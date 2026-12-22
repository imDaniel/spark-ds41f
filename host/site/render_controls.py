#!/usr/bin/env python3
"""Render this site's fixed service controls; never install files or change services."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess


ROOT = Path(__file__).resolve().parents[2]
reject_retired = runpy.run_path(str(ROOT / "host/site/control_transaction.py"))["reject_retired"]
SERVICE = "deepseek-1214-attention"
OLD_SERVICE = "deepseek-1214"
RECIPE = "config/attention-1214.json"
RECEIPT = "experiments/2026-12-19-1214-image/accepted.json"
REPORTS = ("hardware.json", "native.json", "comparison.json")
BASE = "2026-12-14-spark-ds41f-1214"
PROFILE = "83ff3364c8f9fdbeb0064339fc6048bc0c91d781e4fb3af80f2e48a82bf0880f"
BACKEND = "/usr/local/libexec/ai-cluster/services/deepseek-model-control.py"
POLICY = f"/etc/ai-cluster/services/{SERVICE}.json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def qualified(cluster, evidence, additional):
    """Pin the selected build independently of the upstream default image."""
    deployment = cluster["deployment"]
    if (cluster["promoted_baseline"] != BASE
            or cluster["model"] != "v41-flash-1214-attention"
            or deployment.get("branch") != "homelab/main"
            or deployment.get("repository") != "https://github.com/imDaniel/spark-ds41f.git"
            or deployment.get("launch_enabled") is not True
            or cluster["container"]["name"] != "ds41f-1214-attention"
            or "glp" in cluster
            or additional["profile_sha256"] != PROFILE
            or additional["profile_path"] != "/profiles/ressl-1214-attn-v1.safetensors"
            or additional["operator_version"] != "attn-writer-project-bf16-rank-order-v1"):
        raise RuntimeError("Expected the fixed 1214 Attention recipe and ressl profile")
    expected_digests = recipe_digests(cluster)
    recorded_digests = evidence.get("recipe_digests")
    if isinstance(recorded_digests, dict):
        # When the repository's default recipe has advanced past BASE, still verify
        # every inherited 1214 recipe, lock and kernel policy file byte for byte.
        default_baseline = json.loads((ROOT / "config/cluster.json").read_text()).get("promoted_baseline")
        if default_baseline != BASE:
            expected_digests = {k: v for k, v in expected_digests.items()
                                if k not in ("config/cluster.json", "upstreams.lock.json")}
            recorded_digests = {k: v for k, v in recorded_digests.items()
                                if k not in ("config/cluster.json", "upstreams.lock.json")}
    if (evidence.get("status") != "passed" or evidence.get("baseline") != BASE
            or evidence.get("profile_sha256") != PROFILE
            or evidence.get("recipe_sha256") != digest((ROOT / RECIPE).read_bytes())
            or recorded_digests != expected_digests
            or evidence.get("evidence_sha256") != {
                name: digest((ROOT / RECEIPT).with_name(name).read_bytes()) for name in REPORTS
            }
            or evidence.get("image") != cluster["container"]["image"]
            or evidence.get("expected_labels") != cluster["container"]["expected_labels"]
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", evidence.get("image_id", ""))):
        raise RuntimeError("Missing or mismatched TP4 qualification receipt")


def recipe_files():
    # Include every inherited recipe. Updating an ancestor must invalidate the policy.
    files = set()
    name = RECIPE
    while name:
        path = Path(name)
        if path.is_absolute() or ".." in path.parts or name in files:
            raise RuntimeError("Unsafe or cyclic profile inheritance")
        files.add(name)
        name = json.loads((ROOT / name).read_text()).get("extends", {}).get("config")
    return files


def recipe_digests(cluster):
    names = recipe_files() | {cluster["upstreams_config"], cluster["host"]["kernel_policy"],
                              "upstreams.lock.json", "config/cluster.json"}
    return {name: digest((ROOT / name).read_bytes()) for name in sorted(names)}


def render(existing, output):
    existing, output = Path(existing), Path(output)
    spark = runpy.run_path(str(ROOT / "bin/spark"))
    cluster = spark["read_cluster"](RECIPE)
    nodes = json.loads((ROOT / cluster["nodes_config"]).read_text())
    if sorted(n["rank"] for n in nodes["nodes"]) != [0, 1, 2, 3]:
        raise RuntimeError("Expected exactly four ranks")
    evidence = json.loads((ROOT / RECEIPT).read_text())
    args = cluster["serve_args"]
    additional = json.loads(args[args.index("--additional-config") + 1])["ds41_steering"]
    qualified(cluster, evidence, additional)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise RuntimeError("Publish a clean commit first")
    repository = spark["repository_path"](cluster)
    files = {str(p.relative_to(ROOT)) for p in (ROOT / "scripts").glob("*.py")}
    files.update(str(p.relative_to(ROOT)) for p in (ROOT / "spark_ds41f").rglob("*.py"))
    files.update(recipe_files())
    files.update(str(Path(RECEIPT).with_name(name)) for name in REPORTS)
    files.update(["bin/spark", RECEIPT, "config/cluster.json", "upstreams.lock.json",
                  cluster["upstreams_config"], cluster["nodes_config"], cluster["host"]["kernel_policy"]])
    mounts = {}
    for bind in spark["expected_binds"](cluster):
        src, dst, mode = bind.split(":")
        mounts[dst] = {"source": src, "rw": mode == "rw"}
    for argument in cluster["container"]["docker_run_args"]:
        if argument.startswith("--mount="):
            fields = dict(item.split("=", 1) for item in argument.removeprefix("--mount=").split(",") if "=" in item)
            if fields["type"] != "bind":
                raise RuntimeError("Expected a bind mount")
            mounts[fields["target"]] = {"source": fields["source"], "rw": "readonly" not in argument.split(",")}
        if argument.startswith("--security-opt=seccomp={checkout}/"):
            files.add(argument.split("{checkout}/", 1)[1])
    hashes = {f: digest((ROOT / f).read_bytes()) for f in sorted(files)}
    profile_mount = next(dst for dst in mounts if additional["profile_path"].startswith(dst + "/"))
    if mounts[profile_mount]["rw"]:
        raise RuntimeError("The profile must be mounted read-only")
    profile = str(Path(mounts[profile_mount]["source"]) / additional["profile_path"][len(profile_mount) + 1:])
    policy = {
        "schema_version": 2, "baseline": BASE, "container": cluster["container"]["name"], "api_port": 8000,
        "model_id": "deepseek-v4.1-flash", "repository": repository,
        "cluster_config": RECIPE, "config_sha256": hashes[RECIPE],
        "revision": revision, "image_id": evidence["image_id"], "repository_files": hashes,
        "profile_path": profile, "profile_sha256": additional["profile_sha256"],
        "container_profile_path": additional["profile_path"], "operator_version": additional["operator_version"],
        "mounts": mounts,
        "ranks": {str(n["rank"] + 1): {"command": spark["expected_command"](cluster, n), "environment": spark["expected_environment"](cluster, n)} for n in nodes["nodes"]},
    }
    rendered = {}

    def put(path, value, mode=0o644):
        data = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode() if isinstance(value, dict) else value
        target = output / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(mode)
        rendered[path] = {"sha256": digest(data), "mode": mode}

    def read(path):
        return json.loads((existing / path.lstrip("/")).read_text())

    put(BACKEND, (ROOT / "host/site/deepseek-model-control.py").read_bytes(), 0o755)
    put(POLICY, policy)
    power_path = "/usr/local/libexec/ai-cluster/cluster-shutdown.py"
    put(power_path, (ROOT / "host/site/cluster-shutdown.py").read_bytes(), 0o755)
    power = read("/etc/ai-cluster/cluster-power.json")
    power["pinned_files"] = {f"{repository}/{f}": h for f, h in hashes.items()}
    for name in ["engine-power.py", "engine-control.py", "model-control.py"]:
        path = "/usr/local/libexec/ai-cluster/" + name
        power["pinned_files"][path] = digest((existing / path.lstrip("/")).read_bytes())
    power["pinned_files"][power_path] = rendered[power_path]["sha256"]
    power["pinned_files"][POLICY] = rendered[POLICY]["sha256"]
    power["purpose"] = "Stop registered TP4 services and verify every rank before worker-then-head poweroff"
    put("/etc/ai-cluster/cluster-power.json", power)
    registry = read("/etc/ai-cluster/engine-control.json")
    reject_retired(registry)
    matches = {SERVICE, OLD_SERVICE}.intersection(registry["services"])
    if len(matches) != 1:
        raise RuntimeError("Select exactly one registered 1214 service for this control set")
    previous_service, = matches
    old = registry["services"].pop(previous_service)
    old["name"] = "DeepSeek V4.1 Flash 1214"
    old["launcher"]["dir"] = "~/sparkdash-launchers/" + SERVICE
    old["backend"].update({action: [BACKEND, action] for action in ["start", "stop", "probe"]})
    old["backend"]["pinned_files"] = {p: rendered[p]["sha256"] for p in [BACKEND, POLICY]}
    registry["services"][SERVICE] = old
    if previous_service == OLD_SERVICE:
        registry["modes"] = {k: v for k, v in registry["modes"].items() if OLD_SERVICE not in v["services"]}
    registry["modes"]["deepseek-1214"] = {"name": old["name"], "services": [SERVICE], "resources": old["resources"]}
    registry["pinned_files"][power_path] = rendered[power_path]["sha256"]
    put("/etc/ai-cluster/engine-control.json", registry)
    put("/etc/sudoers.d/93-sparkdash-deepseek", (f"spark-monitor ALL=(admin) NOPASSWD: /usr/local/sbin/spark-model-control start {SERVICE}, /usr/local/sbin/spark-model-control stop {SERVICE}\n").encode(), 0o440)
    for action in ["start", "stop"]:
        put(f"/var/lib/spark-monitor/sparkdash-launchers/{SERVICE}/{action}.sh", (f"#!/bin/sh\nexec /usr/bin/sudo -n -u admin /usr/local/sbin/spark-model-control {action} {SERVICE}\n").encode(), 0o755)
    launcher_path = "/srv/ai-cluster/config/sparkdash/state/llm-launchers.json"
    launchers = read(launcher_path)
    reject_retired(launchers)
    rows = launchers["launchers"]["spark01"]
    matches = [l for l in rows if l["dir"] == "~/sparkdash-launchers/" + previous_service]
    if len(matches) != 1:
        raise RuntimeError("Expected one matching SparkDash launcher")
    if previous_service == OLD_SERVICE:
        matches[0]["id"] = SERVICE
    matches[0].update(name=old["name"], dir=old["launcher"]["dir"], notes="DeepSeek V4.1 Flash 1214 · TP4 · 1M context · C16 · Attention steering · 请求 scale 0–4")
    put(launcher_path, launchers)
    manifest = {"revision": revision, "baseline": cluster["promoted_baseline"], "files": rendered,
                "retire_after_verification": (
                    [f"/etc/ai-cluster/services/{OLD_SERVICE}.json",
                     f"/var/lib/spark-monitor/sparkdash-launchers/{OLD_SERVICE}"]
                    if previous_service == OLD_SERVICE else [])}
    (output / "install-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--existing-root", required=True, help="root containing current host controls")
    parser.add_argument("--output", required=True, help="new staging directory")
    args = parser.parse_args()
    result = render(args.existing_root, args.output)
    print(json.dumps({"revision": result["revision"], "files": len(result["files"]), "installed": False}))
