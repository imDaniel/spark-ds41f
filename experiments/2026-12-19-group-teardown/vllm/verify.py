"""Apply the singleton fix in isolation and exercise the pinned destroy method."""
import argparse
import ast
import hashlib
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
MODULE = Path("vllm/distributed/parallel_state.py")
BEFORE = "da98370adfc83861e00cad1f3a06d590571311d400995709a368cf3b97ce1e8f"
AFTER = "860b1501100d1a5c053650c4e504087acd4bc726f86fa7d5cd62078c7cdf7b95"


def render(source):
    data = (source / MODULE).read_bytes()
    if hashlib.sha256(data).hexdigest() != BEFORE:
        raise ValueError("Recheck singleton ownership against the new vLLM source")
    name, = (HERE / "series").read_text().splitlines()
    with tempfile.TemporaryDirectory() as work:
        target = Path(work) / MODULE
        target.parent.mkdir(parents=True)
        target.write_bytes(data)
        subprocess.run(["git", "apply", "--no-index", "--whitespace=error", str(HERE / name)],
                       cwd=work, check=True)
        data = target.read_bytes()
    if hashlib.sha256(data).hexdigest() != AFTER:
        raise ValueError("Unexpected teardown patch result")
    return data


def test_groups(destroy):
    import torch.distributed as dist

    dist.init_process_group("gloo", store=dist.HashStore(), rank=0, world_size=1)
    try:
        for case in ("shared", "distinct", "device_only", "cpu_only"):
            state = SimpleNamespace(device_communicator=None, mq_broadcaster=object())
            groups = [dist.new_group([0], backend="gloo")]
            if case == "distinct":
                groups.append(dist.new_group([0], backend="gloo"))
            if case != "cpu_only":
                state.device_group = groups[0]
            if case != "device_only":
                state.cpu_group = groups[-1]
            with patch.object(dist, "destroy_process_group", wraps=dist.destroy_process_group) as release:
                destroy(state)
                destroy(state)
            if ([call.args[0] for call in release.call_args_list] != groups
                    or hasattr(state, "device_group") or hasattr(state, "cpu_group")
                    or state.mq_broadcaster is not None):
                raise AssertionError(case)
            dist.barrier()
    finally:
        dist.destroy_process_group()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, help="Export a new module for a read-only mount")
    args = parser.parse_args()
    result = render(args.source)
    # The CPU lock includes PyTorch but not vLLM's native CUDA extensions.
    import torch

    cls, = (c for c in ast.parse(result).body if isinstance(c, ast.ClassDef) and c.name == "GroupCoordinator")
    method, = (f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name == "destroy")
    scope = {"torch": torch}
    exec(compile(ast.Module([method], []), str(MODULE), "exec"), scope)
    test_groups(scope["destroy"])
    if args.output:
        with args.output.open("xb") as stream:
            stream.write(result)
    print("Singleton and distinct process group teardown passed")
