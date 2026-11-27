# lx-annotate Cluster Readiness Review

Reviewed: 2026-05-06. Updated: 2026-11-20 (Kubernetes browser media delivery).

## Verdict

The repo now has cluster-oriented scaffolding, but `lx-annotate` should not be
called cluster-ready yet.

The implemented work is enough to validate split NixOS runtime roles, external
service configuration, shared runtime-data assumptions, and a first Kubernetes
deployment shape. The remaining work is runtime proof: multi-worker behavior,
real health checks, and an operator-tested release flow.

## Implemented Contracts

### NixOS Runtime Split

- `lx-annotate-boot.service` stays web-only in wheel mode.
- `lx-annotate-migrate.service` runs wheel-mode database migrations.
- `lx-annotate-load-base-data.service` runs wheel-mode base-data loading after
  migrations.
- `lx-annotate-celery-worker.service` runs asynchronous Celery processing.
- Watcher, SAP import, export, and media migration remain explicit singleton
  services, timers, or batch commands.
- `runtime.limits` applies to the web service.
- `runtime.workerLimits` applies independently to the Celery worker.

### Cluster Guardrails

Cluster-oriented validation is opt-in through:

- `runtime.clustered.enable = true`
- `runtime.externalServices.redisUrl`
- `database.ownership = "external"`
- `database.host` and `database.port`
- `runtime.clustered.sharedStorage = true`
- `runtime.clustered.sharedMasterKeyFile`
- `runtime.autoGenerateMasterKey = false`

With clustered mode enabled, evaluation fails closed for local Redis/Postgres,
missing shared-storage acknowledgement, per-host encrypted-data management, and
hostname-scoped Vault encrypted-data state. `runtime.masterKeyFile` must resolve
to the same path as `runtime.clustered.sharedMasterKeyFile`.

### Kubernetes Package

The first Kubernetes package lives at `kubernetes/lx-annotate` and includes:

- `Deployment/lx-annotate-web`
- `Deployment/lx-annotate-worker-maintenance`, `-pipeline`, `-inference` and
  `-training` (training starts with zero replicas)
- `Service/lx-annotate-web`
- `Ingress/lx-annotate`
- `ConfigMap/lx-annotate-config`
- `Secret/lx-annotate-secret`
- `PVC/lx-annotate-data` with `ReadWriteMany`
- suspended singleton CronJobs for file watcher, SAP import, export, and media
  migration with `concurrencyPolicy: Forbid`
- `bootstrap-job.yaml` as an explicit per-release Job using
  `metadata.generateName`

`bootstrap-job.yaml` is intentionally not part of `kustomization.yaml`. Apply
the steady-state resources with Kustomize, then create the bootstrap Job
explicitly for each release. Web, worker, and CronJob pods wait for the release
marker at:

```text
${LX_ANNOTATE_BOOTSTRAP_MARKER_DIR}/release-${LX_ANNOTATE_RELEASE_ID}.ready
```

## Required Release Flow

1. Update the image tag in the Kubernetes manifests.
2. Update `LX_ANNOTATE_RELEASE_ID` in `configmap.yaml` to a new value for the
   release.
3. Apply the steady-state resources from `kubernetes/lx-annotate`.
4. Create `kubernetes/lx-annotate/bootstrap-job.yaml` explicitly.
5. Wait for the bootstrap Job to finish and write the release marker.
6. Let web and worker pods pass their init gate.
7. Unsuspend singleton CronJobs only when the shared storage and input locations
   are ready.

If `LX_ANNOTATE_RELEASE_ID` is reused, an old marker can allow pods through
without rerunning migrations and base-data loading for the new image.

## Review Findings

- Kubernetes application readiness is currently a loopback TCP check executed
  inside the web container. The media-proxy container additionally requires the
  collected Vite manifest over HTTP. Neither proves database, Redis, shared
  storage availability, or successful annotation.
- The Kubernetes package references external Postgres and Redis endpoints but
  does not provide those services. That is acceptable for a cluster package, but
  the target environment must supply them before rollout.
- The web deployment and each active worker pool start with one replica.
  Multi-worker correctness still needs to be proven by scaling a pool and running
  real queue workloads.
- CronJobs are `suspend: true` by default. That is a safe default, but operators
  must deliberately enable the intended singleton jobs after bootstrap.
- Secrets in `secret.yaml` are placeholders. Production rollout needs a real
  secret-management path for Django, database, OIDC, and the shared workload
  master key.

