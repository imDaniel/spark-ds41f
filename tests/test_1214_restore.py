"""Historical recipes can be inspected without becoming executable rollback targets."""
import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

import spark_ds41f as spark
from spark_ds41f import lab, model_recovery


PROFILE = "config/attention-1214.json"
HISTORICAL = "releases/homelab-1126-attention-fixes-rc3/cluster.json"
NODES = {"nodes": [dict(name=f"node{i}", head=i == 0, rank=i) for i in range(4)]}


class Restores(unittest.TestCase):
    def setUp(self):
        self.config = spark.read_cluster(PROFILE)
        self.target = self.config["container"]
        self.image = "sha256:" + "a" * 64

    def record(self, rank=0, running=True):
        return dict(Name="/" + self.target["name"], Id=str(rank + 1) * 64, Image=self.image,
                    State=dict(Running=running),
                    Config=dict(Labels=self.target["expected_labels"].copy(),
                                Image=self.target["image"],
                                Cmd=spark.expected_command(self.config, NODES["nodes"][rank])),
                    Mounts=[dict(Destination=dst, Source=spark.host_path(self.config, src), RW=mode != "ro")
                            for src, dst, mode in self.target["mounts"]])

    def inventory(self, entries):
        def inspect(nodes, node, *argv):
            self.assertEqual(argv, ("docker", "container", "inspect", self.target["name"]))
            result = entries[node["rank"]]
            if isinstance(result, str):
                return subprocess.CompletedProcess(argv, 1, "", result)
            return subprocess.CompletedProcess(argv, 0, json.dumps([result]), "")

        with mock.patch.object(spark, "run_ssh", side_effect=inspect):
            return spark.replacement_inventory(self.config, NODES)

    def test_absent_and_stopped_remain_distinct(self):
        entries = ["Error: No such container: engine"] * 4
        self.assertEqual(self.inventory(entries), {})
        entries[0] = self.record(running=False)
        self.assertEqual(self.inventory(entries), {"node0": ("1" * 64, False)})
        entries[1] = "Cannot connect to the Docker daemon"
        with self.assertRaisesRegex(RuntimeError, "rollback identity"):
            self.inventory(entries)

    def test_reject_mixed_or_retired_instances_before_replacement(self):
        entries = [self.record(i) for i in range(4)]
        old = spark.read_cluster(HISTORICAL)
        for name, change in (
            ("old tag", lambda c: c["Config"].update(Image=old["container"]["image"])),
            ("old labels", lambda c: c["Config"].update(Labels=old["container"]["expected_labels"])),
            ("model", lambda c: c["Config"]["Cmd"].__setitem__(0, "/old-model")),
            ("old command", lambda c: c["Config"].update(Cmd=old["serve_args"])),
            ("old tokenizer", lambda c: c["Config"]["Cmd"].extend(["--tokenizer", "/models/1126"])),
            ("old entrypoint", lambda c: c["Config"].update(Entrypoint=["/srv/1126/launch"])),
            ("old hub", lambda c: c["Config"].update(Env=["HF_HOME=/path/1126"])),
            ("nested mount", lambda c: c["Mounts"].append(
                dict(Source="/old/1126", Destination="/models/extra", RW=False))),
            ("retired profile label", lambda c: c["Config"]["Labels"].update({"spark.cluster-config": HISTORICAL})),
            ("old model bind", lambda c: c["Mounts"][0].update(Source="/retired")),
            ("writable profile", lambda c: c["Mounts"][-1].update(RW=True)),
            ("mixed image", lambda c: c.update(Image="sha256:" + "2" * 64)),
            ("missing image", lambda c: c.pop("Image")),
            ("stopped rank", lambda c: c["State"].update(Running=False)),
            ("name", lambda c: c.update(Name="/wrong")),
            ("restarting", lambda c: c["State"].update(Restarting=True)),
        ):
            altered = copy.deepcopy(entries)
            change(altered[0])
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                self.inventory(altered)

    def test_rollback_by_id_never_starts_a_stopped_container(self):
        for running in (True, False):
            entries = [self.record(i, running) for i in range(4)]
            previous = self.inventory(entries)
            backups = {name: f"backup-{name}" for name in previous}
            backups["node2"] = self.target["name"]  # original rename failed
            events = []

            def command(nodes, node, docker, action, ident, *args):
                self.assertEqual(ident, previous[node["name"]][0])
                events.append((action, node["name"]))
                return subprocess.CompletedProcess([], 0)

            def guard(config, nodes, node, mode, prelaunch):
                self.assertTrue(prelaunch)
                events.append(("guard", node["name"]))

            with mock.patch.object(spark, "run_ssh", side_effect=command), \
                    mock.patch.object(spark, "stop_memguard"), \
                    mock.patch.object(spark, "start_memguard", side_effect=guard):
                spark.restore_containers(self.config, NODES, backups, [], previous)
            self.assertEqual([n for a, n in events if a == "rename"], ["node1", "node3", "node0"])
            starts = [(i, n) for i, (a, n) in enumerate(events) if a == "start"]
            self.assertEqual([n for i, n in starts], ["node1", "node2", "node3", "node0"] if running else [])
            for i, n in starts:
                self.assertEqual(events[i - 1], ("guard", n))

    def test_old_qualified_profiles_cannot_be_started_even_if_launch_was_enabled(self):
        for path in (HISTORICAL, "releases/spark-ds41f-1126/cluster.json",
                     "releases/homelab-1126-attention/cluster.json",
                     "experiments/2026-11-28-1126-tp4-qualification/cluster.json"):
            old = spark.read_cluster(path, "tp4-ring")
            self.assertTrue(old["deployment"]["launch_enabled"])
            self.assertIsNotNone(lab.boot_problem(old))
            with self.subTest(path=path), \
                    mock.patch.object(spark, "configuration", return_value=(old, NODES, {})), \
                    mock.patch.object(spark, "run_ssh", side_effect=AssertionError("touched nodes")), \
                    self.assertRaisesRegex(SystemExit, "Retired profile"):
                spark.command_cluster_start(argparse.Namespace(cluster_config=path, apply=True))
        self.assertFalse(spark.retired_deployment(self.config))

    def test_hold_and_automatic_recovery_reject_legacy_even_with_an_alias(self):
        old = spark.read_cluster(HISTORICAL)
        with mock.patch.object(lab, "hold_is_ours", return_value=True), self.assertRaises(SystemExit):
            lab.resolve_production(None, {"production_config": HISTORICAL})
        with mock.patch.object(lab.spark, "read_cluster", return_value=old), self.assertRaises(SystemExit):
            lab.check_restore_target(PROFILE)
        with mock.patch.object(lab, "hold_lock"), mock.patch.object(model_recovery, "available"), \
                mock.patch.object(lab, "production_configuration", return_value=(old, NODES, {})), \
                mock.patch.object(model_recovery, "confirm_exit", side_effect=AssertionError("inspected")), \
                self.assertRaises(SystemExit):
            model_recovery.recover(True)

    def test_archived_programs_refuse_before_accessing_a_host(self):
        for folder, names in (
            ("2026-11-28-1126-tp4-qualification", ("window", "install_controls")),
            ("2026-11-28-pr60-tp4", ("window", "promote", "run", "native")),
        ):
            for name in names:
                path = Path(__file__).resolve().parents[1] / "experiments" / folder / f"{name}.py"
                with self.subTest(path=path):
                    result = subprocess.run([sys.executable, "-B", str(path), "--help"],
                                            text=True, capture_output=True, timeout=10)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Retired deployment tool", result.stderr)

    def test_renaming_a_profile_or_tag_cannot_reactivate_a_retired_tree(self):
        locks = list((spark.ROOT / "releases").glob("*1126*/upstreams.lock.json"))
        locks.extend((spark.ROOT / "experiments").glob("*1126-attention*/upstreams.lock.json"))
        trees = {}
        for path in locks:
            source = json.loads(path.read_text())["sources"]["vllm"]
            trees[source["expected_tree"]] = source["patch_head"]
            for field in ("expected_tree", "patch_head"):
                self.assertTrue(spark.retired_deployment({"sources": {"vllm": {field: source[field]}}}))
            self.assertTrue(spark.retired_deployment({"sources": {"vllm": source}}))
            labels = {"local.spark-ds41f.vllm.tree": source["expected_tree"]}
            self.assertTrue(spark.retired_deployment({"container": {"expected_labels": labels}}))
            image = {"Config": {"Labels": labels}, "RootFS": {"Layers": ["sha256:" + "a" * 64]}}
            result = subprocess.CompletedProcess([], 0, json.dumps([image]), "")
            with mock.patch.object(spark.subprocess, "run", return_value=result):
                identity, problem = spark.local_image(self.config, "local:renamed", PROFILE)
            self.assertIsNone(identity)
            self.assertIn("retired image", problem)
        self.assertEqual(trees, spark.RETIRED_VLLM_TREES)

    def test_selected_inputs_and_aliased_locks_are_checked_before_restore(self):
        old = {"sources": {"vllm": {"patch_head": next(iter(spark.RETIRED_VLLM_TREES.values()))}}}
        for config in ({"environment": {"PYTHONPATH": "/build/1126/modules"}},
                       {"ds41_steering": {"profile_path": "/profiles/1126/legacy"}},
                       {"model": "deployed", "models": {"deployed": {"snapshot": "/weights/1126"}}}):
            self.assertTrue(spark.retired_deployment(config))
        self.assertFalse(spark.retired_deployment({"notes": "1126", "model": "current",
                                                   "models": {"inactive": {"path": "/weights/1126"}}}))
        with mock.patch.object(lab.spark, "read_cluster", return_value={"upstreams_config": "alias.json"}), \
                mock.patch.object(lab.spark, "read_json", return_value=old), self.assertRaises(SystemExit):
            lab.check_restore_target(PROFILE)
        args = argparse.Namespace(image="local:renamed")
        with mock.patch.object(spark, "configuration", return_value=(self.config, NODES, {})), \
                mock.patch.object(spark, "smoke_image", side_effect=AssertionError("ran a retired image")), \
                mock.patch.object(spark, "image_labels", return_value={
                    "labels": {"local.spark-ds41f.vllm.tree": next(iter(spark.RETIRED_VLLM_TREES))}
                }), self.assertRaises(SystemExit):
            spark.command_build_smoke(args)

    def test_sync_checks_root_lock_and_parents_before_checkout(self):
        def read(args, **kwargs):
            name = args[2].split(":", 1)[1]
            return json.dumps(overrides.get(name, spark.read_json(name)))
        retired = {"sources": {"vllm": {"patch_head": next(iter(spark.RETIRED_VLLM_TREES.values()))}}}
        custom = self.config["upstreams_config"]
        for overrides in ({}, {custom: retired}, {"config/cluster.json": spark.read_json(HISTORICAL)},
                          {"upstreams.lock.json": {"generated_from_baseline": "1126"}},
                          {PROFILE: {"extends": {"config": HISTORICAL}}},
                          {PROFILE: {"set": {"container": {"image": "spark-ds41f:1126"}}}}):
            with mock.patch.object(spark.subprocess, "check_output", side_effect=read):
                if overrides:
                    with self.assertRaises(SystemExit):
                        spark.verify_deployment_revision("a" * 40, PROFILE)
                else:
                    spark.verify_deployment_revision("a" * 40, PROFILE)

    def test_revision_verifies_root_and_shape_locks_before_checkout(self):
        path = "config/alternate.lock.json"
        for target in ("root", "shape"):
            root = spark.read_json("config/cluster.json")
            owner = root if target == "root" else root["shapes"]["tp4-ring"]
            owner["upstreams_config"] = path
            for baseline in (spark.CURRENT_RELEASE, "1126"):
                files = {"config/cluster.json": root,
                         "upstreams.lock.json": spark.read_json("upstreams.lock.json"),
                         path: {"generated_from_baseline": baseline}}
                def reader(name):
                    return json.dumps(files[name])
                with self.subTest(target=target, baseline=baseline):
                    if baseline == "1126":
                        with self.assertRaises(SystemExit):
                            spark.verify_deployment_revision("a" * 40, "config/cluster.json", reader=reader)
                    else:
                        spark.verify_deployment_revision("a" * 40, "config/cluster.json", reader=reader)

    def test_sync_resolves_inherited_settings_before_checkout(self):
        base = "releases/spark-ds41f-1214/cluster.json"
        for case in ("unused", "selected", "environment", "tokenizer", "hub"):
            parent = spark.read_json(base)
            parent["models"]["alternate"] = {"snapshot": "/archive/1126/model"}
            arm = {"extends": {"config": base, "shape": "tp4-ring"}, "set": {}}
            if case == "selected":
                arm["set"]["model"] = "alternate"
            elif case == "environment":
                parent["shapes"]["tp4-ring"]["environment"]["PYTHONPATH"] = "/archive/1126/lib"
            elif case == "tokenizer":
                arm["add_serve_options"] = {"--tokenizer": "/archive/1126/tokenizer"}
            elif case == "hub":
                parent["models"][parent["model"]] = {"hub": "/archive/1126", "snapshot": "weights"}

            def reader(name):
                if name == PROFILE:
                    return json.dumps(arm)
                return json.dumps(parent if name == base else spark.read_json(name))

            with self.subTest(case=case):
                if case == "unused":
                    spark.verify_deployment_revision("a" * 40, PROFILE, reader=reader)
                else:
                    with self.assertRaisesRegex(SystemExit, "Retired profile"):
                        spark.verify_deployment_revision("a" * 40, PROFILE, reader=reader)

    def test_lab_never_checks_out_an_unverified_branch(self):
        for failed_fetch in (False, True):
            with mock.patch.object(lab.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], int(failed_fetch))) as run, \
                    mock.patch.object(lab, "production_ref", return_value="origin/homelab/main"), \
                    mock.patch.object(lab.spark, "repository_revision", return_value="1" * 40), \
                    mock.patch.object(lab.spark, "verify_deployment_revision", side_effect=SystemExit("old")), \
                    mock.patch.object(lab, "spark_cli", side_effect=AssertionError("synced")):
                if failed_fetch:
                    self.assertFalse(lab.sync_checkouts())
                else:
                    with self.assertRaises(SystemExit):
                        lab.sync_checkouts()
                self.assertEqual(run.call_count, 1)
                self.assertIn("fetch", run.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
