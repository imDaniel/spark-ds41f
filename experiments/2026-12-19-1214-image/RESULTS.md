# Built-in fixes on four Sparks

The [qualification receipt](accepted.json) binds the named service to the tested
image `sha256:1760fda9a34d5d695159e41e5a518d4fe06f27e9fc0de37de2bfee4749c4421c`.
The build used [the 36-patch recipe](https://github.com/imDaniel/spark-ds41f/commit/7afa9273400d5bc37950edae9b48dd461d37c895).
The [prior service](https://github.com/imDaniel/spark-ds41f/commit/f9cff1145f2e9ff66431a29c23f401a71ad3774c)
used the same three module files as host overrides. Both used unmodified
1214 weights, TP4 on the ring, bounded prefill, BF16 WO-A, the same ressl
profile, 16 slots, 1,048,576 tokens and 16.5 GiB of KV cache per rank.

## Image and runtime checks

- The [native report](native.json) covers 365 pinned CPU cases, 7,410 parser
  tests including 382 DeepSeek V4.1 cases, and Gloo teardown for shared,
  distinct, device-only and CPU-only groups. The parser suite emitted two
  pytest mark warnings. No parser or group module was mounted.
- The same 221-file GPU selection produced 14,217 passes, 231 unchanged
  skips and 51 deselections. We compared the case IDs and outcomes. The
  previous fixture controls and bounded OPT test allocation were retained.
- One image was built and copied to three peers. The [four-rank report](hardware.json)
  records two starts of the new image with a real rollback in between.
  All four prior container IDs were restored together and served requests.
  The new and restored groups both stopped with four zero exit codes and
  no invalid process groups. The eight expected streaming validation
  failures on the new group occurred during negative tests before shutdown.
- On each start, two mixed batches of 16 matched the 32 reference outputs
  and first-step top-five log probabilities. Tests covered fractional scales, zero,
  strengths 1 and 4, cache isolation, cancellation, 14 wire formats and
  32 invalid inputs. The first start also passed all eight capacity checks,
  including 16 × 8,192 input with 1,024 output tokens each and four concurrent
  1,000,000-token inputs with 16,384 output tokens each.

## Paired service comparison

Each column contains the same 88 batches and 187 requests with 256 output
tokens apiece. Input signatures, prompt counts and cache hits were matched.
The first three rows report median per-request decode rates for mixed input
lengths. The 16-way row reports aggregate throughput for one short batch.

| Metric | Prior service | First start | After rollback and return |
| --- | ---: | ---: | ---: |
| 1 client, tokens/s | 102.39 | 103.56 | 102.28 |
| 2 clients, tokens/s each | 71.11 | 72.38 | 72.45 |
| 4 clients, tokens/s each | 49.76 | 49.65 | 49.58 |
| 16 clients, total tokens/s | 342.16 | 341.33 | 342.91 |
| Weighted request latency, seconds | 3.95072 | 3.93722 | 3.94059 |

For the mixed prompts we weighted concurrency 1, 2 and 4 by 60%, 20% and
20%, then resampled matched batches 5,000 times within each series and
concurrency. Relative to the same prior run, latency changed by
-13.49 ms (-0.342%, 95% interval [-45.03, +15.89] ms) on the first start and
-10.12 ms (-0.256%, 95% interval [-38.85, +15.71] ms) on the second. Both intervals include zero.
These measurements share a baseline and do not establish a speedup.

All 43 greedy responses matched across the three runs. At temperature 0.6,
28 and 34 of 144 response digests matched the prior run.
79 of 144 matched between the two new starts.
In a separate [42-request control](comparison.json) with 128 output tokens,
all greedy outputs matched across images. Repeating identical seeded sampling
within each image matched 31/42 on the prior image and
18/42 on the new image. Between images the two sampled
passes matched 15/42 and 19/42. These are digest comparisons.
They do not measure task quality.
