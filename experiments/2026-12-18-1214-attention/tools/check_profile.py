"""CPU validation using the private ressl profile and an actual 1214 checkpoint."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace as NS
import tempfile

import numpy as np
import torch

from convert_profile import PROFILE_ID, convert
from spark_ds41.steering.config import load_configured_profile
from spark_ds41.steering.reference import project_reference
from spark_ds41.steering.runtime import SteeringRuntime
from vllm.entrypoints.openai.chat_completion.protocol import ChatCompletionRequest
from vllm.entrypoints.openai.completion.protocol import CompletionRequest
from vllm.exceptions import VLLMValidationError
from vllm.transformers_utils.configs.deepseek_v41 import DeepseekV41Config
from vllm.utils.hashing import sha256
from vllm.v1.core.kv_cache_utils import get_request_block_hasher, init_none_hash
from vllm.v1.core.sched.output import NewRequestData
from vllm.v1.request import Request


def configuration(checkpoint, profiles, receipt):
    model = DeepseekV41Config.from_pretrained(str(checkpoint), local_files_only=True)
    return NS(
        additional_config={"ds41_steering": {
            "schema_version": 1, "operator_version": "attn-writer-project-bf16-rank-order-v1",
            "profile_path": str(profiles / (PROFILE_ID + ".safetensors")),
            "profile_sha256": receipt["profile_sha256"],
        }},
        lora_config=None, kv_transfer_config=None,
        parallel_config=NS(tensor_parallel_size=4, pipeline_parallel_size=1,
                           data_parallel_size=1, decode_context_parallel_size=1,
                           use_ubatching=False),
        model_config=NS(hf_config=model, tokenizer_mode="deepseek_v41", model=str(checkpoint)),
        cache_config=NS(),
        offload_config=NS(uva=NS(cpu_offload_gb=0), prefetch=NS(offload_group_size=0)),
    )


def check_requests(profile):
    from vllm import tilelang_utils
    tilelang_utils._ensure_tilelang_imported()
    from spark_ds41.model.model_state import DeepseekV41ModelState

    init_none_hash(sha256)
    hasher = get_request_block_hasher(32, sha256, 1)
    state = DeepseekV41ModelState.__new__(DeepseekV41ModelState)
    state.attention_steering = runtime = SteeringRuntime(profile, 16, 64, "cpu")
    state.rope_state = state.prompt_embeds_state = state.steered_requests = None
    state.mm_prefix_ranges = state.steering = None
    state.disk_engram_models = ()
    state._ced_prompt_logprobs = set()
    state._ced_prefix_start, state._ced_recovery_prompt_end, state._prefill_tokens = {}, {}, {}

    def request(idx, extra, salted=None, selected=profile):
        if idx % 2:
            wire = CompletionRequest(model="1214", prompt="a", vllm_xargs=extra)
        else:
            wire = ChatCompletionRequest(
                model="1214", messages=[{"role": "user", "content": "a"}], **extra
            )
        return Request(
            request_id=str(idx), prompt_token_ids=list(range(130)),
            sampling_params=wire.to_sampling_params(8, {}), pooling_params=None,
            cache_salt=salted, block_hasher=hasher, steering_profile=selected,
        )

    def fields(scale):
        return {} if scale is None else {"steering_profile": PROFILE_ID, "steering_scale": scale}

    zero = request(0, {})
    assert len(zero.block_hashes) == 4
    assert zero.block_hashes == request(1, fields(0)).block_hashes
    assert zero.block_hashes == request(0, {}, selected=None).block_hashes
    assert request(0, {"steering_profile": PROFILE_ID}).block_hashes == request(1, fields(1)).block_hashes
    chains = {
        tuple(request(i, fields(scale), salt).block_hashes)
        for i, scale in enumerate([0, 0.5, 1, 1.5, 4]) for salt in (None, "A", "B")
    }
    assert len(chains) == 15
    other = replace(profile, manifest_sha256="f" * 64)
    assert tuple(request(1, fields(1), selected=other).block_hashes) not in chains
    for body in ({"steering_profile": "heretic-1017-attn-v1"}, {"steering_scale": 1},
                 fields(-1), fields(4.01)):
        try:
            request(1, body)
        except (VLLMValidationError, ValueError):
            continue
        raise AssertionError("Invalid request accepted")

    for width in (1, 2, 4, 16):
        for mode in ("stock", "active", "mixed"):
            doses = [None if mode == "stock" else 1 if mode == "active"
                     else (None, 0.5, 1.5, 4)[i % 4] for i in range(width)]
            for slot, scale in enumerate(doses):
                req = request(slot, fields(scale))
                state.add_request(slot, NewRequestData.from_request(req, ([],)))
            order = list(reversed(range(width)))
            lengths = [1 + slot % 3 for slot in order]
            rows = sum(lengths)
            batch = NS(
                num_reqs=width, req_ids=list(map(str, order)), idx_mapping_np=np.array(order),
                num_tokens_after_padding=64,
                query_start_loc=torch.tensor([0, *np.cumsum(lengths)]),
                is_padding=torch.tensor([False] * rows + [True] * (64 - rows)),
            )
            controls = runtime.model_inputs(batch)
            active = any(doses)
            assert controls["steering_active"] is active
            assert state.cudagraph_dispatch_case(batch) == int(active)
            if active:
                expected = [doses[i] or 0 for i, n in zip(order, lengths) for _ in range(n)]
                assert controls["steering_scales"].tolist() == expected + [0] * (64 - rows)
            for req_id in batch.req_ids:
                state.remove_request(req_id)
            assert not runtime.requests and not runtime.slots and not runtime.request_scales.any()


def check_projection(profile):
    strengths = torch.tensor([0, 0.5, 1, 1.5, 4], dtype=torch.float64)
    for row, alpha in enumerate(profile.alphas):
        d = torch.tensor(profile.directions[row], dtype=torch.float64)
        writer = d.repeat(len(strengths), 1)
        projected = project_reference(writer, d, strengths, alpha, fp64=True)
        expected = (1 - alpha * strengths * d.dot(d))[:, None] * d
        torch.testing.assert_close(projected, expected, rtol=1e-12, atol=1e-12)
        assert torch.equal(projected[0], writer[0])


def main(args):
    if not __debug__:
        raise RuntimeError("This test requires Python assertions")
    receipt = json.loads(args.receipt.read_bytes())
    config = configuration(args.checkpoint, args.profiles, receipt)
    profile = load_configured_profile(config)
    assert profile.identity == receipt["profile_identity"]
    assert profile.directions.shape == (38, 5120)
    assert not profile.directions.flags.writeable
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        inv = "model-file-hashes.json"
        (root / inv).write_bytes((args.profiles / inv).read_bytes())
        assert convert(args.checkpoint, args.inputs, root) == receipt
        target = root / (PROFILE_ID + ".safetensors")
        assert target.read_bytes() == (args.profiles / target.name).read_bytes()
        config.additional_config["ds41_steering"]["profile_path"] = str(target)
        for variant in ("profile", "inventory"):
            path = target if variant == "profile" else root / inv
            data = path.read_bytes()
            if variant == "profile":
                path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            else:
                inventory = json.loads(data)
                next(iter(inventory["files"].values()))["sha256"] = "e" * 64
                path.write_text(json.dumps(inventory))
            try:
                load_configured_profile(config)
            except ValueError:
                path.write_bytes(data)
            else:
                raise AssertionError(f"Accepted changed {variant}")
    check_projection(profile)
    check_requests(profile)
    print("Verified ressl profile round-trip, tamper rejection, 38 layers, 15 cache identities")
    print("Verified CPU row controls and graph selection for 1, 2, 4 and 16 request slots")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("checkpoint", "inputs", "profiles", "receipt"):
        parser.add_argument("--" + option, type=Path, required=True)
    main(parser.parse_args())
