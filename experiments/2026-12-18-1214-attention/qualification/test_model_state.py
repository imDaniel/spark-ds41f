"""Exercise the real 1214 model state before, during and after graph selection.

Only the weights and a full engine are absent. The base class, GLP discovery,
Attention runtime, slot handling, padding, dispatch and capture hooks are live.
"""
from types import SimpleNamespace as NS

import numpy as np
import pytest
import torch


def model_state(*, profiles=1, sp=False):
    from spark_ds41.model.model_state import DeepseekV41ModelState

    config = NS(
        model_config=NS(
            hf_config=NS(), uses_mrope=False, max_model_len=1024,
            get_inputs_embeds_size=lambda: 5120, dtype=torch.bfloat16,
            enable_prompt_embeds=False, supports_multimodal_inputs=False,
        ),
        scheduler_config=NS(max_num_seqs=16, max_num_batched_tokens=80),
        additional_config={},
    )
    model = torch.nn.Module()
    model.token_lookback_depth = 0
    for number in range(profiles):
        child = torch.nn.Module()
        child.steering_profile = NS(profile_id="attention", identity="e" * 64, hidden_size=5120)
        child.prefill_sp_unreduced = sp
        model.add_module(f"target_{number}", child)
    return DeepseekV41ModelState(config, model, None, torch.device("cpu"))


def request(name, scale, prefix=0):
    args = None if scale is None else {"steering_profile": "attention", "steering_scale": scale}
    return NS(req_id=name, sampling_params=NS(extra_args=args, prompt_logprobs=None),
              num_computed_tokens=prefix, prefill_token_ids=None, prompt_len=16)


@pytest.mark.parametrize("sp", [False, True])
@pytest.mark.parametrize("scale", [None, 0, 1, 4])
def test_1214_initial_profile_and_live_dispatch(sp, scale):
    from vllm.v1.worker.gpu.model_runner import GPUModelRunner

    state = model_state(sp=sp)
    runtime = state.attention_steering
    assert runtime is not None and state.steering is None
    assert (runtime.scratch is not None) is sp
    assert state.cudagraph_capture_cases == [0, 1]
    assert not GPUModelRunner.needs_cudagraph_capture(
        NS(model_state=state, cudagraph_manager=None)
    )
    assert state.cudagraph_dispatch_case(None) == 0
    assert not state.prepare_dummy_inputs(1, 16)["steering_active"]
    state.add_request(15, request("test", scale))
    state.add_request(0, request("stock", None))
    batch = NS(
        req_ids=["stock", "test"], num_reqs=2, num_tokens_after_padding=6,
        idx_mapping_np=np.array([0, 15]), query_start_loc=torch.tensor([0, 1, 4]),
        is_padding=torch.tensor([False, False, False, False, True, True]),
    )
    active = bool(scale)
    assert state.cudagraph_dispatch_case(batch) == int(active)
    actual = state.prepare_inputs(batch, None)
    assert actual["steering_active"] is active
    if active:
        assert actual["steering_scales"].tolist() == [0, scale, scale, scale, 0, 0]
        assert actual["steering_scratch"] is runtime.scratch
    else:
        assert "steering_scales" not in actual
    state.cudagraph_capture_hook(1, 2, 6)
    dummy = state.prepare_dummy_inputs(2, 6)
    assert dummy["steering_active"] and not dummy["steering_scales"].any()
    state.reset_cudagraph_capture_hook()
    assert not state.prepare_dummy_inputs(2, 6)["steering_active"]
    again = state.prepare_inputs(batch, None)
    if active:
        assert again["steering_scales"].tolist() == [0, scale, scale, scale, 0, 0]
    state.remove_request("test")
    assert not runtime.request_scales[15]
    state.add_request(15, request("new", None))
    assert state.cudagraph_dispatch_case(NS(req_ids=["new", "stock"])) == 0


@pytest.mark.parametrize("scale", [0, 1, 4])
def test_streaming_preserves_prefix_and_requires_identical_selection(scale):
    state = model_state()
    state.add_request(0, request("live", 1, 5))
    state.prepare_streaming_update("live")
    state.remove_request("live")
    if scale != 1:
        with pytest.raises(ValueError, match="cannot change"):
            state.add_request(3, request("live", scale, 12))
        assert not state.attention_steering.slots
    else:
        state.add_request(3, request("live", scale, 12))
        assert state._ced_prefix_start["live"] == 5
        assert state.attention_steering.slots == {3: "live"}


def test_single_target_ownership():
    state = model_state(profiles=0)
    assert state.attention_steering is None
    assert state.cudagraph_capture_cases == [0]
    with pytest.raises(ValueError, match="Multiple target"):
        model_state(profiles=2)
