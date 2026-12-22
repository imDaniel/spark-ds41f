"""Rebind the verified 1214 Attention profile to the 1221 tokenizer/renderer template."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile

from spark_ds41.steering import artifact, profile
from spark_ds41.steering.config import OFFICIAL_1214_IDENTITY, OFFICIAL_1214_REVISION

SOURCE_PROFILE_SHA256 = (
    "83ff3364c8f9fdbeb0064339fc6048bc0c91d781e4fb3af80f2e48a82bf0880f"
)
PROJECTED_SHA256 = (
    "104aa8574743bf5eac37d607e03260428d3b2b234ece74306325c487b862ca19"
)
TEMPLATE_1214 = (
    "909cbc3740c444d99a883856fc4cefb737e850e12f59c3d278d5b8ef2a937445"
)
TEMPLATE_1221 = (
    "478de34746f24c550789f37886ed403047387d4dd63b4dd87153693a120468e8"
)
PROFILE_ID = "ressl-1214-attn-v1"
LAYERS = list(range(2, 40))


def _template_identity(checkpoint: Path, vllm_root: Path | None) -> str:
    if vllm_root is None:
        return profile.template_identity(checkpoint)
    files = {
        name: profile.sha256_file(vllm_root / name)
        for name in (
            "tokenizers/deepseek_v41.py",
            "tokenizers/deepseek_v41_encoding.py",
            "renderers/deepseek_v41.py",
        )
    }
    for name in ("tokenizer.json", "tokenizer_config.json", "chat_template.jinja"):
        if (checkpoint / name).is_file():
            files["model/" + name] = profile.sha256_file(checkpoint / name)
    return profile.content_hash(files)


def rebind(
    source_profile: Path,
    checkpoint: Path,
    profiles: Path,
    *,
    vllm_root: Path | None = None,
) -> dict[str, object]:
    if profiles.resolve().is_relative_to(checkpoint.resolve()):
        raise ValueError("Use a private profile directory outside the checkpoint")
    target = profiles / (PROFILE_ID + ".safetensors")
    if target.exists() or target.is_symlink():
        raise FileExistsError("Choose a new profile directory")
    manifest, payload, _ = artifact.read_artifact(
        source_profile, expected_sha256=SOURCE_PROFILE_SHA256
    )
    if manifest["profile_name"] != PROFILE_ID:
        raise ValueError("Unexpected source profile_name")
    if manifest["model"]["chat_template_sha256"] != TEMPLATE_1214:
        raise ValueError("Unexpected source profile template identity")
    if manifest["directions"]["sha256"] != PROJECTED_SHA256:
        raise ValueError("Unexpected source directions digest")

    inventory = profiles / "model-file-hashes.json"
    identity = profile.model_identity(checkpoint, inventory_path=inventory)
    if identity != OFFICIAL_1214_IDENTITY:
        raise ValueError("Checkpoint identity does not match the verified 1214 snapshot")
    template = _template_identity(checkpoint, vllm_root)
    if template != TEMPLATE_1221:
        raise ValueError(
            f"Template identity mismatch: got {template}, expected {TEMPLATE_1221}"
        )

    manifest["model"]["chat_template_sha256"] = template
    manifest["provenance"]["conversion"] = {
        "tool": "experiments/2026-12-22-1221-attention/tools/rebind_profile.py",
        "sha256": profile.sha256_file(Path(__file__)),
    }

    with tempfile.TemporaryDirectory(dir=profiles) as work:
        root = Path(work)
        (root / "manifest.json").write_bytes(profile.canonical_json(manifest) + b"\n")
        (root / "directions.f32").write_bytes(payload)
        packed = root / target.name
        artifact.pack(root, packed)
        sha = profile.sha256_file(packed)
        restored = profile.load_profile(
            packed,
            sha,
            expected_model_identity=identity,
            expected_template_identity=template,
            expected_revision=OFFICIAL_1214_REVISION,
            expected_tokenizer_revision=OFFICIAL_1214_REVISION,
        )
        if (
            restored.directions.tobytes() != payload
            or restored.profile_id != PROFILE_ID
            or list(restored.layers) != LAYERS
            or restored.alphas != (2.5,) * len(LAYERS)
        ):
            raise ValueError("Profile round-trip mismatch")
        os.link(packed, target)
    return {
        "schema_version": 1,
        "profile_id": PROFILE_ID,
        "profile_sha256": sha,
        "profile_identity": restored.identity,
        "template_identity": template,
        "checkpoint_identity": identity,
        "direction_sha256": PROJECTED_SHA256,
        "schedule_sha256": restored.schedule_sha256,
        "direction_bytes": len(payload),
        "profile_bytes": target.stat().st_size,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Verified 1214 safetensors profile")
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--profiles", type=Path, required=True, help="Target 1221 profile directory with inventory")
    parser.add_argument("--vllm-root", type=Path, default=None, help="Prepared 1221 vllm package root")
    args = parser.parse_args()
    print(
        json.dumps(
            rebind(args.source, args.checkpoint, args.profiles, vllm_root=args.vllm_root),
            indent=2,
        )
    )
