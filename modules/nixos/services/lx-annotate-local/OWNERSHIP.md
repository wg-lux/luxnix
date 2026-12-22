# LX-Annotate ownership: LuxNix versus the application wheel

The reviewed LX-Annotate wheel is the primary production artifact. Application
behavior belongs in installed LX-Annotate commands; host provisioning, storage,
secret delivery and systemd integration belong in LuxNix. This guide maps each
concern to its owner, lists application behavior still embedded in OS
configuration, and defines the evidence required before an OS implementation
may be deleted. It is release-independent: facts about a specific wheel belong
in the release change and its tests, not here.

## Conventions

- `L/` means this LuxNix repository. `A/` means an LX-Annotate application
  source checkout. Source references describe ownership, not release proof:
  only the installed, digest-bound wheel is evidence of what runs in production.
- Start in each repository's `structure.yml` and `AGENTS.md`. Relevant
  application manifests are `A/lx_annotate/structure.yml`,
  `A/lx_annotate/hub/structure.yml`, `A/lx_annotate_assets/structure.yml`,
  `A/nix/structure.yml` and `A/tests/structure.yml`.
- Application layering: shared clinical models, encrypted storage and
  filesystem operations belong to `endoreg_db`; knowledge-base schemas and
  registry operations belong to `lx_dtypes`. LX-Annotate exposes and composes
  those APIs and must not copy them. LuxNix must not reimplement any of them.

## Storage boundary

LuxNix owns disk encryption, unlock credentials, mount identity and startup
ordering through `luxnix.storage.operatorUnlocked`. LX-Annotate consumes the
provided runtime directory and application key file under any supported storage
layout; it neither opens devices nor selects a layout. Application-level file
encryption and key validation remain application responsibilities, and every
migration must preserve the existing key.

## Selecting a release

### Image staging target

The application now provides one Nix image release workflow, documented in its
`container/README.md`: `nix run .#image-release -- /absolute/new-release`.
It builds from a clean Git revision and emits `release.json` only after image
acceptance passes. The archive SHA-256 and image configuration ID are distinct
pins; neither is a registry manifest digest.

[image-staging.nix](image-staging.nix) is a separately imported, disabled-by-default
NixOS target for that CPU image. It does not change `runtime.mode` or a host pin.
It requires an existing numeric service identity, isolated encrypted staging
storage, a host-owned storage preflight executable, a systemd environment file,
explicit variable names to forward, and read-only secret mounts. Never import a
production environment file into staging without reviewing its database, broker
and storage destinations. The module refuses coexistence with the existing
application service and unsupported hub/GPU profiles.

Root supervises Podman; the application runs with the configured non-root UID,
GID and supplementary secret groups. Separate image-load and preparation units
verify the archive, migrate, verify storage and publish static assets before the
loopback-only web unit starts. Host TLS/Nginx, PostgreSQL, Redis, encrypted mounts
and secret delivery remain external responsibilities. This staging target does
not yet replace workers, recovery, the hub authentication bridge or GPU services.
Evaluation tests cannot establish these runtime or migration/rollback contracts;
they remain gates before selecting and activating a named staging host.

Run `python -m pytest -q tests/lx-annotate/test_image_staging_contract.py` for
module evaluation. Setting `LX_NIX_IMAGE` to a loaded full image ID also enables
the rootless UID/GID, supplementary-group and read-only secret-mount probe.
The explicit `tests/lx-annotate/image-staging-vm.nix` test takes `archive`,
`archiveSha256` and `imageId` arguments from the reviewed release bundle. It
exercises disposable encrypted storage, PostgreSQL, preparation, web startup
and shutdown; it never selects a fleet host. VM execution remains unverified:
the local attempt stopped with filesystem exhaustion during Nix staging.

