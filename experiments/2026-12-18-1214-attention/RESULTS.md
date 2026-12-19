# TP4 qualification of the 1214 Attention port

We selected **Prefill** for the explicit [TP4 Attention profile](../../config/attention-1214.json).
It retains upstream BF16 WO-A, uses four speculative tokens, and changes two
additional runtime files for prefill and scheduling. No request needs a modified
checkpoint. The default launch still uses the upstream 1214 release.

* Ordinary requests at concurrency 1, 2 and 4 took 3.949 seconds on average
  with the stated weights, versus 3.951 for upstream. The paired 95%
  interval for the difference was −53 to +47 ms. We could not establish
  a speedup in ordinary use.
* Four-way short requests during a 123K-token prefill finished in 7.39
  seconds on average, versus 13.03 for upstream. The long document waited
  about 4.7 seconds longer for its first token.
* The larger tuned package with BF16 WO-A was within 0.17% on every
  continuous throughput measure. It finished the 16-user capacity batch
  and four long documents about 3% sooner in a single measurement each.
  We chose the smaller change for frequent one-to-four-user workloads. Enabling MXFP8 for WO-A
  changed ordinary output. Neither addition is in the selected package.

## Scope and inputs

The study used three 1214 Attention packages, five profiles and an unmodified
upstream image for ordinary requests. All used the same 48 official weight
shards. The five Attention profiles shared the same vLLM tree and ressl
directions. We measured a parameter change on one image before evaluating
additional compute and scheduling changes. Each combined result applies to
the complete configuration.

