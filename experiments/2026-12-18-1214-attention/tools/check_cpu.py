"""Run the host subset in a candidate image with GPU devices hidden."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

SOURCE = Path("/opt/spark-ds41f/candidate")
BOOT = """
import sys
import vllm.platforms as platforms
from vllm.platforms.cpu import CpuPlatform
platforms._current_platform = CpuPlatform()
import vllm.tilelang_utils as tilelang
tilelang._ensure_tilelang_imported()
if sys.argv.pop(1) == "package":
    import tests.conftest
import pytest
raise SystemExit(pytest.main(sys.argv[1:]))
"""
ENGINE = [
    "tests/tokenizers_/test_deepseek_v41.py",
    "tests/tokenizers_/test_1214_tool_roundtrip.py",
    "tests/parser/engine/test_deepseek_v41.py",
    "tests/parser/engine/test_token_id_scanner.py",
    "tests/parser/engine/test_deepseek_v41_token_provenance.py",
    "tests/parser/engine/test_1214_byte_fallback.py",
    "tests/v1/core/test_1214_steering_cache.py",
    "tests/v1/worker/test_gpu_model_runner_v2_cudagraph_profiling.py",
]
PACKAGE = [
    "tests/v1/core/test_idle_burst_coalesce.py",
    "tests/kernels/quantization/test_deepseek_v41_block_scale_words.py",
    "tests/parser/engine/test_deepseek_v41_dsml_provenance.py",
    "tests/parser/engine/test_token_id_scanner_provenance.py",
    "tests/parser/test_deepseek_v41_structural_closers.py",
    "tests/tokenizers_/test_deepseek_v41_extensions.py",
    "tests/v1/spec_decode/test_verify_and_finish_shard_guard.py",
    "tests/test_cluster_features.py",
    "tests/v1/core/test_ced_prefix_restore.py",
    "tests/v1/core/test_ced_prefix_window.py",
    "tests/v1/worker/test_prompt_score_positions.py",
    "tests/kernels/attention/test_deepseek_v41_candidate_blocks.py",
    "tests/kernels/attention/test_deepseek_v41_tilelang.py",
    "tests/kernels/quantization/test_deepseek_v41_tilelang_wo.py",
    "tests/kernels/quantization/test_deepseek_v41_tilelang_linear.py",
    "tests/kernels/test_deepseek_v41_tilelang_collectives.py",
    *[f"tests/models/test_deepseek_v4_1_{test}.py" for test in (
        "attention", "ced_model", "ced_sp", "sp_prefill", "glp", "prepare",
        "steering_consume", "steering_gpu", "steering_identity", "steering_profile",
        "steering_request", "steering_rows", "steering_state",
    )],
]


def run(root, group, files, env):
    print(f"Running {group} host checks", flush=True)
    subprocess.run([
        sys.executable, "-c", BOOT, group, "--noconftest", "-p", "no:cacheprovider",
        "--rootdir=.", "-q", "-rs", "--tb=short", *files,
    ], cwd=root, env=env, check=True)


def main(options):
    repo = options.repo.resolve()
    if not Path("/models/tokenizer.json").is_file():
        raise SystemExit("Mount the pinned 1214 checkpoint read-only at /models")
    env = dict(os.environ, HF_HUB_OFFLINE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               PYTHONDONTWRITEBYTECODE="1", VLLM_USE_V2_MODEL_RUNNER="1",
               SPARK_DS41F_BOUNDED_TP4="0", CUDA_VISIBLE_DEVICES="")
    base = json.loads((repo / "config/release-tests.json").read_text())
    tokenizer_omissions = ["--deselect=" + node for node in base["deselect"]
                           if node.startswith(ENGINE[0] + "::")]
    native = repo / "scripts/release_tests/test_native_arguments.py"
    run(options.vllm, "engine", [*ENGINE, str(native), *tokenizer_omissions], env)
    run(options.vllm, "cache", [
        "tests/v1/core/test_kv_cache_utils.py", "tests/v1/engine/test_llm_engine.py",
        "-k", "block_hash or cache_salt or hash_request or profile_controls or "
        "duplicate_profile or forwards_mm or dummy_batch or prepare_on_startup",
    ], env)
    run(options.package, "package", [
        "tests/v1/core/test_aligned_prefill_chunks.py", "tests/v1/core/test_prefill_yield.py",
    ], env)
    files = list(PACKAGE)
    if options.tuned or options.prefill:
        env.update(SPARK_DS41F_BOUNDED_TP4="1", SPARK_DS41F_PREFILL_FP8_K64="1")
        if options.tuned:
            env["SPARK_DS41F_MOE_SLICE_TOKENS"] = "32768"
        else:
            env.pop("SPARK_DS41F_MOE_SLICE_TOKENS", None)
            env.pop("SPARK_DS41F_WOA_MXFP8", None)
        files.append("tests/v1/core/test_tp4_bounded_prefill.py")
    run(options.package, "package", files, env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--vllm", type=Path, default=SOURCE / "vllm")
    parser.add_argument("--package", type=Path, default=SOURCE / "spark_ds41")
    variants = parser.add_mutually_exclusive_group()
    variants.add_argument("--tuned", action="store_true")
    variants.add_argument("--prefill", action="store_true")
    main(parser.parse_args())
