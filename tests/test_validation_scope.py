"""Workflow event and path contracts for the live and historical matrices."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import validation_scope as validation


class ScopeTest(unittest.TestCase):
    def pr(self, *files):
        with patch.object(subprocess, "check_output", return_value=b"".join(
            name.encode() + b"\0" for name in files
        )) as git:
            result = validation.scope("pull_request")
        git.assert_called_once_with(
            ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD", "--"]
        )
        return result

    def test_live(self):
        for name in (
            "upstreams.lock.json", "bin/spark", "spark_ds41f/build.py", "docker/Dockerfile",
            "config/attention-1214.json", "config/attention-1221.json", "config/release-tests.json",
            "packages/spark_ds41/spark_ds41/model/model.py",
            "experiments/2026-12-18-1214-attention/spark_ds41/tuned-series",
            "experiments/2026-12-18-1214-attention/spark_ds41/prefill/series",
            "experiments/2026-12-18-1214-attention/upstreams-prefill.lock.json",
            "experiments/2026-12-19-1214-image/cluster.json",
            "experiments/2026-12-19-1214-image/upstreams.lock.json",
            "experiments/2026-12-19-1214-image/source.json",
            "experiments/2026-12-22-1221-attention/cluster.json",
            "experiments/2026-12-22-1221-attention/upstreams.lock.json",
            "experiments/2026-12-22-1221-attention/source.json",
            "experiments/2026-12-19-group-teardown/vllm/verify.py",
            "experiments/2026-12-19-muse-callbacks/render.py",
            "experiments/2026-12-19-muse-callbacks/vllm/0500-muse-token-spans.patch",
            "experiments/2026-10-03-balanced-policy/adaptive.json",
            "patches/vllm/series", "tests/test_attention_1214_ci.py", "tests/test_attention_1221.py",
            "scripts/check_attention_1214.py", ".github/workflows/validate.yml",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.pr(name), (True, False))

    def test_archive(self):
        for name in (
            "experiments/2026-10-18-request-steering/vllm/series",
            "experiments/2026-10-19-r6x-steering-gpu/cluster.json",
            "experiments/2026-10-23-1022-attention-review/cpu-cases.json",
            "experiments/2026-11-28-1126-attention-fixes-rc3/vllm/a.patch",
            "releases/homelab-1126-attention-fixes-rc3/upstreams.lock.json",
            "config/release-tests-1126-attention.json",
            "requirements/steering-1022-cpu.txt", "patches/tile_kernels/series",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.pr(name), (False, True))

    def test_imported_series_and_shared_payloads(self):
        root = "experiments/2026-10-26-spark-ds41f-candidate/"
        for source in ("vllm", "sparknet", "tilelang", "nccl"):
            self.assertEqual(self.pr(f"{root}candidate-83/{source}/series"), (True, False))
        live = root + "candidate-77/tilelang/0003-jit-prepare-and-frozen-kernel-cache.patch"
        old = "experiments/2026-10-05-ced-decoder-routing-mask/vllm/0045-tilelang-ced-decoder-routing-mask.patch"
        shared = root + "1107/tilelang/0001-sm120-mxf8f6f4-block-scaled-mma.patch"
        self.assertEqual(self.pr(live), (True, False))
        self.assertEqual(self.pr(old), (False, True))
        self.assertEqual(self.pr(shared), (True, True))
        self.assertEqual(self.pr(live, old), (True, True))

    def test_nested_entries_resolve_to_repository_paths(self):
        active, old = validation.dependencies()
        self.assertTrue(active & old)
        with patch.object(validation, "paths") as changed:
            for name in sorted(active | old):
                self.assertNotIn("..", Path(name).parts)
                self.assertTrue((validation.ROOT / name).is_file(), name)
                changed.return_value = [name]
                self.assertEqual(validation.scope("pull_request"), (name in active, name in old), name)

    def test_adaptive_nccl_inputs_retain_the_plan_job(self):
        root = "experiments/2026-10-03-balanced-policy/"
        for path in ("upstreams-adaptive.lock.json", "source-adaptive.json", "test-allocation.py"):
            self.assertEqual(self.pr(root + path), (True, False))
        for path in (root + "nccl-adaptive/series", "patches/nccl/0001-ib-cts-nreqs-acquire-fence.patch",
                     "experiments/2026-10-03-nccl-bidirectional/nccl/0002-bidirectional-switchless-rings.patch"):
            self.assertEqual(self.pr(path), (True, True))

    def test_mixed_and_shared_inputs(self):
        for shared in validation.SHARED:
            self.assertEqual(self.pr(shared), (True, True))
        self.assertEqual(self.pr("patches/tile_kernels/old", "patches/tilelang/new"), (True, True))

    def test_quoted_files_and_large_diffs(self):
        self.assertEqual(self.pr("docs/file\npatches/tile_kernels/series"), (False, False))
        files = ["docs/消息.md", "README.md"] * 20000
        self.assertEqual(self.pr("bin/spark", *files, "patches/tile_kernels/series"), (True, True))

    def test_non_pr_events_do_not_need_a_parent_commit(self):
        with patch.object(subprocess, "check_output", side_effect=AssertionError):
            self.assertEqual(validation.scope("schedule"), (True, False))
            self.assertEqual(validation.scope("workflow_dispatch"), (True, False))
            self.assertEqual(validation.scope("workflow_dispatch", True), (True, True))
            with self.assertRaises(ValueError):
                validation.scope("push")

    def test_archived_fault_fixtures_are_independent_of_patch_replay(self):
        for name in ("scripts/check-recovery-fixtures.py", "experiments/2026-10-23-1022-window/site_adapter.py",
                     "experiments/2026-10-24-1022-matched-performance/test_compare.py",
                     "experiments/2026-11-28-1126-tp4-qualification/test_window.py",
                     ".github/workflows/validate.yml", "servebench/load.py"):
            self.assertTrue(validation.fixture_inputs([name]), name)
        self.assertFalse(validation.fixture_inputs(["README.md", "config/attention-1214.json"]))
        self.assertEqual(self.pr("scripts/check-recovery-fixtures.py"), (False, False))

    def test_diff_error_fails_the_job(self):
        with patch.object(subprocess, "check_output", side_effect=subprocess.CalledProcessError(1, "git")):
            with self.assertRaises(subprocess.CalledProcessError):
                validation.scope("pull_request")


if __name__ == "__main__":
    unittest.main()