* The upstream source is [759419e9](https://github.com/christopherowen/spark-ds41f/commit/759419e964f76b9df154a9828ebe1dd3760687a4).
  The promoted upstream release is candidate 83, `spark-ds41f-1214`. The default
  lock selects the official [8108c1f4 snapshot](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/tree/8108c1f477ea07125394e8be834696f6f9b13cfe).
  The TP4 Attention runs used the [1589ebaa snapshot](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/tree/1589ebaad349c28fa53ee02584ff0b48c1728522).
  The two inventories list 85 paths each. Only `README.md` differs. All 48
  shard sizes and SHA-256 digests match, totaling 510,296,712,944 bytes.
  The [direction file](profile.json) is specific to the 1214 checkpoint.
* [1423ef98](https://github.com/imDaniel/spark-ds41f/commit/1423ef98953826a7f3fd4437dee4058c6043a2c8)
  supplied the source code and patches used to build the three packages. The [native audit](qualification/native.json)
  binds each image ID, package digest and four native shard digests. Build once
  on the head and distribute that exact image to all workers over the fabric.
* [9620d2d6](https://github.com/imDaniel/spark-ds41f/commit/9620d2d6b058692927b6eb208a7198f4e48b314f)
  supplied the launch controller. The change between those commits covers the
  host memory guard and its tests. Changes to recovery checks and site
  controls after the run have separate host tests.
* Four GB10 nodes formed a switchless TP4 ring with a 64 KiB kernel, UVM leaf
  packing, 16 slots, a 1,048,576 token limit and a 16.5 GiB KV allocation per
  rank. All workload requests used the private loopback endpoint. The normal
  upstream configuration retains its original 16 shapes.

The staged prefill profile, lock and source manifest used private filenames
on the two published checkouts. The [series](spark_ds41/prefill/series)
contains exactly the common series followed by 0504 and 0505. We reproduced
the package directly from both sets of paths and checked the file digests.
The only differences are references to the filenames. The builder hashes
the series pathname in its build directory key. Both exports have the same
package content digest `067d8507` and Git tree `e419417a`. The fixed profile
uses the tracked files.

## What differs from upstream

The default deployment keeps candidate-83. Its source lock, release snapshot
and unpatched `packages/spark_ds41` directory match upstream. With fresh example
maps the two repositories produced identical launch commands for all 70 ranks
across 16 shapes. The fork changes the deployment remote and branch. Its
controller also checks the selected package, container, rollback targets and
startup guards. This comparison used generated commands. The hardware runs
cover only the four-node ring.

The [1214 release](https://github.com/christopherowen/spark-ds41f/releases/tag/spark-ds41f-1214)
points to `585cf27ce4`. The 16 files that differ between that commit and
`759419e964` cover documentation and two standalone experiments. The build
inputs and default inference code are identical.

The explicit test profiles select 16 slots instead of the default TP4 ring's
32, a loopback listener, a materialized 1214 snapshot, private mounts, container
limits and an isolated rendezvous port. The host policy checks build 1027
of the 64 KiB kernel and the installed UVM binary. The upstream TP4 ring
recipe specifies build 1019, also with 64 KiB pages and Memory Saver.
The unmodified upstream image used a separate local tag, the same 16-slot
limit, an explicit V2 runner, loopback binding and the same materialized
weights for ordinary inference. It had no steering profile or direction
mount. The controller reported the expected runner and serving argument
differences against the default release. All five component tree labels
matched the release lock.

The four images had the same Python version, the same version lists for
495 Debian packages and 286 Python distributions, and the same installed
NCCL library (SHA-256 `669efa21cdeffa29036083a7a5f0176bddd2fef926c20c366fbf71db4855ff87`).
We checked the library against each build's own checksum. The model package
changes are tracked by source digest because its distribution version is
the same across these builds.

The [patch map](patch-map.json) tracks the 15 previous downstream patches.
The table counts final files after applying each series, including the source
inside local patch files. Each experimental image shares the same 10 added vLLM
patches. The prefill and tuned packages each build on the eight common patches. Five of the 22
patches change only tests.

| Relative to upstream 1214 | Runtime files | Test files | Purpose |
| --- | ---: | ---: | --- |
| Shared vLLM changes | 21 | 8 | Requests, cache keys, graph capture, tool history, scheduler and MoE default |
| Shared model package changes | 17 | 12 | Attention projection, per-row scales, greedy verification and warmup compatibility |
| Prefill package over the common series | 2 | 2 | K64 prefill and bounded interleaving |
| Tuned package over the common series | 8 | 7 | WO overlap, K64 prefill and bounded interleaving |

The last two rows are alternatives. The NCCL, Sparknet, TileLang and vLLM base image entries are identical across
these locks. The [NCCL series](../2026-10-26-spark-ds41f-candidate/candidate-83/nccl/series)
already applies four patches to 2.32.3 for IB ordering, balanced ring lanes,
channel allocation and small messages. All five profiles retain the 42 NCCL
and Sparknet settings from the TP4 ring. Only the tuned package changes how
the model overlaps these collectives.

We verified the 46 affected runtime paths in the upstream, reference, prefill
and tuned images against the expected Git objects, including absence where appropriate.
A separate CPU diagnostic applied the same 117 boundary cases to each installed
implementation. It mounted the test sources read-only, used the pinned OPT
configuration and excluded the GPU. The upstream image passed 94. All three candidate
images passed 117. The 23 differences covered 16 tool encoding and history cases,
two byte-fallback cases, two truncated tool arguments, two programmatic MoE
defaults and a greedy verification guard. These are downstream regression
examples. They cannot estimate a failure rate for ordinary user traffic.

A separate scheduler comparison reproduced six failures in 22 selected cases
with the upstream scheduler. These concerned final prefix publication, empty
draft accounting and encoder ownership or progress. The first repair passed
all 22. A later package test caught an overcorrection to EAGLE lookahead.
The final code retains the margin until encoder pressure requires freeing an
already consumed input.

The host topology loader serializes first use and removes partially imported
modules on failure. The two offline tests for concurrent access and retry
failed against the upstream loader and passed with the fork loader. This
change leaves the Sparknet runtime unchanged.

The fork checks the deployment target and rollback revisions before moving a
node. The current checkout resolves inherited profiles from the target JSON.
Regression cases cover a selected parent model, a shape environment, an
added tokenizer argument and a hub mount referencing retired inputs.
Keeping an unselected historical model in the catalog remains valid.

## Runtime choices

| Setting | Reference | Parameters | Prefill | Tuned with BF16 WO-A | Tuned |
| --- | --- | --- | --- | --- | --- |
| WO-A | BF16 | BF16 | BF16 | BF16 | MXFP8 |
| Additional WO overlap code | No | No | No | Yes | Yes |
| K64 prefill and bounded interleaving | No | No | Yes | Yes | Yes |
| MoE slice tokens | 4,096 | 4,096 | 4,096 | 32,768 | 32,768 |
| Drafts and adaptive row cost | 5, 0.035 | 4, 0.045 | 4, 0.045 | 4, 0.045 | 4, 0.045 |
| L2 prefetch WO / FFN / next, MiB | 15 / 12 / 12 | 18 / 20 / 20 | 18 / 20 / 20 | 18 / 20 / 20 | 18 / 20 / 20 |
| Idle burst coalescing, ms | 20 | 40 | 40 | 40 | 40 |

The WO band for 17–32 rows stays at 10 MiB. Grid size 2 and late admission
at layer 30 stay unchanged. The BF16 variant selects
`SPARK_DS41F_WOA_MXFP8=0` in the tuned image with a separate compilation
cache. All five use the same BF16 Attention steering operator. The
[implementation notes](README.md) explain which upstream operations already
use MXFP8 and where the optional tuned series changes numerical behavior.

### Isolated prefill kernel comparison

On two SM121 devices we toggled `SPARK_DS41F_PREFILL_FP8_K64` on the
prefill image and used the existing MXFP8 input and weight formats.
We exercised all nine projection shapes in `PREFILL_FP8_CONFIGS` at 256,
1,024, 4,096, 6,144, 8,192 and 16,384 rows. Each device used different
seeded inputs and opposite starting orders. We compared BF16 output bits
before and after timing eight CUDA event samples per configuration.

All 108 pairs matched bit for bit. K64 was faster in 83 pairs. Both devices
improved on 36 of the 54 shape and length combinations and slowed down on
seven. The median baseline-to-K64 duration ratio was 1.029. The ratio
of the sums of the individual median times was 1.004, ranging from 1.063
at 256 rows to 0.990 at 16,384. Actual requests exercise a different mix
of shapes. The full engine comparison also changes scheduling.

## Native and protocol checks

| Candidate image | Release files | Passed | Skipped | Deselected | Failed or errored |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference | 220 | 14,194 | 231 | 51 | 0 |
| Prefill | 221 | 14,217 | 231 | 51 | 0 |
| Tuned | 221 | 14,231 | 231 | 51 | 0 |

Every selected release file completed. Matching previously passing PR #60
identities against the new ledgers found zero transitions to a skip. Earlier
experiments helped identify a missing high-offset GPU test and a scheduler
lookahead error. The final runs exercised that GPU test and passed the corrected
scheduler tests. The release classifications and deselections are recorded
separately from additional checks.

A discarded prefill run omitted the real fixture plugin. A stand-in
resolved the OPT repository to DeepSeek metadata, two embedding tests failed
and the worker process exhausted unified memory. The offline plugin now
excludes OPT from its stand-ins. With the right fixture and the original
automatic cache size, the physical memory guard stopped an isolated repeat.
The accepted prefill run uses a pinned copy of that one worker test with
`gpu_memory_utilization=0.20` on its OPT constructor. The weights, profiling,
freeze check and all assertions are unchanged. The reference and tuned runs
used the real fixture and the original worker memory setting. The overlay
applies only to the native tests. See [reproduction](#reproduction).

Each image also passed 87 encoder, 322 parser, 12 model-state and nine real
CUDA graph checks. These groups overlap the native collection. The additional
parser probe used the original PR #60 identities for 290 replay and 92
delegating replay cases involving DeepSeek V4.1. All 382 passed. The optional
[trace input plugin](qualification/replay_inputs.py) supplies missing Ergo and
Qwen4 trace builders for collection, checks their inputs with the real parsers
and leaves the DeepSeek parser and expectations intact.

The wider multi-model probe outside the release list ran on the reference
and tuned images. Each passed 7,278 cases and failed 89 Muse cases. The upstream Muse callbacks lack the new
`token_id_spans` parameter. Repeating with the upstream DeepSeek and scanner
files restored, and adding the Muse unit file, reproduced 120 failures. An
isolated diagnostic change to the Muse signatures passed all 7,407 expanded
cases. The candidate images do not include this unrelated change.

The 1214 gate reorganized files after the package split. Of the 195 former
test paths, 35 no longer appear under the same name in the main gate.
Eight are explicitly excluded, twelve are absent at the old path, thirteen
are outside the 1214 selection, and the two general replay files have the
DeepSeek-specific checks above. We checked critical behavior in its current
location. This does not imply identical test collections across releases.

| PR #60 requirement | Previous minimum | Same file in 1214 | Additional coverage in 1214 |
| --- | ---: | ---: | --- |
| Steering on device | 29 | 33 | Wire boolean rejection now lives in the request suite |
| Input consumption | 32 | 27 | 12 live model-state checks |
| Profile identity | 1 | 1 | Fixed profile and checkpoint digests |
| CUDA graph profiling | 37 | 20 | 9 worker checks and 9 real-device graph checks |

The audit checks the exact case names for both graph families, cleanup after
warmup failure, native allocations of zero and 256 MiB, row replay and the
22 Attention cache namespace checks. Thirty-seven encoder cases use the
checkpoint tokenizer. The [native ledger](qualification/native.json) records
these groups separately. The native Engram fault-injection checks exercise
CUDA failures. Device events in the later serving windows are tracked
independently.

## HTTP and generation

Every Attention profile completed 24 paired token sequences, 34 targeted cases,
the functional suite, 13 cache and cancellation checks, 14 wire comparisons
and the mixed-scale test. Repeating a cold 32,768-token prefix reused 32,512
tokens for each of nine scale and salt identities. Canceled work drained before
the next requests. Two reordered 16-request batches reached 16 active slots.
Each row matched its single-request token IDs and first-step top five values
for scales 0, 0.375, 1 and 4. The tests exercise row isolation for 96 generated
tokens per request. These samples do not measure general model quality.

For Reference, Parameters, Prefill and tuned BF16 WO-A, the 24 sequences,
20 functional texts and 14 wire checks agreed under the same settings.
The tuned MXFP8 WO-A path reproduced only 11 of the 24 sequences and 16
of the 20 texts. Ordinary inference was affected. We excluded that path.

Prefill matched all 23 ordinary checks on the upstream image and all 27
short greedy completions. For a separate control we replayed the 204
ordinary inputs one at a time, without steering or prefix hits, using
temperature 0, top-p 1 and 64 generated tokens. The input token IDs,
generated IDs and all returned log probability records with the top five
values matched for **204 of 204** inputs. The timed 256-token workload
below used nonzero temperature.

A fixed seed does not guarantee identical sampled completions. Only 2
of the 204 timed text hashes for Prefill matched upstream at temperature
0.6 and top-p 0.95, including reasoning. A separate diagnostic repeated
12 seeded inputs six times each on one uninterrupted engine per image
and configuration. We used fresh salts, zero prefix hits and 64 output
tokens. The numbers of prompts with at least one different
completion were 5 on upstream, 5 on Reference, 5 on Parameters and 1 on Prefill.
For each configuration, all 72 first-step top-five records and 12 separate
greedy runs matched the controls. Upstream and Reference used the same five
drafts. Across 120 requests issued in the same order after a fresh start,
both returned identical token IDs and probability records, including 12
explicit scale-zero cases on Reference. The 120 include the 72 repeats,
those 12 cases, 12 greedy controls and two sets of 12 sampled requests
at 96 tokens. The Prefill diagnostic followed the capacity run. The other three started
on fresh processes. Different prior workloads limit comparisons between
these counts.
This check does not establish equivalent response distributions or
identify the cause of individual sampling differences.

## Matched continuous load

Each profile ran twice on fresh engine processes. The second start retained
its compilation cache. Each start used six stages of the PR #60 client,
including three repetitions at scale 1 and concurrency 4. Each stage had
15 seconds of warmup and 90 seconds of measurement with 256 output tokens
and about 4K input tokens per request. All stages met the 90% cache-hit
minimum. Throughput is aggregate output tokens per second.

| Profile | Scale 1, C1 | Scale 1, C4 | Scale 4, C1 | Scale 4, C4 | Scale 1, C4 first token P99 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference | 84.01 | 157.17 | 83.59 | 156.12 | 518.7 |
| Parameters | 83.94 | 160.19 | 83.58 | 158.74 | 974.9 |
| Prefill | 84.13 | 159.80 | 83.88 | 158.50 | 511.8 |
| Tuned, BF16 WO-A | 84.12 | 160.06 | 83.93 | 158.51 | 520.0 |
| Tuned, MXFP8 WO-A | 84.97 | 159.40 | 83.56 | 158.32 | 509.6 |

The [paired comparison](qualification/comparison.json) uses Parameters and Prefill.
It retains the four start identities, 24 source hashes, pooled values and
per-start uncertainty estimates. Two starts give limited power to resolve small changes.

We also inspected every completed request including warmup and drain. The
maximum first-token time below includes outliers even if they fall beyond P99.

| Profile | Requests | First token over 700 ms | Stream gap over 500 ms | Worst first token (s) | Worst gap (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference | 671 | 2 | 2 | 1.313 | 0.923 |
| Parameters | 676 | 4 | 4 | 1.370 | 0.744 |
| Prefill | 675 | 0 | 0 | 0.519 | 0.310 |
| Tuned, BF16 WO-A | 676 | 2 | 2 | 1.170 | 0.632 |
| Tuned, MXFP8 WO-A | 672 | 2 | 2 | 1.386 | 0.835 |

Pooling the two starts, Prefill changed throughput relative to Parameters
by +0.23%, −0.24%, +0.36% and −0.15% in table order. None met the #60
criterion for a change. Median time per output token and completion time
improved 0.27% at scale 4 and concurrency 1. Compared with the reference
profile, four-way throughput was 1.67% and 1.52% higher at scales 1 and 4,
also within repeat uncertainty. The single-user scale 1 reference had a
lower P90 time per output token by about 3% and a smaller worst event gap.

In a post hoc check across the ten Attention starts, five of 29 pairs of
four-way requests sent within 2 ms of each other had both first tokens later
than 700 ms. All ten stream gaps over 500 ms overlapped those waiting periods.
This association does not identify a cause. Prefill had no such events in
its two continuous runs. That sample cannot rule out future stalls.

## Ordinary requests

These additional diagnostics used a separate client and zero prefix hits.
Each profile and the upstream image served the same two series of 42 batches
and 102 requests each. Every response had 256 output tokens. Average request
time within each batch was weighted 60%, 20% and 20% at concurrency 1, 2 and 4.
The 95% intervals resample paired batches within each series and concurrency
5,000 times. A second score uses 50%, 20%, 20% and 10% including concurrency 5.
These weights reflect a mostly single-user workload. Lower times are better.
These prompts use temperature 0.6, top-p 0.95 and a seed per prompt.
Sampled answers can vary with batch scheduling and speculation. The
greedy output controls above use a separate collection and scoring rule.

| Profile | C1 (s) | C2 (s) | C4 (s) | Weighted C1–4 (s) | Change vs upstream | 95% interval (ms) | Including C5 (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Upstream | 2.979 | 4.292 | 6.527 | 3.951 | Base | — | 4.417 |
| Reference | 2.979 | 4.272 | 6.499 | 3.942 | -0.24% | -51 to +29 | 4.410 |
| Parameters | 2.991 | 4.286 | 6.519 | 3.956 | +0.12% | -46 to +55 | 4.418 |
| Prefill | 2.973 | 4.257 | 6.568 | 3.949 | -0.07% | -53 to +47 | 4.432 |
| Tuned, BF16 WO-A | 2.961 | 4.216 | 6.556 | 3.931 | -0.51% | -70 to +31 | 4.399 |
| Tuned, MXFP8 WO-A | 2.950 | 4.207 | 6.443 | 3.900 | -1.30% | -114 to +14 | 4.361 |

For a short interactive check we used nine single-user prompts of about
50 tokens each, temperature zero and no thinking. Median decode speed is
255 divided by the time between the first and last visible pieces of each
256-token answer. Whole-request throughput includes first-token time.
The short probe was added after the first reference startup.

| Profile | Decode by start (tokens/s) | Whole-request throughput by start (tokens/s) |
| --- | ---: | ---: |
| Upstream | 104.33 / 102.62 | 99.67 / 99.91 |
| Reference | 104.02 | 100.00 |
| Parameters | 100.45 / 101.90 | 98.97 / 99.21 |
| Prefill | 102.16 / 102.24 | 99.17 / 98.99 |
| Tuned, BF16 WO-A | 101.03 / 103.21 | 99.13 / 99.22 |
| Tuned, MXFP8 WO-A | 102.33 / 102.98 | 98.95 / 98.79 |

## Short requests during a long prefill

Each run used the same cold document of about 123K tokens per arrival
schedule. One or three short prompts arrived after 0.93, 1.89, 3.12, 4.63,
6.28 or 7.73 seconds, with a further 170 ms between short users.
The client checked lengths, arrival times, batch hashes and zero cache hits.
All users requested 256 tokens. Times are seconds. First-token values are
medians, completion values are means. A row is one independent start.

| Profile | C2 short completion | C4 short first token | C4 short completion | C4 long first token | C4 all users |
| --- | ---: | ---: | ---: | ---: | ---: |
| Upstream 1 | 11.502 | 2.645 | 12.979 | 12.761 | 14.019 |
| Upstream 2 | 11.606 | 2.148 | 13.081 | 12.902 | 14.125 |
| Reference 2 | 11.506 | 2.207 | 13.111 | 12.784 | 14.160 |
| Parameters 1 | 11.672 | 1.846 | 13.172 | 12.884 | 14.212 |
| Parameters 2 | 11.720 | 1.961 | 13.215 | 12.830 | 14.250 |
| Prefill 1 | 5.955 | 1.957 | 7.408 | 17.573 | 10.509 |
| Prefill 2 | 5.993 | 1.929 | 7.375 | 17.483 | 10.482 |
| Tuned, BF16 WO-A 2 | 5.674 | 1.847 | 7.341 | 17.039 | 10.341 |

The two Prefill starts averaged 7.39 seconds for short answers at four
users, 43.3% below the upstream image. Mean completion time across all four
users fell from 14.07 to 10.50 seconds. The long document's median time to
first token rose from 12.83 to 17.53 seconds, averaging the two medians.
For a lone 123K-token document, the mean of the two cold first-token medians
went from 11.93 to 12.46 seconds.

A separate post hoc split of the 84 ordinary batches found a tradeoff when
two 11K–12K prompts arrived together. In those six batches Prefill reduced
mean time to first token from 2.75 to 2.05 seconds and increased mean completion
time from 8.42 to 8.77 seconds. Six of eight responses at concurrency 4
and 16 of 20 at concurrency 5 had an output gap over 500 ms, with a maximum
of 818 ms. Upstream and Parameters had none. All three served the remaining 176
ordinary responses without a gap over 500 ms.
For a workload dominated by simultaneous document uploads, prefer the
[parameter-only comparison](qualification/parameters.json) when testing
a different scheduling policy.

## Capacity and stability

Each cell reports batch completion in seconds. All requests used the full
input and output lengths with no prefix hits. The engine reached the requested
concurrency in every case. This is a capacity check with synthetic inputs.

| Concurrency | Input per request | Output per request | Prefill | Tuned, BF16 WO-A |
| --- | ---: | ---: | ---: | ---: |
| 1 | 32,768 | 32 | 3.45 | 3.22 |
| 1 | 131,072 | 32 | 12.53 | 12.02 |
| 1 | 262,144 | 32 | 24.86 | 23.96 |
| 1 | 524,288 | 32 | 50.61 | 48.70 |
| 1 | 1,000,000 | 32 | 100.39 | 96.69 |
| 16 | 8,192 | 1,024 | 30.93 | 29.98 |
| 4 | 262,144 | 4,096 | 138.41 | 133.40 |
| 4 | 1,000,000 | 16,384 | 625.92 | 605.11 |

* Prefill completed 695 four-request stability batches in the two-minute check.
* Tuned, BF16 WO-A completed 698 four-request stability batches in the two-minute check.

## Resources

Startup duration includes the controller. Workload counters exclude startup
and include the supplemental workloads for that profile. Peak temperature and
minimum available memory are extrema over all four ranks. Capacity was run
only on the profiles shown in the preceding table.

| Profile | Startup by run (s) | Minimum available (GiB) | Peak GPU (°C) | Swap-out (pages) | Thermal slowdown (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference | 111.0 / 111.6 | 14.90 | 74.0 | 0 | 0.0 |
| Parameters | 785.5 / 111.0 | 14.49 | 74.0 | 0 | 0.0 |
| Prefill | 794.2 / 111.1 | 14.94 | 79.0 | 0 | 0.0 |
| Tuned, BF16 WO-A | 784.6 / 112.6 | 14.85 | 78.0 | 0 | 0.0 |
| Tuned, MXFP8 WO-A | 110.5 / 117.9 | 15.45 | 68.0 | 0 | 0.0 |

The resource table excludes runs that lacked complete measurements. In an
earlier attempt the startup guard lost access to the Docker client and the
controller rolled back. The corrected controller verified the client and a
live guard on every rank. We excluded an earlier window, including a run
with an incomplete host monitor record. Two interrupted reference runs
and the incomplete offline native run above were also discarded. No partial stage was joined to another
start. Fault-injection tests intentionally exercise GPU reader failures and
display allocation limits in separate test processes. Those tests ran outside
the serving measurements.

These results cover one four-node ring, the specified fixed inputs and two
starts per profile. The capacity test exercises finite requests. It does
not establish sustained throughput at 16 requests, semantic accuracy or
long-term availability.

## Comparisons on the same image

For each contrast we reused the two starts on each side. We first validated
each side against a common third profile with the normal image comparator,
including identical control starts, timed inputs, client and workloads.
We then applied the #60 per-boot test to the two disjoint pairs of starts.
These supplemental contrasts do not replace the two-image acceptance check.

* **Parameters versus Reference.** Aggregate output changed by −0.08% and
  −0.01% in the two single-request cells. At four requests and scale 1 it
  rose 1.92%, from 157.17 to 160.19 tokens/s. All four pairings improved
  by 1.48% to 2.35%. At scale 4 it rose 1.68%, within repeat uncertainty.
  Mean completion time at four requests improved 1.94% and 1.65%.
  Single-request time per output token increased 2.87% at P90 for scale 1
  and 1.15% at the median for scale 4. Four-request first-token P99 at
  scale 1 rose from 519 to 975 ms, with substantial variation between starts.
* **Tuned MXFP8 versus tuned BF16 WO-A.** The throughput changes were
  +1.01%, −0.41%, −0.44% and −0.12% in table order. None cleared the
  repeat and interval checks. At scale 4, first-token P99 improved 20.93%
  at four requests and regressed 5.85% at one request. The single-request
  end-to-end P99 also regressed 2.39% at scale 4. At scale 1, the single
  stream's P99 output gap grew 6.46% and four-request median completion
  improved 0.89%.

Two starts per profile provide limited evidence about tail behavior.
Secondary metrics are descriptive across many comparisons.

## Reproduction

Use the [build and profile instructions](README.md) and the
[site checklist](../../docs/site-service.md). Prepare all private inputs before
the exclusive window. The commands below show the named launch paths and
the matching stop. Inspect the live engine and the plan before applying any
operation. Stop and remove only the disposable qualification group.

```sh
qa=experiments/2026-12-18-1214-attention/qualification
profile="$qa/prefill.json"
bin/spark --cluster-config "$profile" doctor
bin/spark --cluster-config "$profile" cluster start
bin/spark --cluster-config "$profile" cluster start --apply
bin/spark --cluster-config "$profile" doctor --live
# Run the checks on the reserved loopback endpoint.
bin/spark --cluster-config "$profile" cluster stop --parallel --remove
bin/spark --cluster-config "$profile" cluster stop --parallel --remove --apply
```

Run the full release selection in each image with the
[real configuration inputs](qualification/real_configs.py) and pinned test data.

For all native shards mount the 1214 config, tokenizer, tokenizer config
and weight index at `/models` with read-only access. Use the small offline
hub fixtures from [config-digests.json](qualification/config-digests.json)
at `/fixtures`. The OPT worker test needs its real weights. Mount the release
plugins at `/b` and the qualification directory at `/qualified`. Use the
following settings for the native runner only.

```sh
export DS41F_SNAPSHOT=/models DS41F_TEST_CONFIGS=/fixtures
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
export PYTHONPATH="/b:/qualified:$PYTHONPATH"
export PYTEST_ADDOPTS="-p real_configs"
```

On the prefill run the OPT worker used a test-only GPU budget of 20%.
Prepare its input from the locked vLLM test in the image, then bind the
output read-only at the original test path inside each native container.
Use a new scratch directory and check the command status before launching.

```sh
set -eu
test_file=tests/v1/worker/test_gpu_worker.py
python3 "$qa/real_configs.py" < "$vllm/$test_file" > "$scratch/test_gpu_worker.py"
echo "2aa7d4312baccb64ff086ef85431a2e4227065d6fd99dfb84a5cd7db73ab84ef  $scratch/test_gpu_worker.py" | sha256sum -c -
```

Keep physical-memory supervision on the host when running these isolated
tests. The prefill run checked the fixture bindings before every pytest
session and reserved 18 GiB of available host memory. The serving profiles
use their own limits and guards.

Use the 1214 configuration for the [state](qualification/test_model_state.py),
[encoder](qualification/test_encoder.py) and [graph](qualification/test_graphs.py)
tests. To reproduce the additional replay sweep, put the absolute qualification
directory on `PYTHONPATH` in the test environment and run this from the
prepared vLLM root.

```sh
python3 -m pytest -p replay_inputs --confcutdir=tests/parser \
  tests/parser/engine/test_replay.py tests/parser/engine/test_delegating_replay.py \
  -k deepseek_v41
```

The site controller owns the exclusive window, recovery and monitoring. Its
receipt is a private JSON object with an `identity` object and four fresh
`thermal` entries. The identity contains `window_id`, `deployment_commit`,
`arm` (`reference`, `parameters`, `prefill`, `bf16` or `cluster`), `image_id`, `profile_sha256`, `vllm_tree`,
`package_tree` and a `ranks` mapping from `spark01` through `spark04` to
`container_id`, `started_at` and the SHA-256 of the JSON command vector.
For `parameters`, `prefill` and `bf16`, also record the SHA-256 of the overlay as `recipe_sha256`.
The controller must verify the actual commands, mounts, profile, image,
guards and window before and after every stage. Refresh the receipt while the
identities match. Each thermal entry records the node as `node`, Unix time as
`at` and the hottest zone as `hottest_c`. The measured controller refreshed
every seven seconds.

Run from a clean repository root on the head. Use a new output directory for
each stage next to its live receipt and keep the raw data outside Git. The
workload runner checks the pinned Sonar revision and 144 corpus file hashes.

```sh
python3 "$qa/workloads.py" inputs --corpus "$corpus"
python3 "$qa/workloads.py" parity --receipt "$receipt" --out "$run/parity" --corpus "$corpus"
python3 "$qa/workloads.py" targeted --receipt "$receipt" --out "$run/targeted" --corpus "$corpus"
python3 "$qa/workloads.py" functional --receipt "$receipt" --out "$run/functional" --corpus "$corpus"
python3 "$qa/workloads.py" performance --receipt "$receipt" --out "$run/performance" --corpus "$corpus"
python3 "$qa/wire.py" wire --receipt "$receipt" --out "$run/wire"
python3 "$qa/dose.py" dose --receipt "$receipt" --out "$run/dose"
python3 "$qa/workloads.py" capacity --receipt "$receipt" --out "$run/capacity" --corpus "$corpus"
python3 "$qa/compare_1214.py" --reference "$ref1/performance" "$ref2/performance" \
  --tuned "$tuned1/performance" "$tuned2/performance" --output "$fresh_result"
```

The comparison requires four independent starts and verifies the client,
workloads, document identities, image trees and 24 distinct timed receipts.
Private node inventories, credentials, raw prompts, traces, JUnit files and
hardware logs stay outside the public repository.
