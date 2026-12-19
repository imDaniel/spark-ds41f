# 1214 Attention image

The [image profile](cluster.json) inherits the measured [bounded prefill recipe](../2026-12-18-1214-attention/qualification/prefill.json).
Its [series](vllm/series) imports the original 34 vLLM patches and the two
existing corrections in order. No patch payload is duplicated.

| Previous service override | New image input |
| --- | --- |
| Muse parser, both import paths | [Muse token span callbacks](../2026-12-19-muse-callbacks/vllm/series) |
| GroupCoordinator.destroy in the Spark checkout | [Shared group teardown](../2026-12-19-group-teardown/vllm/series) |

The patched source tree is the primary Python import path. The canonical base
also contains a separate vLLM wheel. The lock pins the unmodified Muse file
in that wheel. The build checks its digest before installing the patched
module there and invalidating stale bytecode. The wheel's separate distributed
implementation has no Spark singleton alias and stays intact.

## Build from the fork

Use the [site setup](../../docs/setup.md) for the four-node ring, Docker
permissions and [1214 model and profile](../2026-12-18-1214-attention/README.md).
Start from a clean checkout on the idle build host. Choose the named profile
for every command. The default profile still tracks the upstream release.

```bash
git clone --branch homelab/main --single-branch https://github.com/imDaniel/spark-ds41f.git
cd spark-ds41f
# Configure the site and node maps before live use.
q=config/attention-1214.json
bin/spark --cluster-config "$q" doctor
bin/spark --cluster-config "$q" build prepare
bin/spark --cluster-config "$q" build check
bin/spark --cluster-config "$q" build image
bin/spark --cluster-config "$q" build image --apply
```

Before the first launch, reproduce the qualified per-container seccomp profile.
On the build host, fetch Moby's seccomp v0.2.3 default once. The offline
renderer checks both input and output hashes and adds only the three
io_uring calls used on the qualified Docker CE 29.6.2 hosts.

```sh
umask 077
mkdir -p .work
curl --proto '=https' --proto-redir '=https' -fsSL \
  https://raw.githubusercontent.com/moby/profiles/seccomp/v0.2.3/seccomp/default.json \
  -o .work/moby-seccomp-v0.2.3.json
python3 scripts/attention_inputs.py .work/moby-seccomp-v0.2.3.json config/uring.local.json
```

Place the identical generated policy in each node's checkout using the data
network. The renderer refuses to overwrite an existing file. Keep the policy
and the converted ressl profile outside Git. Neither is copied by cluster
sync. Run the start plan before a replacement. It checks both files by SHA-256
on every rank before stopping the existing group. A host with a different
Docker policy requires its own review.

Preparation applies the entire series. The build checks the installed wheel
and copies the corrected parser before the GPU smoke test. Remove both
parser bind mounts and the group module bind mount from any old site template
before recreating containers. A restart of an existing container keeps its
original mounts. Keep the checkpoint and steering profile read-only.

Build once. Distribute the same image ID to all ranks. Check the image on each
node without any host files mounted. The final line verifies that the separate
wheel's distributed implementation is still the original one.

```bash
tag=ds41f-1214-attention:c8f95e48b1-067d850788
image=$(docker image inspect --format '{{.Id}}' "$tag")
docker run --pull=never --rm --network none --read-only --entrypoint /bin/sh "$image" -ec '
cd /opt/spark-ds41f/candidate/vllm/vllm
sha256sum --check - <<CHECK
3222c268dfce589360db73154c7ce04d0e01f5f1a2f10d54cad8361fe07f665d  parser/muse.py
860b1501100d1a5c053650c4e504087acd4bc726f86fa7d5cd62078c7cdf7b95  distributed/parallel_state.py
3222c268dfce589360db73154c7ce04d0e01f5f1a2f10d54cad8361fe07f665d  /usr/local/lib/python3.14/dist-packages/vllm/parser/muse.py
5c4000450d0e5f0d69a56b814b66e31d635028040e6558c1cea7afb3690f37eb  /usr/local/lib/python3.14/dist-packages/vllm/distributed/parallel_state.py
CHECK
'
```

Review the plans for `bin/spark --cluster-config "$q" cluster sync` and
`bin/spark --cluster-config "$q" cluster start`. Apply each separately only
after checking the published revision, image, TP4 shape and recovery target.
Use [site controls](../../docs/site-service.md) for existing managed services.
The [four-rank results](RESULTS.md) cover both starts and a rollback.
The [receipt](accepted.json) identifies the exact tested artifact. Rebuilding
can produce a new Docker ID even with the same source trees. Qualify a new
artifact before updating a pinned production policy.

## Optional registry mirror

When the build host cannot reach Docker Hub, use a trusted mirror that
serves the locked manifest by digest. The [transport wrapper](transport/docker)
requires an embedded BuildKit frontend compatible with Dockerfile 1.7.
It uses a temporary Dockerfile without the external frontend directive and
changes only the registry of the pinned base. The tracked Dockerfile, base
digest, source labels and patch stacks stay fixed. An unexpected digest or
frontend directive stops this path.

```bash
# Set SPARK_IMAGE_MIRROR to the mirror hostname, with an optional port.
transport=experiments/2026-12-19-1214-image/transport
SPARK_DOCKER="$(command -v docker)" PATH="$PWD/$transport:$PATH" \
  SPARK_IMAGE_MIRROR="${SPARK_IMAGE_MIRROR:?}" \
  bin/spark --cluster-config config/attention-1214.json build image --apply
```

## Updating the base

Start a new experiment when the parent changes. Import the new parent series,
then retain only the fixes still needed. Check both callback signatures and the
identity of singleton device and CPU groups before retiring either fix.
Recheck the wheel file against the new base image. Never bypass a digest failure.
Follow [the lock procedure](../../docs/upstreams.md#patched-release-arms),
review the new patch head and tree, then run the CPU and real image tests.
Update the service profile and its acceptance record only after a new TP4 run.
Frozen stamps and measurements identify the images actually tested.
