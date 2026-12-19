"""Run the PR 60 HTTP, capacity and Sonar workloads on the isolated 1214 endpoint.

The controller supplies a four-rank attestation and fresh thermal samples. Its
per-host guards own the window. All output paths must be private and distinct.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT = Path.cwd()
ARM = ROOT / "experiments/2026-12-18-1214-attention"
PR60 = ROOT / "experiments/2026-11-28-pr60-tp4"
PROFILE = json.loads((ARM / "profile.json").read_text())
NODES = {f"spark{n:02d}" for n in range(1, 5)}
sys.path[:0] = [str(PR60), str(ROOT)]
import qualify as previous
from spark_ds41f import sonar


def inputs(benchmark, corpus):
    identity = sonar.revision()
    if not identity["pinned"] or identity["dirty"]:
        raise ValueError("Unpinned or dirty Sonar checkout")
    for name in ("client", "load", "prom", "prompts", "report"):
        setattr(benchmark, name, sonar.module(name))
    sources = json.loads((benchmark.HERE / "external-inputs.json").read_text())["files"]
    files = []
    for name, digest in sorted(sources.items()):
        path = Path(name) if corpus is None else corpus / Path(name).name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Benchmark document source changed at {path.name}")
        files.append(path)
    if not files or len(set(files)) != len(sources):
        raise ValueError("Missing or ambiguous benchmark text inputs")
    # The historical corpus is data only. Do not add its directory to sys.path.
    benchmark.prompts.standard_library_sources = lambda: files.copy()
    history = json.loads((benchmark.HERE / "history.json").read_text())
    if benchmark.prompts.digest(benchmark.prompts.load(str(benchmark.HERE / "prompts.jsonl"))) != history["prompts_sha256"]:
        raise ValueError("Historical prompt digest differs")
    identity.update(stream_collector="text-chunks", document_files=len(files),
                    corpus_sha256=hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest())
    return identity


def window(receipt, start):
    hold = json.loads((Path.home() / "spark-hold.json").read_text())
    if hold["window"] != start["window_id"] or hold["commit"] != start["deployment_commit"]:
        raise RuntimeError("Lost qualification window")
    if (Path.home() / "spark-request.json").exists():
        raise RuntimeError("Another user requested the cluster")
    if set(start["ranks"]) != NODES or len({v["container_id"] for v in start["ranks"].values()}) != 4:
        raise RuntimeError("Incomplete TP4 start receipt")
    if start["profile_sha256"] != PROFILE["profile_sha256"]:
        raise RuntimeError("Unexpected startup profile")
    if not 0 <= time.time() - receipt.stat().st_mtime < 45:
        raise RuntimeError("The four-rank controller heartbeat expired")
    current = json.loads(receipt.read_text())
    if current["identity"] != start:
        raise RuntimeError("The worker group changed during the qualification stage")
    return {"site_nodes": sorted(NODES)}, receipt.parent


def temperatures(receipt, verify, output):
    deadline = time.monotonic() + 600
    while True:
        verify()
        rows = json.loads(receipt.read_text())["thermal"]
        with (output / "thermal.jsonl").open("a") as stream:
            stream.write(json.dumps(rows) + "\n")
        if (len(rows) == 4 and {r["node"] for r in rows} == NODES and all(
                0 <= r["hottest_c"] < 55 and 0 <= time.time() - r["at"] < 20 for r in rows)):
            return rows
        if time.monotonic() >= deadline:
            raise RuntimeError("Four-node thermal baseline unavailable")
        time.sleep(5)


def parity(base, output):
    """Compare ordinary and explicit zero with distinct cold and warm cache keys."""
    import targeted

    output.mkdir(exist_ok=False)
    results = []
    for prompt in ("Return the decimal value of 19 + 23.", "The chemical symbol for silver is",
                   "请用一句话介绍水的三态。", "Write a Python function for the mean of a list."):
        salt = uuid.uuid4().hex
        ids = targeted.post(base, "/tokenize", {"model": targeted.MODEL, "prompt": prompt})["tokens"]
        control = None
        for scale in (None, 0, 1, 4, 0, None):
            body = targeted.completion(ids, scale, salt, 32)
            response = targeted.post(base, "/v1/completions", body)
            answer = response["choices"][0]
            if not answer["token_ids"] or len(answer["token_ids"]) != 32:
                raise AssertionError("Incomplete parity response")
            if control is None:
                control = answer["token_ids"]
            if scale in (None, 0) and answer["token_ids"] != control:
                raise AssertionError("Ordinary and zero-scale token IDs differ")
            results.append({"scale": scale, "tokens": answer["token_ids"], "usage": response["usage"]})
        (output / "parity.json").write_text(json.dumps(results))
    if len(results) != 24:
        raise AssertionError("Incomplete parity cohort")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["inputs", "targeted", "functional", "capacity", "performance", "parity"])
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Checks require Python assertions")
    benchmark = previous.workload()
    pinned = inputs(benchmark, args.corpus)
    if args.stage == "inputs":
        print(json.dumps(pinned))
        return
    import capacity_requests
    import functional
    import targeted

    output, receipt = args.out.resolve(), args.receipt.resolve()
    if output.parent != receipt.parent or output.exists():
        raise ValueError("Choose a fresh directory under the operation root")
    start = json.loads(receipt.read_text())["identity"]
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != start["deployment_commit"]:
        raise ValueError("Controller commit and host checkout differ")
    if subprocess.check_output(["git", "status", "--porcelain"]):
        raise ValueError("Host checkout has uncommitted changes")

    def verify():
        return window(receipt, start)

    verify()
    profile = PROFILE["profile_id"]
    targeted.PROFILE = benchmark.PROFILE = benchmark.functional.client.PROFILE = profile
    functional.cache_screen.PROFILE = capacity_requests.client.PROFILE = profile
    benchmark.functional.client.BASE = capacity_requests.client.BASE = benchmark.BASE
    if args.stage == "targeted":
        targeted.run(output)
    elif args.stage == "functional":
        functional.run(output)
    elif args.stage == "parity":
        parity(benchmark.BASE, output)
    elif args.stage == "capacity":
        capacity_requests.CASES = previous.capacity_cases(capacity_requests.CASES)
        capacity_requests.run(output)
    else:
        benchmark.require_window = verify
        benchmark.thermal_gate = lambda _site, dest: temperatures(receipt, verify, dest)
        os.environ["SONAR_STREAM_COLLECTOR"] = "text-chunks"
        try:
            benchmark.run(output)
        finally:
            if output.is_dir():
                (output / "sonar.json").write_text(json.dumps(pinned, indent=2) + "\n")
    verify()
    with (output / "engine-start.json").open("x") as stream:
        json.dump({**start, "stage": args.stage}, stream, indent=2)
    print(args.stage, "passed", flush=True)


if __name__ == "__main__":
    main()
