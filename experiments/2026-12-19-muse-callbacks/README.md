# Muse streaming callbacks for 1214

The [current Attention image](../2026-12-19-1214-image/README.md) includes
this fix. The mount instructions below describe the earlier frozen images.
Omit the render step and both Muse file mounts to test the current image.

The pinned vLLM engine sends token origin spans to both streaming callbacks.
Muse implemented the older signatures. A fourth argument to the terminal callback or a third to the text callback
raised a type error before message processing. This [single patch](vllm/0500-muse-token-spans.patch)
accepts the optional spans, forwards them on delegated calls, and retains
the existing recipient, header and tool buffering. Generic tool argument
events are the only consumers of span data in this engine.

The [1214 qualification](../2026-12-18-1214-attention/RESULTS.md) used
frozen images. This correction is a read-only override for those images.
The exported vLLM tree stays at `ea6fc59f0cadbf6709c91eb85a98cc72d3f542f9`.
Its recorded patch series, source locks, image IDs, test receipts and DeepSeek
implementations are unchanged. Those frozen images still have the old callbacks when unmounted.

## Reproduction

Start from the verified 1214 Attention checkout at
`bf97644a622d0bd13bf1937f6bea4609e73ee44a` in the vLLM build directory.
The [renderer](render.py) checks both original modules, applies the patch to
a temporary copy, checks the final digest and compiles the result. The normal
vLLM CI job runs this check. The real parser suite uses the serving image.
Review the new interface on the next source update. Retire this overlay once
the new base passes both replay and callback tests directly.

Run the following in Bash from the repository root, with `source_dir` pointing
to that prepared vLLM tree and `image` set to the verified local image ID.
The output directory must be new. Reuse the same command without the two
Muse mounts and the new test file for the original comparison.

```bash
set -euo pipefail
exp=experiments/2026-12-19-muse-callbacks
qual=experiments/2026-12-18-1214-attention/qualification
src=/opt/spark-ds41f/candidate/vllm
out=$(mktemp -d)
mkdir "$out/results"
python3 -B "$exp/render.py" "$source_dir" --output "$out/muse.py"
docker run --rm --pull=never --network none --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges --user="$(id -u):$(id -g)" --cpus=2 \
  --memory=4g --memory-swap=4g --pids-limit=96 --tmpfs /tmp:size=384m \
  -e HOME=/tmp -e OMP_NUM_THREADS=1 -e OPENBLAS_NUM_THREADS=1 \
  -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 -e VLLM_NO_USAGE_STATS=1 \
  -e PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 -e "PYTHONPATH=/qual:$src" \
  -v "$PWD/$qual:/qual:ro" -v "$out/results:/out:rw" \
  -v "$out/muse.py:$src/vllm/parser/muse.py:ro" \
  -v "$out/muse.py:/usr/local/lib/python3.14/dist-packages/vllm/parser/muse.py:ro" \
  -v "$PWD/$exp/test_muse_spans.py:/check/test_muse_spans.py:ro" \
  -w "$src" --entrypoint python3 "$image" -B -m pytest --noconftest \
  -p no:cacheprovider -p replay_inputs -p tests.parser.engine.conftest \
  --rootdir=. -o addopts= -o junit_family=xunit1 --junitxml=/out/results.xml -q \
  tests/parser/engine/test_{qwen3_reasoning,replay,seed_oss,ufffd_reasoning_transition,deepseek_v32,delegating_replay,engine,gemma4_streaming_reasoning,glm47_moe,inkling,ling3,minimax_m2,nemotron_v3,qwen3,muse}.py \
  tests/tool_parsers/test_{deepseekv32,deepseekv4}_tool_parser.py /check/test_muse_spans.py
```

Only the two read-only Muse file mounts are needed for serving. The second
path is the installed wheel in these images. Check the import paths before
using another image. The replay helper supplies the missing Ergo and Qwen4
trace builders. It does not change the parser classes or expected results.

## Results on 2026-12-19 UTC

On the prefill image the original collection passed 7,287 of 7,407 tests.
All 89 failing delegating replays and all 31 failing Muse tests raised the
same callback argument error. The corrected run retained every original
test ID, including all 382 DeepSeek V4.1 replays. Three additional checks
cover the imported module, legacy and extended calls, and span forwarding.

| 1214 package | Original tests passed | Additional tests passed | Failed, errored or skipped |
| --- | ---: | ---: | ---: |
| Reference | 7,407 | 3 | 0 |
| Prefill | 7,407 | 3 | 0 |
| Tuned | 7,407 | 3 | 0 |

Each corrected collection has SHA-256
`239a7550d4358cb109c88c8424009d949feb378f248136405432c2ec511eaccf`
over the sorted JUnit `classname::name` identifiers encoded as compact JSON
with Python's default ASCII escaping. These are CPU parser tests. They do
not evaluate generation quality or require Muse model weights.
