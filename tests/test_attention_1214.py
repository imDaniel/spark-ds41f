"""Host checks for the unpromoted 1214 Attention stack and both input trees."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import spark_ds41f as spark
from scripts import release_tests

ARM = "experiments/2026-12-18-1214-attention"
UPSTREAM = "releases/spark-ds41f-1214"


class Attention1214Test(unittest.TestCase):
    def test_patch_map_covers_both_sides_of_the_port(self):
        def members(series):
            path = ROOT / series
            return [str((path.parent / patch).resolve().relative_to(ROOT))
                    for patch in spark.active_series_patches(path)]

        mapping = spark.read_json(f"{ARM}/patch-map.json")
        previous = members("experiments/2026-11-28-1126-attention-fixes-rc3/vllm/series")
        self.assertEqual(len(mapping["ports"]), 15)
        self.assertEqual([p["previous"] for p in mapping["ports"]], previous[-15:])
        vllm = members(f"{ARM}/vllm/series")
        package = members(f"{ARM}/spark_ds41/tuned-series")
        references = set()
        for entry in mapping["ports"] + mapping["additions"]:
            self.assertTrue(entry["change"] and entry["current"])
            references.update(entry["current"])
        # The only reused vLLM patch is candidate-83's graph specialization hook.
        graph_hook, = (p for p in vllm if Path(p).name.startswith("0024-Specialize-"))
        downstream = {p for p in vllm + package if p.startswith(ARM + "/")}
        self.assertEqual(references, downstream | {graph_hook})
        for path in references | set(previous[-15:]):
            self.assertTrue((ROOT / path).is_file(), path)

    def test_unpromoted_recipes_render_one_configuration(self):
        binding = spark.read_json(f"{ARM}/profile.json")
        images = set()
        for variant in ("", "-tuned"):
            cluster = spark.read_cluster(f"{ARM}/cluster{variant}.json")
            lock = spark.read_json(cluster["upstreams_config"])
            deployment = cluster["deployment"]
            self.assertIs(deployment["launch_enabled"], False)
            self.assertEqual(deployment["repository"], "https://github.com/imDaniel/spark-ds41f.git")
            self.assertNotIn("glp", cluster)
            images.add(cluster["container"]["image"])
            args = cluster["serve_args"]
            self.assertEqual(args.count("--additional-config"), 1)
            config = json.loads(args[args.index("--additional-config") + 1])
            self.assertEqual(config["ds41_steering"]["profile_sha256"], binding["profile_sha256"])
            self.assertEqual(config["ds41_steering"]["profile_path"],
                             "/profiles/" + binding["profile_id"] + ".safetensors")
            self.assertEqual(config["scheduler"]["idle_burst_coalesce_ms"], 40 if variant else 20)
            self.assertTrue(config["sink"]["enabled"])
            self.assertEqual(config["ced"]["replay_window"], 128)
            self.assertEqual(config["dead_rows_tau"], 0.2)
            self.assertEqual(args[args.index("--max-num-seqs") + 1], "16")
            self.assertEqual(args[args.index("--tensor-parallel-size") + 1], "4")
            self.assertEqual(args[args.index("--max-model-len") + 1], "1048576")
            drafts = json.loads(args[args.index("--speculative-config") + 1])
            self.assertEqual(drafts["num_speculative_tokens"], 4 if variant else 5)
            self.assertEqual(cluster["environment"].get("SPARK_DS41F_BOUNDED_TP4"),
                             "1" if variant else None)
            mounts = {dest: (source, mode) for source, dest, mode in cluster["container"]["mounts"]}
            self.assertEqual(mounts["/models"][1], "ro")
            self.assertEqual(mounts["/profiles"][1], "ro")
            self.assertEqual(Path(mounts["/models"][0]).name, lock["sources"]["model"]["revision"])
            self.assertEqual(args[0], "/models")
            self.assertEqual(cluster["environment"]["VLLM_USE_V2_MODEL_RUNNER"], "1")
        self.assertEqual(len(images), 2)

    def test_replay_package_and_verify_labels_and_series_prefix(self):
        upstream = spark.read_json(f"{UPSTREAM}/upstreams.lock.json")
        origin = upstream["sources"]["vllm"]
        base = spark.active_series_patches(ROOT / origin["patch_series"])
        self.assertEqual(len(base), 24)
        prefix = [(ROOT / origin["patch_series"]).parent / name for name in base]
        for variant in ("", "-tuned"):
            cluster = spark.read_cluster(f"{ARM}/cluster{variant}.json")
            upstreams = spark.read_json(cluster["upstreams_config"])
            manifest = spark.read_json(upstreams["source_manifest"])
            self.assertEqual(spark.source_identifier_problems(upstreams, manifest), [])
            inputs = spark.build_inputs(upstreams)
            labels = cluster["container"]["expected_labels"]
            for project in ("vllm", "spark_ds41"):
                self.assertEqual(labels[f"local.spark-ds41f.{project}.tree"],
                                 inputs[project]["expected_tree"])
            series = ROOT / inputs["vllm"]["patch_series"]
            paths = [(series.parent / name).resolve() for name in spark.read_series(series)]
            self.assertEqual(paths[:24], [p.resolve() for p in prefix])
            self.assertEqual(len(paths), 34)
            package = inputs["spark_ds41"]
            self.assertEqual(package["patch_count"], 12 if variant else 8)
            self.assertEqual(package["base_tree"], upstream["sources"]["spark_ds41"]["expected_tree"])
            with tempfile.TemporaryDirectory() as work:
                output = Path(work) / "export"
                spark.export_spark_package(package, output)
                self.assertEqual(spark.tree_digest(output), package["expected_tree"])
                self.assertTrue((output / "spark_ds41/steering/profile.py").is_file())
                for name in ("ops", "row_kernel"):
                    source = (output / f"spark_ds41/steering/{name}.py").read_text()
                    self.assertIn("@tilelang.jit", source)
                    self.assertIn("prepare.declare(", source)
                    self.assertNotIn("triton", source.lower())
                discovered = release_tests.package_test_files(output / "tests")
                self.assertIn("packages/spark_ds41/tests/models/test_deepseek_v4_1_steering_gpu.py",
                              discovered)
                tuned = "packages/spark_ds41/tests/v1/core/test_tp4_bounded_prefill.py"
                self.assertEqual(tuned in discovered, bool(variant))

    def test_current_defaults_and_fork_profiles_use_the_same_1214_foundation(self):
        default = spark.read_json("config/cluster.json")
        frozen = spark.read_json(f"{UPSTREAM}/cluster.json")
        self.assertEqual(default["promoted_baseline"], "2026-12-14-spark-ds41f-1214")
        self.assertEqual(default["deployment"]["branch"], "homelab/main")
        self.assertEqual(default["model"], "v41-flash-1214")
        self.assertEqual(default["shapes"], frozen["shapes"])
        self.assertEqual(len(frozen["shapes"]), 16)
        self.assertEqual(spark.read_json("upstreams.lock.json"),
                         spark.read_json(f"{UPSTREAM}/upstreams.lock.json"))
        for overlay in ("qualification/reference", "qualification/cluster"):
            arm = spark.read_cluster(f"{ARM}/{overlay}.json")
            self.assertEqual(arm["promoted_baseline"], default["promoted_baseline"])
            self.assertIn("1214", arm["model"])
            self.assertEqual(arm["container"]["name"], "ds41f-1214-attention")
            self.assertNotIn("glp", arm)
            source = spark.read_json(arm["upstreams_config"])
            self.assertEqual(source["generated_from_baseline"], default["promoted_baseline"])
            self.assertEqual(source["sources"]["model"]["repository"],
                             "deepseek-ai/DeepSeek-V4.1-Flash-1214")
            self.assertNotIn("tile_kernels", source["sources"])
            self.assertEqual(arm["serve_args"][arm["serve_args"].index("--host") + 1],
                             "127.0.0.1")

    def test_qualification_uses_the_tuned_image_and_loopback_only(self):
        cluster = spark.read_cluster(f"{ARM}/qualification/cluster.json")
        tuned = spark.read_cluster(f"{ARM}/cluster-tuned.json")
        self.assertEqual(cluster["upstreams_config"], tuned["upstreams_config"])
        self.assertEqual(cluster["container"]["image"], tuned["container"]["image"])
        self.assertEqual(cluster["ds41_steering"], tuned["ds41_steering"])
        args = cluster["serve_args"]
        self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
        self.assertTrue(cluster["deployment"]["launch_enabled"])
        nodes = spark.read_json("config/examples/nodes-ring4.json")["nodes"]
        for node in nodes:
            cmd = spark.rendered_docker_command(cluster, node)
            self.assertIn("--security-opt=seccomp=" + spark.repository_path(cluster)
                          + "/config/uring.local.json", cmd)
            self.assertIn("--security-opt=no-new-privileges", cmd)
            self.assertIn("--pids-limit=2048", cmd)
            self.assertNotIn("--security-opt=seccomp=unconfined", cmd)

    def test_invalid_pin_and_dual_steering_are_rejected(self):
        cluster = spark.read_cluster(f"{ARM}/cluster.json")
        for field, invalid in (("schema_version", True), ("profile_path", "relative"),
                               ("profile_sha256", "unverified"), ("operator_version", "unknown")):
            broken = copy.deepcopy(cluster)
            broken["ds41_steering"][field] = invalid
            with self.assertRaisesRegex(SystemExit, "ds41_steering"):
                spark.cluster_recipe._with_additional_config(broken)
        with self.assertRaisesRegex(SystemExit, "GLP"):
            spark.cluster_recipe._with_additional_config({**cluster, "glp": {"required": True}})
        stock = spark.read_cluster(f"{UPSTREAM}/cluster.json", "tp4-ring")
        self.assertNotIn("ds41_steering", " ".join(stock["serve_args"]))

    def test_doctor_rejects_changed_package_record(self):
        lock = spark.read_json(f"{ARM}/upstreams.lock.json")
        data = spark.read_json(lock["source_manifest"])
        data["spark_ds41"]["expected_tree"] = "0" * 64
        issues = spark.source_identifier_problems(lock, data)
        self.assertIn("spark_ds41: lock expected_tree differs from source manifest", issues)


if __name__ == "__main__":
    unittest.main()
