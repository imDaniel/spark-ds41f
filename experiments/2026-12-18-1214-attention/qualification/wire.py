"""Replay fractional scales and both wire spellings on an isolated TP4 endpoint."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib import error, request
import uuid

import workloads

sys.path.insert(0, str(workloads.PR60))
import targeted


def require(valid, message):
    if not valid:
        raise ValueError(message)


def reject(base, path, body):
    payload = request.Request(base + path, json.dumps(body).encode(),
                              headers={"Content-Type": "application/json"})
    try:
        with request.urlopen(payload, timeout=60) as response:
            require(body["stream"], "Server accepted invalid steering parameters")
            rejected = False
            for raw in response:
                if not raw.startswith(b"data:"):
                    continue
                stanza = raw[5:].strip()
                if stanza == b"[DONE]":
                    break
                message = json.loads(stanza)
                if message.get("error"):
                    require(message["error"].get("code") == 400, "Unexpected SSE error")
                    rejected = True
                for choice in message.get("choices", []):
                    delta = choice.get("delta", {})
                    require(not choice.get("text") and not any(
                        delta.get(k) for k in ("content", "reasoning", "reasoning_content", "tool_calls")
                    ), "Server emitted output before rejecting a request")
            require(rejected, "Invalid steering parameters did not trigger a stream error")
            return {"transport": "sse", "status": 400}
    except error.HTTPError as exc:
        with exc:
            result = json.load(exc)
            require(exc.code == 400 and ("error" in result or result.get("code") == 400),
                    f"Unexpected rejection on {path} ({exc.code})")
        return {"transport": "http", "status": 400}


def run(output, verify):
    base = "http://127.0.0.1:8000"
    profile = workloads.PROFILE["profile_id"]
    targeted.PROFILE = profile
    nonce = uuid.uuid4().hex
    text = "Report the measured water level in metres. " * 800
    ids = targeted.post(base, "/tokenize", {"model": targeted.MODEL, "prompt": text})["tokens"][:4096]
    require(len(ids) == 4096, "Incomplete prompt")
    report = {"status": "running", "rows": []}
    output.mkdir(exist_ok=False)

    def save():
        (output / "wire.json").write_text(json.dumps(report, indent=2) + "\n")

    def sample(scale, mode, length=24, barrier=None):
        body = targeted.completion(ids, None, nonce, length)
        fields = {"steering_profile": profile, "steering_scale": scale}
        if mode == "top":
            body.update(fields)
        elif mode == "nested":
            body["vllm_xargs"] = fields
        elif mode == "both":
            body.update(fields, vllm_xargs=fields.copy())
        elif mode == "default" and scale == 1:
            body["steering_profile"] = profile
        elif mode == "empty" and scale == 0:
            pass
        else:
            raise ValueError("Unknown probe")
        if barrier:
            barrier.wait(20)
        response = targeted.post(base, "/v1/completions", body)
        usage = response["usage"]
        item = response["choices"][0]
        tokens = item["token_ids"]
        require(item["finish_reason"] == "length" and len(tokens) == usage["completion_tokens"] == length
                and usage["prompt_tokens"] == len(ids), "Response length differs")
        return dict(scale=scale, mode=mode, length=length, cached=usage["prompt_tokens_details"]["cached_tokens"],
                    digest=hashlib.sha256(json.dumps(tokens).encode()).hexdigest(), prefix=tokens[:24])

    scales = (0, 1, 0.375, 4)
    reference = {}
    for scale in scales:
        verify()
        for i, mode in enumerate(("top", "nested", "both")):
            row = sample(scale, mode)
            report["rows"].append(row)
            save()
            require(row["cached"] == (0 if i == 0 else 3840), "Wire forms did not share exactly one scale key")
            require(row["prefix"] == reference.setdefault(scale, row["prefix"]), "Wire token IDs differ")
    for scale, mode in [(0, "empty"), (1, "default")]:
        row = sample(scale, mode)
        report["rows"].append(row)
        save()
        require(row["cached"] == 3840 and row["prefix"] == reference[scale], "Default form differs")
    rejected = [
        {"steering_profile": profile, "steering_scale": True},
        {"vllm_xargs": {"steering_profile": profile, "steering_scale": False}},
        {"steering_profile": profile, "steering_scale": 1, "vllm_xargs": {"steering_scale": 2}},
        {"steering_profile": profile, "vllm_xargs": {"steering_profile": "unregistered"}},
        {"steering_scale": 0.375},
        {"steering_profile": "unregistered", "steering_scale": 0},
        {"steering_profile": profile, "steering_scale": 4.00000001},
        {"steering_profile": profile, "steering_scale": -0.01},
    ]
    report["rejections"] = []
    for path, prompt in [("/v1/completions", {"prompt": "Test"}),
                         ("/v1/chat/completions", {"messages": [{"role": "user", "content": "Test"}]})]:
        verify()
        for idx, fields in enumerate(rejected):
            body = {"model": targeted.MODEL, "max_tokens": 1, **prompt, **fields}
            for stream in (False, True):
                body["stream"] = stream
                rejection = reject(base, path, body)
                report["rejections"].append(dict(path=path, case=idx, stream=stream, **rejection))
                save()
    targeted.wait_requests(base, 0, 20)
    verify()
    barrier = threading.Barrier(16)
    peak = 0
    with ThreadPoolExecutor(max_workers=16) as pool:
        tasks = [pool.submit(sample, scale, mode, 128, barrier)
                 for mode in ("nested", "top", "both", "nested") for scale in scales]
        while any(not f.done() for f in tasks):
            peak = max(peak, targeted.request_counts(base)["num_requests_running"])
            time.sleep(0.1)
        mixed = [f.result() for f in tasks]
    report.update(mixed=mixed, peak=peak)
    save()
    require(peak == 16, "Did not observe all 16 streams")
    for row in mixed:
        require(row["cached"] == 3840 and row["prefix"] == reference[row["scale"]], "Slot crossover")
    targeted.wait_requests(base, 0, 20)
    verify()
    report.update(status="passed")
    save()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=["wire"])
    p.add_argument("--receipt", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--corpus", type=Path)
    args = p.parse_args()
    output, receipt = args.out.resolve(), args.receipt.resolve()
    require(output.parent == receipt.parent and not output.exists(), "Need a new result directory")
    start = json.loads(receipt.read_text())["identity"]
    require(subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() == start["deployment_commit"]
            and not subprocess.check_output(["git", "status", "--porcelain"]), "Checkout differs")

    def verify():
        return workloads.window(receipt, start)

    verify()
    run(output, verify)
    verify()
    with (output / "engine-start.json").open("x") as f:
        json.dump({**start, "stage": args.stage}, f, indent=2)
    print(args.stage, "passed", flush=True)


if __name__ == "__main__":
    main()