For another long-running application, the [protected application template](../../../../docs/deploying-services-lx-annotate-style.md#run-an-application-on-encrypted-raid-storage) reuses the host storage guard and NixOS OCI service lifecycle.

### TestPyPI wheel staging

Import the [wheel staging overlay](../../../../tests/lx-annotate/wheel-staging-profile.nix)
into the base LuxNix profile of a disposable NixOS machine named
`lx-annotate-wheel-staging`. Enable the existing LX-Annotate service and provision
the local PostgreSQL role with `roles.postgres.default.defaultDbName =
"lx_annotate_stage"` so it creates the matching application database and user.
Use the local Redis broker. Supply staging-only database, Django signing,
OpenID Connect and encryption credential files through the existing service
settings. Supply the identity salt through the normal staging secret provider.
Configure the `lx-annotate-wheel-staging` LUKS device at `/var/lib/lx-annotate-wheel-staging/data`. Use synthetic inputs and
allow workload traffic only on the staging network. The existing wheel, web,
and worker units remain responsible for runtime preparation and execution.

Pass the TestPyPI application wheel selected by the application's published
release evidence as `wheelPath`. Supply the complete reviewed dependency
wheelhouse as `wheelhousePath`. Verify the downloaded application SHA-256
against the release evidence and bind both inputs to immutable artifact paths.
Runtime wheel preparation uses the offline wheelhouse. Record the installed
versions and digests before running the mixed workload.

Run `nix eval --impure --json --file tests/lx-annotate/wheel-staging-contract.nix`
to check the overlay's admission rules. Boot and workload evidence belong in
the [environment lifecycle feature](../../../../feature-tracking/lx_annotate_environment_lifecycle_audit.yaml).

### Existing wheel hosts

The release is selected only through `runtime.wheelPath` in
[options/runtime.nix](options/runtime.nix). The wheel filename supplies the
read-only `runtime.packageVersion` used by the installer and shared service
environment. In repo mode, the version comes from `runtime.package`. To change
the wheel release:

1. Take the wheel's exact download URL from the package index (for PyPI, the
   "Download files" page or `https://pypi.org/pypi/lx-annotate/<version>/json`).
   The URL path contains a per-file hash directory, so it cannot be derived by
   substituting a version into a previous URL.
2. Compute the SRI hash of that exact file:

   ```bash
   nix hash convert --hash-algo sha256 --to sri "$(nix-prefetch-url '<wheel-url>')"
   ```

3. Update the `fetchurl` `url` and `hash` of `runtime.wheelPath` together, then
   run the release parity checks below against the new artifact.

Dependency rules that apply to every release:

- Dependencies follow the selected wheel's `Requires-Dist` metadata, generated
  from the application's `pyproject.toml`. No separate YAML dependency catalog,
  source archive or independent flake input may supply runtime versions.
- With `runtime.wheelhousePath = null` (the default), runtime preparation waits
  for `network-online.target` and pip resolves and downloads dependencies using
  the persistent pip cache. An explicit wheelhouse enables offline installation
  with `--no-index --find-links`; it must contain every required dependency and
  any configured `runtime.wheelDependencyOverrides`.
- The downgrade guard admits the resolver plan and rejects protected-package
  downgrades before installation.
- The runtime stamp binds the application digest, interpreter, wheelhouse
  contents, overrides and installer revision. Default online resolution does not
  produce a complete hashed transitive lock; account for that when assessing
  reproducibility.
- A development checkout of the application or its backend is implementation
  context only. Its lock file is not a deployment lock, and neither a checkout
  nor a successful host deployment identifies the exact deployed dependency
  closure.
- Command presence in a wheel is not sufficient to delete an OS
  implementation; behavior parity must be demonstrated against that wheel.

## Wheel deployment files to read first

