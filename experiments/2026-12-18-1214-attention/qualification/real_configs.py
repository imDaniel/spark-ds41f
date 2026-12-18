"""Supply digest-checked data to offline tests that require other architectures.

Load alongside the release suite's deepseek_models plugin. The hub cache is a
private temporary directory created by that plugin. Keep its DeepSeek bindings
and all unrelated stand-ins. Only the heap-freeze regression loads OPT weights, using the pinned upstream
weights-only loader. No fixture is used by the serving profile.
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