## Accepted Activation on NixOS Hosts

`luxnix-safe-activate` (`lx_administration/activation.py`) already bound
automatic rollback to a matching stateful footprint or a reviewed
application/database pair. A switched generation can now also declare
`/etc/luxnix/activation-acceptance.json`, rendered from
`system.boot.activationAcceptance`:

| Phase | Behavior |
|---|---|
| Admit | Storage and compatibility checks, then each paired invariant captures its baseline from the still-running generation. A failure rejects the activation before anything changes. |
| Switch | Unchanged. |
| Observe | After `settleSeconds`, every acceptance unit and every invariant check must pass on `attempts` consecutive observations, `intervalSeconds` apart. |
| Decide | All observations pass: the record reaches `awaiting-ack` with `acceptance: passed`, and the operator acknowledgement stays mandatory. Any failure returns to the previous generation at once instead of leaving the failed release serving until the 35-minute watchdog. |

The gate never restores a database or media. An invariant is asserted only when
the outgoing generation declares the same name; otherwise the root-private
record under `/var/lib/luxnix-activation` reports `no-baseline` for it instead
of a pass. `boot` activations record `not-observed-until-boot`.

Every failed worker or recovery run, and every watchdog rollback, also writes a
report to `~/Desktop/LuxNix-Activation-Failures/` of the admin account on that
host (`system.boot.activationFailureReports`), named
`activation-failed-<time>-<id>.log`. It states the phase, final status, both
generations, the acceptance and invariant results, the error (including the
acceptance unit and observation that failed) and the `journalctl` commands to
run. Raw command output stays out of it because it may contain secrets. The
folder is created for the account, symbolic links are refused, and a report
that cannot be written is logged to the unit journal without interrupting
recovery. Refusals from `luxnix-safe-activate start` are printed to the calling
terminal only.

LX-Annotate opts in per host:

```nix
services.luxnix.lxAnnotateLocal.runtime.activationAcceptance.enable = true;
```

This gates on `lx-annotate-acceptance.service`. With
`hub.outboundTransfer.enable` it also declares the `hub-transfer` invariant:
`lx-annotate-hub-transfer-baseline.service` records the outbound job counts
before the switch and `lx-annotate-hub-transfer-verify.service` fails when,
compared with that baseline,

- an outbound transfer job record disappeared,
- the number of completed transfers decreased, or
- configuration rejections, authorization denials, integrity inconsistencies or
  unclassified failures increased.

Exhausted transient retries do not fail the invariant; they follow network
conditions and stay with the `lx-annotate-hub-export-health` timer.

Rollout notes:

- The option defaults to off. Enable it on one host after
  `lx-annotate-acceptance.service` passes there; otherwise every switch through
  `luxnix-safe-activate` returns to the previous generation.
- Enabling it adds units, so the first activation changes the stateful footprint
  and needs a compatibility receipt like any other unit change. Later changes to
  the observation settings do not.
- The first activation that introduces the invariant reports `no-baseline`; it
  is asserted from the following activation on.
- An activation of the wheel runtime still shares mutable state between
  releases. Automatic return is therefore only as safe as the compatibility
  decision that admitted the activation.

## Conditions for the Name "LX-Annotate Cloud"

The central multi-site service should carry this name only when every row is
closed with retained evidence. Rows marked open are not satisfied by code in
this repository.

| Guarantee | State |
|---|---|
| A failed release stops serving without operator presence | Implemented for NixOS hosts by accepted activation; not yet exercised on a deployed host. |
| Outbound hub transfers survive a release change | Implemented as the `hub-transfer` invariant; not yet exercised on a deployed host. |
| Acceptance proves upload, processing and playback | Open. `lx-annotate-acceptance.service` checks Django, encrypted storage, required workers and static assets only. A synthetic-media acceptance command belongs in the upstream wheel. |
| Readiness reflects database, Redis and storage | Open for Kubernetes. The probes are TCP checks because the application exposes no health endpoint; one is needed upstream. |
| Rollback compatibility is known per release pair | Open. Guards exist; a tested matrix covering schema, dependencies, media formats, queued tasks and key generations does not. |
| Previous runtime is retained independently | Open. The wheel runtime uses shared mutable state. |
| Restore is rehearsed | Open. Coordinated backups exist; independent restore drills are outstanding. |
| Monitoring is deployed | Open. See the operational monitoring feature record. |
| The cluster gates below pass | Open. |

