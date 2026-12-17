# Infrastructure and Application State Boundary

This contract separates durable host-infrastructure state in LuxNix from
durable application and compute-job state in EndoReg DB. Acceptance criteria
and evidence live only in
`feature-tracking/durable_infrastructure_state.yaml`.
The application side of the contract is the "Boundary to Host Infrastructure
and Cluster Coordination" section of `docs/endoreg_db_state_management.md` in
the endoreg-db repository.

**Rule:** a recovery mechanism must not depend on the component it recovers.

## Ownership

| Component | Owns | Must not own |
| --- | --- | --- |
| Nix and Autoconf | Package pins, desired configuration, deployment policy | Mutable operation progress |
| LuxNix storage and boot tooling (`lx_administration/storage`) | Local infrastructure operations, recovery progress, maintenance receipts | Application jobs, patient data |
| `lx-cluster` (Go) | Node enrollment, admission slot leases, drain and capacity limits | Job claims, retries, completion, publication |
| EndoReg DB over PostgreSQL | Jobs, attempts, leases, fencing tokens, reconciliation, artifacts, clinical data | Host infrastructure recovery |
| `endoreg_rust_backend` | In-process pure reducers, cryptography, staging helpers | Database writes, daemons |
| Celery workers | Execution under an EndoReg-issued attempt fence | Independent job lifecycle authority |

Neither `lx-cluster` nor any infrastructure tool receives database credentials
to change application state. If one later needs to act on application jobs, it
uses the typed intent API that EndoReg DB tracks under
`LongRunningServiceStateMachines.yml/typed_control_api`. That API does not exist
yet, and no current workflow requires it.

## Existing durable infrastructure state

LuxNix already persists infrastructure progress without PostgreSQL. Any new
journal must consolidate these records or justify its separation; it must not
add a parallel one.

| Record | Location | Writer |
| --- | --- | --- |
| Boot-storage setup journals | `boot_storage.state_root/<host>` | `boot-storage-setup` |
| Boot migration progress | `progress.json` on the recovery drive | `lx_administration/storage/boot_migration.py` |
| Migration stage record with a typed transition table | `lifecycle.json` | `lx_administration/storage/migration_lifecycle.py` |
| In-place consolidation state | `/var/lib/luxnix-in-place` | `lx_administration/storage/in_place.py` |
| Provisioning receipts and unit override backups | `/var/lib/luxnix-storage-overrides` | `lx_administration/storage/operator_migration.py` |
| Coordinator limits and session ownership | `limits.json`, `limits.json.owners` in the private systemd state directory | `lx-cluster` coordinator |

`lx_administration/storage/cutover.py:atomic_json` is the shared writer. It
synchronizes the file, replaces the target, and synchronizes the parent
directory. Replacement suits mutable progress records. Immutable receipts need
publication without replacement. Its fixed `.pending` name also requires an
exclusive writer lock.

## Durable record requirements

A record on which recovery depends must:

1. synchronize file content before publication;
2. publish immutable receipts without replacing an existing name;
3. synchronize the parent directory after publication;
4. hold one exclusive writer lock per journal directory;
5. carry a `schema_version` and reject unknown versions;
6. recover interrupted publications without deleting published records;
7. be verified on the deployed filesystems (encrypted btrfs root and the
   `luxnix-app-storage` volume), not only on a developer workstation.

A recorded stage is history, never proof of disk state. Recovery inspects
interrupted external effects before repeating them.

### `endoreg_atomic_stage` is not a journal

The endoreg-db crate `rust/endoreg_atomic_stage` is a temporary handoff stage
for the hub gateway. It synchronizes content and the parent directory and
publishes without replacement. However:

- `StageDirectory::open` deletes every `hub-*` file in its root, including
  published files, at each startup;
- dropping a `StagedFile` deletes the published file;
- the lock name, file prefix, permission modes and log events are gateway
  specific, and it depends on `endoreg-crypto` and `tokio`;
- it has no schema versioning and is `GPL-3.0-only` with `publish = false`.

Reuse its techniques, not the crate. Consider SQLite only when one transaction
must update several local operation records or reserve resources atomically.

## Pre-unlock data isolation

A journal that is readable before encrypted storage is unlocked holds only
operation identifiers, phases and sanitized receipts. It holds no patient data,
media, sensitive metadata, keys, credentials, command arguments, environment
variables, job payloads or application identifiers. Detailed operation
information stays on encrypted storage.

## PostgreSQL storage dependency

At the current revision, `systems/x86_64-linux/gs-01/default.nix` and
`systems/x86_64-linux/gs-02/default.nix` bind `/var/lib/postgresql` onto the
`luxnix-app-storage` volume, and operator-unlocked storage guards PostgreSQL
with `RequiresMountsFor`, `BindsTo` and `AssertPathIsMountPoint`. Hosts with an
encrypted root keep PostgreSQL behind the root unlock. In both layouts
PostgreSQL is unavailable until storage recovery succeeds, so storage recovery
must not depend on it.

Confirm the deployed state on each host with read-only commands:

```bash
pgdata="$(sudo -u postgres psql -XAt -d postgres -c 'SHOW data_directory;')"
sudo findmnt -T "$pgdata" -o TARGET,SOURCE,FSTYPE,OPTIONS
lsblk -o NAME,TYPE,FSTYPE,MOUNTPOINTS
systemctl show postgresql.service -p RequiresMountsFor -p BindsTo -p After
```

## Signals and execution

These signals are independent and must not be conflated:

| Signal | Meaning |
| --- | --- |
| `lx-cluster` heartbeat | The node is reachable and reports Celery slots. |
| `lx-cluster` admission lease | The consumer may accept new Celery deliveries. |
| EndoReg attempt heartbeat | A worker still owns an attempt fence. |
| Training progress | Computation advances. |
| GPU admission check | Local hardware permits execution at admission time. |
| Artifact verification | Published output matches its recorded checksum. |

Execution requires all three of: an `lx-cluster` admission lease, local host
readiness (no maintenance or drain, storage mounted), and EndoReg admission with
a valid attempt fence. A free-slot report is not an execution permit.

When `lx-cluster` loses a node, it stops admissions to that node. Celery
consumers warm-shut down when their local admission lease expires, so running
tasks finish. Only EndoReg DB marks an attempt `lost` after its database lease
expires and decides whether to retry. A node may lose the coordinator yet keep
a valid attempt through its PostgreSQL connection.

The EndoReg GPU check is a point-in-time snapshot. If concurrent admissions can
compete for one GPU, the snapshot alone cannot prevent overcommit; that needs
serialization or a reservation in the admitting service.
