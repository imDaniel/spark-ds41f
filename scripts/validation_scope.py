#!/usr/bin/env python3
"""Select the live patch stacks and the optional historical validation matrix."""
import argparse
from functools import cache
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from spark_ds41f import series_files_and_entries  # noqa: E402


# Historical jobs predate the package split. Match their own inputs, including
# both sides of a rename. Changes to the live CLI do not wake every old stack.
HISTORY = re.compile(
    r"^(?:"
    r"experiments/(?:2026-10-18-(?:request-steering|steering-consume)"
    r"|2026-10-19-r6x-steering(?:-gpu)?"
    r"|2026-10-23-1022-(?:attention-(?:steering|review)|output-parser|release-fixtures|parser-byte-alignment)"
    r"|2026-11-28-1126-attention(?:-[^/]+)?)/"
    r"|releases/(?:homelab-(?:1022|1126)-[^/]+|spark-ds41f-1126)/"
    r"|config/release-tests-1126-attention\.json$"
    r"|patches/tile_kernels/"
    r"|requirements/steering-1022-cpu\.(?:txt|in)$"
    r"|tests/test_steering_cpu_gate\.py$"
    r")"
)
SHARED = {
    "scripts/check_steering_cpu.py",
    "requirements/steering-cpu.in",
    "requirements/steering-cpu-linux.txt",
}
LIVE = re.compile(
    r"^(?:"
    r"\.github/workflows/validate\.yml$|bin/spark$|docker/Dockerfile$|upstreams\.lock\.json$"
    r"|spark_ds41f/|packages/spark_ds41/|scripts/(?!check-recovery-fixtures\.py$)|requirements/|patches/|config/"
    r"|releases/spark-ds41f-(?:1214|1221)/|experiments/2026-12-18-1214-attention/"
    r"|experiments/2026-12-19-(?:muse-callbacks|1214-image)/"
    r"|experiments/2026-12-22-1221-attention/"
    r"|experiments/2026-10-03-balanced-policy/"
    r"|experiments/[^/]+/(?:vllm|nccl[^/]*|tilelang|sparknet)/"
    r"|tests/test_(?:attention_12(?:14(?:_ci)?|21)|validation_scope)\.py$"
    r")"
)


def stack_inputs(locks, *, component=None):
    """Track the exact source records, nested series and payloads used by a job."""
    names = set()
    for path in locks:
        lock = json.loads(path.read_text())
        names.update((path.relative_to(ROOT).as_posix(), lock["source_manifest"]))
        sources = lock["sources"]
        selected = sources.values() if component is None else (sources[component],)
        for source in selected:
            if not source.get("patch_series"):
                continue
            series = ROOT / source["patch_series"]
            indexes, entries = series_files_and_entries(series)
            for item in (*indexes, *(series.parent / name for name in entries)):
                names.add(item.resolve().relative_to(ROOT).as_posix())
    return names


@cache
def dependencies():
    # The promoted candidate uses nested component directories. Its series
    # also import patches outside those directories, some shared with 1126.
    arm = ROOT / "experiments/2026-12-18-1214-attention"
    active = stack_inputs((ROOT / "upstreams.lock.json", arm / "upstreams.lock.json",
                           arm / "upstreams-prefill.lock.json", arm / "upstreams-tuned.lock.json",
                           ROOT / "experiments/2026-12-19-1214-image/upstreams.lock.json",
                           ROOT / "experiments/2026-12-22-1221-attention/upstreams.lock.json"))
    # The retained adaptive-plan job prepares only NCCL from a separate lock.
    # Several of its patches are also consumed by the archived recipes.
    adaptive = ROOT / "experiments/2026-10-03-balanced-policy/upstreams-adaptive.lock.json"
    active.update(stack_inputs((adaptive,), component="nccl"))
    history = stack_inputs(
        path for parent in ("experiments", "releases")
        for path in (ROOT / parent).glob("*/upstreams.lock.json")
        if HISTORY.match(path.relative_to(ROOT).as_posix())
    )
    return active, history


def paths():
    # The Actions PR checkout is a merge commit. Do not pipe to grep -q:
    # large diffs can turn an early match into SIGPIPE under pipefail.
    output = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD", "--"]
    )
    return [os.fsdecode(name) for name in output.split(b"\0") if name]


def fixture_inputs(changed):
    """The archived fault simulators do not need to prepare an engine."""
    return any(name.startswith((
        "experiments/2026-10-23-1022-", "experiments/2026-10-24-1022-",
        "experiments/2026-11-28-1126-", "servebench/", "host/site/",
        "scripts/check-recovery-fixtures.py", "scripts/validation_scope.py",
        "tests/test_validation_scope.py", ".github/workflows/validate.yml",
    )) for name in changed)


def scope(event, history=False, *, changed=None):
    if event == "workflow_dispatch":
        return True, history
    if event == "schedule":
        return True, False
    if event != "pull_request":
        raise ValueError(f"Unsupported event {event!r}")
    if changed is None:
        changed = paths()
    live_inputs, old_inputs = dependencies()
    archived = any(name in SHARED or name in old_inputs or HISTORY.match(name) for name in changed)
    current = any(
        name in live_inputs or (LIVE.match(name) and name not in old_inputs and not HISTORY.match(name))
        for name in changed
    )
    return current, archived


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event")
    parser.add_argument("--history", choices=["true", "false"], default="false")
    args = parser.parse_args()
    changed = paths() if args.event == "pull_request" else []
    current, history = scope(args.event, args.history == "true", changed=changed)
    print(f"patches={str(current).lower()}")
    print(f"history={str(history).lower()}")
    print(f"fixtures={str(history or fixture_inputs(changed)).lower()}")


if __name__ == "__main__":
    main()