## Remaining Gates

Call this cluster-ready only after these checks pass:

1. One web process plus one Celery worker processes a representative job.
2. Two or more worker processes process the same workload without duplicate
   processing.
3. Redis, Postgres, shared storage, and shared master key are external/shared in
   the deployed environment.
4. The generated bootstrap Job is run once per release before web and worker
   pods pass their init gate.
5. Health/readiness endpoints reflect database, Redis, and storage availability.
6. Worker tasks are audited for idempotency, locking, retries, and cleanup
   races.
7. Kubernetes rollout and rollback are tested with changed image tags and
   changed `LX_ANNOTATE_RELEASE_ID` values.

## Remote annotation and workload movement

The target is approximately 20 users annotating through LX-Annotate from remote
connections, with web and selected worker workloads movable between servers.
Keep the existing hub as the data owner during staged migration. Nextcloud is
not required for this workflow. The authoritative acceptance record is
`feature-tracking/lx_annotate_cloud_workload_mobility.yaml` in the repository root.

### Browser delivery implementation

The web pod runs Daphne on loopback and a digest-pinned Nginx sidecar on port
8080. The existing Service's named `http` port now selects Nginx. Before Daphne
starts, `python -m django prepare_web_assets` populates a pod-local static volume
from the same installed application release and validates its Vite manifest.
The command lives in the LX-Annotate repository; ordinary `collectstatic` alone
does not establish that the packaged Vite bundle is available.

Nginx mounts static and protected data read-only and receives no database
credentials or master key. Django remains responsible for authorization and
encrypted-media handling. The internal `/protected_media/` alias implements
the application's `X-Accel-Redirect` contract, supports range requests for
seeking, rejects symlinks, and forbids direct browser access. `/media/` is denied.
Authenticated HLS requests continue through the application; this proxy does
not decrypt `LXENC01` files or authorize access on its own. Machine hub-transfer
routes are denied here: the existing dedicated mTLS receiver remains separate.
Only a trusted HTTPS ingress may supply forwarded-protocol headers; validate
ingress isolation and encrypted inter-node transport before deployment.

The static volume is intentionally per pod; the data PVC must still be shared
and encrypted. Provision storage permissions so UID/GID 101 can read only the
artifacts authorized for Nginx delivery. Do not make protected storage globally
readable to satisfy the sidecar. Validate this on the selected storage backend.

**Release prerequisite:** the historical application image `0.5.1` is still a
scaffolding reference, not a release containing `prepare_web_assets`. Build and
verify an application image containing the command and packaged frontend, then
select its immutable digest consistently for web, workers and bootstrap and
use a fresh release ID. No application image was published by this change.
Missing commands/assets must stop startup; do not bypass asset verification.

### Local verification

From the LuxNix root, these tests use synthetic bytes, a loopback application
stub and rootless Podman. They do not use clinical data, contact hosts or apply
Kubernetes resources. The explicit pull downloads only the pinned test image:

```bash
podman pull docker.io/library/nginx@sha256:4d1d4ce08432dc7dfe4af762cb224ce6b5273ae878f41e020ea2425d02ea91a4
LX_RUN_CONTAINER_TESTS=1 python -m pytest -q tests/lx-annotate/test_lx_annotate_kubernetes_contract.py tests/lx-annotate/test_kubernetes_media_proxy.py
```

The proxy test verifies denied requests, authorized internal delivery, byte
ranges, manifest serving and symlink escape rejection. It does not test real
Django authorization, decryption, browser playback or storage permissions.

### Staging acceptance before production

Use an explicitly selected isolated staging cluster, synthetic media, separate
database/broker/credentials, and a verified application artifact. First prove
login, video opening, seeking and annotation save/reload. Then move a web pod
and one selected worker queue between two nodes, including interruption during
a task; verify saved annotations, recovery and no duplicate publication.
Keep the production database and storage outside this experiment.

Record client network conditions and concurrent sessions alongside p50/p95
time to first frame, seek completion, annotation-save response, playback stalls,
queue delay and server/storage saturation. Twenty registered users is not a
concurrency measurement. Agree acceptance thresholds from representative
hospital and partner connections before calling remote annotation fast.
Repeat after node movement and perform a separate backup restore rehearsal.
Until these results exist, this is a delivery foundation, not an accepted cloud.
