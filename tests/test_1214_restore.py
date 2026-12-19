"""Historical recipes can be inspected without becoming executable rollback targets."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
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
                    Mounts=[dict(Type="bind", Destination=dst, Source=spark.host_path(self.config, src), RW=mode != "ro")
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
            ("wrong role", lambda c: c["Config"]["Cmd"].append("--headless")),
            ("wrong rank", lambda c: c["Config"].update(
                Cmd=spark.expected_command(self.config, NODES["nodes"][1]))),
            ("changed rendezvous", lambda c: c["Config"]["Cmd"].__setitem__(-1, "9090")),
            ("duplicate rank", lambda c: c["Config"]["Cmd"].extend(["--node-rank", "0"])),
            ("mixed request limits", lambda c: c["Config"]["Cmd"].extend(["--max-num-seqs", "2"])),
            ("unexpected parser override", lambda c: c["Mounts"].append(
                dict(Source="/old/muse.py", Destination="/opt/vllm/parser/muse.py", RW=False))),
            ("shadow profile", lambda c: c["Mounts"].append(
                dict(Source="/old/vec", Destination="/profiles/ressl-1214-attn-v1.safetensors", RW=False))),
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
            ("duplicate ID", lambda c: c.update(Id="2" * 64)),
            ("missing mount type", lambda c: c["Mounts"][0].pop("Type")),
            ("wrong mount type", lambda c: c["Mounts"][0].update(Type="volume")),
            ("name", lambda c: c.update(Name="/wrong")),
            ("restarting", lambda c: c["State"].update(Restarting=True)),
        ):
            altered = copy.deepcopy(entries)
            change(altered[0])
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                self.inventory(altered)

    def test_duplicate_arguments_do_not_become_valid_when_all_ranks_share_them(self):
        for override in ("--node-rank=2", "--nnodes=3", "--additional-config={}"):
            entries = [self.record(i) for i in range(4)]
            for item in entries:
                item["Config"]["Cmd"].insert(1, override)
            with self.subTest(override=override), self.assertRaises(RuntimeError):
                self.inventory(entries)

    def test_accepts_a_consistent_previous_shape_without_conflating_rank_roles(self):
        entries = [self.record(i) for i in range(4)]
        for row in entries:
            cmd = row["Config"]["Cmd"]
            cmd[cmd.index("--max-model-len") + 1] = "262144"
        self.assertEqual(len(self.inventory(entries)), 4)
        entries[1]["Config"]["Cmd"][entries[1]["Config"]["Cmd"].index("--max-model-len") + 1] = "524288"
        with self.assertRaisesRegex(RuntimeError, "mixed ranks"):
            self.inventory(entries)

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
                    mock.patch.object(spark, "memguard_is_active", return_value=True), \
                    mock.patch.object(spark, "stop_memguard"), \
                    mock.patch.object(spark, "start_memguard", side_effect=guard):
                spark.restore_containers(self.config, NODES, backups, [], previous)
            self.assertEqual([n for a, n in events if a == "rename"], ["node1", "node3", "node0"])
            starts = [(i, n) for i, (a, n) in enumerate(events) if a == "start"]
            self.assertEqual([n for i, n in starts], ["node1", "node2", "node3", "node0"] if running else [])
            if starts:
                self.assertEqual([n for a, n in events[:starts[0][0]] if a == "guard"],
                                 [n for i, n in starts])

    def test_failed_restore_never_leaves_a_partially_restarted_group(self):
        previous = self.inventory([self.record(i) for i in range(4)])
        backups = {name: f"backup-{name}" for name in previous}
        for failure in ("rename", "guard", "start"):
            events = []

            def command(nodes, node, docker, action, *args):
                self.assertIn(previous[node["name"]][0], args)
                events.append((action, node["rank"]))
                return subprocess.CompletedProcess([], int(action == failure and node["rank"] == 2))

            def guard(config, nodes, node, mode, prelaunch):
                if failure == "guard" and node["rank"] == 2:
                    raise RuntimeError("cannot arm")

            with self.subTest(failure=failure), mock.patch.object(spark, "run_ssh", side_effect=command), \
                    mock.patch.object(spark, "memguard_is_active", return_value=True), \
                    mock.patch.object(spark, "stop_memguard"), \
                    mock.patch.object(spark, "start_memguard", side_effect=guard), \
                    mock.patch("sys.stderr"):
                self.assertFalse(spark.restore_containers(self.config, NODES, backups, [], previous))
                self.assertEqual([e for e in events if e[0] in ("start", "stop")],
                                 [("start", 1), ("start", 2), ("stop", 1)] if failure == "start" else [])

    def test_cleanup_requires_the_new_id_and_preserves_uncertain_guards(self):
        node = NODES["nodes"][1]
        for ident, rc in (("c" * 64, 0), ("d" * 64, 1), ("", 0)):
            result = subprocess.CompletedProcess([], rc)
            with self.subTest(ident=ident), mock.patch.object(spark, "run_ssh", return_value=result) as run, \
                    mock.patch.object(spark, "stop_memguard") as disarm, mock.patch("sys.stderr"):
                ok = spark.restore_containers(self.config, NODES, {}, [dict(node, launched_id=ident)], {})
                self.assertEqual(ok, bool(ident) and not rc)
                if ident:
                    run.assert_called_once_with(NODES, node, "docker", "rm", "--force", ident)
                else:
                    run.assert_not_called()
                self.assertEqual(any(call.args[2] == node for call in disarm.call_args_list), ok)

    def test_check_the_actual_vector_and_seccomp_before_disarming(self):
        def findings():
            return subprocess.check_output(["sh", "-c", spark.mount_test_script(self.config)], text=True)

        with tempfile.TemporaryDirectory(prefix="host's files ") as tmp:
            for mount in self.target["mounts"]:
                mount[0] = tmp
            self.config["deployment"]["path"] = tmp
            policy = Path(tmp) / "config/uring.local.json"
            policy.parent.mkdir()
            pin = self.config["ds41_steering"]
            vector = Path(tmp) / Path(pin["profile_path"]).name
            pin["profile_sha256"] = hashlib.sha256(b"ok").hexdigest()
            for data in (None, b"wrong", b"ok"):
                if data:
                    vector.write_bytes(data)
                    policy.write_bytes(data)
                output = findings()
                self.assertIn(str(policy), output)
                self.assertEqual(str(vector) in output, data != b"ok")
            pin["profile_path"] = "/profiles/../wrong"
            with self.assertRaises(SystemExit):
                spark.mount_test_script(self.config)

    def test_local_overlay_must_check_the_versioned_lock_in_the_target_commit(self):
        path = "experiments/2026-12-19-1214-image/upstreams.lock.json"
        local = "config/override.local.json"
        load = spark.read_json
        def target(file):
            if file == path:
                return json.dumps({"sources": {"vllm": {"expected_tree": next(iter(spark.RETIRED_VLLM_TREES))}}})
            return json.dumps(load(file))

        def working(file):
            return {"upstreams_config": path} if file == local else load(file)

        with mock.patch.object(spark, "read_json", side_effect=working), self.assertRaisesRegex(SystemExit, "Retired"):
            spark.verify_deployment_revision("HEAD", local, tracked=False, reader=target)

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