| Concern | LuxNix sources | Application and release sources | Implementation direction |
| --- | --- | --- | --- |
| Artifact selection | [options/runtime.nix](options/runtime.nix), [runtime-context.nix](runtime-context.nix), `L/flake.nix` and `L/flake.lock` | `A/pyproject.toml`, `A/uv.lock`, `A/package.nix`, `A/flake.nix` | Keep wheel URL and digest as the production release selection. Do not add an independent backend input to provide runtime version metadata. The upstream flake remains the Nix module and package provider. |
| Installation and executable surface | [config.nix](config.nix): `lx_annotate_wheel_ensure`, `wheelRuntimePackage`, `make_entrypoint`; [subservices/lx-annotate-wheel-runtime.nix](subservices/lx-annotate-wheel-runtime.nix) | `A/lx_annotate/cli.py`, `A/pyproject.toml` `[project.scripts]`, `A/deployment_example/deploy.sh` | The wrapper exposes the core commands, the packaged operational commands and `lx-annotate-check-static` through one prepared runtime. Unit adoption still requires behavior parity against the selected wheel. |
| Installation safety | [scripts/wheel-downgrade-guard.py](scripts/wheel-downgrade-guard.py), [scripts/wheel-python-repair.py](scripts/wheel-python-repair.py), installer in `config.nix` | `A/lx_annotate/management/commands/check_migration_compatibility.py`, `A/lx_annotate/management/commands/repair_legacy_migration_history.py` | Preserve metadata admission, protected-dependency downgrade rejection, resolver constraints, locking, failure stamps and Python ABI checks. Deployment tooling installs the application; application commands own database compatibility checks. |
| Build and installed-artifact evidence | [scripts/wheel-static-check.py](scripts/wheel-static-check.py); release manifests under `L/release-artifacts/lx-annotate/` are historical only | `A/.github/workflows/ci-cd.yml`, `A/.github/workflows/wheel-testpypi.yml`, `A/lx_annotate_assets/__init__.py`, `A/docs/guides/asset-deployment.md` | Test operational commands against the installed wheel beside the release smoke tests. Record the tested wheel digest and resolved dependency versions; source-tree tests alone are insufficient. |
| Configuration and host adaptation | [scripts/env.nix](scripts/env.nix), [runtime-context.nix](runtime-context.nix), [subservices/lx-annotate-runtime-env.nix](subservices/lx-annotate-runtime-env.nix), `L/modules/nixos/roles/endoreg-client/lx-annotate.nix` | `A/secretspec.toml`, `A/lx_annotate/settings/config.py`, `A/lx_annotate/settings/settings_base.py`, `A/nix/runtime-environment.nix` | Application settings own parsing and defaults. Pass host policy, roots and secret-file handles once; keep the shared environment used by units and maintenance commands until replacement parity is demonstrated. |
| Core services and scheduling | [worker.nix](worker.nix), [worker-pools.nix](worker-pools.nix), [Workers.md](Workers.md), `subservices/` | `A/nix/module.nix`, `A/nix/runtime-environment.nix`, `A/nix/tests/resource_priority_test.nix` | Consolidate reusable Nix unit definitions separately from moving Python behavior. Moving shell from LuxNix into upstream `nix/module.nix` does not put a feature in the wheel. |

Wheel mode is the production default. Prioritizing it means completing the
installed command surface, removing checkout-dependent runtime behavior and
making one preparation service responsible for installation. Inventory the
existing `ensure_wheel_runtime_installed` calls before removing any: every web,
worker, maintenance and one-shot entry must still depend on a prepared runtime.
Do not replace this with a mandatory source-built Nix package; an immutable
wheel-derived environment is a separate deployment improvement.

## Existing wheel functionality to integrate

### Recovery

- OS implementation: [scripts.nix](scripts.nix), `runLocalDataRecoveryScript`;
  [subservices/lx-annotate-data-recovery.nix](subservices/lx-annotate-data-recovery.nix).
- Application implementation: `A/lx_annotate/cli.py:recover_data`,
  `A/lx_annotate/management/commands/recover_runtime_data.py`,
  `A/lx_annotate/services/runtime_recovery.py`,
  `A/lx_annotate/management/commands/repair_managed_payloads.py`.
- Interface: `lx-annotate-recover-data --target PATH --state-file PATH`, repeated
  `--source PATH`, and explicit force/repair controls. Pass existing state and
  marker locations so one-time recovery is not rerun after an upgrade.
- Confirm that the selected wheel runs `check_migration_compatibility` before
  `migrate`. Replacement additionally requires installed-artifact parity for
  legacy marker/state reuse, interrupted copy, retries, repair gates and
  retained originals. The generated recovery stays until that contract is
  proven.
- Mount access, unit ordering, service identity and legacy-root policy stay in
  LuxNix. Recovery/repair eligibility, state publication and structured events
  belong in the application service using backend atomic wrappers.

### Hub node provisioning

