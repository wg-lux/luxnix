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

## Manual LX-AI GPU jobs

The optional `services.luxnix.lxAiLocal.cluster` setting changes the manual
`lx-ai-boot.service` into a Kubernetes Job submitter. Leaving it null keeps
the existing local trainer. Set the service's enable option through its
owning role when that role manages the host. A switch does not submit work.

Use the [LX-AI Job renderer](https://github.com/wg-lux/lx-ai/blob/5f3661e300d9ff6f9345c400a8e3ee00723ccf9b/cluster/job.nix)
from a reviewed, pinned LX-AI source. A site module with the source path
`lxAiSource`, renderer arguments `trainingJobArgs` and runtime credential
path `kubeconfigFile` can set the following option.

```nix
services.luxnix.lxAiLocal.cluster = {
  inherit kubeconfigFile;
  job = import (lxAiSource + "/cluster/job.nix") trainingJobArgs;
};
```

The Job is public Nix store data. Supply only resource names, a trainer
image digest and non-secret settings. Use a protected, self-contained
kubeconfig under `/run` or `/etc` with verified server TLS and client
authentication. The dynamic service user receives it through LoadCredential.
Restrict the principal to Job submission in the target namespace. Enforce
the allowed image, workload security policy and volume references through
cluster admission. Provision the [training inputs and output claim](https://github.com/wg-lux/lx-ai/blob/5f3661e300d9ff6f9345c400a8e3ee00723ccf9b/README.md#independent-gpu-jobs-on-luxnix)
separately. The submitter does not provision PostgreSQL, clone a repository,
fetch weights, read the clinical master key or consume Celery deliveries.

Each authorized `systemctl start lx-ai-boot.service` submits a new independent
Job. Read the generated name with `journalctl -u lx-ai-boot.service`.
A successful unit exit confirms submission only. Inspect Job conditions and
the trainer's JSON events for completion. If submission times out, reconcile
existing Jobs in the namespace before starting again. Stopping the submitter
cannot cancel an accepted Job. Use the cluster's authorized cancellation
workflow and keep partial artifacts separate. This path does not register
or promote clinical models.

### LX-Annotate access to an approved Job

For a co-located LX-Annotate web service, set the optional
`services.luxnix.lxAiLocal.cluster.api` alongside the reviewed Job.

```nix
services.luxnix.lxAiLocal.cluster.api = {
  jobId = approvedJobUuid;
  centerId = approvedCenterId;
  socketGroup = webServiceGroup;
};
```

Use a new lowercase canonical UUID and the approved positive center ID.
Restrict the existing group to the trusted web service. Any member can
assert an actor ID and submit this Job. LX-Annotate authenticates the
operator and checks center access. Its process needs access only to
`/run/lx-ai-api.sock` (0660). Keep the kubeconfig readable only by the
system credential manager. Require verified server TLS and client
certificate authentication. Grant Job create and get in the dedicated
namespace, limiting get to `lx-ai-training-<UUID>`. Admission must enforce
the exact workload, immutable input references and annotations, and prevent
other principals from creating or changing this named Job. Enable durable
cluster audit logging for these accesses.

**Retain the Job for the entire approval.** Disable garbage collection,
TTL injection and deletion, including namespace removal. The Job itself
records submission. Its absence means ready, so deletion during approval
permits another run. Before cleanup or changing the approved configuration,
disable API access, drain accepted requests, reconcile the Job and preserve
the audit evidence. Never reuse its UUID. Manual service starts create
independent Jobs and bypass this deduplication.

The socket accepts one newline-terminated JSON object per connection with
`action` (`status` or `submit`), `job_id`, `center_id` and positive
`actor_id`. An accepted Job records the submitting actor and a SHA-256
digest over the approval UUID, center and rendered Job. Only the submitting
actor can read the Job state or retry submission. Both actions return
`unavailable` for a different actor, including after a concurrent submission.
Only true Complete or Failed conditions yield terminal states. On unavailability
check status before repeating submission. No API response contains cluster
credentials, logs, manifests or model artifacts.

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

### Concurrency and state safety

Track release evidence in `feature-tracking/concurrent_state_safety.yaml`.
Run `./feature-tracking/tracker.py check concurrent_state_safety` before a
release review. The live-host gate remains separate. Only an assessor with
reproducible results should change an individual assessment.

For shared criteria, cite the reviewed EndoReg result and its scope once.
Record both the tested source revision (including any local diff) and the
LuxNix pin from `jq -r '.nodes["endoreg-db"].locked.rev' flake.lock`.
A checkout run cannot certify a different pinned build. Use the following
criteria in EndoReg's `feature-tracking/LongRunningServiceStateMachines.yml`
and verify any remaining cross-service requirements separately.

| LuxNix checklist entries | EndoReg evidence |
| --- | --- |
| unsafe, miri, audit, pyo3, sanitizers, fence, invalid, loom, threads, fork | `native_core_safety_verification` |
| lifecycle, parity | `transition_and_failure_tests` |
| claims, stale, expiry, cancel, delivery, outages, artifacts | `postgres_race_and_fault_matrix` |
| heartbeat | `shared_native_heartbeat` |
| progress | `native_state_flag_transitions` in `StateMachineConformance.yml` |
| model | `lease_protocol_model` is optional upstream. LuxNix requires the TLC result. |

| Boundary | Authority | Verification |
| --- | --- | --- |
| Agent and Go coordinator | Admission to the stateless queue within the configured lease and limits | Go race detector, protocol fuzzing, TLS relay partition and durable restart |
| Celery | At-least-once delivery | Duplicate receipt, worker loss, warm shutdown and post-commit dispatch tests |
| EndoReg Rust state core | Deterministic verdict for a supplied snapshot and database time | Property tests, exhaustive lifecycle tables, Miri and sanitizer runs |
| Python and PyO3 | Typed conversion, transaction management and side effects | Differential tests, threaded binding calls, writer checker and heartbeat failure tests |
| PostgreSQL | Committed claim, renewal and conditional publication | Synchronized sessions, rollback, disconnect, takeover, cancellation and late writes |
| Storage and model registry | Attempt-specific output plus fenced metadata | Check winning bytes and metadata after a delayed trainer returns. Separately test storage ACLs, deletion and promotion on staging. |

A lease with zero remaining microseconds is expired. A successful native
decision proposes a change. The row lock serializes contenders and commit
establishes ownership. A detached agent may finish existing work during a
warm drain. It cannot grant a database publication right. Model training
continues to use the site's own application workers.

**Per change.** Run the checks below from the indicated checkout. The
individual builds select the concurrency checks out of the larger
`nix flake check --print-build-logs` suite. Run the existing loopback test
below as well. Its transparent TCP relay drops only the agent's coordinator
traffic. Confirm the broker accepts pending work, the agent expires, and a
drain issued during isolation survives reconnection.

```bash
nix build --no-link --print-build-logs \
  .#checks.x86_64-linux.go-coordinator-race \
  .#checks.x86_64-linux.distributed-lease-model
cd /home/admin/endoreg-db
nix build --no-link --print-build-logs .#checks.x86_64-linux.rust-state-properties
```

In the EndoReg development shell, rebuild the local extension after changing
the Rust API. Check the actual extension path and sibling imports before
running tests. Use only a disposable PostgreSQL test database with at least
32 available connections plus the parent and test infrastructure. The
disconnect test closes its own PostgreSQL backend during a renewal.
It never restarts a server. Run this group serially outside pytest-xdist.

```bash
.devenv/state/venv/bin/python scripts/check_state_mutation_owners.py
.devenv/state/venv/bin/pyright tests/services/test_training_concurrency.py tests/rust_backend/test_lease_safety.py
PYTHONPATH=/home/admin/lx-ai-core/src:/home/admin/lx-anonymizer RUN_VIDEO_TESTS=true \
  .devenv/state/venv/bin/pytest -n 0 tests/services/test_training_concurrency.py \
  tests/services/test_upload_job_import_lease_postgresql.py tests/services/test_import_lease.py \
  tests/services/test_model_training_jobs{,_unit}.py tests/rust_backend/test_lease_safety.py \
  tests/scripts/test_state_mutation_owners.py
```

**Nightly.** LuxNix uses the `coordinator-audit` shell for a 60-second
admission fuzz run, staticcheck and binary govulncheck. EndoReg's
`state-nightly` shell pins Rust, Miri and audit tools. Its CI runs dependency
checks, strict workspace Clippy, Miri and address and thread sanitizers.
Review the audit database revision, target triple, failures and unsupported
FFI coverage. The pure reducer has no shared mutable state. Apply Loom to
actual synchronization if introduced. The current heartbeat uses Python
threading and separate database connections.

**Protocol model.** The adjacent `tests/atomic-compute/Lease.tla` and
`Lease.cfg` explore two workers, one job, three fencing generations,
two database time ticks, partitions, restarts and stale attempts. TLC checks
that each new claim had admission, publication used the current fence,
epochs never decrease and a terminal result remains unique. This abstracts
broker delivery as repeated attempts and storage as a publication set.
It establishes bounded safety only. It cannot establish eventual recovery,
GPU scheduling, filesystem isolation or implementation conformance.

**Before deployment.** Repeat the nightly checks on pinned artifacts. Require
approved physical-host and GPU evidence, including capacity after a crash.
Record the database restart, storage outage, certificate rotation and model
promotion drills in the live-host gate. Keep all test input synthetic.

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

## Named Rust compute pool

The pool runs bounded, deterministic computations on **non-clinical numbers**.
Start with the `gpu_server` group, currently `gs-01` and `gs-02`. Any additional
Podman host can join with the same task catalog and broker trust. The pool is
CPU-only. It does not move application state, import leases, patient identifiers,
raw media, files, model weights or encryption keys. Existing EndoReg queues,
including `ffmpeg_media` and `hub_transfer`, stay on their existing workers.

### From LX-Annotate to a receipt

1. The application calls `AtomicCompute.submit("timeline_span", [100, 120, 171])`
   and retains the returned UUID. See the application's `container/README.md`.
2. The producer publishes a JSON Celery message to `lx.atomic.v1` on a dedicated
   mTLS Redis broker. No host is selected by the caller. Each worker pulls only
   when a slot is free. More slots increase a machine's share of available work.
   This policy measures free consumer slots, not total machine or GPU idle time.
3. The worker resolves the name in an immutable catalog, runs a fresh rootless
   Podman container, and passes unsigned integers on stdin. The task has a
   read-only filesystem, no network, no host data mounts, no capabilities, one
   CPU, 128 MiB of memory, 16 processes and a 60-second lifetime.
4. The worker publishes the first outcome under the UUID with Redis `SET NX`
   before acknowledging delivery. The receipt expires after 24 hours. Consumption
   is at least once. Pure computations may repeat after a crash. A receipt is
   neither a clinical checkpoint nor a permanent audit record.

| Receipt | Meaning |
| --- | --- |
| `{"status":"done","result":71}` | The processor returned one unsigned 64-bit value. |
| `{"status":"retry"}` | Processing remained unavailable after the initial attempt and three retries at 1, 2 and 4 seconds. Check the worker and resubmit if appropriate. |
| `{"status":"unresolvable"}` | The name, input or output is invalid. Correct it before resubmitting. |
| `None` | No receipt is available. The job may be queued, running, lost or expired. |

Worker-process loss triggers requeue. A vanished host leaves an unacknowledged
delivery for Redis transport recovery after the 180-second visibility timeout
and the next restore scan. A broker outage can delay all work. Use a dedicated
durable broker with tested persistence and failover. Do not promise exactly-once
processing or recovery of an unpersisted message.

### Connect existing Celery jobs

LX-Annotate can check a timing sample after a successful timeline backfill
that wrote rows, HLS materialization, post-validation rebuild or temporal
inference. The original task, its return value, model calls, retry policy and
database transactions stay on the site. EndoReg owns those jobs. The site
image supplies lx-anonymizer and lx-ai-core. Neither library needs Celery
credentials or installation on the compute hosts. Keep the optional
`kubernetes/lx-annotate/offload.py` CronJobs out of this deployment. Those
consume complete site jobs and require a separate placement decision.

1. Install the same LX-Annotate release on the site workers. Check that
   `lx_annotate.audit_timeline_sample` is registered and the site's configured
   maintenance queue has a consumer.
2. On **site maintenance workers only**, set `LX_ATOMIC_HOST` and
   `LX_ATOMIC_PORT` to the dedicated TLS broker and `LX_ATOMIC_CA`,
   `LX_ATOMIC_CERT` and `LX_ATOMIC_KEY` to absolute mounted file paths.
   Use a separate producer identity. Verify the certificate chain, hostname,
   key pairing and read permissions before enabling the check.
3. Set `LX_ATOMIC_TIMELINE_AUDIT=1` on those workers first, then on the site
   media and inference workers. The default is `0`. Keep it disabled unless
   site policy permits sharing relative frame cadence. A timing pattern can
   distinguish recordings even without an identifier.
4. Trigger a test job with synthetic media. Confirm that the site maintenance
   queue receives the video ID and the compute broker receives only a new
   UUID, the name `timeline_span` and unsigned relative ticks. No site task
   signature, video ID, model ID, file path, absolute timestamp or media
   belongs on the compute broker. Check the maintenance log for the result.
   Disable the flag on producers first to drain, then on maintenance workers.

The maintenance job reads up to the first 3,000 frame rows in frame order,
subtracts the minimum PTS and submits one sample. Missing ticks or fewer
than two rows stop locally. Rust checks strict ordering and returns the
span in stream ticks. The site compares it with the original endpoints.
Pending receipts are polled via Celery retries every ten seconds for up to
36 retries, retaining the UUID and expected span. A final `retry` or
`unresolvable` receipt produces a warning. A mismatched span fails the
maintenance job. Polling never resubmits the clinical task.

This optional check samples current rows when maintenance runs. It cannot
certify an entire recording or a specific historical generation. The
post-run signal is best effort. A worker crash or a failed site publication
can omit a check, and redelivery can duplicate a pure check. No clinical
transition depends on its result.

### Check one candidate before enrollment

Use the approved inventory name for any candidate. For gs-01, verify VPN
reachability and pin its SSH host key against an independent console fingerprint
before remote use. On the candidate, from a reviewed LuxNix checkout as an
unprivileged user with subordinate UID/GID ranges, run

```sh
host=gs-01
nix run ".#nixosConfigurations.${host}.config.services.luxnix.atomicCompute.preflightPackage"
```

This works with the consumer disabled. It checks the local hostname, rootless
Podman and cgroup v2 CPU, memory and PID controllers, then runs one networkless
`timeline_span` task from the immutable catalog. Expect `local_compute` to be
`passed`. No broker credentials, queue subscription or NixOS switch are needed.
Repeat as `lx-compute` after provisioning to check that account's delegation.
Hostname matching catches operator mistakes. SSH trust still requires the pin.

A pass covers only local execution. For gs-01, follow the
storage rollout gate in `systems/x86_64-linux/gs-01/storage-node-rollout.yml`
before switching the declared system. Keep hub balancing disabled. Verify the
archive encryption and restore evidence, release pins and storage identities
separately. Never use application Redis as the compute broker.

### Prepare the pool hosts

Provision a separate Redis endpoint for this pool, with plaintext TCP disabled,
client certificate authentication required, server hostname verification,
a compute-only trust boundary, restricted network access, no eviction and AOF
on verified encrypted storage. Use a distinct compute certificate and private
key per host and producer. Provision the private key for the `lx-compute` user
only. Never expose or repurpose the volatile loopback Redis instance on gs-02.
The pool module opens no ports and provisions no broker or keys.

Once that endpoint is available, merge these options into the existing group
mapping with the actual DNS name and provisioned files. No inventory is enabled
by this example. For a single host use `host_services`. Keep one slot per host
until foreground latency and memory headroom have been measured under load.

```yaml
group_services:
  luxnix.atomicCompute.enable: "true"
  luxnix.atomicCompute.brokerHost: '"compute.example.org"'
  luxnix.atomicCompute.brokerPort: 6380
  luxnix.atomicCompute.caFile: '"/run/compute/ca.pem"'
  luxnix.atomicCompute.certificateFile: '"/run/compute/cert.pem"'
  luxnix.atomicCompute.keyFile: '"/run/compute/key.pem"'
  luxnix.atomicCompute.slots: 1
```

The account uses a lingering user manager, subordinate UID/GID ranges and
rootless Podman. Check cgroup v2 CPU and memory delegation, client certificate
validity, private key permissions and network reachability on **each** host.
Review the generated configuration before switching. Inspect the
`lx-atomic-compute.service` user journal under `lx-compute`. Drain by stopping
the user service and allowing its warm shutdown to finish. Restart the user
unit after changing the catalog or certificates. Deploy the same catalog to
all consumers before publishing a new name. A worker with an older catalog
will reject that name.

### Optional Go coordination for a site pool

Use `services.luxnix.lxCluster` when operators need to see live worker
capacity and drain or resize consumers without a host rebuild. Without
agent enrollment the existing worker runs independently. No coordinator
is required for local annotation, Django, PostgreSQL, or site Celery queues.

One cluster covers one site, one isolated Redis broker and one compatible
Rust task catalog. Enroll the two servers as agents and choose one coordinator,
for example gs-02. A second site needs its own broker, trust boundary and
coordinator. This service does not exchange patient data, distribute
annotation assignments, or move GPU, inference or storage workloads.

**Enrollment.** Use a dedicated cluster CA. Give each agent a different
client certificate with exactly one DNS SAN equal to its enrolled lowercase
node ID. The coordinator certificate must identify the DNS name in
`agent.address`. Check the certificate chains, purposes, validity, key
pairings and service-user read permissions before rollout. Keep broker,
agent and coordinator keys separate. The coordinator receives systemd
credentials under a dynamic user. Agent credentials must be readable by
the rootless `lx-compute` account. Restrict the listener to the private
site network and explicitly allow only the enrolled hosts through the
firewall. The module opens no ports.

For example, merge these options into the existing group settings after
provisioning the real endpoints and paths. Keep the `atomicCompute` settings
above, including the slot count on each host. The default agent ID is the
host name.

```yaml
group_services:
  luxnix.lxCluster.siteId: '"wuerzburg"'
  luxnix.lxCluster.clusterId: '"atomic"'
  luxnix.lxCluster.leaseSeconds: 30
  luxnix.lxCluster.agent.enable: "true"
  luxnix.lxCluster.agent.heartbeatSeconds: 10
  luxnix.lxCluster.agent.address: '"gs-02.intern:8491"'
  luxnix.lxCluster.agent.caFile: '"/run/cluster/ca.pem"'
  luxnix.lxCluster.agent.certificateFile: '"/run/cluster/agent.pem"'
  luxnix.lxCluster.agent.keyFile: '"/run/cluster/agent.key"'
```

Add the coordinator role to gs-02 alone. Substitute its actual private
listen address. Here each enrollment permits up to two slots. A worker
with one local slot still receives at most one.

```yaml
host_services:
  luxnix.lxCluster.coordinator.enable: "true"
  luxnix.lxCluster.coordinator.address: '"gs-02.intern:8491"'
  luxnix.lxCluster.coordinator.members.gs-01: 2
  luxnix.lxCluster.coordinator.members.gs-02: 2
  luxnix.lxCluster.coordinator.caFile: '"/run/cluster/ca.pem"'
  luxnix.lxCluster.coordinator.certificateFile: '"/run/cluster/server.pem"'
  luxnix.lxCluster.coordinator.keyFile: '"/run/cluster/server.key"'
```

Use the reviewed Autoconf and deployment process. Start the coordinator
before the agents. Enroll **every** consumer of a managed broker. An
independent Celery consumer with broker credentials bypasses admission.
The coordinator only returns a bounded slot count and lease duration.
Nix fixes the executable, task catalog, broker, site and enrollment ceiling.
Celery assigns jobs to consumers with free slots. The Go service never
reserves a clinical job or sends commands over the network.

**Operations.** Run the following on the coordinator with administrative
access to its private Unix socket. HTTPS handles authenticated heartbeats
and optionally exposes metrics to a separately enrolled monitoring client.

```bash
lx-cluster status
lx-cluster limit gs-01 1
lx-cluster drain gs-02
lx-cluster check-drained gs-02
```

Run `check-drained NODE` until it exits successfully within the maintenance
window. Without a node it checks every enrolled agent in one snapshot.
Failure, timeout, an unknown identity or an offline agent blocks handoff.
A drain requires a fresh zero-slot report after the limit changed. The check
is a point-in-time observation. Serialize maintenance and resume operations
through one operator. Keep the drain in place through verification.

The coordinator stores limits in `limits.json` and session ownership in
`limits.json.owners` in its private systemd state directory. A local
exclusive lock prevents two servers from using that directory. A returning
owner can reconnect immediately after restart. A replacement waits for the
saved lease bound from startup while the previous owner remains unseen.
Health always requires a new report. On first upgrade from a version without
ownership records, drain and stop agents and wait out the previous lease.
Use this same procedure for state loss or rollback. Retain the state pair
together. Investigate damaged files or a site mismatch before restarting.
Run one coordinator per pool. Separate machines with independent state
directories cannot fence one another.

| Status | Meaning |
| --- | --- |
| `starting` | Awaiting a fresh Celery heartbeat from the local process. |
| `ready` / `busy` | Recent Celery activity reports show free slots or all slots occupied. |
| `draining` | A stop or resize is pending. The supervisor sends SIGTERM for Celery warm shutdown. |
| `drained` | The agent has reported the consumer stopped with a zero limit. |
| `incompatible` | The worker catalog differs from the coordinator's Nix store generation. Admission is closed. |
| `offline` | No current report. Other fields show the last observation. |

Celery emits a local capacity sample every two seconds. At each agent
heartbeat only the newest sample counts. A missing, invalid or seven-second-old
sample clears readiness and free slots on that report. Check `SampleHealthy`
before interpreting `Active`. A stalled worker can still have an agent lease.
The agent allows in-flight work to recover without forcing a restart. Use
`check-drained` for maintenance even when the ready count is zero.

Status is sampled, with no machine-wide GPU, storage or CPU utilization
claim. Each agent reports over TLS 1.3. Keep the same lease on both sides
and at least three heartbeat intervals per lease. A lost coordinator stops
new admissions immediately. Existing consumers begin warm shutdown when
their local leases expire. Queued work waits on the dedicated broker and
consumers automatically return after a fresh grant. The existing receipt
and retry semantics still apply. During upgrades drain old consumers first,
deploy matching catalogs, then resume. Restart affected services after
rotating credentials.

### Live-host procedure and production gate

Run `./feature-tracking/tracker.py check lx_cluster_live_acceptance` before
production coordination. A nonzero result blocks rollout. Inspect the
21 required drills in `feature-tracking/lx_cluster_live_acceptance.yaml`
for the fault, expected outcome and individual assessment. Local tests and
scrapes alone cannot establish live acceptance.

1. Obtain site approval for the exact hosts, failure window, isolated test
   dependencies and restoration plan. Pin revisions, processor digests,
   certificate validity windows, lease lengths, retry limits and recovery
   budgets. Record the healthy baseline and previous drain and capacity settings.
2. Use synthetic data and separate queues. Exercise admission on gs-01 and
   gs-02 with stateless work only. Exercise training on authorized staging
   application hosts against a disposable database, broker and artifact share.
   The Go admission lease and the database publication fence are independent.
3. Exercise one fault at a time. Capture timestamps, redacted task transitions,
   scrape deltas and artifact digests before, during and after recovery.
   Include the local playback and annotation check during isolation. Stop and
   restore immediately on unintended site impact or an exceeded budget.
4. Restore connectivity, credentials, worker versions and policy after each
   drill. Verify queue recovery, artifact integrity and local annotation again.
   Attach redacted evidence and the named assessor to each tracker criterion.
   Missing infrastructure or untested interfaces leave the criterion open.

### Prometheus collection

Both exports default off. Set
`services.luxnix.lxCluster.coordinator.metricsClient` to the sole DNS SAN of
a separate monitoring client certificate outside the worker roster. Scrape
`GET /metrics` over HTTPS on the existing coordinator port with the site CA,
matching server name, client certificate and protected key. Use fresh
connections when testing rotation. No additional listener or firewall rule
is needed.

| Coordinator series | Interpretation |
| --- | --- |
| `lx_cluster_nodes_registered` | Members with a fresh report, including incompatible and drained members |
| `lx_cluster_nodes_ready` | Healthy compatible members with a free slot |
| `lx_cluster_nodes_draining` | Pending shutdown or resize, excluding confirmed drains |
| `lx_cluster_worker_capacity` | Per-node policy limit, including offline members. This is a ceiling. |
| `lx_cluster_worker_active_jobs` | Active slots only when both the agent report and local Celery sample are healthy |
| `lx_cluster_heartbeat_age_seconds` | Age since the last accepted report, absent before first contact |
| `lx_cluster_lease_expirations_total` | Positive grants observed expiring since coordinator start, counted once even across delayed reports |

Only the configured member name appears as a label. Set pool and site labels
on scrape targets. Alert on scrape failure separately from zero ready capacity.

On an application host running an EndoReg build with
`endoreg_db.services.jobs.training_metrics`, enable
`services.luxnix.lxAnnotateLocal.runtime.monitoring.trainingMetrics` with
an existing access-controlled Prometheus node exporter and its textfile
collector enabled. The option sets `ENDOREG_TRAINING_METRICS=1` for the
application and workers. Pin and test the actual dependency builds. Older
lx-ai-core wheels can reject the `model` artifact kind even when the version
string matches the local checkout. Run the EndoReg modified-model test
against the exact packaged dependencies before rollout.

Every 30 seconds after the previous run,
`lx-annotate-training-metrics.service` atomically refreshes
`/run/lx-annotate-training-metrics/endoreg.prom`. Check the timer, unit
failures, `node_textfile_scrape_error` and missing or stale
`node_textfile_mtime_seconds` (over 120 seconds). Failed exports preserve
the last complete snapshot.

| Training series | Interpretation |
| --- | --- |
| `endoreg_training_jobs_pending` | Queued and retry-wait rows |
| `endoreg_training_jobs_running` | Rows in running state until completion or reconciliation |
| `endoreg_training_job_retries_total` | Committed retry schedules |
| `endoreg_training_stale_publications_rejected_total` | Completion writes refused by the database ownership fence |
| `endoreg_training_recovery_duration_seconds` | Wall time of the last successful recovery task including dispatch and enabled artifact reconciliation. Absent until observed. |
| `endoreg_training_artifact_verification_failures_total` | Rejected result or artifact validation and confirmed post-publication loss |

Database gauges cover the entire database. Deduplicate them across exporters
for the same database. Event counters use a private file under the EndoReg
runtime locks directory. Collect once per distinct root and require working
advisory locks and atomic rename for shared roots. Counters survive worker
restarts and reset when that state is removed. Writes are best effort and
can miss events on process loss or lock contention. Use database history
and digests for acceptance evidence. The exported text contains aggregate
numbers only. No job IDs, paths, credentials or clinical labels are included.

### Site acceptance and expansion

Record individual host fault drills in the
live coordination criteria in `feature-tracking/lx_cluster_live_acceptance.yaml`.
Reference those results from the mobility acceptance record in `feature-tracking/lx_annotate_cloud_workload_mobility.yaml`
with the storage and scaling results. Test on gs-01 and gs-02 with synthetic
inputs before adding hosts. Record pinned generations, node IDs, timings, queue depth, UUIDs and
receipt counts. Exclude credentials, patient data and session tokens.

1. **Enrollment.** Use a dedicated site trust chain, private broker and
   explicit member limits. Require zero grants for an unknown node, different
   site, wrong certificate identity or incompatible catalog. Verify both
   enrolled hosts process jobs. Drain one while the other completes a fresh
   batch. Repeat with the roles reversed. Require one final receipt per UUID
   and zero conflicting results, even on redelivery.
2. **Recovery.** Restart the coordinator during a live lease. Try a second
   session for the same node before expiry. Require refusal and a fresh
   report before counting capacity. Partition the coordinator for longer
   than a lease and observe warm shutdown. Confirm local reporting remains
   available. Restore connectivity and verify the backlog clears without
   manual resubmission. Record time to recovery against the site's agreed
   objective. Repeat with a broker restart and verify queued work survives.
3. **Storage handoff.** Drain affected nodes, verify the checks above and
   stop affected services through the existing maintenance workflow. For
   shared storage, check the entire pool and independently quiesce application
   writers, database jobs and unmanaged consumers. The pool cannot attest to
   their state. Follow [storage migration and recovery](boot-storage-migration.md)
   for backup, disk identity, recovery media and host-bound approval. On a
   disposable target interrupt migration, resume the same reviewed plan,
   verify restored hashes, mounts, access and application reads. Leave the
   drain active on any failure. After verification start the agent, confirm
   the drain again, then run `lx-cluster resume NODE` or restore the previous
   numeric limit. Confirm a fresh synthetic job succeeds.
4. **Expansion.** Add one enrolled identity at a time inside the same site.
   Repeat the isolation and recovery drills at target concurrency. Compare
   queue latency, throughput and recovery time with the two-host baseline
   and stop expansion if any site objective fails. Keep other institutions
   on independent coordinators, brokers and trust roots. Cross-site exchange
   requires separate authorization. Clinical work stays in EndoReg.

### Add a task

Add `packages/atomic-compute/tasks/<name>.rs` with
`pub fn run(values: &[u64]) -> super::Outcome` and task-specific tests.
Use `timeline_span.rs` as the example. The basename is the registry key.
Start with a lowercase ASCII letter, then use lowercase letters, digits or
underscores, up to 63 characters. The build discovers each file, runs Rust
tests and creates a separate static processor root filesystem. No queue
mapping, image tag or caller-supplied command is needed. Keep handlers pure,
bounded and independent of clinical data. Inputs are limited to 4,096 values
and 65,536 bytes of space-separated ASCII. Introduce a new protocol version
for incompatible input or outcome changes.

This follows the named, late-acknowledged tasks in EndoReg's `tasks.py`
and separates execution from queue selection as in `services/jobs/heavy_jobs.py`.
EndoReg still owns the durable Rust import stack, its leases and all clinical
transitions. Never enqueue those jobs on this stateless pool.

### Local verification

From LuxNix with the LX-Annotate development environment, rootless Podman,
OpenSSL and Redis with TLS support available, run the following. The test
generates short-lived credentials and a loopback-only broker, runs local
workers, kills a disposable prefork child during processing and verifies
redelivery, duplicate suppression, drain, permanent failure and retry limits.
The additional Go phase tests live resizing, a drain during a real job,
persistent limits across restart, lease expiry and recovery. It also pauses
the Celery parent while the agent remains online and verifies that readiness
and active-job samples disappear and recover on resume. The test
does not connect to either server.

```bash
nix eval --offline --impure --json --file tests/atomic-compute/hosts.nix
cluster=$(nix build .#lx-cluster --no-link --print-out-paths)
roots=$(nix build .#atomic-compute --no-link --print-out-paths)
runtime=$(nix build --no-link --print-out-paths --impure --expr '
  let f = builtins.getFlake ("git+file://" + toString ./.);
  in f.inputs.nixpkgs.legacyPackages.x86_64-linux.python3.withPackages
    (ps: [ ps.celery ps.redis ])')
lx=/home/admin/dev/lx-annotate
"$lx/.devenv/state/venv/bin/python" tests/atomic-compute/pool.py "$lx" "$roots" "$runtime/bin/python" "$cluster/bin/lx-cluster"
```

Before releasing EndoReg, run the training contract against the sibling
checkouts in the EndoReg development shell. Verify the source paths so an
installed wheel cannot accidentally satisfy the test. The 0.0.5 release
of lx-ai-core includes the `model` artifact kind.

```bash
cd /home/admin/endoreg-db
(
  set -e
  export PYTHONPATH=/home/admin/lx-ai-core/src:/home/admin/lx-anonymizer
  .devenv/state/venv/bin/python - <<'PYTHON'
from importlib.util import find_spec
from pathlib import Path
from lx_ai_core.training import TrainingArtifactKind

for name, root in (("lx_ai_core", "/home/admin/lx-ai-core/src"),
                   ("lx_anonymizer", "/home/admin/lx-anonymizer"),
                   ("endoreg_db", "/home/admin/endoreg-db")):
    source = Path(find_spec(name).origin).resolve()
    if not source.is_relative_to(root):
        raise SystemExit(f"Unexpected {name} source: {source}")
if TrainingArtifactKind.MODEL.value != "model":
    raise SystemExit("Incompatible artifact catalog")
PYTHON
  .devenv/state/venv/bin/pyright endoreg_db/services/jobs/model_training_jobs.py endoreg_db/tasks.py
  RUN_VIDEO_TESTS=true .devenv/state/venv/bin/pytest -n 0 tests/services/test_model_training_jobs{,_unit}.py
)
```

For cross-machine acceptance use a reviewed application image and actual
compute credentials. Submit a batch of non-clinical ticks, correlate UUIDs
with both host journals, drain each consumer in turn and check the remaining
worker completes fresh jobs. Test broker recovery and visibility-timeout
recovery separately before relying on the pool.
