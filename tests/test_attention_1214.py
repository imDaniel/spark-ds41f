"""Host checks for the 1214 Attention stack and its input trees."""

from __future__ import annotations

import copy
import hashlib
import json
import runpy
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
IMAGE = "experiments/2026-12-19-1214-image"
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
        for recipe, count in (("cluster", 8), ("cluster-tuned", 12), ("qualification/prefill", 10)):
            cluster = spark.read_cluster(f"{ARM}/{recipe}.json")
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
            self.assertEqual(package["patch_count"], count)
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
                self.assertEqual(tuned in discovered, recipe != "cluster")
                if recipe == "qualification/prefill":
                    base_out = Path(work) / "base"
                    if package.get("base_tag"):
                        spark._export_frozen_package(package["base_tag"], package["path"], base_out)
                    else:
                        base_out = ROOT / "packages/spark_ds41"
                    for relative in ("tilelang/wo.py", "tilelang/collectives.py", "model/attention.py",
                                     "model/sp_prefill.py", "tilelang/sparse_mla.py"):
                        self.assertEqual((output / "spark_ds41" / relative).read_bytes(),
                                         (base_out / "spark_ds41" / relative).read_bytes())

    def test_current_defaults_and_fork_profiles_use_the_same_1214_foundation(self):
        default = spark.read_json("config/cluster.json")
        current_frozen = spark.read_json("releases/spark-ds41f-1221/cluster.json")
        self.assertEqual(default["promoted_baseline"], "2026-12-21-spark-ds41f-1221")
        self.assertEqual(default["deployment"]["branch"], "homelab/main")
        self.assertEqual(default["model"], "v41-flash-1214")
        self.assertEqual(len(current_frozen["shapes"]), 16)
        self.assertEqual(current_frozen.pop("upstreams_config"), "releases/spark-ds41f-1221/upstreams.lock.json")
        current_frozen["deployment"].update(
            repository="https://github.com/imDaniel/spark-ds41f.git", branch="homelab/main"
        )
        self.assertEqual(default, current_frozen)
        self.assertEqual(spark.read_json("upstreams.lock.json"),
                         spark.read_json("releases/spark-ds41f-1221/upstreams.lock.json"))
        frozen = spark.read_json(f"{UPSTREAM}/cluster.json")
        for overlay in ("qualification/reference", "qualification/parameters",
                        "qualification/cluster", "qualification/bf16", "qualification/prefill"):
            arm = spark.read_cluster(f"{ARM}/{overlay}.json")
            self.assertEqual(arm["promoted_baseline"], frozen["promoted_baseline"])
            self.assertIn("1214", arm["model"])
            self.assertEqual(arm["container"]["name"], "ds41f-1214-attention")
            self.assertNotIn("glp", arm)
            source = spark.read_json(arm["upstreams_config"])
            self.assertEqual(source["generated_from_baseline"], frozen["promoted_baseline"])
            self.assertEqual(source["sources"]["model"]["repository"],
                             "deepseek-ai/DeepSeek-V4.1-Flash-1214")
            self.assertNotIn("tile_kernels", source["sources"])
            self.assertEqual(arm["serve_args"][arm["serve_args"].index("--host") + 1],
                             "127.0.0.1")

    def test_parameter_only_recipe_keeps_the_reference_package(self):
        ref = spark.read_cluster(f"{ARM}/qualification/reference.json")
        params = spark.read_cluster(f"{ARM}/qualification/parameters.json")
        tuned = spark.read_cluster(f"{ARM}/qualification/cluster.json")
        self.assertEqual(params["serve_args"], tuned["serve_args"])
        for name in ("environment", "model", "upstreams_config", "ds41_steering", "host", "deployment"):
            self.assertEqual(params[name], ref[name], name)
        expected = copy.deepcopy(ref["container"])
        cache, = (row for row in expected["mounts"] if row[1] == "/cache")
        self.assertTrue(cache[0].endswith("-reference"))
        cache[0] = cache[0].removesuffix("-reference") + "-parameters"
        self.assertEqual(params["container"], expected)
        self.assertNotEqual(params["serve_args"], ref["serve_args"])

    def test_prefill_adds_only_two_patches_to_the_parameter_recipe(self):
        params = spark.read_cluster(f"{ARM}/qualification/parameters.json")
        lean = spark.read_cluster(f"{ARM}/qualification/prefill.json")
        for key in ("serve_args", "ds41_steering", "model", "deployment", "host"):
            self.assertEqual(params[key], lean[key], key)
        self.assertEqual(lean["environment"], dict(params["environment"],
                         SPARK_DS41F_BOUNDED_TP4="1", SPARK_DS41F_PREFILL_FP8_K64="1"))
        packages = ROOT / ARM / "spark_ds41"
        base, prefill = packages / "series", packages / "prefill/series"
        paths = [(prefill.parent / s).resolve() for s in spark.active_series_patches(prefill)]
        self.assertEqual(paths, [(packages / s).resolve() for s in spark.active_series_patches(base)]
                         + [packages / "0504-k64-prefill.patch", packages / "0505-bounded-interleave.patch"])
        old = spark.read_json(params["upstreams_config"])["sources"]
        new = spark.read_json(lean["upstreams_config"])["sources"]
        self.assertEqual(set(old), set(new))
        self.assertEqual({k for k in new if new[k] != old[k]}, {"spark_ds41"})
        self.assertEqual(new["spark_ds41"]["patch_series"], str(prefill.relative_to(ROOT)))
        comparison = runpy.run_path(str(ROOT / ARM / "qualification/compare_1214.py"))
        self.assertIn("6ecff459410fa9a67dedda8fa0ebf1c60a4ec9ba9b69b8073029cfe41cc71286",
                      comparison["recipe_hashes"]("prefill", ROOT / ARM / "qualification/prefill.json"))

    def test_bf16_isolates_woa_on_the_same_tuned_image(self):
        tuned = spark.read_cluster(f"{ARM}/qualification/cluster.json")
        bf16 = spark.read_cluster(f"{ARM}/qualification/bf16.json")
        self.assertEqual(bf16["environment"], dict(tuned["environment"], SPARK_DS41F_WOA_MXFP8="0"))
        expected = copy.deepcopy(tuned["container"])
        cache, = (row for row in expected["mounts"] if row[1] == "/cache")
        cache[0] += "-bf16"
        self.assertEqual(bf16["container"], expected)
        for name in ("serve_args", "model", "upstreams_config", "ds41_steering", "host", "deployment"):
            self.assertEqual(bf16[name], tuned[name], name)

    def test_fixed_service_binds_the_measured_recipe_and_image(self):
        selected = spark.read_cluster("config/attention-1214.json")
        control = runpy.run_path(str(ROOT / "host/site/render_controls.py"))
        self.assertEqual(control["RECEIPT"], f"{IMAGE}/accepted.json")
        evidence = spark.read_json(control["RECEIPT"])
        args = selected["serve_args"]
        additional = json.loads(args[args.index("--additional-config") + 1])["ds41_steering"]
        control["qualified"](selected, evidence, additional)
        self.assertEqual(additional, selected["ds41_steering"])
        parent = spark.read_json(f"{ARM}/qualification/accepted.json")
        with self.assertRaisesRegex(RuntimeError, "qualification receipt"):
            control["qualified"](selected, parent, additional)
        self.assertNotEqual(evidence["image_id"], parent["image_id"])
        self.assertEqual(evidence["recipe"], parent["recipe"])
        self.assertEqual(selected["upstreams_config"], f"{IMAGE}/upstreams.lock.json")
        self.assertEqual(selected["container"], spark.read_cluster(f"{IMAGE}/cluster.json")["container"])
        inputs = evidence["evidence_sha256"]
        self.assertEqual(set(inputs), {"native.json", "comparison.json", "hardware.json"})
        for name, digest in inputs.items():
            path = ROOT / IMAGE / name
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
            report = json.loads(path.read_bytes())
            self.assertEqual(report["image_id"], evidence["image_id"])
            self.assertEqual(report["build_commit"], evidence["build_commit"])
        native = spark.read_json(f"{IMAGE}/native.json")
        self.assertTrue(native["release"]["unchanged_results"])
        self.assertEqual(native["release"]["totals"], {"passed": 14217, "skipped": 231})
        self.assertEqual(native["parser"]["passed"], 7410)
        self.assertEqual(native["parser"]["skipped"], 0)
        self.assertEqual(native["cpu"]["passed"], 365)
        hw = spark.read_json(f"{IMAGE}/hardware.json")
        self.assertEqual(len({run["id"] for run in hw["starts"]}), 2)
        for run in hw["starts"]:
            self.assertEqual(run["ranks"], 4)
            self.assertEqual(run["module_mounts"], 0)
            self.assertEqual(run["dose_matches"], 32)
        self.assertEqual(hw["shutdown"]["exit_codes"], [0] * 4)
        self.assertEqual(hw["shutdown"]["invalid_groups"], 0)
        self.assertGreater(hw["capacity"]["stability_batches"], 0)
        self.assertEqual([(r["concurrency"], r["input_tokens"], r["output_tokens"])
                          for r in hw["capacity"]["cases"]],
                         [(1, n, 32) for n in (32768, 131072, 262144, 524288, 1000000)] +
                         [(16, 8192, 1024), (4, 262144, 4096), (4, 1000000, 16384)])
        comparison = spark.read_json(f"{IMAGE}/comparison.json")
        self.assertEqual(comparison["before_image_id"], parent["image_id"])
        self.assertEqual(len(comparison["trials"]), 2)
        for trial in comparison["trials"]:
            self.assertEqual(trial["requests"], 187)
            self.assertEqual(trial["greedy_matches"], 43)

    def test_prefill_qualification_and_runtime_are_preserved(self):
        evidence = spark.read_json(f"{ARM}/qualification/accepted.json")
        selected = spark.read_cluster("config/attention-1214.json")
        additional = selected["ds41_steering"]
        self.assertEqual(evidence["profile_sha256"], additional["profile_sha256"])
        tested = spark.read_cluster(f"{ARM}/qualification/prefill.json")
        self.assertEqual(tested["container"]["image"], evidence["image"])
        self.assertEqual(tested["container"]["expected_labels"], evidence["expected_labels"])
        self.assertEqual(evidence["baseline"], selected["promoted_baseline"])
        inputs = evidence["evidence_sha256"]
        self.assertEqual(set(inputs), {"native.json", "comparison.json", "hardware.json"})
        for name, digest in inputs.items():
            self.assertEqual(hashlib.sha256((ROOT / ARM / "qualification" / name).read_bytes()).hexdigest(), digest)
        choice = evidence["variant"]
        self.assertIn(choice, ("reference", "tuned"))
        hardware = spark.read_json(f"{ARM}/qualification/hardware.json")
        self.assertEqual(choice, hardware["selected"])
        primary = hardware["reference_recipe"]
        self.assertIn(primary, ("reference", "parameters"))
        candidate = hardware["tuned_recipe"]
        self.assertIn(candidate, ("cluster", "bf16", "prefill"))
        qualification = candidate if choice == "tuned" else primary
        self.assertEqual(qualification, evidence["recipe"])
        self.assertEqual(qualification, "prefill")
        self.assertNotIn("SPARK_DS41F_WOA_MXFP8", selected["environment"])
        self.assertEqual(tested["upstreams_config"], f"{ARM}/upstreams-prefill.lock.json")
        expected = copy.deepcopy(tested)
        expected["notes"] = selected["notes"]
        expected["deployment"]["branch"] = "homelab/main"
        expected["upstreams_config"] = f"{IMAGE}/upstreams.lock.json"
        expected["container"]["image"] = selected["container"]["image"]
        tree = "local.spark-ds41f.vllm.tree"
        expected["container"]["expected_labels"][tree] = selected["container"]["expected_labels"][tree]
        self.assertEqual(selected, expected)
        nodes = spark.read_json("config/examples/nodes-ring4.json")["nodes"]
        for peer in nodes:
            self.assertEqual(spark.expected_command(selected, peer), spark.expected_command(tested, peer))
            self.assertEqual(spark.expected_environment(selected, peer), spark.expected_environment(tested, peer))
        native = spark.read_json(f"{ARM}/qualification/native.json")
        perf = spark.read_json(f"{ARM}/qualification/comparison.json")
        self.assertEqual(perf["deployment_commit"], hardware["controller"])
        self.assertEqual(perf["profile_sha256"], additional["profile_sha256"])
        self.assertEqual(perf["vllm_tree"], evidence["expected_labels"]["local.spark-ds41f.vllm.tree"])
        self.assertEqual(len({h for group in perf["raw_sha256"] for h in group}), 24)
        self.assertEqual({(r["scale"], r["concurrency"]) for r in perf["comparisons"]},
                         {(1, 1), (1, 4), (4, 1), (4, 4)})
        self.assertEqual(len(perf["engine_starts"]), 2)
        self.assertEqual(len({item["image_id"] for item in perf["engine_starts"]}), 2)
        self.assertEqual(len({boot for item in perf["engine_starts"] for boot in item["boots"]}), 4)
        self.assertEqual([item["recipe"] for item in perf["engine_starts"]], [primary, candidate])
        for item in perf["engine_starts"]:
            arm = "tuned" if item["recipe"] == candidate else "reference"
            for key in ("image_id", "package_tree"):
                self.assertEqual(item[key], native[arm][key])
            for key in ("failed", "errors", "formerly_passing_now_skipped"):
                self.assertEqual(native[arm][key], 0)
            self.assertEqual(len(item["boots"]), 2)
            self.assertEqual(item["boots"], [start["id"] for start in hardware["starts"][arm]])
            measured = spark.read_cluster(f"{ARM}/qualification/{item['recipe']}.json")
            self.assertEqual(item["package_tree"],
                             measured["container"]["expected_labels"]["local.spark-ds41f.spark_ds41.tree"])
        # PR 60 grouped the consumer and graph checks in the old monolithic
        # runner. The split package and the separate device tests cover them now.
        coverage = native["critical_coverage_per_image"]
        floors = {"test_deepseek_v4_1_steering_consume.py": 32, "test_deepseek_v4_1_steering_gpu.py": 29,
                  "test_deepseek_v4_1_steering_identity.py": 1,
                  "test_gpu_model_runner_v2_cudagraph_profiling.py": 37}
        self.assertEqual(set(coverage["files"]), set(floors))
        for filename, minimum in floors.items():
            group = coverage["files"][filename]
            self.assertEqual(group["pr60_minimum"], minimum)
            self.assertGreaterEqual(group["direct"] + group["other_files"], minimum)
        self.assertEqual(coverage["profiled_bytes"], [0, 268435456])
        self.assertGreaterEqual(coverage["real_tokenizer"], 37)
        self.assertEqual(coverage["cache_identity"], 22)
        for name, minimum in {"variant": 2, "warmup": 7, "encoder": 87, "parser": 104}.items():
            self.assertGreaterEqual(coverage["additional"][name], minimum)
        self.assertEqual(native[choice]["image_id"], evidence["image_id"])
        self.assertEqual(native[choice]["package_tree"],
                         evidence["expected_labels"]["local.spark-ds41f.spark_ds41.tree"])
        self.assertEqual(hardware["selected"], choice)
        self.assertEqual(hardware["capacity"]["image_id"], evidence["image_id"])
        self.assertGreater(hardware["capacity"]["stability_batches"], 0)
        self.assertEqual([(r["concurrency"], r["input_tokens"], r["output_tokens"])
                          for r in hardware["capacity"]["cases"]],
                         [(1, n, 32) for n in (32768, 131072, 262144, 524288, 1000000)] +
                         [(16, 8192, 1024), (4, 262144, 4096), (4, 1000000, 16384)])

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
