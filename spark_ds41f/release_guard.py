"""Fork deployment checks shared by launch, distribution, sync and recovery."""

from __future__ import annotations

import re
from typing import Callable

import recipe
import source_labels

# Review both values with the new upstream release and its lock before deployment.
CURRENT_MODEL = "v41-flash-1214"
CURRENT_RELEASE = "2026-12-21-spark-ds41f-1221"
RETIRED_RELEASE = re.compile(r"(?<![A-Za-z0-9])1126(?![A-Za-z0-9])", re.IGNORECASE)


# The 1126 release and the six Attention variants can also be referenced
# through a renamed profile or a new tag on an existing local image.
# The base commit was shared by older experiments. Only the applied patch
# head and final tree identify a retired build.
RETIRED_VLLM_TREES = {
    "0487c35c06a4e3c0efb94a1ab117ccd00210df98": "320e4b04cbf1351b5aa65711f3cf67467d291ca2",
    "2f003a3cd5fcb135b3dbfdd3f67556052956a9c0": "f32ecc918435920d2b22301406b5b4ee5d162e1c",
    "4d6258642732812b83af5ce8be482f00e575fec5": "44f3ee2ea2acd7aa70b12053c7f11d4d3d37c90c",
    "50402286dbe6d2f5975211809be8ecada25c8f69": "f54bee45a79182ca0de85aeddff6697e7659f626",
    "7c445f265a7bf21b4860735cd972b326968150c3": "9a71ded060b015e40f721a9caf506e43bd1f3fa0",
    "b87c425f0ec0301a8a1b509f4a5158c5e817a4a0": "46f15c3ba4dabeebfb6cc4aaa510d3ec96e5c758",
    "f3783b0ec61851ba481f6a3a316d0a76d0e171d8": "d8784b841c360f523ec20e44bf8fb0898f36d3e4",
}


def retired_image_labels(labels: dict) -> bool:
    return (any(labels.get(prefix + "vllm.tree") in RETIRED_VLLM_TREES
                or labels.get(prefix + "vllm.patch-head") in RETIRED_VLLM_TREES.values()
                for prefix in (source_labels.PREFIX, source_labels.LEGACY_PREFIX))
            or bool(RETIRED_RELEASE.search(str(labels.get("spark.cluster-config", "")))))


def retired_deployment(cluster: dict, relative: str = "") -> bool:
    """Inspect executable settings only. Unselected models and notes are historical data."""
    container = cluster.get("container", {})
    deployment = cluster.get("deployment", {})
    source = cluster.get("sources", {}).get("vllm", {})
    if (source.get("patch_head") in RETIRED_VLLM_TREES.values()
            or source.get("expected_tree") in RETIRED_VLLM_TREES
            or retired_image_labels(container.get("expected_labels") or {})):
        return True
    model = cluster.get("model")
    selected = cluster.get("models", {}).get(model, {}) if isinstance(model, str) else {}
    identities = (relative, cluster.get("promoted_baseline"), cluster.get("upstreams_config"),
                  cluster.get("generated_from_baseline"), cluster.get("source_manifest"),
                  source.get("patch_series"), model, selected.get("snapshot"), selected.get("hub"),
                  selected.get("blobs"), selected.get("path"), selected.get("mounts"),
                  cluster.get("ds41_steering"), cluster.get("environment"), cluster.get("serve_options"),
                  container.get("image"), container.get("name"), container.get("mounts"),
                  container.get("docker_run_args"), container.get("env"), cluster.get("serve_args"),
                  deployment.get("path"), deployment.get("branch"))
    return any(RETIRED_RELEASE.search(str(value)) for value in identities)


def require_current_deployment(cluster: dict, relative: str = "") -> None:
    if retired_deployment(cluster, relative):
        raise SystemExit("Retired profile is not authorized for launch, distribution or recovery")


def verify_inputs(revision: str, default: str, relative: str, read: Callable[[str], dict],
                  local: Callable[[str], dict] | None = None) -> None:
    """Read the target revision through the supplied reader. Only an untracked
    top-level override and its local source lock survive a checkout in place."""
    root = read(default)
    lock = read("upstreams.lock.json")
    if (root.get("promoted_baseline") != CURRENT_RELEASE or root.get("model") != CURRENT_MODEL
            or lock.get("generated_from_baseline") != CURRENT_RELEASE):
        raise SystemExit(f"Refusing a different deployment baseline at {revision}")

    def verify(data: dict, path: str, load: Callable[[str], dict]) -> None:
        for settings in (data, data.get("set", {}), *data.get("shapes", {}).values()):
            require_current_deployment(settings, path)
            custom_lock = settings.get("upstreams_config")
            if custom_lock and custom_lock != "upstreams.lock.json":
                require_current_deployment(load(custom_lock), custom_lock)

    verify(root, default, read)
    require_current_deployment(lock)
    path = relative
    arms = {}
    while path and path != default:
        if path in arms:
            raise SystemExit(f"Cyclic profile inheritance at {revision}")
        load = local if local is not None else read
        data = load(path)
        verify(data, path, load)
        if not recipe.is_overlay(data):
            break
        arms[path] = data
        local = None
        path = data["extends"]["config"]
    else:
        data = root

    # An arm can activate a model defined only in its parent. Resolve the
    # target data with this checkout's renderer before moving any node.
    for arm in reversed(arms.values()):
        if recipe.is_recipe(data):
            shape = arm["extends"].get("shape")
            if not shape:
                raise SystemExit(f"Missing base shape at {revision}")
            data = recipe.resolve(data, shape)
        data = recipe.overlay(arm, data)
        require_current_deployment(data)
