# Site service controls

The default [recipe](../config/cluster.json) runs upstream **spark-ds41f-1214**.
The optional [Attention service](../config/attention-1214.json) selects a
four-rank overlay of that release. It uses the official 1214 tensors, a read-only
ressl 1214 profile, separate caches and a loopback API. The service ID is
`deepseek-1214-attention` and the container is `ds41f-1214-attention`.
The [qualification results](../experiments/2026-12-18-1214-attention/RESULTS.md)
identify the selected variant. Follow the [current image build](../experiments/2026-12-19-1214-image/README.md)
and [model and profile notes](../experiments/2026-12-18-1214-attention/README.md).
Remove legacy Muse and group teardown file mounts before recreating the group.
Keep the previous image, overrides and exact container IDs together for rollback.

## Before any change

1. Identify the actual supervisor, service owner and original command on each
   rank. Preserve the current **1214** image ID, model revision, profile digest,
   node map, parent recipes, launch arguments and rollback command. Check the
   management path and fabric routes. Use a single maintenance window.
2. Inspect `bin/spark --cluster-config config/attention-1214.json doctor` and
   the plan from `bin/spark --cluster-config config/attention-1214.json cluster start`.
   Verify the [accepted image and recipe](../experiments/2026-12-19-1214-image/accepted.json)
   against the intended target before applying the plan.
3. A historical checkout or a different model needs a separate migration.
   Stage the verified 1214 checkout and assets while the older service is
   untouched. Keep the previous checkout for evidence. Check ownership,
   names, ports and restart policies before stopping the old group. A retired
   profile can still be inspected or stopped explicitly. It cannot serve as
   the recovery target of a launch, lab window or checkout sync.

## Optional fixed host controls

These files support sites already using the fixed service registry. They are
not required for a systemd-managed deployment. Cloning this repository, running
tests and rendering files do not install the controls.

`host/site/render_controls.py` uses a clean published checkout, a snapshot of
the host registry and the matching TP4 receipt. It checks every inherited
recipe, the locks, kernel policy, image identity and profile. The rendered
policy pins the source revision, CLI inputs, node map, four rank commands,
environment and mounts. It rejects retired DeepSeek registrations and ambiguous
launcher mappings. A preview from a stock 1214 entry requires separate review
before adoption. The installer accepts only an existing fixed 1214 Attention
registration, with no retirement or deletion step.

For an authorized update, use a single window UUID and the `prepare`, `install`
and, if needed, `rollback` actions of `host/site/install_controls.py`. Render the
captured `controls-input` into a new `controls-rendered` directory inside that
window. Review its manifest before installation. Recovery requires an intact
backup of the same 1214 service, a matching journal and unchanged host inputs.
It never runs an installer from an archived experiment.

## Verify or recover

Check all four ranks, model identity, memory guards and scheduler readiness.
Verify an authenticated ordinary completion, a steered request and a second
ordinary completion before reopening ingress. Keep site receipts and raw logs
outside Git.

A replacement inspects the existing containers on every rank before disarming
the guards. An unverified model, image, mount or inconsistent group blocks
replacement. A failed start restores previously running containers by their
inspected IDs. Stopped containers stay stopped. When a host uses a separate
supervisor, restore its recorded 1214 configuration as one group and verify the
API again. If no verified 1214 recovery target is available, keep the window
open and investigate.
