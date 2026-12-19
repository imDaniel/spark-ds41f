"""Supply digest-checked data to offline tests that require other architectures.

Load alongside the release suite's deepseek_models plugin. The hub cache is a
private temporary directory created by that plugin. Keep its DeepSeek bindings
and all unrelated stand-ins. Only the heap-freeze regression loads OPT
weights, using the pinned upstream weights-only loader. Running this module
as a command prepares a read-only test overlay for unified-memory devices.
No fixture is used by the serving profile.
"""

import hashlib
import json
import os
from pathlib import Path


def install(cache: Path, fixture: Path, digests: dict[str, str]) -> None:
    sources = {}
    for name, digest in digests.items():
        source = (fixture / name).resolve(strict=True)
        target = cache / name
        if (not source.is_relative_to(fixture.resolve()) or not source.is_file()
                or not target.resolve().is_relative_to(cache.resolve())
                or name.split("/")[0] not in {
                    "models--facebook--opt-125m", "models--llava-hf--llava-1.5-7b-hf",
                    "models--TinyLlama--TinyLlama-1.1B-Chat-v1.0",
                }):
            raise ValueError(f"Bad fixture path {name}")
        with source.open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
        if actual != digest:
            raise ValueError(f"Invalid metadata for {name}")
        sources[target] = source
    for target, source in sources.items():
        target.parent.mkdir(exist_ok=True, parents=True)
        if target.name == "main":
            # Only update the ephemeral refs file, never a checkpoint symlink.
            if target.is_symlink():
                raise ValueError("Cache ref must be a regular file")
            target.write_bytes(source.read_bytes())
        elif not target.exists():
            target.symlink_to(source)
        elif target.resolve() != source:
            raise ValueError(f"Fixture collision at {target.name}")


def pytest_configure():
    import deepseek_models
    if deepseek_models.CACHE is None:
        raise RuntimeError("Set DS41F_SNAPSHOT to the read-only 1214 checkpoint")
    pinned = json.loads(Path(__file__).with_name("config-digests.json").read_text())
    install(deepseek_models.CACHE, Path(os.environ["DS41F_TEST_CONFIGS"]), pinned)


def bound_opt_worker(source: bytes) -> bytes:
    """Keep profiling and actual weight loading. Leave room for the OS on a shared GPU."""
    if hashlib.sha256(source).hexdigest() != "71695c7acac265b6cde2c6c7ddf904fc6c831bbffabc0630e75c13f14c2e460b":
        raise ValueError("Review the worker test revision before applying the memory budget")
    call = b'    LLM("facebook/opt-125m", enforce_eager=True)'
    if source.count(call) != 1:
        raise ValueError("Expected a single eager OPT engine")
    return source.replace(call, call[:-1] + b", gpu_memory_utilization=0.20)")


if __name__ == "__main__":
    import sys

    sys.stdout.buffer.write(bound_opt_worker(sys.stdin.buffer.read()))
