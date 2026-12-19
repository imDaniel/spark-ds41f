"""Compare two starts of each 1214 recipe under the PR 60 measurement rules."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

ROOT = Path.cwd().resolve()
ARM = ROOT / "experiments/2026-12-18-1214-attention"
PR60 = ROOT / "experiments/2026-11-28-pr60-tp4"
sys.path.insert(0, str(ROOT))

from spark_ds41f import read_cluster, sonar  # noqa: E402

SPEC = importlib.util.spec_from_file_location("tp4_metrics", PR60 / "compare.py")
metrics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(metrics)


def read(path):
    return json.loads(path.read_text())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def recipe_hashes(name, recipe):
    """Also accept the measured prefill overlay with its staging lock path."""
    data = recipe.read_bytes()
    hashes = {hashlib.sha256(data).hexdigest()}
    if name == "prefill":
        public = b"/upstreams-prefill.lock.json"
        if data.count(public) != 1:
            raise ValueError("Missing or ambiguous prefill lock")
        staged = data.replace(public, b"/upstreams-prefill.local.json")
        hashes.add(hashlib.sha256(staged).hexdigest())
    return hashes


def check_starts(reference, tuned):
    """Bind workload receipts to both tested source variants and all 16 containers."""
    profile = read(ARM / "profile.json")
    controls = []
    seen = set()
    receipts = []
    primary = read(reference[0] / "engine-start.json")["arm"]
    if primary not in ("reference", "parameters"):
        raise ValueError("Expected the reference 1214 package")
    candidate = read(tuned[0] / "engine-start.json")["arm"]
    if candidate not in ("cluster", "bf16", "prefill"):
        raise ValueError("Expected a tuned 1214 recipe")
    for name, pair, other in ((primary, reference, tuned), (candidate, tuned, reference)):
        recipe = ARM / "qualification" / f"{name}.json"
        config = read_cluster(str(recipe.relative_to(ROOT)))
        labels = config["container"]["expected_labels"]
        starts = metrics.independent_starts(pair, read(other[0] / "engine-start.json")["image_id"])
        hashes = recipe_hashes(name, recipe)
        if name in ("parameters", "bf16", "prefill"):
            tested = {boot.get("recipe_sha256") for boot in starts}
            if len(tested) != 1 or not tested <= hashes:
                raise ValueError(f"Changed or inconsistent {name} recipe")
        if name == "bf16" and config["environment"].get("SPARK_DS41F_WOA_MXFP8") != "0":
            raise ValueError("The BF16 isolation recipe changed")
        for boot in starts:
            if (boot.get("stage") != "performance" or boot["arm"] != name
                    or boot["profile_sha256"] != profile["profile_sha256"]
                    or boot["vllm_tree"] != labels["local.spark-ds41f.vllm.tree"]
                    or boot["package_tree"] != labels["local.spark-ds41f.spark_ds41.tree"]):
                raise ValueError("Unexpected recipe, phase or source")
            controls.append((boot["deployment_commit"], boot["vllm_tree"], boot["profile_sha256"]))
            for node in sorted(boot["ranks"]):
                rank = boot["ranks"][node]
                if rank["container_id"] in seen or not re.fullmatch("[0-9a-f]{64}", rank["cmd"]):
                    raise ValueError("Container reused or command digest missing")
                seen.add(rank["container_id"])
        for node in starts[0]["ranks"]:
            if starts[0]["ranks"][node]["cmd"] != starts[1]["ranks"][node]["cmd"]:
                raise ValueError("Launch arguments changed between engine starts")
        receipts.append({
            "recipe": name, "image_id": starts[0]["image_id"], "package_tree": starts[0]["package_tree"],
            "boots": [digest(start["ranks"]) for start in starts],
        })
    if len(set(controls)) != 1 or len(seen) != 16:
        raise ValueError("All four starts must use the same controller, engine and profile")
    return controls[0], receipts


def compare(reference, tuned):
    common, receipts = check_starts(reference, tuned)
    client = sonar.revision()
    if client["dirty"] or not client["pinned"]:
        raise ValueError("The pinned Sonar checkout is required")
    documents = read(ROOT / "experiments/2026-10-24-1022-matched-performance/external-inputs.json")["files"]
    pin = dict(client, corpus_sha256=digest(documents), document_files=len(documents))
    cohorts = [metrics.read_cohort(d, pin) for d in reference + tuned]
    if any(cohort["workloads"] != cohorts[0]["workloads"] for cohort in cohorts):
        raise ValueError("Prompts or workload definitions are not paired")
    profile = read(ARM / "profile.json")["profile_id"]
    if any(w["extra_body"]["steering_profile"] != profile
           for cohort in cohorts for w, _ in cohort["workloads"]):
        raise ValueError("Unexpected steering selection")
    hashes = [[raw["sha256"] for raw in cohort["inputs"]] for cohort in cohorts]
    if len({h for group in hashes for h in group}) != 24:
        raise ValueError("Missing or duplicate timed receipts")
    report, stats = sonar.module("report"), sonar.module("stats")
    comparisons = []
    for cell in dict.fromkeys(metrics.historical.CASES):
        a = metrics.cell_summary(cohorts[:2], cell, report, stats)
        b = metrics.cell_summary(cohorts[2:], cell, report, stats)
        base, candidate = a["pooled"]["metrics"], b["pooled"]["metrics"]
        comparisons.append({
            "scale": cell[0], "concurrency": cell[1],
            "reference": a, "tuned": b,
            "change_pct": {k: metrics.pct(base[k], v) for k, v in candidate.items()},
            "boot_comparison": {
                k: metrics.metric_comparison(k, a["boots"], b["boots"], stats) for k in candidate
            },
        })
    return {
        "schema": "matched-1214-tp4/1", "deployment_commit": common[0],
        "vllm_tree": common[1], "profile_sha256": common[2], "client": pin,
        "engine_starts": receipts, "raw_sha256": hashes,
        "workload_sha256": digest(cohorts[0]["workloads"]), "comparisons": comparisons,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, nargs=2, required=True)
    parser.add_argument("--tuned", type=Path, nargs=2, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.reference, args.tuned)
    with args.output.open("x") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")
    for row in result["comparisons"]:
        print(row["scale"], row["concurrency"], row["change_pct"]["output_tps"],
              row["boot_comparison"]["output_tps"]["verdict"])
