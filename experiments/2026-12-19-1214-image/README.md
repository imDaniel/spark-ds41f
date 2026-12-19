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

## Updating the base

Start a new experiment when the parent changes. Import the new parent series,
then retain only the fixes still needed. Check both callback signatures and the
identity of singleton device and CPU groups before retiring either fix.
Recheck the wheel file against the new base image. Never bypass a digest failure.
Follow [the lock procedure](../../docs/upstreams.md#patched-release-arms),
review the new patch head and tree, then run the CPU and real image tests.
Update the service profile and its acceptance record only after a new TP4 run.
Frozen stamps and measurements identify the images actually tested.