- LuxNix generates topology JSON with secret-file handles and invokes
  `lx-annotate-provision-hub-nodes --require-existing-centers --config PATH`.
  It must not carry its own provisioning implementation.
- The wheel owns validation and the transaction through
  `lx_annotate/hub/node_provisioning.py` and its management command.
- `L/tests/lx-annotate/test_installed_node_provisioning.py` installs the
  digest-bound wheel outside source checkouts and covers camelCase inputs,
  existing-center rejection, repeat idempotence, secret rotation and rollback
  after a later failure, using real SQLite transactions and lightweight domain
  API models. This is application-command parity, not the backend's full
  PostgreSQL suite.

### Acceptance and static assets

- OS implementations: [subservices/lx-annotate-preflight.nix](subservices/lx-annotate-preflight.nix),
  [subservices/lx-annotate-acceptance.nix](subservices/lx-annotate-acceptance.nix),
  [scripts/acceptance-static.nix](scripts/acceptance-static.nix),
  [scripts/wheel-static-check.py](scripts/wheel-static-check.py) and
  `config.nix:lx_annotate_wheel_sync_static`.
- Application implementations:
  `A/lx_annotate/management/commands/runtime_acceptance.py`,
  `A/lx_annotate/management/commands/verify_encrypted_storage.py`,
  `A/lx_annotate_assets/__init__.py`, `A/lx_annotate/checks.py`.
- Compare `lx-annotate-acceptance --static-root PATH` with both OS units.
  Preserve migration compatibility checking; packaged acceptance also checks
  HLS readiness, so account for startup ordering before enabling it at boot.
- Consolidate Vite validation into the standalone assets package. Preserve
  pre-install rejection of invalid wheels, including the OS checker's
  central-runtime-path contract; a post-install CLI alone is not equivalent.
- Live HTTPS/TLS probes, required-worker activity checks, Nginx serving paths
  and host permissions stay in LuxNix.

### Storage relief and terminology

- Storage relief: `config.nix:emergencyStorageReliefScript` and
  [scripts/storage-relief.nix](scripts/storage-relief.nix) delegate the domain
  operation to `lx-annotate-manage emergency_storage_relief`;
  `A/lx_annotate/cli.py:storage_relief` is the packaged console adapter. Reuse
  the backend command; external mount/UUID validation stays in LuxNix.
