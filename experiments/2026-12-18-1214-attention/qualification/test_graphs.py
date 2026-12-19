"""Capture the two 1214 Attention cases on an SM121 device.

Port of the PR 60 real-device replay and active-warmup failure checks. Only the
KV allocation hooks are substituted. The manager, graph pools, streams, capture,
dispatch, replay, cleanup and injected error paths all run in the candidate.
"""

from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("stage", ["runtime", "profiling", "warmup_failure"])
@pytest.mark.parametrize("sizes", [[1, 2, 4, 8], [1, 4, 16], [1, 5, 20, 80]])
def test_attention_graph_families(stage, sizes, tmp_path, monkeypatch):
    import torch
    from vllm.config import VllmConfig, set_current_vllm_config
    from vllm.config.compilation import CUDAGraphMode
    from vllm.distributed.parallel_state import (
        cleanup_dist_env_and_memory,
        init_distributed_environment,
        initialize_model_parallel,
    )
    from vllm.v1.worker.gpu import cudagraph_utils as graphs

    assert torch.cuda.get_device_capability() == (12, 1)
    monkeypatch.setenv("GLOO_SOCKET_IFNAME", "lo")
    monkeypatch.setenv("NCCL_SOCKET_IFNAME", "lo")
    monkeypatch.setenv("VLLM_HOST_IP", "127.0.0.1")
    device = torch.device("cuda", 0)
    torch.cuda.set_device(device)
    config = VllmConfig()
    comp = config.compilation_config
    comp.cudagraph_capture_sizes = sizes
    comp.max_cudagraph_capture_size = max(sizes)
    config.scheduler_config.max_num_seqs = max(sizes)
    with set_current_vllm_config(config):
        try:
            init_distributed_environment(
                world_size=1, rank=0, local_rank=0, backend="nccl",
                distributed_init_method=(tmp_path / "rendezvous").as_uri(),
            )
            initialize_model_parallel(1, 1)
            manager = graphs.CudaGraphManager(
                config, device, CUDAGraphMode.FULL, decode_query_len=1, lora_capture_cases=[0, 1]
            )
            descs = manager._capture_descs[CUDAGraphMode.FULL]
            assert len(descs) == 2 * len(sizes)
            inputs = {d: torch.zeros(d.num_tokens, device=device) for d in descs}
            outputs = {d: torch.empty_like(x) for d, x in inputs.items()}
            calls = {0: [], 1: []}
            pool = graphs.current_platform.get_global_graph_pool()

            def make_forward(desc, warmup):
                variant = desc.num_active_loras

                def forward(_mode):
                    capturing = torch.cuda.is_current_stream_capturing()
                    assert capturing != warmup
                    calls[variant].append(("capture" if capturing else "warmup", desc.num_tokens))
                    if stage == "warmup_failure" and variant and warmup:
                        raise RuntimeError("injected active warmup failure")
                    torch.add(inputs[desc], variant + 1, out=outputs[desc])

                return forward

            def capture(*, profile_only):
                if profile_only:
                    assert manager.pool != pool
                    assert manager._max_full_descs_to_capture is None
                    assert manager._capture_mem_samples is None
                before = torch.cuda.memory_reserved()
                manager.capture(make_forward)
                expected = [("warmup", max(sizes))] + [("capture", n) for n in reversed(sizes)]
                assert calls == {0: expected, 1: expected}
                assert set(manager.graphs) == set(descs)
                for generation in (11, 29):
                    for size in sizes:
                        for variant in (1, 0):
                            desc = manager.dispatch(size, size, 1, variant)
                            assert desc.cg_mode == CUDAGraphMode.FULL
                            assert desc.num_tokens == size and desc.num_active_loras == variant
                            inputs[desc].fill_(generation)
                            outputs[desc].fill_(-1)
                            manager.run_fullgraph(desc)
                            assert outputs[desc].cpu().tolist() == [generation + variant + 1] * size
                return max(0, torch.cuda.memory_reserved() - before)

            if stage == "runtime":
                try:
                    capture(profile_only=False)
                finally:
                    torch.cuda.synchronize()
                    manager.reset_graphs()
                    manager.release_graphs()
                assert not manager.graphs and not manager._graphs_captured
            else:
                lifecycle = []
                runner = SimpleNamespace(
                    compilation_config=comp, vllm_config=config, cudagraph_manager=manager,
                    model_state=SimpleNamespace(attention_steering=object()),
                    needs_cudagraph_capture=lambda: True, capture_model=capture,
                )
                monkeypatch.setattr(graphs, "_init_minimal_kv_cache_for_profiling",
                                    lambda _runner: lifecycle.append("init"))
                monkeypatch.setattr(graphs, "_teardown_profiling_state",
                                    lambda _runner: lifecycle.append("teardown"))
                count = graphs.compilation_counter.num_cudagraph_captured
                if stage == "warmup_failure":
                    with pytest.raises(RuntimeError, match="injected active warmup failure"):
                        graphs.profile_cudagraph_memory(runner)
                    assert calls[1] == [("warmup", max(sizes))]
                    assert any(mode == "capture" for mode, _ in calls[0])
                else:
                    assert graphs.profile_cudagraph_memory(runner) >= 0
                assert lifecycle == ["init", "teardown"]
                assert not manager.graphs and not manager.graph_capture_resources
                assert not manager._graphs_captured
                assert graphs.current_platform.get_global_graph_pool() == pool
                assert graphs.compilation_counter.num_cudagraph_captured == count
        finally:
            cleanup_dist_env_and_memory()
