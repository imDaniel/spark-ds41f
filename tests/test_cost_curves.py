"""Only explicit curve paths from frozen profiles survive in the release renderer."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import spark_ds41f as spark  # noqa: E402


class CostCurveDirectoryTest(unittest.TestCase):
    def test_no_implicit_directory_even_with_a_legacy_image_label(self):
        frozen = "experiments/2026-10-24-1022-promotion/previous/cluster.json"
        for path in (frozen, "config/cluster.json"):
            for shape in ("tp3-triangle", "tp4-ring"):
                cluster = spark.read_cluster(path, shape)
                example = "config/examples/nodes-ring4.json" if shape == "tp4-ring" else "config/nodes.example.json"
                for node in spark.read_json(example)["nodes"]:
                    with self.subTest(profile=path, shape=shape, rank=node["rank"]):
                        self.assertNotIn("SPARK3_DSPARK_COST_DIR", spark.expected_environment(cluster, node))

    def test_pinned_directories_remain_replayable(self):
        for path, example, directory in (
            ("2026-10-14-one-recipe/tp3-r6h-production.json", "nodes.example", "tp3-r6h-20261012"),
            ("2026-10-17-r6u/r6n-tp4-dev-1017-ring-curves.json", "examples/nodes-ring4", "ring4-r6h-headout-20261012"),
        ):
            cluster = spark.read_cluster(f"experiments/{path}")
            for node in spark.read_json(f"config/{example}.json")["nodes"]:
                self.assertEqual(spark.expected_environment(cluster, node)["SPARK3_DSPARK_COST_DIR"],
                                 f"/cache/kkref/dspark-costs/{directory}")


if __name__ == "__main__":
    unittest.main()