- Terminology: [subservices/lx-dtypes-kb-bootstrap.nix](subservices/lx-dtypes-kb-bootstrap.nix)
  orders the upstream module's dependency-provided `lx-dtypes-kb-registry
  bootstrap` after wheel preparation. Read `A/nix/module.nix` and
  `A/docs/guides/terminology-delivery.md`. Consolidate remaining registry path
  defaults without recreating registry logic in LX-Annotate.

## Application behavior still embedded in OS configuration

These are extraction work units, not permission to delete existing safeguards.
Command names marked as examples are proposals, not installed interfaces.

| Work unit | Implementation to extract | Application destination or existing API | Required behavior and host residue |
| --- | --- | --- | --- |
| SAP drop handling | `config.nix:sapImportServiceScript`; duplicated `A/nix/module.nix:sapImportScript`; [subservices/lx-annotate-sap-import.nix](subservices/lx-annotate-sap-import.nix) | Extend `A/lx_annotate/cli.py:import_sap` through an application service; the command currently converts one input through `import_sap_is_h_zip`. | Package stable-file detection, collision handling, conversion, processed/failed transitions and retry policy. LuxNix keeps path/timer triggers and directory grants. Test incomplete ZIPs, concurrent arrivals, repeated runs and failure moves. |
| Legacy duplicate cleanup | `config.nix:dataCleanupScript`, `move_duplicate_tree`; [subservices/lx-annotate-data-cleanup.nix](subservices/lx-annotate-data-cleanup.nix) | A typed cleanup service near `A/lx_annotate/services/runtime_recovery.py`, composing backend filesystem APIs. | Move duplicate eligibility, archive collision rules, move/delete operations and audit events. Preserve ciphertext handling and active-root exclusion. LuxNix keeps persisting-mount validation and scheduling. Hub-export cleanup has different semantics and is not a drop-in replacement. |
| Hub backup | [scripts/hub-backup.nix](scripts/hub-backup.nix): `runLocalHubBackupScript`; [subservices/lx-annotate-hub-backup.nix](subservices/lx-annotate-hub-backup.nix) | An application service with a thin command (example: `lx-annotate-hub-backup`); `A/docs/guides/secure-backup-disaster-recovery.md` is the contract reference. | Preserve pending snapshots, verified checksums/manifests, free-space reserves, the database/media publication boundary, an atomic latest pointer and retention. Database dump creation, credential delivery and the mounted destination stay in LuxNix. Test interrupted publication and restore integrity. |
| Authentication route policy | [scripts/hub-oidc-entrypoint.py](scripts/hub-oidc-entrypoint.py) preserves both native node-authenticated transfer routes and refuses overlap with public prefixes. Only legacy backends use the browser redirect exception. No global `sitecustomize` or policy `PYTHONPATH` injection is permitted. | `A/lx_annotate/settings/settings_base.py`, `A/lx_annotate/urls.py`, `A/lx_annotate/api_urls.py`; coordinate with the backend middleware owner. | Replace the compatibility bridge only with a released application/backend contract (for example native `NODE_AUTHENTICATED_PATH_PREFIXES`) proven against the installed artifact for route, method, transfer authentication and mTLS. Non-wheel hub transfers are rejected until that contract exists. Test permitted and rejected route/method combinations before removing the bridge. |
| HLS dispatch policy | [scripts.nix](scripts.nix): `runLocalHlsMaterializationScript`; [subservices/lx-annotate-hls-materialization.nix](subservices/lx-annotate-hls-materialization.nix), [subservices/lx-annotate-hls-backfill.nix](subservices/lx-annotate-hls-backfill.nix) | A thin LX-Annotate adapter over the backend `materialize_video_hls` and `migrate_media_storage` commands. | Keep processed-before-raw ordering, queued execution, artifact validation and rejection of unsafe force/inline operation in the application contract. LuxNix supplies the unit, timer and resources. Do not duplicate backend materialization algorithms. |
| Runtime and key validation | [scripts.nix](scripts.nix): `runLocalMasterKeyCheckScript`; `config.nix:hubEnvelopeKeyPreflightScript`; [runtime-context.nix](runtime-context.nix), [scripts/env.nix](scripts/env.nix) | `A/lx_annotate/settings/settings_base.py`, `A/lx_annotate/checks.py`, `A/lx_annotate/management/commands/verify_encrypted_storage.py`; backend runtime-path and cryptographic validators. | Centralize path, default and cryptographic interpretation in the application. Secret provisioning, host-specific owner/group checks and mount/device identity stay at the OS boundary. Application startup must still reject missing, malformed or unusable keys. |
| Worker and monitoring contracts | `config.nix:workerConfigs`, `monitoringConfig`, `ffmpegStreamThrottleScript`; [worker.nix](worker.nix), [worker-pools.nix](worker-pools.nix) | `A/lx_annotate/celery.py`, `A/lx_annotate/monitoring/contracts.py`, `A/lx_annotate/monitoring/service.py`, `A/nix/module.nix` | The application owns task/queue semantics and health interpretation. The OS owns concrete unit names, CPU/memory/GPU budgets and cgroup controls. Preserve web priority and aggregate background limits; do not move privileged `systemctl` operations into web code. |

## Verification files to carry into implementation

| Area | LuxNix regression references | LX-Annotate regression references |
| --- | --- | --- |
| Installation and dependency authority | `L/tests/lx-annotate/test_lx_annotate_wheel_runtime_install.py`, `test_wheel_downgrade_guard.py`, `test_lx_annotate_nix_eval_contract.py` | `A/tests/system/test_migration_compatibility.py`, `A/tests/system/test_migration_history_safety.py`, `A/.github/workflows/wheel-testpypi.yml` |
| Operational command parity | `L/tests/lx-annotate/test_lx_annotate_data_recovery_repair_gate.py`, `test_installed_node_provisioning.py`, `test_lx_annotate_nix_eval_contract.py` | `A/tests/system/test_operational_commands.py`, `A/tests/system/test_operational_command_boundaries.py`, `A/tests/system/test_center_node_provisioning.py`, `A/tests/storage/test_data_dir_migration.py` |
| Static and acceptance | `L/tests/lx-annotate/test_wheel_static_check.py`, `test_lx_annotate_static_acceptance.py` | `A/tests/system/test_static_assets_contract.py`, `A/tests/system/test_operational_commands.py` |
| Storage and backup | `L/tests/lx-annotate/test_persisting_storage_contract.py`, `test_encrypted_data_mount.py`; `L/tests/nixtest/lx_annotate_hub_backup_vm_test.nix` | `A/tests/hub/test_storage_recovery.py`, `A/tests/storage/test_data_dir_migration.py`; add command-level backup and legacy-cleanup tests beside their new owners |
| Intake and environment | `L/tests/lx-annotate/test_lx_annotate_nix_eval_contract.py`, `test_lx_annotate_terminology_contract.py` | `A/tests/ingestion/test_packaged_watcher_acceptance.py`, `A/tests/system/test_secretspec_environment_contract.py`, `A/tests/system/test_environment_checks.py` |
| HLS, workers and monitoring | `L/tests/lx-annotate/test_hls_startup_ordering.py`, `test_lx_annotate_worker_shape.py`, `test_lx_annotate_monitoring_contract.py` | `A/tests/system/test_admin_monitoring.py`, `A/tests/system/test_production_celery_redis_recovery.py`, `A/nix/tests/resource_priority_test.nix` |

## Implementation order and acceptance criteria

1. Complete the wheel executable surface and release smoke tests. Keep
   `runtime.mode = "wheel"` as the production default, with an explicit
   supported package-mode boundary. Do not add a second installer or
   dependency-version map.
2. Close parity gaps in existing packaged commands, then replace generated
   recovery, provisioning and application-acceptance implementations one at a
   time. Delete superseded code in the same change that adopts its new owner.
3. Extract SAP orchestration, legacy cleanup and backup as application services
   with thin CLI adapters. Resolve authentication policy with the backend owner.
4. Consolidate application configuration and queue contracts; reduce repeated
   core unit definitions through the upstream Nix module. Keep fleet policy in
   inventory. Retire repo-mode and checkout-specific paths only after their
   remaining consumers have a tested wheel replacement.
5. Build the release wheel and install it in an isolated environment from an
   unrelated working directory. Verify entry points, installed dependency
   metadata and packaged assets, then exercise operations against disposable
   data and a disposable database. No development checkout may satisfy imports.
6. Run the affected LuxNix regression files and NixOS integration/VM checks.
   Preserve missing-mount/key failure, downgrade rejection, interrupted-install
   behavior, migration compatibility, mTLS and encrypted storage. Compare the
   effective units and environment before and after; deployment is a separate
   step.

Successful extraction reduces independently maintained application algorithms,
defaults and schemas. Moving a script to another Nix file, adding a parallel CLI
implementation, or accepting a wrapper that still imports a checkout does not
meet that criterion. Entry-point inventories and source inspection are not
execution or production-readiness evidence.

## Reproducing release-specific parity

Set `LX_ANNOTATE_PARITY_WHEEL` to the realized wheel selected by
`runtime.wheelPath`, then run the installed-artifact lane with the framework
versions that wheel requires (read them from its `Requires-Dist` metadata):

```bash
uv run --with 'django==<pinned>' --with 'celery==<pinned>' --with 'pydantic==<pinned>' \
  pytest -q tests/lx-annotate/test_installed_node_provisioning.py
```

The lane fails if the supplied wheel's digest differs from the selected one;
ordinary test discovery skips it when no artifact is supplied. Parity evidence
is valid only for the digest it was produced against, so rerun it for every
release change.

## Related references

[LuxNix deployment guide](../../../../docs/deployment-guide.md),
[service deployment](../../../../docs/deploying-services-lx-annotate-style.md),
[database ownership](../../../../docs/database-ownership.md),
`A/docs/guides/deployment-strategy.md`, `A/docs/guides/wheel-deployment.md` and
`A/feature-tracking/DeploymentSourceHygiene.yml`. Readiness is tracked in the
existing feature trackers; this document is not a tracker.
