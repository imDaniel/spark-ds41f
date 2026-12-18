"""The local runtime package can be patched without changing its frozen source."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import spark_ds41f as spark


class LocalPackageSeries(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = self.root = Path(temp.name).resolve()
        checkout = mock.patch.object(spark, "ROOT", root)
        checkout.start()
        self.addCleanup(checkout.stop)
        for name in ("base", "patched", "downstream", "shared"):
            (root / name).mkdir()
        (root / "base/operator").write_text("base\n")
        (root / "patched/operator").write_text("patched\n")
        self.patch = root / "shared/0500-operator.patch"
        self.patch.write_text(
            "diff --git a/operator b/operator\n"
            "--- a/operator\n+++ b/operator\n@@ -1 +1 @@\n-base\n+patched\n"
        )
        (root / "shared/series").write_text(self.patch.name + "\n")
        (root / "downstream/series").write_text("include ../shared/series\n")
        self.package = {
            "path": "base",
            "version": "test",
            "base_tree": spark.tree_digest(root / "base"),
            "expected_tree": spark.tree_digest(root / "patched"),
            "patch_series": "downstream/series",
            "patch_count": 1,
        }
        self.package["patchset_sha256"] = spark.patchset_sha256(self.package)
        self.out = root / "context"

    def test_untouched_package_has_legacy_identity(self) -> None:
        source = {"path": "base", "version": "test"}
        record = spark.package_inputs(source)
        self.assertEqual(record, {**source, "expected_tree": self.package["base_tree"]})
        spark.export_spark_package(record, self.out)
        self.assertEqual((self.out / "operator").read_text(), "base\n")

    def test_verify_both_trees_and_keep_checkout_pristine(self) -> None:
        record = spark.package_inputs(self.package)
        self.assertEqual(record, self.package)
        spark.export_spark_package(record, self.out)
        self.assertEqual(spark.tree_digest(self.out), record["expected_tree"])
        self.assertEqual(spark.tree_digest(self.root / "base"), record["base_tree"])
        self.assertFalse((self.out / ".git").exists())

    def test_recheck_payload_even_if_series_is_unchanged(self) -> None:
        record = spark.package_inputs(self.package)
        self.patch.write_text(self.patch.read_text().replace("+patched", "+drift"))
        with self.assertRaisesRegex(SystemExit, "differs from its lock"):
            spark.export_spark_package(record, self.out)
        self.assertFalse(self.out.exists())

    def test_base_drift_and_count_mismatch_fail_closed(self) -> None:
        with self.assertRaisesRegex(SystemExit, "differs from its lock"):
            spark.package_inputs({**self.package, "patch_count": 0})
        (self.root / "base/operator").write_text("drift\n")
        with self.assertRaisesRegex(SystemExit, "base tree"):
            spark.package_inputs(self.package)

    def test_reject_external_input_and_missing_patch(self) -> None:
        with self.assertRaisesRegex(SystemExit, "relative"):
            spark.package_inputs({**self.package, "patch_series": "../series"})
        (self.root / "downstream/series").write_text("include ../missing/series\n")
        with self.assertRaisesRegex(SystemExit, "missing package patch"):
            spark.package_inputs(self.package)

    def test_wrong_result_does_not_replace_prepared_context(self) -> None:
        self.out.mkdir()
        marker = self.out / "previous"
        marker.write_text("ready")
        record = spark.package_inputs({**self.package, "expected_tree": "0" * 64})
        with self.assertRaisesRegex(SystemExit, "locked result"):
            spark.export_spark_package(record, self.out)
        self.assertEqual(marker.read_text(), "ready")


if __name__ == "__main__":
    unittest.main()
