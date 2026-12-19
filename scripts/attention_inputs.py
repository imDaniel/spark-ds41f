"""Reproduce the 1214 io_uring policy and locate the external files pinned at launch."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath


# moby/profiles seccomp/v0.2.3, as used by the qualified Docker CE 29.6.2 host.
BASE_SHA256 = "536529b665dd0972c37bfb569f5d4ac8a53592e7b00752bc39ff063ca9864c74"
POLICY_SHA256 = "a417d4808eb5fdeebfb74feba549af22b351462578992b12c3a25dbe6407b63d"
POLICY = "{checkout}/config/uring.local.json"


def pinned_files(cluster):
    container = cluster["container"]
    if "--security-opt=seccomp=" + POLICY in container.get("docker_run_args", []):
        yield POLICY, POLICY_SHA256
    steering = cluster.get("ds41_steering")
    if not steering or steering["profile_path"].startswith("hf:"):
        return  # Bundled selectors are resolved by the model package.
    path = PurePosixPath(steering["profile_path"])
    mounts = [(source, dest, mode) for source, dest, mode in container["mounts"]
              if path.is_relative_to(dest)]
    if ".." in path.parts or len(mounts) != 1 or mounts[0][2] != "ro":
        raise SystemExit("ds41_steering profile requires one unambiguous read-only mount")
    source, dest, _ = mounts[0]
    yield str(PurePosixPath(source) / path.relative_to(dest)), steering["profile_sha256"]


def render_policy(data: bytes) -> bytes:
    if hashlib.sha256(data).hexdigest() != BASE_SHA256:
        raise SystemExit("Unexpected Moby seccomp source. Check the pinned version.")
    policy = json.loads(data)
    policy["syscalls"].append({"names": ["io_uring_setup", "io_uring_register", "io_uring_enter"],
                               "action": "SCMP_ACT_ALLOW"})
    output = (json.dumps(policy, separators=(",", ":")) + "\n").encode()
    if hashlib.sha256(output).hexdigest() != POLICY_SHA256:
        raise SystemExit("The rendered seccomp policy differs from the qualified profile")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Moby seccomp/v0.2.3 default.json")
    parser.add_argument("output", type=Path, help="new node-local policy file")
    args = parser.parse_args()
    rendered = render_policy(args.source.read_bytes())
    with args.output.open("xb") as stream:
        stream.write(rendered)
