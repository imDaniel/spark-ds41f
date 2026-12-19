# TP4 Attention on DeepSeek V4.1 Flash 1214

This experiment ports the [15 downstream changes from 1126 RC3](patch-map.json) to
[upstream main at 759419e9](https://github.com/christopherowen/spark-ds41f/commit/759419e964f76b9df154a9828ebe1dd3760687a4).
The [1214 release](../../releases/spark-ds41f-1214/) supplies the default fork recipe.
Use the [fixed TP4 profile](../../config/attention-1214.json) to enable Attention.
The [current image](../2026-12-19-1214-image/README.md) adds two service
fixes to the prefill build documented here.
The reference and tuned build recipes disable launch. Five loopback profiles
support isolated tests on three packages. The reference package also serves
the parameter-only test. The prefill package uses the original WO-A and
communication code. The tuned package serves the two WO-A comparison tests. See the [hardware results and selection](RESULTS.md)
for the accepted image, limitations and performance.

## What changed

* [vllm/series](vllm/series) replays 24 upstream patches on `f07ca06331e1` to
  `596a7f5a16e8` and applies ten downstream patches. The result is
  `bf97644a622d0bd13bf1937f6bea4609e73ee44a` with Git tree
  `ea6fc59f0cadbf6709c91eb85a98cc72d3f542f9`.
  This keeps the upstream model hook for CUDA graph selection. The port handles
  request validation, prefix isolation, dummy rows, graph memory accounting,
  tool argument types and identities, nested controls, byte fallback and
  the programmatic MoE backend default. It restores four scheduler invariants
  and covers unmanaged allocations during CUDA graph profiling.
* The model now lives in [packages/spark_ds41](../../packages/spark_ds41).
  The build verifies the base package digest, replays a local series in a temporary
  tree and verifies the exported package. The base package stays untouched.
  The [reference](source.json), [prefill](source-prefill.json) and
  [tuned](source-tuned.json) records pin the series digests, Git trees and
  build input digests.
* All TP4 Attention profiles use 16 request slots, a 1,048,576 token limit, the V2 runner,
  and the tokenizer and greedy verification fixes from
  [#1409](https://github.com/christopherowen/spark-ds41f/pull/1409).
  [cluster.json](cluster.json) is the base for the
  [reference test](qualification/reference.json).
* [parameters.json](qualification/parameters.json) applies the same four-token
  draft budget, verification cost, L2 and coalescing settings as the tuned
  recipe to the reference image. It has a separate compilation cache and
  includes no changes from #1413 or #1418.
* [prefill.json](qualification/prefill.json) uses the same serving arguments
  as the parameter-only profile. Its [series](spark_ds41/prefill/series)
  includes the shared series, the K64 prefill GEMM from
  [#1418](https://github.com/christopherowen/spark-ds41f/pull/1418) and
  bounded interleaving. The two additional runtime files change tile
  scheduling for existing MXFP8 projections and the balance between
  long prefills and ongoing decodes. The package excludes #1413.
* [cluster-tuned.json](cluster-tuned.json) is a separate interaction test. It adds
  [#1413](https://github.com/christopherowen/spark-ds41f/pull/1413) TP4 WO overlap,
  the GEMM change from [#1418](https://github.com/christopherowen/spark-ds41f/pull/1418),
  bounded prefill interleaving and four speculative tokens. Its L2 prefetch values
  of 18/20/20 MiB trigger three expected doctor warnings against 15/12/12 MiB.
  The tuned package defaults to MXFP8 for WO-A. This can change ordinary
  outputs even with steering disabled. The [BF16 overlay](qualification/bf16.json) sets
  `SPARK_DS41F_WOA_MXFP8=0` on the same image.

The upstream package already uses MXFP8 in its [output projection](../../packages/spark_ds41/spark_ds41/tilelang/wo.py)
and MoE kernels. WO-A normally expands the FP8 weights to BF16 and accumulates
in FP32. WO-B consumes block-scaled MXFP8 activations. The optional tuned
series adds a different WO-A implementation. It feeds the packed values and
scales from sparse MLA directly to an MXFP8 GEMM. It keeps the same checkpoint
files. This can change the output even when a request omits steering.

The reference and prefill packages have no dependency on the fused WO-A kernel.
The tuned image controls it with `SPARK_DS41F_WOA_MXFP8`. A separate
`SPARK_DS41F_WO_SP_OVERLAP` switch allows eligible prefill slices to overlap
projection with communication when WO-A uses BF16. The same experimental patch
also adds conditional WQ-B overlap, grouping of four-rank relay operations and
a transposed sparse MLA route for eight local heads. These changes are outside
the common Attention series.

## Request contract

Add these fields to a chat or completion request to select the startup profile.

```json
{"steering_profile": "ressl-1214-attn-v1", "steering_scale": 1.0}
```

Clients may also send these fields inside `vllm_xargs`. Conflicting values fail
validation. Omit both fields for ordinary inference. A named profile defaults
to scale 1. The scale must be finite in [0, 4]. Zero uses the ordinary path
and cache identity. Positive scales require the loaded profile. Active cache
keys include the profile, operator and effective scale in addition to the caller's
salt. Attention and GLP remain separate startup modes.

The runtime uses the **unaltered official 1214 checkpoint**. It projects the
rank-ordered BF16 attention output before mHC at layers 2 through 39, using one
direction per layer and a base coefficient of 2.5 multiplied by the request scale.
Applying a projection at runtime can round differently from editing and repacking
FP8 weights. Equivalence to a separately modified checkpoint has not been established.

## Updating the fork

1. Record the new stable tag, its commit and the upstream main commit. Inspect
   the changes between them before choosing the release inputs. Merge upstream
   in an integration branch of the fork. Keep the upstream package, release
   directory and default lock intact. Diff the resolved commands for every
   shape against a separate checkout of the same upstream commit.
   Update the release and model identities in the
   [deployment guard](../../spark_ds41f/release_guard.py) after review.
   Keep the retired image identities in that file.
2. Start a new experiment from that release. Keep the direction file bound to
   its checkpoint and check the model layout, layer range, dtype and hashes.
   Reuse the upstream request, graph and cache interfaces where they exist.
   Track each downstream change in a [patch map](patch-map.json).
3. Replay the common series first. Run the regression cases against the new
   upstream implementation before carrying any bug fix forward. Drop the
   downstream fix from the new series when upstream covers the same case.
   Keep published experiments and their historical test inputs intact.
4. Compare the unmodified image and the Attention image with the same
   settings. Check ordinary and zero-scale requests first. Repeat active
   and mixed-scale cases, tool calls, cache reuse, cancellation and capacity.
   Measure parameter changes on the same image before adding kernel changes.
5. Re-evaluate optional kernel work on its own branch of the experiment.
   Replay the [prefill series](spark_ds41/prefill/series) directly on the
   common series. The [tuned series](spark_ds41/tuned-series) includes
   other changes to the same GEMM file and has its own tree. Check the upstream WO-A implementation and the status
   of [#1413](https://github.com/christopherowen/spark-ds41f/pull/1413)
   before carrying that patch forward. Compare the generated tokens and
   first-step probabilities even when steering is off.
6. Pin the new source trees, build digests, operator and recipe. Collect fresh
   native and two-start hardware evidence before updating the fixed profile.
   Preserve the last accepted checkout and recovery plan throughout testing.

## Reproduce the offline checks

Use a clean checkout. Initialize example maps only on a checkout without site
configuration. Supply the pinned build dependencies and run from the repository root.

```sh
arm=experiments/2026-12-18-1214-attention
scripts/example_site.py
for config in "$arm/cluster.json" "$arm/qualification/prefill.json" "$arm/cluster-tuned.json"; do
    bin/spark --cluster-config "$config" doctor
    bin/spark --cluster-config "$config" build prepare
    bin/spark --cluster-config "$config" build check
done
python3 "$arm/tools/check_release.py"
python3 "$arm/tools/check_release.py" --prefill
python3 "$arm/tools/check_release.py" --tuned
```

Use a materialized [official snapshot](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/tree/1589ebaad349c28fa53ee02584ff0b48c1728522)
and the two files `ablation_directions.pt` and `manifest.json` from
[ressl's pinned 1214 abliteration directory](https://huggingface.co/ressl/DeepSeek-V4.1-Flash-1214-uncensored/tree/a16ae994d7c0c91e74287361023fb3868d365734/abliteration).
Keep these inputs, the inventory and the generated profile outside Git.
The inventory checks all 48 shard hashes and five metadata files against the
pinned checkpoint identity. Use an empty profile directory for a new conversion.

```sh
data="$HOME/.local/share/spark-ds41f/1214"
snapshot="$data/models/1589ebaad349c28fa53ee02584ff0b48c1728522"
python3 "$arm/tools/inventory.py" --checkpoint "$snapshot" --profiles "$data/profiles" --direct
```

Omit `--direct` on filesystems without Linux direct I/O. In a 1214 environment
with the prepared vLLM and package sources on the Python path, mount the checkout
at `/review`, the snapshot at `/models`, the directory containing both ressl files
at `/ressl` and the profile directory at `/profiles`. The profile directory needs
write access only for conversion. Keep the model and the source files read-only.

```sh
arm=/review/experiments/2026-12-18-1214-attention
python3 "$arm/tools/convert_profile.py" --checkpoint /models --inputs /ressl --profiles /profiles
python3 "$arm/tools/check_profile.py" --checkpoint /models --inputs /ressl \
    --profiles /profiles --receipt "$arm/profile.json"
python3 "$arm/tools/check_encoder.py" --encoder /models/encoding/encoding.py \
    --tokenizer /models/tokenizer.json
python3 "$arm/tools/check_cpu.py" --repo /review
python3 "$arm/tools/check_sm121.py"
```

Use the [pinned encoder](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/blob/1589ebaad349c28fa53ee02584ff0b48c1728522/encoding/encoding.py)
as a separate read-only input if it is absent from the checkpoint directory.
The CPU runner defaults to the source roots under `/opt/spark-ds41f/candidate`.
Use `--vllm` and `--package` for alternate prepared test roots. Add `--prefill`
or `--tuned` to match the selected package. Ensure imports resolve to the matching prepared sources.
The compiler check needs the pinned TileLang package and nvcc.

The converter verifies both input digests and reads a pinned storage member
without unpickling. Its own file hash is part of the profile identity.
[profile.json](profile.json) records the deterministic 780,264-byte output.
Changing the converter requires a new receipt and recipe binding.

## Offline evidence and limits

The initial reference and tuned checks used an isolated arm64 1214 runtime with native dependencies and the
prepared Python sources mounted read-only. No GPU was exposed. Both clean source
replays, build input checks and wheel builds passed. All 147 Python files in each
wheel matched the prepared sources. The exported wheels imported independently.

| Check | Primary | Tuned |
| --- | ---: | ---: |
| Release files classified with zero problems | 302 | 303 |
| Files selected for the full release gate | 220 | 221 |
| CPU tests passed | 1,356 | 1,374 |
| Skipped cases | 101 | 101 |
| Deselected cases | 136 | 136 |
| SM121 binaries compiled offline | 10 | 10 |

Classification only enumerates the full gate. CPU counts include 283 engine,
37 cache and 20 scheduler tests plus 1,016 or 1,034 package tests. Skips cover
GPU execution and one optional GLP input. Selection preserves 28 upstream
tokenizer exclusions and scopes the cache run to 37 relevant tests.
[release-tests.json](release-tests.json) records two removed loop tests and
rejects their silent return. No new tokenizer deselections were added.

* The independent tensor comparison matched `projected[2:40]` byte for byte.
  Profile checks covered deterministic conversion, tamper rejection, 38 layers,
  15 cache identities and CPU row controls at 1, 2, 4 and 16 slots.
* Initial replay exposed three structural-closer failures on both upstream and the
  port. The text fallback could silently discard a truncated DSML parameter.
  It now rejects incomplete arguments and keeps complete ones. All 89 structural
  and 20 native-argument cases passed after the fix.
* Against the official 1214 encoder, 64 of 96 histories matched exactly.
  In 32 completed tool turns with empty reasoning, the runtime omits the
  opening token 128821 and retains the closing token. The check permits only
  those exact differences and validates the grounding token in tool arguments.
* Ten TileLang kernels compiled for SM121 per variant. The row mapping and
  compensated reductions use the upstream preparation registry. Both writers
  use the same BF16 rounding and correction code as the fused mHC path.
* With the 1214 integration sources restored, the real offline configurations
  exposed six scheduler failures. The fix restores completed-prefix publication,
  empty-draft statistics, encoder eviction ownership and lookahead progress.
  The first fix released encoder data too early for Spark's lookahead test.
  The final policy keeps the margin unless an input is blocked by cache
  pressure. Only the finalized prefix is eligible for early release.
  The 17 Spark scheduler tests and 18 targeted cases passed. The canonical
  scheduler selection passed 348 cases with 14 skips and five existing
  deselections before adding the two new pending-output tests.
* The isolated worker heap-freeze test loads the pinned OPT-125M checkpoint.
  The Spark warmup registration now uses the same backend decision as worker
  construction. All 58 GPU worker cases passed in the focused run.
* In a follow-up device run, 227 cases in seven files passed with the corrected
  sources mounted on the candidate image. This includes two real CUDA graph
  pools, a controlled 0 or 256 MiB native allocation, changing request layouts
  at 1, 2, 4 and 16 slots and the package-wide TileLang requirement.
  These results are separate from full image qualification.

[Hardware qualification](RESULTS.md) covers cold and repeat starts, traffic,
mixed-scale isolation, response tails, long contexts and recovery. Repeat the
checks when changing the engine, kernel, profile or measured recipe.
