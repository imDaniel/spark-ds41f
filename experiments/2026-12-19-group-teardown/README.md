# Singleton process group teardown on 1214

The [candidate-83 SparkNet patch](../2026-10-26-spark-ds41f-candidate/candidate-83/vllm/0002-Add-sparknet-one-shot-RoCE-collectives-ring-relay-an.patch)
reuses the Gloo process group for a one-member NCCL subgroup. During shutdown,
the worker can then pass the same object to PyTorch twice. The second call
raises `ValueError: Invalid process group specified` in `_DCP.destroy()`.

[This patch](vllm/0500-release-shared-process-group-once.patch) releases the
shared object on the CPU path and clears both references. Distinct groups
retain device-first teardown. It preserves the singleton memory saving,
leaves inference untouched and propagates real cleanup errors.

The [current Attention image](../2026-12-19-1214-image/README.md) includes
this fix. The single-file override below is only for the earlier frozen image.

## Verification and deployment

Use the prepared 1214 Attention vLLM source and the CPU test environment.

```bash
python3 -B experiments/2026-12-19-group-teardown/vllm/verify.py \
  "$source_dir" --output "$out/parallel_state.py"
```

The verifier checks both file digests and runs the patched method with real
one-rank Gloo process groups. CI extracts just this method to avoid loading
CUDA extensions. On the 1214 Prefill image with PyTorch 2.16, the imported
coordinator reproduced the failure before the patch. Shared, distinct,
device-only, CPU-only and repeated cleanup passed after it.

For the frozen Attention image, mount the output read-only at
`/opt/spark-ds41f/candidate/vllm/vllm/distributed/parallel_state.py` on every
rank. Leave the separate stock wheel alone. The patch does not modify the
published series or image. Retire it if the SparkNet alias disappears or
upstream teardown handles it. Recheck the import path on image changes.
