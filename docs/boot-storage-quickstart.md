# Encrypted storage setup

New machines get a fresh LUKS2 installation. `devenv shell luxnix` shows the machine setup guide,
including installed-host commands for verifying storage, managing unlock credentials
and starting services. You can also open it with `devenv shell luxnix setup`. The
[current contract](https://github.com/wg-lux/luxnix/blob/main/boot-storage.yml)
holds the requirements, and the [encrypted storage map](boot-storage-map.md)
shows how the parts fit together.

| Machine | Command | Purpose |
| --- | --- | --- |
| New, or explicitly disposable | `devenv shell luxnix install --profile /absolute/host.yml` | Build the fresh installer |
| Already encrypted | `devenv shell luxnix inspect <host>` | Verify storage and administrator credentials |
| Contents must survive | `devenv shell luxnix migrate` | Encrypt the existing installation in place |

An existing machine is treated as disposable only when its profile says so.
Configuration updates to encrypted hosts use the [deployment workflow](deployment-guide.md).

## Fresh installation

At the live console, identify the machine and whole disks without writing them.
Keep the results in the private hardware record.

```sh
test -d /sys/firmware/efi
cat /sys/class/dmi/id/product_uuid
lsblk --bytes --nodeps --output PATH,TYPE,MODEL,SERIAL,SIZE
ls -l /dev/disk/by-id/
swapon --show
```

Stop if UEFI is missing, swap is active, a serial is missing or ambiguous, or
a selected disk is in use. Match each whole-disk link to its device. Exclude
partition links, installer media and the independent recovery drive. Confirm
the keyboard layout at the console and retain the passphrase off-machine.

### Generate the hardware profile

If the target has Devenv and a clean, reviewed checkout with the correct
Disko by-id paths, run this from its repository root as the normal operator.
Replace `<host>` with the registered hostname. Use `--new-disks` only for
new media.

```sh
devenv shell luxnix profile <host> --new-disks --output "$HOME/host.yml"
```

This command evaluates the host and reads the local hardware UUID, disk
serials and byte counts. It creates a new mode-0600 file outside the checkout.
It never scans for substitute drives, builds the installer or authorizes a
disk write. If UUID access is restricted, add `--hardware-uuid` with the
value verified at the console. Use `--discard-approved` in place of
`--new-disks` only after a separate decision to erase existing contents.

Review each entry against the hardware record. If building on a different
controller, transfer the profile privately and set `checkout` to the clean
controller checkout of the same reviewed revision. Never run discovery on
the controller for another machine. Continue with [profile validation](#validate-the-profile).

### Prepare a profile manually

For a bare installer without the checkout, prepare a YAML profile with `schema_version: 1`,
`host`, absolute `checkout`, `hardware_uuid` and `disks`. Each disk has a by-id
`path`, its exact `serial` and `size_bytes`. Choose one:

- Empty media: `installation: fresh` with `source_retention: new-disks`.
- Approved erasure: `installation: disposable` with `source_retention: discard-approved`.

The following is the single-disk [VM test](testing-nixtests.md#fresh-encrypted-installation-in-a-small-vm)
profile. Its disk and UUID belong only to that VM. For a real host, create
a private file outside the release checkout using your verified values.
For a second drive append another entry under `disks` with its own path,
serial and integer size in bytes.

```yaml
schema_version: 1
host: fresh-test
checkout: /reviewed-release
hardware_uuid: "12345678-1234-1234-1234-123456789012"
installation: fresh
source_retention: new-disks
disks:
  - path: /dev/disk/by-id/virtio-fresh-target
    serial: "fresh-target"
    size_bytes: 8589934592
```

### Validate the profile

Use the actual profile path in place of `/absolute/host.yml` below.
Check the profile before building, even from a machine without access to the
server. Quote disk serials to preserve leading zeros. Use each YAML key once
and enter the hardware UUID in the standard 8-4-4-4-12 format.

```sh
devenv shell luxnix install --check-profile /absolute/host.yml
```

Compare the reported host, installation mode and disk count with your inventory.
This local check reads only the profile. Bundle preparation repeats it and
checks the release and host configuration. The live installer verifies hardware.

The supported layout is one GPT disk with an EFI partition and a LUKS2 Btrfs root,
unlocked by passphrase at the console. The host configuration supplies the
subvolumes. The installer also supports independent LUKS2 Btrfs data disks
with their keys on encrypted root and declared [data arrays](storage-arrays.md).
Remote initrd SSH and signed first installation need separate integration.
A fresh console install requires a working administrator password and sudo.
Add an SSH key when you need remote administration. The installer verifies
the password before erasure even if SSH is unavailable.

Build from the controller with the same reviewed file.

```sh
devenv shell luxnix install --profile /absolute/host.yml
```

Preparation prints `/nix/store/.../bin/luxnix-install`. Copy its **complete store
closure** to trusted installer media; it carries the system, the Disko script and
its Python runtime, so the installer needs no checkout. Set `bundle` to the printed
store directory and use that path wherever the examples show `/bundle`.
For a signed offline Nix cache on separate media, use
`nix copy --to "file://$cache" "$bundle"` on the controller and
`nix copy --from "file://$cache" "$bundle"` on the live installer. Set
`cache` to the absolute mount path of the approved cache on each system and
`bundle` to the same store directory on both. Use the organization's trusted
signing and import process for local builds. Stop on any trust error. Compare
the recursive path list from `nix-store -qR "$bundle" | LC_ALL=C sort` on
both machines and verify the media before use.

### Stage the required credentials

From the prepared bundle, print the sorted, deduplicated paths required by
this host. This reads the public plan without opening credential files or
probing target disks. Use a newly built bundle for this option.

```sh
"$bundle/bin/luxnix-install" --list-credentials
```

Compare the list with the [machine secrets checklist](machine-secrets-checklist.md).
Place the evaluated account and application credentials on independent encrypted
media, in a private directory that mirrors their target paths: root-owned files
with mode 0400 or 0600. Provision application identities through their usual
workflow. Mirror absolute paths below the credential directory, without
symlinks. When a persistent boot hash has a separate source, supply identical
validated bytes at both paths. Include the client's hash when enabled.
The installer reads every declared input, including application directories
with their contents. An empty directory cannot satisfy a credential requirement.
Never put credentials in the bundle, profile or Nix store.

Use a separate private, persistent state directory on independent media.
Keep its parent root-owned and mode 0700. Use a new state location for a new
attempt and retain it across interruptions. Never replace a failed journal
to force another erase.

From a root terminal in the live installer, with the credential media unlocked:

```sh
/bundle/bin/luxnix-install --state /recovery/install-state --credentials /custody/credentials
/bundle/bin/luxnix-install --state /recovery/install-state --credentials /custody/credentials --apply
```

The first command checks the target hardware and live environment. The second verifies hardware and credentials,
tests the administrator password, shows the host and disk serial, and asks once for
typed erasure approval. Disko then asks for the disk passphrase; keep it
off-machine, separate from account passwords and backups. Match the displayed
hostname and every serial before confirming. For additional data disks, retain
each original passphrase for secondary key enrollment. If any step fails,
stop and follow the recovery section below.

After creating encrypted storage, the installer checks all credential destinations
for conflicts before copying any files. It leaves matching private files untouched
and copies only missing credentials. After system installation it verifies the
mounts and checks every required file against the provisioning media before
recording completion. Reboot, unlock, log in and test application and recovery
access to complete cold-boot acceptance.

### Continue an interrupted fresh installation

With the original bundle, journal and credential media, from the same installer:

```sh
/bundle/bin/luxnix-install --state /recovery/install-state --credentials /custody/credentials --resume
/bundle/bin/luxnix-install --state /recovery/install-state --credentials /custody/credentials --resume --apply
```

The first command previews recovery without writing credentials. It checks the
bundle, hardware, disk and filesystem identities, and existing credentials.
For an interrupted installation, use the second command to approve copying
missing credentials and retrying the same installation without formatting.

If the journal already records completion, both commands require every credential
to match the original media. A missing or conflicting file stops verification
even with `--apply`. Preserve the journal and investigate the discrepancy.
Neither command repairs a completed installation.

After a reboot, unlock the custody media and the existing root mapping, then mount
the root subvolumes and EFI partition at `/mnt` exactly as the host profile
describes, without Disko. Recovery verifies the mounted layout against the journal.

Without a verified storage checkpoint, formatting may have stopped part-way. Keep
the journal and have an administrator inspect that disk from trusted media; a new
destructive installation is a separate, reviewed operation.

Fresh installation discards the old contents only. Keep every key, identity and
dataset still needed elsewhere. Consent to erase comes from this operation's
profile alone.

## Preserve an existing installation

### Prepare a disposable USB stick

**This optional step destroys every partition on the selected stick.** Use it
only for disposable media, such as a NixOS installer you no longer need. Keep
any required rescue installer and existing recovery records on separate media.
Skip this step if you already have a suitable recovery filesystem.

On the installed target, open **Setup → Encrypt in place → Prepare recovery USB**
or run the following from the reviewed checkout. The terminal menu also accepts
`format-usb` (option 7).

```sh
lsblk -p -o PATH,TRAN,RM,RO,MODEL,SERIAL,SIZE,FSTYPE,MOUNTPOINTS
ls -l /dev/disk/by-id/usb-*
devenv shell luxnix wizard encrypt --step format-usb
```

1. Match the size and serial. Supply the **whole** `/dev/disk/by-id/usb-…`
   link without a `-part1` suffix, in the terminal, the Recovery device field
   or via `--device`. No drive is selected automatically. Use a removable
   stick (`RM=1`) with sufficient space for the migration. Close open files.
2. Review the host, device, partitions and mount points. Enter the displayed
   `ERASE USB <host> <serial>` phrase exactly to proceed. Enter alone cancels.
   The wizard verifies the host and disk again, unmounts desktop volumes,
   removes old signatures and creates one Linux partition on a GUID partition
   table (GPT). It formats ext4 with label `LX_RECOVERY` and 1% reserved space.
   This is a reformat, not a secure data wipe.
3. The wizard checks the partition table, runs a read-only filesystem check
   and verifies recovery discovery. It stops before migration. If interrupted,
   inspect `lsblk -fp` before retrying. Never reformat a stick holding a journal.
4. Use the **partition** path printed on success for the next step. For example,
   if the new filesystem is `/dev/sda1`, run
   `devenv shell luxnix wizard encrypt --step start-no-backup --device /dev/sda1 --launch-ram`
   only when you intend to skip the application copy. Recheck the path after
   reconnecting the stick.

### Choose a recovery device

Both start options need an external recovery drive, including when booting
into RAM. It holds the journal, installer payload and encrypted credentials.
`start-no-backup` skips only the local database and application file copy.

On the **target machine**, run `lsblk -p -o PATH,TRAN,SERIAL,SIZE,FSTYPE,MOUNTPOINTS`.
Match the removable drive by serial and size. Choose the row with the existing
ext4 or Btrfs filesystem, for example `/dev/sdb1` if that partition holds it.
Use the actual path on this machine. Do not select the root disk, an encryption
target or a mount directory. Migration never formats the recovery drive.
If `lsblk` shows `ntfs`, `exfat` or `vfat`, use a different drive with an
existing ext4 or Btrfs filesystem. The RAM loader must be able to mount it
during early boot. Supplying `--device` does not override this requirement.

From the target checkout, use one of these alternatives, replacing `/dev/sdb1`
with the verified path. The first opens the menu. The second selects the step
directly and offers a separately confirmed RAM boot.

```sh
devenv shell luxnix wizard encrypt --device /dev/sdb1
devenv shell luxnix wizard encrypt --step start-no-backup --device /dev/sdb1 --launch-ram
```

In **Setup → Encrypt in place**, enter the same path in **Recovery device**.
The field and `--device` apply to `check`, `start`, `start-no-backup` and
`resume`. Leave them empty for `status` and `verify`. Without a path the guide
selects a single eligible filesystem or reuses the eligible one already mounted
at `/recovery`. If selection is ambiguous, review the candidates and specify one.
Keep the same drive connected through reboot and acceptance.

### Verify the admin vault backup

When the target has an admin vault, the guide asks for a separate backup
passphrase after checking the host credentials. Keep this passphrase off
the computer and the USB stick. Follow the `age` prompts, then enter the
same **vault backup passphrase** again to verify decryption. This is separate
from the custody volume passphrase and the root unlock passphrase.

The guide saves a new `lxv.key.age` only after the recovered key matches
the live key. On an older checkout, a 60-second timeout at `age --decrypt`
can interrupt verification. Keep the USB attached and run the printed retry
command from the same checkout. Do not format the stick. The guide rechecks
an existing archive or asks you to create one if none was saved. Interactive
vault prompts now wait for input. Press Ctrl+C to pause.

### Choose an encryption step

On the installed machine, run `devenv shell luxnix wizard encrypt` to review
the configured host, disk serials and sizes. Use `--host <host>` if local detection
fails. Choose one step by name or number. At either confirmation, use
`b` to return to the menu or `:q` to cancel. Enter at the final prompt cancels.
The [desktop wizard](getting-started.md#desktop-wizard) passes the selected
step directly. For example, `luxnix wizard encrypt --step status` skips the
menu. Both start options and `resume` accept `--launch-ram`.
The storage guide keeps its own hardware checks and typed approvals.

- [`format-usb`](#prepare-a-disposable-usb-stick) prepares a disposable
  recovery stick in a separate, destructive step.
- `status` shows saved progress. `check` sets up recovery media and checks
  disks and credential custody against an existing plan.
- `start` creates a local PostgreSQL and application file copy with `--backup`.
- `start-no-backup` skips that copy when there is no application data to keep
  or a recent independent backup has been tested. Run
  `devenv shell luxnix wizard encrypt --step start-no-backup` on the target.
  Recovery media, credential checks and disk confirmations still apply.
  For a blank disk, use the [fresh installer](#fresh-installation).
- `resume` continues without another local copy. Pause writes before starting
  or resuming. Decline the RAM boot offer for signed staging.
- `verify` checks the disk against the plan. For custom backup locations,
  use the direct commands below.

If the migration RAM terminal is already open, go straight to the
[console checklist](migration-environment.md#already-at-the-ram-terminal).

The in-place converter handles the plaintext Btrfs root and independent Btrfs
data partitions. Follow [the order](boot-storage-migration.md#order); deploy every
pending change first. The standard setup uses two machines: your controller and the
target, on one wired network
([step by step](migration-environment.md#two-machines-the-standard-setup)). If
`luxnix migrate` stops before planning, it lists the missing configuration;
[selecting a host](boot-storage-migration.md#selecting-a-host-for-migration)
explains each item.

1. **Keep credentials safe.** Keep the original credentials, historical keys and
   independent recovery access. Conversion encrypts from now on; older plaintext
   SSD data needs a separate data-remanence review.
2. **Prepare and launch.** Connect the recovery drive. From the clean checkout
   on the target, pause application writes and run as the normal operator.

   ```sh
   devenv shell luxnix migrate --backup --launch-ram
   ```

   Keep Devenv and Git under your own account. If firmware access is restricted,
   the guide uses sudo to read the one-shot entry after staging.
   It checks the entry again before reboot. Leave EFI permissions unchanged.
   If a run printed `Armed` and then failed on `LoaderEntryOneShot`, keep the
   recovery drive connected. Compare the one-shot entry in `sudo bootctl status`
   with the exact ID printed after `Armed`. If they match and the plan is unchanged,
   continue with the attended restart. If either check fails, stop and investigate.

   The guide checks hardware and credentials, records recovery evidence, then
   offers a [PostgreSQL and file copy](boot-storage-migration.md#local-application-copies)
   using free space under your home directory. Supply `--backup /absolute/directory`
   to choose another filesystem. Keep an independently tested backup off the
   target disk. To skip the extra copy on the first run, use
   `devenv shell luxnix wizard encrypt --step start-no-backup --launch-ram`
   instead. Choose `resume` for an existing migration.
   If your host requires USB boot checks, type `VERIFIED` only after testing.
   The guide copies its source to `/recovery/luxnix-state/sources/<revision>`.
3. **Convert.** For console-approved boot, check the displayed machine, revision
   and network settings. Type `ARM UNVERIFIED <host>` to schedule one boot,
   then `REBOOT <host>` to restart now. Enter alone at the second prompt leaves
   the boot scheduled. With Secure Boot use
   [signed staging](migration-environment.md#3-build) instead of `--launch-ram`.
   Approve the displayed phrase at the target's screen. In RAM, run

   ```sh
   luxnix-migration run --apply
   ```

   It runs the plan's own source. If recovery preparation is pending, return to
   the installed system and run `devenv shell luxnix migrate`. In RAM, confirm
   `ENCRYPT IN PLACE` and enter the passphrases. From the first disk write until
   installation, every reboot returns to this environment. Continue in the same
   session through access preparation, the automated prepared review and installation.
4. **Accept.** Cold boot and unlock at the console, log in, then run
   `devenv shell luxnix migrate` again. It records acceptance automatically when
   the planned system booted from the encrypted root, every mount and encrypted
   volume is up and no unit failed
   ([criteria](boot-storage-migration.md#order)). Keep backups and custody.
5. **Retire.** After acceptance, preview `devenv shell luxnix retire-containers`;
   `--apply` asks for typed approval before deleting the old container files.

An interruption resumes with the same journal; see
[interrupted setup](boot-storage-migration.md#interrupted-setup). Once the disk
has started to change, the approvals that started it stay valid until installation.

`devenv shell boot-storage-setup` and `devenv tasks run boot-storage:setup` remain
available as compatibility entry points, with the same explicit approvals.

## gc-10 and independent data disks

Both fresh installation and preservation support independent Btrfs data partitions
alongside the system disk. gc-10 keeps the existing data partition directly under
LUKS2 rather than introducing a RAID array. Its deployed inventory remains
`legacy-containers` until a separately authorized migration and acceptance.

For a fresh or disposable profile, list **every** disk from the evaluated layout
with its exact by-id path, serial and byte size. A multidisk profile cannot remap
roles by list order. Erasure approval names every selected serial. After Disko,
the installer asks for each secondary disk's existing passphrase to enroll a
random unlock key on encrypted root. Interrupted installation reuses that key;
`--resume` never formats a disk again. The external Backup export disk is not
part of this selection and must not be added to the profile.

For preservation, record gc-10's measured hardware UUID and both disks' exact
by-id paths, serials and byte sizes under `boot_storage.hosts.gc-10` in
`autoconf/config.yml` if that reviewed profile is absent. Never reuse another
host's identity. Then use `devenv shell luxnix migrate`. The conversion checks source
containers and free space on each destination filesystem before beginning a new
partition, encrypts each partition in place, and copies application data into data
disk subvolumes. The chosen root recovery passphrase also opens converted data
partitions; normal boot prompts for root once and opens data with its enrolled
key. Keep backups and original containers through cold-boot, login, database,
application and recovery acceptance. Repository checks alone do not establish
physical gc-10 acceptance.
