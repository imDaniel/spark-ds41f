# 2026-12-22: 1221 Attention Port

Downstream port of request-scoped TileLang Attention dynamic ablation onto
`spark-ds41f-1221` (`tp4-ring`, DirectMesh 544 MiB, TileLang prefill, 8-segment
layer-interleaved prefill, `drafts=5`, `max_num_seqs=32`, 16.5 GiB GPU KV).

## Scope

- Rebase downstream `packages/spark_ds41` (6 patches, `0500..0505`) and `vllm`
  (10 patches, `0500..0509`, composed after upstream 44-patch `1221` series)
  without modifying any upstream patch files.
- Backport upstream `candidate-90` `vllm-r10/0059` (`0509-preserve-reasoning-content-and-length-trunc.patch`)
  so `ChatMessage` and `DeltaMessage` emit `reasoning_content` alongside `reasoning`
  for multi-turn clients and `finish_reason="length"` cleanly drops trailing unclosed
  DSML invokes without raising `GenerationError` (HTTP 500).
- Backport the exact-cycle `RunawayGuard` (`0505-exact-cycle-runaway-guard.patch`,
  upstream PR #1530 + `9dda1261c7` scheduler hooks with `in_tool` / `cycle_period`
  warning diagnostics) so structured multi-row tool arguments and long file edits
  are not cut off mid-DSML.
- Keep all unsteered `1221` fast paths untouched (`DirectRocePending`, fused
  mHC norm/RoCE, chunked projection); bypass them only on steered steps.
- Preserve steering state across `PausedPrefillCarry` so layer-segmented
  prefill interleaving works safely with active steered requests.
- Fail closed at startup when Attention steering is configured alongside
  incompatible selectors (`glp`, `lite`, `ultra`/TileLang LoRA, `kv_offload`).
- Rebind `ressl-1214-attn-v1.safetensors` to `1221`'s updated tokenizer/renderer
  template identity (`478de34746f24c550789f37886ed403047387d4dd63b4dd87153693a120468e8`)
  into `/home/admin/.local/share/spark-ds41f/1221/profiles/` while preserving
  the `1214` profile untouched.
