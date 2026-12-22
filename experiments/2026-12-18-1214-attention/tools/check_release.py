"""Check the prepared candidate against the upstream gate and recorded 1214 changes."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

EXPERIMENT = Path(__file__).resolve().parents[1]
ROOT = EXPERIMENT.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import release_tests as release  # noqa: E402
import spark_ds41f as spark  # noqa: E402


def main(tuned, manifest, *, prefill=False):
    name = "upstreams-prefill.lock.json" if prefill else (
        "upstreams-tuned.lock.json" if tuned else "upstreams.lock.json"
    )
    # Both optional packages include the bounded scheduler and its tests.
    tuned = tuned or prefill
    lock = json.loads((EXPERIMENT / name).read_text())
    inputs = spark.build_inputs(lock)
    build = spark.build_directory(inputs)
    problems = spark.build_problems(build, inputs)
    if problems:
        raise SystemExit("\n".join(problems))
    vllm = str(build / "src/vllm")
    package = build / "context/spark_ds41-source/tests"
    return check_sources(tuned, manifest, inputs, vllm, package)


def check_sources(tuned, manifest, inputs, vllm, package):
    """Classify the same test set for a full build or a verified CPU export."""
    base_tag = inputs.get("spark_ds41", {}).get("base_tag")
    if base_tag:
        raw = subprocess.check_output(
            ["git", "show", f"{base_tag}:config/release-tests.json"], cwd=ROOT
        )
        with tempfile.TemporaryDirectory() as cfg_tmp:
            cfg_path = Path(cfg_tmp) / "release-tests.json"
            cfg_path.write_bytes(raw)
            config = release.load_config(cfg_path)
    else:
        config = release.load_config(ROOT / "config/release-tests.json")
    downstream = json.loads((EXPERIMENT / "release-tests.json").read_text())
    for path, reason in downstream["retired"].items():
        relative = Path(path).relative_to("packages/spark_ds41/tests")
        if not reason or path not in config["gate"] or (package / relative).exists():
            raise SystemExit(f"Review retired candidate-83 loop test: {path}")
        del config["gate"][path]
    for group in ("gate", "periodic"):
        additions = dict(downstream[group])
        if tuned:
            additions.update(downstream["tuned"].get(group, {}))
        for path, reason in additions.items():
            if release.classify(path, config):
                raise SystemExit(f"Already classified upstream: {path}")
            config[group][path] = reason
    with tempfile.TemporaryDirectory() as work:
        merged = Path(work) / "release-tests.json"
        merged.write_text(json.dumps(config))
        base, head = inputs["vllm"]["revision"], inputs["vllm"]["patch_head"]
        result = release.check(vllm, base, head, str(merged), pkg_tests=package)
        if not result and manifest:
            return release.gate(vllm, head, str(manifest), str(merged), pkg_tests=package)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    variants = parser.add_mutually_exclusive_group()
    variants.add_argument("--tuned", action="store_true")
    variants.add_argument("--prefill", action="store_true")
    parser.add_argument("--manifest", type=Path)
    options = parser.parse_args()
    sys.exit(main(options.tuned, options.manifest, prefill=options.prefill))
