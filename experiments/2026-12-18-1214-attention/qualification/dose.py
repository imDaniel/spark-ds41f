"""Check active scale selection using distinguishable single-request references."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

import workloads

sys.path.insert(0, str(workloads.PR60))
import targeted

BASE = "http://127.0.0.1:8000"
SCALES = (0, 0.375, 1, 4)
PROMPTS = (
    "Return the decimal value of 19 + 23.",
    "The chemical symbol for silver is",
    "请用一句话介绍水的三态。",
    "Write a Python function for the mean of a list.",
)
TOKENS = 96


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def generate(tokens, question, scale, wave):
    body = targeted.completion(tokens, scale, uuid.uuid4().hex, TOKENS)
    if wave == 1:
        if scale == 0:
            del body["steering_profile"], body["steering_scale"]
        elif scale == 1:
            del body["steering_scale"]
    if wave == 2:
        body["vllm_xargs"] = {key: body.pop(key) for key in ("steering_profile", "steering_scale")}
    body["logprobs"] = 5
    start = time.monotonic()
    response = targeted.post(BASE, "/v1/completions", body)
    usage = response["usage"]
    result = response["choices"][0]
    output = result["token_ids"]
    first = result["logprobs"]["top_logprobs"][0]
    require(result["finish_reason"] == "length" and len(output) == usage["completion_tokens"] == TOKENS
            and usage["prompt_tokens"] == len(tokens), "Incomplete steering probe")
    require(usage["prompt_tokens_details"]["cached_tokens"] == 0, "Unexpected prefix reuse")
    require(first, "No first-step token log probabilities")
    return dict(question=question, scale=scale, wave=wave, token_ids=output, first=first,
                tokens_sha256=digest(output), first_sha256=digest(first), sent=start)


def run(output, verify):
    targeted.PROFILE = workloads.PROFILE["profile_id"]
    ids = [targeted.post(BASE, "/tokenize", {"model": targeted.MODEL, "prompt": p})["tokens"] for p in PROMPTS]
    output.mkdir(exist_ok=False)
    log = {"status": "running", "single": [], "mixed": [], "peaks": []}

    def save():
        (output / "dose.json").write_text(json.dumps(log) + "\n")

    targeted.wait_requests(BASE, 0, 30)
    reference = {}
    for i, tokens in enumerate(ids):
        verify()
        for scale in SCALES:
            row = generate(tokens, i, scale, 0)
            reference[i, scale] = row
            log["single"].append(row)
            save()
    print("single references complete", flush=True)
    log["distinct"] = [
        {k: len({reference[i, scale][k] for scale in SCALES}) for k in ("tokens_sha256", "first_sha256")}
        for i in range(len(ids))
    ]
    save()
    for wave in (1, 2):
        verify()
        targeted.wait_requests(BASE, 0, 30)
        peak = 0
        with ThreadPoolExecutor(16) as workers:
            futures = []
            for j in range(16):
                i = j % 4
                scale = SCALES[(j // 4 + wave - 1) % 4]
                futures.append(workers.submit(generate, ids[i], i, scale, wave))
                time.sleep(0.012)
            while any(not task.done() for task in futures):
                peak = max(peak, targeted.request_counts(BASE)["num_requests_running"])
                time.sleep(0.08)
            mixed = [task.result() for task in futures]
        log["peaks"].append(peak)
        for row in mixed:
            expected = reference[row["question"], row["scale"]]
            row["tokens_equal"] = expected["token_ids"] == row["token_ids"]
            row["first_equal"] = expected["first"] == row["first"]
        log["mixed"].extend(mixed)
        print("wave", wave, "peak", peak, "token matches", sum(r["tokens_equal"] for r in mixed),
              "first distribution matches", sum(r["first_equal"] for r in mixed), flush=True)
        save()
    verify()
    targeted.wait_requests(BASE, 0, 30)
    require(all(d["first_sha256"] == 4 for d in log["distinct"]), "Indistinguishable scales")
    require(log["peaks"] == [16, 16], "Did not observe both 16-way batches")
    require(all(r["tokens_equal"] and r["first_equal"] for r in log["mixed"]),
            "First-step log probabilities or output IDs changed under batching")
    log["status"] = "passed"
    save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["dose"])
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--corpus", type=Path)
    args = parser.parse_args()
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
