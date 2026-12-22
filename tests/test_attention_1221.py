from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

from spark_ds41f import config as spark_config  # noqa: E402
from spark_ds41f import release_guard  # noqa: E402


class Attention1221ProfileTest(unittest.TestCase):
    def test_profile_binding_and_resolved_config(self) -> None:
        exp = ROOT / "experiments/2026-12-22-1221-attention"
        profile = json.loads((exp / "profile.json").read_text())
        lock = json.loads((exp / "upstreams.lock.json").read_text())
        source = json.loads((exp / "source.json").read_text())
        cluster = spark_config.read_cluster("config/attention-1221.json")

        self.assertEqual(cluster["promoted_baseline"], "2026-12-21-spark-ds41f-1221")
        self.assertEqual(cluster["container"]["name"], "ds41f-1221-attention")
        self.assertEqual(cluster["container"]["image"], "ds41f-1221-attention:f51f98a0ef-50e48c5404")
        self.assertEqual(cluster["ds41_steering"]["profile_sha256"], profile["profile_sha256"])
        self.assertEqual(
            cluster["ds41_steering"]["profile_path"],
            f"/profiles/{profile['profile_id']}.safetensors",
        )
        self.assertIsNone(cluster.get("glp"))
        self.assertIsNone(cluster.get("lite"))
        self.assertIsNone(cluster.get("lora"))
        self.assertIsNone(cluster.get("kv_offload"))
        self.assertEqual(cluster["environment"]["VLLM_USE_V2_MODEL_RUNNER"], "1")
        self.assertEqual(cluster["environment"]["SPARKNET_ROCE_DIRECT_MESH_MB"], "544")

        args = cluster["serve_args"]
        self.assertNotIn("--kv-transfer-config", args)
        additional = json.loads(args[args.index("--additional-config") + 1])
        self.assertEqual(additional["ds41_steering"], cluster["ds41_steering"])
        self.assertTrue(additional["scheduler"]["prefill_layer_segments"]["enabled"])

        labels = cluster["container"]["expected_labels"]
        self.assertEqual(labels["local.spark-ds41f.vllm.tree"], lock["sources"]["vllm"]["expected_tree"])
        self.assertEqual(labels["local.spark-ds41f.spark_ds41.tree"], lock["sources"]["spark_ds41"]["expected_tree"])
        self.assertEqual(labels["local.spark-ds41f.vllm.tree"], source["vllm"]["expected_tree"])
        self.assertEqual(labels["local.spark-ds41f.spark_ds41.tree"], source["spark_ds41"]["expected_tree"])

        release_guard.require_current_deployment(cluster, "config/attention-1221.json")


if __name__ == "__main__":
    unittest.main()
