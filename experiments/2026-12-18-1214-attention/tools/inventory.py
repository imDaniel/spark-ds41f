"""Hash the complete 1214 snapshot without writing to the checkpoint directory."""

from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import os
from pathlib import Path
import stat

CHUNK = 4 << 20
TOTAL = 510_296_712_944
EXPECTED = "5a094ce5456e1e0a2689b373c64b954617ed76f979e478b4bd695607e03c7a29"
METADATA = (
    "config.json", "model.safetensors.index.json", "tokenizer.json",
    "tokenizer_config.json", "chat_template.jinja",
)


def digest(obj):
    data = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def hash_shard(path, *, direct=False):
    flags = os.O_RDONLY | (os.O_DIRECT if direct else 0)
    fd = os.open(path, flags)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size <= 0:
            raise ValueError("Expected a nonempty regular weight shard")
        result = hashlib.sha256()
        remaining = before.st_size
        with mmap.mmap(-1, CHUNK) as buffer:
            while remaining:
                count = os.readv(fd, [buffer])
                if count != min(remaining, CHUNK):
                    raise ValueError("Short read or shard size changed")
                result.update(memoryview(buffer)[:count])
                remaining -= count
        if signature(os.fstat(fd)) != signature(before):
            raise ValueError("Shard changed during verification")
        return {"size": before.st_size, "sha256": result.hexdigest()}, signature(before)
    finally:
        os.close(fd)


def inventory(checkpoint, direct=False):
    metadata = {key: hashlib.sha256((checkpoint / key).read_bytes()).hexdigest()
                for key in METADATA}
    index = json.loads((checkpoint / "model.safetensors.index.json").read_bytes())
    names = sorted(set(index["weight_map"].values()))
    if len(names) != 48 or any(
        Path(name).name != name or not name.endswith(".safetensors") for name in names
    ):
        raise ValueError("Unexpected 1214 weight index")
    files, identities = {}, {}
    for n, name in enumerate(names, start=1):
        files[name], identities[name] = hash_shard(checkpoint / name, direct=direct)
        print(f"Verified read {n}/{len(names)}", flush=True)
    if any(signature((checkpoint / k).stat()) != v for k, v in identities.items()):
        raise ValueError("A checkpoint file changed during hashing")
    if any(hashlib.sha256((checkpoint / k).read_bytes()).hexdigest() != v
           for k, v in metadata.items()):
        raise ValueError("Checkpoint metadata changed during hashing")
    if sum(entry["size"] for entry in files.values()) != TOTAL:
        raise ValueError("Unexpected 1214 checkpoint length")
    if digest({**metadata, "weight_inventory": digest(files)}) != EXPECTED:
        raise ValueError("Unexpected 1214 checkpoint identity")
    return {"schema_version": 1, "algorithm": "sha256", "coverage": "complete", "files": files}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--profiles", required=True, type=Path)
    parser.add_argument("--direct", action="store_true", help="Use Linux direct I/O")
    args = parser.parse_args()
    if args.profiles.resolve().is_relative_to(args.checkpoint.resolve()):
        parser.error("Choose a separate, private profile directory")
    args.profiles.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = args.profiles / "model-file-hashes.json"
    if target.exists():
        parser.error("An inventory already exists in that directory")
    result = inventory(args.checkpoint, args.direct)
    with target.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print(f"Verified {len(result['files'])} shards, {TOTAL} bytes, identity {EXPECTED}")


if __name__ == "__main__":
    main()
