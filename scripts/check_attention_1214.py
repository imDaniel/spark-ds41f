#!/usr/bin/env python3
"""Exercise the 1214 package series on the verified, shared vLLM checkout."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/2026-12-18-1214-attention"
REPORTS = ROOT / ".work/attention-1214"
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(EXPERIMENT / "tools")]

import check_release  # noqa: E402
from check_steering_cpu import check_report, pytest_environment  # noqa: E402
import spark_ds41f as spark  # noqa: E402


MODEL = "tests/models/test_deepseek_v4_1_steering_"
# The OpenAI wire classes and real worker hooks need the serving image. Keep
# them mandatory in the native gate. This subset runs with the CPU-only lock.
PACKAGE = (
    *(f"{MODEL}{group}.py" for group in ("identity", "profile", "request", "rows", "state")),
    f"{MODEL}consume.py::test_actual_consumer_formula_matches_fp64_and_skips_zero_loads",
    f"--deselect={MODEL}request.py::test_openai_wire_boolean_is_not_coerced_into_a_dose",
)


def cases():
    data = json.loads((EXPERIMENT / "cpu-cases.json").read_text())
    if data.get("schema_version") != 1 or set(data) != {"schema_version", "package", "protocol", "scheduler"}:
        raise ValueError("Invalid 1214 CPU manifest")
    for key in ("package", "protocol", "scheduler"):
        items = data[key]
        if (not isinstance(items, list) or not items
                or any(not isinstance(x, str) or "::test_" not in x for x in items)
                or items != sorted(set(items))):
            raise ValueError(f"Invalid pinned {key} collection")
    return data


def verify(report, expected):
    counts = check_report(report, expected)
    if any(len(case) and any(case.find(tag) is not None for tag in ("failure", "skipped", "error"))
           for case in ET.parse(report).iter("testcase")):
        raise ValueError("Inconsistent 1214 CPU outcomes")
    return counts["tests"]


def run_tests(source, directory, name, selection, expected):
    report = REPORTS / f"{name}.xml"
    report.unlink(missing_ok=True)
    env = pytest_environment()
    if name.endswith("-scheduler"):
        env["SPARK_DS41F_BOUNDED_TP4"] = "1"
    env.update(PYTHONPATH=str(source), STEERING_VLLM_SOURCE=str(source),
               DO_NOT_TRACK="1", OMP_NUM_THREADS="2", PYTHONNOUSERSITE="1")
    subprocess.run([
        sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
        "--noconftest", "--rootdir=.", "-o", "addopts=", "-o", "junit_family=xunit1",
        "--junitxml", str(report), *selection,
    ], cwd=directory, env=env, check=True)
    passed = verify(report, expected)
    print(f"{name} passed all {passed} pinned cases", flush=True)


def integrated_source(parent):
    """Check the service tree and the exact 34-patch intermediate without a second fetch."""
    service = spark.read_cluster("config/attention-1214.json")
    lock = spark.read_json(service["upstreams_config"])
    inputs = spark.build_inputs(lock)
    if inputs["spark_ds41"] != parent["spark_ds41"]:
        raise SystemExit("Service package differs from the measured prefill version")
    source = spark.build_directory(inputs) / "src/vllm"
    problems = spark.project_problems(source, inputs["vllm"])
    if problems:
        raise SystemExit("\n".join(problems))
    before = parent["vllm"]
    if (spark.git_output(source, "rev-parse", "HEAD~2") != before["patch_head"]
            or spark.git_output(source, "rev-parse", "HEAD~2^{tree}") != before["expected_tree"]):
        raise SystemExit("Unexpected parent of the two service fixes")
    checks = {
        "vllm/parser/muse.py": "2026-12-19-muse-callbacks/render.py",
        "vllm/distributed/parallel_state.py": "2026-12-19-group-teardown/vllm/verify.py",
    }
    changed = spark.git_output(source, "diff", "--name-only", "HEAD~2", "HEAD").splitlines()
    if sorted(changed) != sorted(checks):
        raise SystemExit("Unexpected changes beyond the parser and shared group fixes")
    with tempfile.TemporaryDirectory(prefix="attention-parent-") as work:
        # The original verifiers also check the callback's caller and exercise real Gloo groups.
        for path in (*checks, "vllm/parser/engine/streaming_parser_engine.py"):
            target = Path(work) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(subprocess.check_output(["git", "show", f"HEAD~2:{path}"], cwd=source))
        for module, check in checks.items():
            rendered = Path(work) / Path(module).name
            subprocess.run([sys.executable, "-B", str(ROOT / "experiments" / check),
                            work, "--output", str(rendered)], check=True)
            if rendered.read_bytes() != (source / module).read_bytes():
                raise SystemExit(f"Service module differs from verified patch: {module}")
    return source, inputs["vllm"]


def main():
    expected = cases()
    REPORTS.mkdir(parents=True, exist_ok=True)
    locks = {
        "reference": "upstreams.lock.json",
        "prefill": "upstreams-prefill.lock.json",
        "tuned": "upstreams-tuned.lock.json",
    }
    records = {
        name: spark.build_inputs(json.loads((EXPERIMENT / filename).read_text()))
        for name, filename in locks.items()
    }
    base = records["reference"]
    if any(r["vllm"] != base["vllm"] for r in records.values()):
        raise SystemExit("The 1214 recipes no longer share one vLLM source")
    source, service_vllm = integrated_source(records["prefill"])
    # The heap-freeze regression builds a real OPT engine on a shared-memory GPU.
    # Verify that the test overlay changes only its memory budget, without executing GPU code.
    original = (source / "tests/v1/worker/test_gpu_worker.py").read_bytes()
    bounded = subprocess.check_output(
        [sys.executable, "-B", str(EXPERIMENT / "qualification/real_configs.py")], input=original,
    )
    budget = b", gpu_memory_utilization=0.20"
    if bounded.count(budget) != 1 or bounded.replace(budget, b"") != original:
        raise SystemExit("Unexpected worker memory overlay")
    for name, inputs in records.items():
        with tempfile.TemporaryDirectory(prefix="attention-1214-") as work:
            package = Path(work) / "spark_ds41"
            record = inputs["spark_ds41"]
            spark.export_spark_package(record, package)
            if spark.tree_digest(package) != record["expected_tree"]:
                raise SystemExit(f"{name} export does not match the locked tree")
            if check_release.check_sources(
                name != "reference", None, {**inputs, "vllm": service_vllm}, str(source), package / "tests"
            ):
                raise SystemExit(f"{name} release test classification failed")
            run_tests(source, package, name, PACKAGE, expected["package"])
            if name != "reference":
                run_tests(source, package, f"{name}-scheduler",
                          ("tests/v1/core/test_tp4_bounded_prefill.py",), expected["scheduler"])
    run_tests(source, EXPERIMENT / "qualification", "protocol",
              ("test_cpu_protocol.py",), expected["protocol"])


if __name__ == "__main__":
    main()
