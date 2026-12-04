# Unmigrated hosts: legacy storage until boot-LUKS

The fleet target is [boot LUKS](boot-storage-migration.md), with in-place root
encryption replacing the previous repartition-and-restore direction. This page is
only for hosts that still run the older layout. It covers operating and
recovering them until their migration is verified, then it stops applying. It is not
an installation, enrollment or provisioning path.

## Supported direction and retained recovery tools

| Task | Intended result | What must remain available |
| --- | --- | --- |
| Set up a host with an existing root filesystem | Encrypt root in place without creating application or secrets partitions/loop containers; retain application-level encryption inside root | Root conversion, boot unlock, credential escrow and recovery verification |
| Enable server Vault and preserve migration credentials | Use the central Vault on gs-02; save and verify recovery credentials before root conversion and keep gs-02 reachable during maintenance | Vault enrollment, authenticated custody, independently usable access/unseal materials and recovery copies |
| Consolidate gc-10 once | Completed November 25, 2026 on the internal data disk under the approved interim plaintext exception | Native application and secrets subvolumes, their access controls and the private recovery copy |

These are the requested outcomes, not evidence of completed deployment. The
in-place implementation is under active development. A blank disk installation
is outside the existing-root operation. gc-10's loop containers are filesystem
images, not physical partitions; removing them does not authorize changing the
partition table or deleting `/data/raid01`.

Vault on gs-02 must remain running during gc-09/gc-10 conversion. Verify actual
authenticated credential retrieval from the installer/recovery environment,
including its network/VPN route, CA trust and login credentials; SSH reachability
alone is insufficient. Access must not require the root being converted to be
mounted or unlocked. If gs-02 itself is the target, arrange an independently
reachable recovery service before proceeding. Preserve a separate usable
recovery copy and its unlocking materials; a copy inside the target root cannot
recover an inaccessible root. The credential archive helper remains available
as independent recovery, not a replacement for reachable server Vault.

The interactive new-container provisioning wizard has been removed. Keep the
underlying escrow, unlock, copy and recovery helpers while these consumers remain;
do not remove them merely because root encryption is now the target layout.

