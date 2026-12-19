"""Build a private, immutable 1214 Attention profile in the candidate runtime."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import zipfile

from spark_ds41.steering import artifact, profile
from spark_ds41.steering.config import OFFICIAL_1214_IDENTITY, OFFICIAL_1214_REVISION

REPOSITORY = "ressl/DeepSeek-V4.1-Flash-1214-uncensored"
REVISION = "a16ae994d7c0c91e74287361023fb3868d365734"
DIRECTIONS = "a1d50194dfe617e0a36f2c3dbb9b1b68da2e367b1364466e77a4432777e6a2c0"
MANIFEST = "f1594cfc8396d3a6e70405081292ae1c3dacb42cd655fc7ab38b35c38551d53c"
PROJECTED = "104aa8574743bf5eac37d607e03260428d3b2b234ece74306325c487b862ca19"
TEMPLATE = "909cbc3740c444d99a883856fc4cefb737e850e12f59c3d278d5b8ef2a937445"
PROFILE_ID = "ressl-1214-attn-v1"
LAYERS = list(range(2, 40))


def pinned(path, size, digest):
    with path.open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected size or digest for {path.name}")
    return data


def read_inputs(inputs):
    description = json.loads(pinned(inputs / "manifest.json", 17116, MANIFEST))
    expected = {
        "base_model": "deepseek-ai/DeepSeek-V4.1-Flash-1214",
        "base_revision": OFFICIAL_1214_REVISION,
        "direction_file": "abliteration/ablation_directions.pt",
        "direction_sha256": DIRECTIONS,
        "direction_key": "projected",
        "layers": LAYERS,
        "rank": 1,
        "target_suffix": "attn.wo_b.weight",
        "strength": 2.5,
    }
    if any(description.get(k) != v for k, v in expected.items()):
        raise ValueError("Unexpected 1214 direction schedule")
    # This exact PyTorch archive stores projected[0:40] in storage 3, contiguous
    # little-endian FP32. Its slice digest was checked independently against
    # the named tensor. No pickle object or repository code is executed.
    data = pinned(inputs / "ablation_directions.pt", 9017541, DIRECTIONS)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        member = archive.getinfo("directions_1214/data/3")
        if member.file_size != 40 * 5120 * 4:
            raise ValueError("Unexpected projected tensor size")
        payload = archive.read(member)[2 * 5120 * 4:]
    if hashlib.sha256(payload).hexdigest() != PROJECTED:
        raise ValueError("Unexpected projected direction bytes")
    return payload


def convert(checkpoint, inputs, profiles):
    if profiles.resolve().is_relative_to(checkpoint.resolve()):
        raise ValueError("Use a private profile directory outside the checkpoint")
    target = profiles / (PROFILE_ID + ".safetensors")
    if target.exists() or target.is_symlink():
        raise FileExistsError("Choose a new profile directory")
    payload = read_inputs(inputs)
    inventory = profiles / "model-file-hashes.json"
    identity = profile.model_identity(checkpoint, inventory_path=inventory)
    if identity != OFFICIAL_1214_IDENTITY:
        raise ValueError("Checkpoint identity does not match the verified 1214 snapshot")
    template = profile.template_identity(checkpoint)
    if template != TEMPLATE:
        raise ValueError("Use the matching 1214 Attention tokenizer and renderer")
    manifest = {
        "schema_version": 1,
        "operator_version": profile.OPERATOR_VERSION,
        "profile_name": PROFILE_ID,
        "model": {
            "name": profile.MODEL_NAME,
            "revision": OFFICIAL_1214_REVISION,
            "weight_set": identity,
            "tokenizer_revision": OFFICIAL_1214_REVISION,
            "chat_template_sha256": template,
            "hidden_size": 5120,
            "layer_count": 40,
        },
        "scope": "attention",
        "layers": LAYERS,
        "alphas": [2.5] * len(LAYERS),
        "directions": {
            "file": "directions.f32", "dtype": "float32-le",
            "byte_count": len(payload), "sha256": PROJECTED,
        },
        "provenance": {
            "kind": "imported",
            "source": {
                "repository": REPOSITORY, "revision": REVISION, "license": "MIT",
                "directions": {
                    "file": "abliteration/ablation_directions.pt",
                    "sha256": DIRECTIONS, "tensor": "projected[2:40]",
                },
                "schedule": {
                    "file": "abliteration/manifest.json", "sha256": MANIFEST,
                    "value": "attn.wo_b.weight layers 2-39, rank 1, alpha 2.5",
                },
            },
            "conversion": {
                "tool": "experiments/2026-12-18-1214-attention/tools/convert_profile.py",
                "sha256": profile.sha256_file(Path(__file__)),
            },
            "dataset_manifests": None,
        },
    }
    with tempfile.TemporaryDirectory(dir=profiles) as work:
        root = Path(work)
        (root / "manifest.json").write_bytes(profile.canonical_json(manifest) + b"\n")
        (root / "directions.f32").write_bytes(payload)
        packed = root / target.name
        artifact.pack(root, packed)
        sha = profile.sha256_file(packed)
        restored = profile.load_profile(
            packed, sha, expected_model_identity=identity,
            expected_template_identity=template,
            expected_revision=OFFICIAL_1214_REVISION,
            expected_tokenizer_revision=OFFICIAL_1214_REVISION,
        )
        if (restored.directions.tobytes() != payload or restored.profile_id != PROFILE_ID
                or list(restored.layers) != LAYERS or restored.alphas != (2.5,) * 38):
            raise ValueError("Profile round-trip mismatch")
        # Publish only the validated result, without replacing an existing file.
        os.link(packed, target)
    return {
        "schema_version": 1, "profile_id": PROFILE_ID,
        "profile_sha256": sha, "profile_identity": restored.identity,
        "template_identity": template, "checkpoint_identity": identity,
        "direction_sha256": PROJECTED, "schedule_sha256": restored.schedule_sha256,
        "direction_bytes": len(payload), "profile_bytes": target.stat().st_size,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True, help="Pinned abliteration directory")
    parser.add_argument("--profiles", type=Path, required=True, help="Directory with verified inventory")
    args = parser.parse_args()
    print(json.dumps(convert(args.checkpoint, args.inputs, args.profiles), indent=2))
