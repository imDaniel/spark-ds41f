"""Fork-only checks for archived experiments and site benchmark evidence."""

import gzip
import hashlib
import json
import statistics
import sys
import unittest
from collections import defaultdict
from pathlib import Path

sys.path[:0] = [str(path) for path in Path(__file__).resolve().parents[:2]]
from test_releases import ROOT, load, load_spark, recipe, releases, render_docs  # noqa: E402


class SiteReleaseTest(unittest.TestCase):
    def setUp(self):
        self.releases = releases()

    def test_historical_input_paths_never_redirect_the_current_recipe(self):
        # These old inputs ask to unset a removed GLP field or provide obsolete
        # variables. Reproduce their *original* setting only in this offline test.
        # The active resolver must read exactly the requested base and reject an
        # incompatible overlay. It must never silently select a different release.
        from unittest.mock import patch
        import spark_ds41f as config

        spark = load_spark()
        originals = {
            "experiments/2026-11-03-site-tp4-1030-1017/candidate-arm-4k.json": "1030",
            "experiments/2026-11-03-site-tp4-1030-1017/candidate-arm-64k.json": "1030",
            "experiments/2026-11-20-pp2-tp2/pp2-tp2-ring.json": "1120",
            "experiments/2026-11-20-pp2-tp2/pp2-tp2-socket.json": "1120",
            "experiments/2026-11-20-pp2-tp2/pp2-tp2-switched.json": "1120",
            "experiments/2026-11-20-pp2-tp2/pp2-tp3-switched.json": "1120",
            "experiments/2026-11-20-pp2-tp2/pp2-tp4-switched.json": "1120",
        }
        for path, archived in originals.items():
            with self.subTest(profile=path):
                arm = load(path)
                base = spark.read_cluster(f"releases/spark-ds41f-{archived}/cluster.json",
                                          arm["extends"]["shape"])
                replay = recipe.overlay(arm, base)
                self.assertEqual(replay["container"]["image"], f"spark-ds41f:{archived}")
                with patch.object(config, "read_json", wraps=config.read_json) as opened:
                    if archived == "1030":
                        resolved = config.read_cluster(path)
                        self.assertEqual(resolved["container"]["image"],
                                         load("config/cluster.json")["container"]["image"])
                    else:
                        with self.assertRaisesRegex(SystemExit, "unsets glp|typed feature config conflicts"):
                            config.read_cluster(path)
                self.assertEqual({c.args[0] for c in opened.call_args_list},
                                 {path, "config/cluster.json"})

    def test_site_performance_reference_replays_the_accepted_raw_runs(self):
        for name, release in self.releases.items():
            if not release.get("site_release"):
                continue
            with self.subTest(release=name):
                ref = load(release["benchmark_reference"])
                self.assertEqual(ref["identity"]["image_id"], release["image_id"])
                self.assertEqual(ref["identity"]["profile_sha256"], release["profile"]["sha256"])
                cases = ref["workload"]["cases_scale_concurrency"]
                inputs = ref["comparison"]["candidate_inputs"]
                directories = ref["native_receipts"]
                self.assertEqual(len(set(directories)), len(directories))
                self.assertGreaterEqual(len(directories), 2)
                runs = defaultdict(list)
                digests = set()
                for directory, boot in zip(directories, inputs, strict=True):
                    for case, receipt in zip(cases, boot, strict=True):
                        raw = (ROOT / directory / Path(receipt["path"]).name).read_bytes()
                        digest = hashlib.sha256(raw).hexdigest()
                        self.assertEqual((len(raw), digest), (receipt["bytes"], receipt["sha256"]))
                        self.assertNotIn(digest, digests)
                        digests.add(digest)
                        run = json.loads(gzip.decompress(raw))
                        load_case = run["workload"]
                        self.assertEqual([load_case["extra_body"]["steering_scale"], load_case["concurrency"]], case)
                        runs[tuple(case)].append(run["summary"])
                rows = ref["comparison"]["comparisons"]
                self.assertCountEqual([(r["scale"], r["concurrency"]) for r in rows], list(runs))
                for row in rows:
                    measured = runs[row["scale"], row["concurrency"]]
                    pooled = row["candidate"]
                    self.assertEqual(pooled["requests"], sum(s["requests"]["started_in_window"] for s in measured))
                    self.assertAlmostEqual(pooled["metrics"]["output_tps"],
                                           statistics.mean(s["output_tps"]["mean"] for s in measured))

    def test_site_results_stay_out_of_upstream_tables(self):
        data = render_docs.collect_manifest_data()
        site_baselines = {name for name, manifest in self.releases.items()
                          if manifest.get("site_release") is True}
        self.assertTrue(site_baselines)
        self.assertTrue(site_baselines.isdisjoint(row["stem"] for row in data["timeline"]))
        self.assertFalse(any("-homelab-" in row["stem"] for row in data["timeline"]))
        self.assertFalse(any("-homelab-" in row["path"] for row in data["benchmarks"]))
        for name in site_baselines:
            reference = load(self.releases[name]["benchmark_reference"])
            self.assertEqual(reference["baseline"], name)
            self.assertEqual(reference["schema"], "accepted-matched-performance-reference/1")
            self.assertNotIn(self.releases[name]["benchmark_reference"],
                             {row["path"] for row in data["benchmarks"]})


if __name__ == "__main__":
    unittest.main()