| Host | Repository configuration | Old live storage to preserve |
| --- | --- | --- |
| gc-09 | `boot-luks` encryption target; plaintext root still runs the recovery generation | Both inaccessible containers explicitly discarded by the operator on 2026-11-11; no container data to consolidate |
| gc-10 | Boot-LUKS target. The deployed maintenance release uses `gc10-interim` | Both live images retired November 25, 2026. Preserve the [native subvolumes and recovery copy](#gc-10). |
| gs-02 | Anonymized-data exception; root encryption is not an upgrade prerequisite | Recovered application and PostgreSQL binds active; application LUKS image removed after acceptance on 2026-11-20 |

For gs-02, the operator-approved exception retains plaintext root and disables
storage migration during upgrades. `/etc/secrets`, `/var/lib/vault` and
`/var/backup/postgresql` keep their existing root-backed locations; the nested
`/etc/secrets/vault` mount stays encrypted. The retirement configuration binds
`/var/lib/lx-annotate` and `/var/lib/postgresql` from the corresponding
`application` and `postgresql` directories under `/var/lib/luxnix-app-data`.
Credentials bind from the verified `app-container-recovery-20261120/wheel-conf`
directory on the existing encrypted PKI volume. LX-Annotate application
encryption, managed secrets, identity salts and mTLS remain required.
The canonical PostgreSQL application password is preserved unchanged as
`postgresql-password` in that encrypted credentials directory. Runtime environment
generation exempts only explicitly approved legacy root data directories;
credential destinations and the database password still require encrypted storage.
The root-layout guard accepts this plaintext layout instead of
requiring `cryptroot`; it still rejects a configuration that mismatches the disk.
This exception does not certify backup recovery or transfer readiness.

On December 4, 2026, the live plaintext root held about 634 GiB, including
PostgreSQL and LX-Annotate. The separate `/archive` Btrfs filesystem held
about 1.8 TiB. The proposed boot-LUKS target leaves the four archive members
outside Disko and defines `/archive` as a manual mount. The in-place target
covers the three NVMe disks, including the three nearly empty data
filesystems. The current plaintext recovery configuration still mounts the
archive as before.

Keep a restore-tested backup of the selected NVMe filesystems on independent
encrypted storage. Allow space for EFI recovery and keep a separate copy of the
recovery credentials. The recovery boot media carry the tools and plan. The
archive and data backup can remain on separate storage. Use the RAM environment
to convert the unmounted root in place.

Before creating or activating a boot-LUKS migration plan, resolve the
plaintext-root exception and verify the Vault/PKI cutover. In particular,
verify the Vault seal and recovery credentials off-host, preserve nested
credential and identity-salt data, and rehearse starting the hub under the
encrypted configuration. The archive exclusion alone does not clear
these gates.

On 2026-11-20 a stopped-writer copy of the open application container was
checksum-verified at `/var/lib/lx-annotate-container-recovery-20261120/data`;
PostgreSQL was cleanly shut down and the source filesystem read-only during
verification. After an intervening reboot closed the container and its password
could not be recovered, the operator authorized restoring that snapshot. It was
copied into `/var/lib/luxnix-app-data` and checksum-verified; PostgreSQL clean
shutdown was confirmed before startup. Both the verified snapshot and the later,
unverified staging copy remain retained. Writes made after the verified snapshot
are not proven recovered. Application acceptance passed after booting generation
81, and `/var/lib/luxnix-app-storage.luks` was removed. The retirement receipt is
`/var/lib/lx-annotate-container-recovery-20261120/retired-container.json`.

The previous generation lacked the storage contract required for guarded rollback.
The operator completed console boot staging, including rotation of the retired
shared admin password. Generation 76 booted kernel 6.12.115 successfully; the
Vault/PKI container was reopened and production Vault unsealed. The disposable
local OpenBao test instance is disabled; its data is retained. Coordinate PKI
unlock and Vault unseal for subsequent reboots.

Generation 81 uses LuxNix revision `2cb5b7bdba331bcd48f4acadd2f74faa048715b9`,
LX-Annotate 1.8.4, endoreg-db 1.8.8 and lx-dtypes 0.7.0. An explicit processed
ordinal repair filled timestamps for videos 1–2 while preserving existing frame
IDs, annotations and segment boundaries. Its encrypted database backup and repair
receipt remain retained. Videos 3–4 are incomplete gc-10 transfers awaiting media;
the operator confirmed that gc-10 is offline but recoverable.

On the gs-02 hub, `runtime.requireVideoTimelineBackfill = false` permits
startup after post-schema timeline recovery failures; schema and per-video
integrity failures remain enforced. NVIDIA services currently fail because no
NVIDIA GPU is detected. These failures caused guarded live activation to roll
back, so the verified configuration was staged through guarded boot activation
and rebooted. Scheduled hub backups still require block-encrypted source storage
and are not certified by the application acceptance check.

gc-10 runs the container-retirement maintenance release. Future deployment
requires a configuration that recognizes its native storage layout. Encrypt
root and data as a separate maintenance operation.

The repository describes intent, not live state. Inspect the host before
acting. Do not activate the boot-LUKS configuration on an old disk layout: it
does not convert storage (see [temporary compatibility](boot-storage-migration.md#temporary-compatibility-and-removal)).

## Local annotation during hub outages

The gc-02 and gc-10 configurations reuse previously accepted Vault-managed
credentials during a transient outage. The local web and worker checks do
not require the hub transfer worker. Database migrations still run before
startup, and the scheduled worker recovers existing media timelines in the
background. Where a local Django password account is already configured, it
can be used while the Keycloak provider is unavailable.

## Rules until migration is accepted

- Keep every existing container, LUKS keyslot, recovery record, OpenBao seal
  record and Raft state. Never delete or reformat one to resolve an unlock error.
- Do not start new TPM, OpenBao, network-release or login-unlock enrollment.
  These paths are frozen; their apply commands are rejected.
- No plaintext fallback: a missing or locked volume keeps its services stopped.
- Keep disk swap disabled; only RAM-only zram may remain. Do not roll back to a
  generation that re-enables disk swap.
- A NixOS generation rollback does not undo keyslot changes, formatting or
  database migrations.
- Never put a passphrase in chat, command arguments, inventory or logs.

## Unlocking gc-09 and gc-10 at boot

gc-09 no longer has containers to unlock. Its inventory clears the legacy volume
and bind metadata so a new encryption plan does not request their passphrases or
copy their data. After retaining a clean reviewed release, rerun `luxnix migrate`
to replace an unstarted plan; never edit an existing plan by hand. Do not activate
the boot-LUKS target on gc-09 before root conversion and verification.

Unlock policy is shared across hosts, without a hostname allowlist. Selecting
`legacy-containers` with passphrase-protected volumes enables Plymouth and
orders their unlock before the display manager and password-agent shutdown.
Inventory supplies the installed layout, container paths, UUIDs and mounts;
passwords remain private operator credentials. This configuration never converts
an existing plaintext partition into LUKS or provisions a new container at boot.

The configured method is `unlockMethod = "passphrase"`. The boot splash, or the
console, asks `Unlock luxnix-app-storage:` and then `Unlock luxnix-secrets:`.
These are the LUKS container passphrases, not the login password and not an
OpenBao password. When both containers share a passphrase, the second prompt is
skipped. The volumes then open and PostgreSQL and LX-Annotate start. The account
password only logs the user in.

Container unlocks finish before `systemd-ask-password-wall.service` starts:
its startup stops the Plymouth agent. Starting it earlier hides pending splash
prompts and leaves the unlock services waiting until their timeout.

Each unlock service is bounded: 90 seconds execution, 120 seconds job timeout,
up to five attempts. On failure the storage-dependent services stay stopped and
login still appears. To recover without rebooting, run this in a private terminal:

```bash
sudo luxnix-operator-storage status
sudo luxnix-operator-storage start     # one password agent, then guarded services
sudo luxnix-operator-storage open      # unlock only
```

During a remote reboot, answer the prompt over SSH with
`sudo systemd-tty-ask-password-agent`. Open containers are reused, so a rebuild
or switch does not ask again.

When startup fails, inspect `luxnix-storage-unlock-*.service`,
`luxnix-storage-migrate.service` and `luxnix-storage-check-*.service`, then
`findmnt` sources, Vault enrollment, PostgreSQL and HTTPS. Old interim units
under `/etc/systemd/system.control` take precedence over generated units. Retire
only the overrides that the reviewed configuration replaces, while writers are
stopped.

On gc-10, the 2026-11-04 boot ran the newly staged generation but still loaded
old native `.mount` files from `/etc/systemd/system.control`. Those files omitted
the generated unlock dependencies and `nofail`, making `local-fs.target` wait for
a locked device while the unlock waited for `local-fs.target`. The 90-second
device timeout left only 30 seconds of the queued unlock job before Plymouth
stopped. This is stale host-local configuration, not evidence of a bad password
or of the new generation failing to boot. Check the active definition with:

```bash
systemctl show 'var-lib-luxnix\x2dapp\x2dstorage.mount' -p FragmentPath
systemctl cat 'var-lib-luxnix\x2dapp\x2dstorage.mount'
```

The reviewed fstab-backed replacement should load from `/run/systemd/generator/`.
Preserve a backup and retire only matching interim overrides, including nested
binds, during a stopped-writer maintenance window; do not delete the whole
`system.control` directory. A theme change or longer password timeout cannot
repair a mount definition that still shadows the declared configuration.

The shared helper now checks those replacements and preserves the old definitions:

```bash
sudo luxnix-normalize-storage          # preview exact overrides and writer units
# Stop the writer services listed by the preview during a maintenance window.
sudo luxnix-normalize-storage --apply  # confirm the displayed hostname
sudo luxnix-operator-storage start
```

It rejects foreign sources, missing replacements and active writers. It keeps
backups under `/var/lib/luxnix-storage-overrides`, reloads systemd, and restores
the native files if replacement verification fails. It does not unmount, move
data, rename disks or change keys. The standard secrets mapping remains
`luxnix-secrets`, with `/etc/secrets` bound to `host-secrets` and
`/etc/secrets/vault` bound to `managed-secrets` inside that volume.

### Hidden nested secret mounts

A live switch can add a parent bind, such as `/etc/secrets`, while a child bind
such as `/etc/secrets/vault` is already mounted. systemd then mounts the parent
over the child: `etc-secrets-vault.mount` still reports `active` and
`findmnt /etc/secrets/vault` still lists the stale entry, but the path is no
longer a mount point. The journal shows `Directory /etc/secrets to mount over is
not empty`, and `luxnix-storage-check-vault-auth-setup.service` fails with
`Assertion failed`. That assertion is correct. Do not remove it. Trust
`mountpoint /etc/secrets/vault` over `findmnt` here.

Each storage check pulls in `luxnix-storage-restack.service`, which repairs
exactly this state. It identifies mounts by kernel mount ID. It bind-mounts only
the configured encrypted source on top of a verified encrypted parent, and
creates only the missing final directory. It refuses to act while a writer
guarding that path is running, and it never creates a bind source. On a cold
boot it does nothing. To repair manually after stopping affected writers:

```bash
sudo systemctl start luxnix-storage-restack.service
sudo luxnix-operator-storage start
```

The hidden stale entry remains below the parent until the next reboot. Reboot
before locking or closing the containers.

### Local OpenBao on these hosts

`openbao.local.enable` installs the retained OpenBao recovery tooling. It does
not change the container unlock method. Check what is actually enrolled before
choosing any operation:

```bash
devenv shell openbao-local status --limit <host> [--sudo-password-file <private-file>]
```

An inactive service does not prove that no enrollment or Raft data exists.
If a host was enrolled with the passphrase seal, the boot prompt for it has the
same 90/120-second bounds; after exhausted attempts restart
`openbao-local-seal-key.service`, then start the storage unlock units.

- **Lost OpenBao boot passphrase:** there is no reset command. Preserve the
  wrapped record in `/var/lib/openbao-bootstrap/`, the Raft state and the
  containers. The retained LUKS recovery passphrases below are the independent
  route to the data. Do not reinitialize OpenBao.
- **`interrupted-initialization`:** the store holds no data and its recovery
  key was never escrowed. Stop `openbao-local.service`, move
  `/var/lib/openbao-local` aside for inspection, then contact the storage owner.
  New enrollment is retired, so do not rerun it to repair this.
- `openbao-local rotate-unlock` replaces an AppRole SecretID only. It never
  changes the boot passphrase, the seal key or any LUKS passphrase.

## Recovery credentials

Use the shared setup command in an unrecorded private controller terminal:

```bash
devenv shell storage-provision setup --host gc-10 --volume luxnix-secrets --sudo-password-file /home/admin/pwd_gc-10.txt --apply
devenv shell storage-provision setup --host gc-10 --volume luxnix-app-storage --sudo-password-file /home/admin/pwd_gc-10.txt --apply
```

Omit `--apply` for a read-only preview. Setup requires the previously configured
`~/.lxv/storage-recovery/custody.json` selection from `storage-recovery-custody
prepare`; it verifies the independent age envelope as well as the vault record.
It tests a stored credential against the actual LUKS volume, or privately asks
for the current password when no record exists. After verified escrow it shows
the password once and asks you to type `SAVED`. Subsequent runs retest the key
and recovery copies without redisplaying an acknowledged credential. Cancelling
retains encrypted copies for retry. Wrong keys or conflicting identities stop
the operation; existing records and keyslots are never replaced.

`--existing-key-file` uses exact UTF-8 file bytes, including a deliberate newline,
in setup mode. Never put a password on the command line. For an installed
encrypted root, use the same command with its host and `--volume cryptroot`.
Use `storage-provision setup` above for password custody on existing volumes;
it does not perform root conversion or gc-10 data consolidation.
Contributor regression lanes are `devenv tasks run tests:operator-storage-migration-vm`
and `devenv tasks run tests:openbao-local-vm`; these exercise disposable VM storage,
not production enrollment or approval to reactivate a retired backend.

Each container has a random recovery passphrase, which is also its manual
unlock credential. It is stored as an authenticated Ansible Vault record under
`~/.lxv/storage-recovery/<machine-id>/<volume>.vault` on the controller. An
encrypted copy is on the recovery host under
`~/.luxnix-recovery/<machine-id>/<luks-uuid>.vault`. Both use the same admin
vault key, so an independent age copy is needed as well.

Read a record in an unrecorded private terminal inside `devenv shell`. Confirm
the displayed host, volume and LUKS UUID before using the passphrase:

```bash
uv run python - /path/to/<volume>.vault <<'PY'
import json
from pathlib import Path
import resource
import sys
from lx_administration.models.vault.secret import decrypt_secret

resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
record = json.loads(decrypt_secret(Path(sys.argv[1]), Path.home() / ".lxv.key"))
with open("/dev/tty", "w") as terminal:
    print(f"Host: {record['host']}; volume: {record['volume']}", file=terminal)
    print(f"Container: {record['container']}; LUKS UUID: {record['luks_uuid']}", file=terminal)
    print(record["recovery_passphrase"], file=terminal)
PY
```

Escrow an existing container that has no record yet. The existing credential is
tested; keyslots and data are not changed. Omit `--apply` to inspect:

```bash
devenv shell storage-provision escrow --host <host> --volume <volume> \
  --recovery-host <host> --existing-key-file <private-file> [--apply]
```

Prepare and verify independent custody. It is needed for the
[restore step](boot-storage-migration.md#reprovision-and-restore-explicit-destructive-operator-action):

```bash
devenv shell storage-recovery-custody prepare \
  --identity <controller-age-identity> \
  --custodian-identity <independent-age-identity> \
  --vault-dir <existing-admin-vault> \
  --export-directory <independent-encrypted-directory>
devenv shell storage-recovery-custody verify \
  --identity <controller-age-identity> --custodian-identity <independent-age-identity>
devenv shell storage-recovery-custody export-vault-record \
  --source <existing-volume.vault> --vault-key <existing-admin-vault-key> \
  --custodian-identity <independent-age-identity> \
  --destination <independent-encrypted-directory/volume.age>
```

`export-vault-record` publishes only age ciphertext, checks readback and refuses
to replace a different existing envelope. Do not delete old keys or records to
force a retry.

`sudo luxnix-operator-storage header-backup <mapping> <destination-file>` writes
a LUKS header backup to a new file. Keep it on independent encrypted recovery
storage. A header backup retains every keyslot present when it was created, so
replace it after keyslot changes.

## gc-10

On November 25, 2026 gc-10 accepted its container-retirement release under
a host-specific plaintext exception pending root and data encryption. PostgreSQL,
application data and credentials use two native Btrfs subvolumes on the
internal data disk. Their filesystem roots are
`/gc10-container-retirement/luxnix-app-storage` and
`/gc10-container-retirement/luxnix-secrets`. Both are siblings of
`/storage`, the subvolume mounted at `/data/raid01`. A snapshot of
`/data/raid01` alone omits both. Before root conversion, include both
subvolumes in the stopped-writer backup and test recovery of the database,
application data and corresponding keys together. The legacy container
snapshot command cannot perform this backup.

The accepted release is `a69445f43b624f8090d622c9feb023b292c9ec66` in
`/home/admin/luxnix-releases/gc10-container-retirement-20261125`. Both
machines built the same closure. Live checks verified the original ownership,
modes and ACLs on all 11 mount paths. PostgreSQL and the application passed
the storage and application encryption checks. The former system generation
expects the retired images and cannot serve as an application rollback.

The root-only recovery directory on gc-10 is
`/run/media/admin/Backup-24-11/gc10-container-migration-20261125.8IXVAQ13`.
It contains the stopped-writer recovery copy and the verified other contents
of the retired November 18 data snapshot. It holds plaintext credentials.
The two original image files and their live mappings were removed.

### Historical container identities

| Volume | Retired live image | Historical LUKS UUID |
| --- | --- | --- |
| luxnix-app-storage | `/data/raid01/luxnix-app-storage.luks` | `f5869d54-4ea5-407c-a690-7238fe79cd6b` |
| luxnix-secrets | `/var/lib/luxnix-secrets.luks` | `dc53d362-e6e2-43ee-9cbf-4726d55c3055` |

Keep application master keys, salts and the database together: a successful
unlock does not prove application decryption. Recovery custody is the
encrypted admin vault on gc-02 (`~/.lxv`) and an export on gs-02
(`~/.luxnix-recovery`). A copy outside both gs-02 and gc-10 is still required
before reprovisioning. Private controller inputs are `/home/admin/pwd_gc-10.txt`
(sudo), `/home/admin/Desktop/token-gc-10-enc.txt` (application container) and
`/home/admin/Desktop/token-gc-10.txt` (secrets container). They are never boot
or repository inputs. gc-10 has no recovery console. Use
`ansible/playbooks/storage-legacy-recovery.yml` as described in
[temporary compatibility](boot-storage-migration.md#temporary-compatibility-and-removal).

### Local Backup export mount

The operator authorized plaintext annotation export copies on gc-10's existing
Backup disk. Only
`/var/lib/lx-annotate/data/storage/frame_annotation_exports` is affected, bound
from `/run/media/admin/Backup-24-11/lx-annotate-exports` by the host's
`backup-exports.nix`. Evidence is in
`feature-tracking/lx_annotate_environment_lifecycle_audit.yaml`
(`gc10_local_backup_exports`). The external copies must stay under the
operator's physical control.

The mount activates on access and fails without writing to the application disk
when the disk is missing. If a temporary bind blocks the automount, confirm no
export is running, then:

```sh
sudo systemctl stop 'var-lib-lx\x2dannotate-data-storage-frame_annotation_exports.mount'
sudo systemctl start 'var-lib-lx\x2dannotate-data-storage-frame_annotation_exports.automount'
sudo systemctl start --no-block lx-annotate.service lx-annotate-celery-ffmpeg-worker.service
```

`--no-block` only schedules startup, so check both services afterwards. Stop
export activity before removing the disk. After reconnecting, run
`systemctl reset-failed` for `gc10-backup-exports-prepare.service` and the
export mount. Never force an unmount or move export files.

## gs-02 Vault container

While gs-02 uses the legacy layout, its live Vault CA, server leaf, managed secrets,
enrollment bundles, site lifecycle state and identity-salt recovery copies are
in the manually unlocked container `/var/lib/luxnix-vault-tls.luks`. Vault's
Raft data stays in `/var/lib/vault`, protected by the Vault barrier. The
container passphrase and Vault unseal shares are separate credentials.

After each reboot, from an authenticated SSH session on gs-02:

```bash
sudo cryptsetup open --type luks /var/lib/luxnix-vault-tls.luks luxnix-vault-pki
sudo systemctl start etc-secrets-vault.mount vault.service
for path in /var/lib/luxnix-vault-site-lifecycle /root/vault-enrollment; do
  sudo systemctl start "$(systemd-escape --path --suffix=mount "$path")" || break
done
```

If the mapping is already open, verify its backing file and mount instead.
Then [check and unseal Vault](vault-hub-machine-enrollment.md#check-and-unseal-vault).
After that, restart managed-secret setup, then restore CA publication and the
applications in that order. Starting `lx-annotate-identity-salts.service` pulls
in both salt recovery mounts. Verify encrypted placement with:

```bash
sudo python3 lx_administration/secret_storage.py --allow-runtime \
  /run /var/lib/luxnix-vault-site-lifecycle /root/vault-enrollment \
  /etc/secrets/vault/hub-pki
```

Recovery always uses the existing container, CA and unseal shares. Never
initialize Vault or create a new CA to make a service start. If two CAs are
found, preserve both sets in separate root-only directories on the encrypted
volume. Identify the original from trusted deployment evidence by SHA-256
fingerprint and key match, not by subject. The 2026-10-23 migration restored
the original August CA after TLS maintenance had created a different one.

## Back to normal

1. Take snapshots and verified, restorable backups:
   [snapshot backups](boot-storage-migration.md#snapshot-backups-from-the-existing-gc-09-and-gc-10-installations)
   and, on gs-02, [coordinated hub snapshots](boot-storage-migration.md#coordinated-hub-snapshots).
2. Select [in-place root encryption](boot-storage-migration.md#in-place-root-encryption)
   if the host passes its preflight. For a fresh install, follow the
   [operator checklist](boot-storage-quickstart.md) and restore data and keys
   into the boot-LUKS layout.
3. Pass cold-boot and [acceptance checks](boot-storage-migration.md#acceptance-recovery-and-rollback-limits).
4. Remove the host's `legacy-containers` exception through Autoconf, keeping
   old disks until retention removal is approved separately.

When no host needs this page any more, delete it together with the
legacy-only metadata and tests.
