# Encrypted storage setup

Start with the [LX operator handbook](deployment-guide.md#lx-operator-handbook).
Routine production work covers fresh installation and adoption of matching
encrypted systems. Keep the original disks intact when replacing a machine.
If data must survive, first verify an independent restore on spare storage.

For a fresh LUKS2 installation, use the guided command below from the
trusted controller's checkout. It prepares the installer and prints the
exact command for the target console. See the [storage contract](https://github.com/wg-lux/luxnix/blob/main/boot-storage.yml)
and [encrypted storage map](boot-storage-map.md) for the underlying requirements.

| Machine | Command | Purpose |
| --- | --- | --- |
| New, or explicitly disposable | `devenv shell luxnix install` | Start or resume guided preparation |
| Already encrypted | `devenv shell luxnix inspect <host>` | Verify storage and administrator credentials |
| Preservation exception only | `devenv shell luxnix wizard encrypt` | Encrypt the existing installation in place |

An existing machine is treated as disposable only when its profile says so.
Configuration updates to encrypted hosts use the [deployment workflow](deployment-guide.md).

## Fresh installation

[Choose + for a new machine](getting-started.md#continue-a-fresh-installation)
or select a registered name to resume. The guide can use a target report
to declare one blank system disk. A plain live USB can use the
[manual record](hardware-setup.md#fresh-installation-without-devenv).
After guided preparation, go to [transfer the installer](#transfer-the-installer).
If the bundle is already in the live store, go to
[credential staging and the live preview](#stage-the-required-credentials).
The profile and build commands below are for manual preparation only.

At the live console, identify the machine and whole disks without writing them.
Keep the results in the private hardware record.

```sh
test -d /sys/firmware/efi
sudo cat /sys/class/dmi/id/product_uuid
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

Every disk path must match the evaluated disk declaration exactly, even
for a single disk. A profile cannot redirect the installer to a different drive.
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

### Build a host-specific ISO

**Experimental.** The ISO build and a physical boot still need verification.
For the existing upstream live USB route, use [cache transfer](#transfer-the-installer).
Both routes use the same reviewed profile and guarded installer. The ISO
can save a separate cache drive and the live-store import. You still need
independent persistent state and encrypted credentials.

On the controller choose **i** at **Export the installer cache** or use
the reviewed profile directly instead of the bundle-only build.

```sh
devenv shell luxnix install --profile /absolute/host.yml --iso
```

- **Build.** Use a controller with sufficient RAM and store space for both
  systems and the compressed image. The ISO command requests one local
  job, one core and one concurrent substitution. These settings do not cap
  memory. Defer the build if the controller is actively swapping.
- **Verify.** Record the printed store path, byte count and SHA-256 digest.
  Keep a durable copy before garbage collection. Compare `sha256sum` on any
  transferred copy with the trusted controller result. The image includes
  the reviewed source, hardware identifiers and target closure. Protect it
  as host-specific material. Keep provisioning credentials off the image.
- **Write and boot.** The build writes no USB. Use an image writer with
  verification after checking the disposable stick's identity and size.
  Writing the image erases that stick. Boot it in UEFI mode and compare the
  host and revision with the reviewed release. SSH is disabled on this live
  image. Anyone with physical console access can obtain root.
- **Start.** Run `sudo luxnix-install --guide` at the local console.
  For the manual commands below, use a root shell and replace
  `"${bundle:?Set bundle}/bin/luxnix-install"` with `luxnix-install`.
  Continue with [credential staging](#stage-the-required-credentials).
  Booting the ISO does not start installation. Preserve the same image
  for recovery.

### Transfer the installer

If you booted the [host-specific ISO](#build-a-host-specific-iso), skip
cache transfer and [stage the credentials](#stage-the-required-credentials).

The [NixOS USB](getting-started.md#start-on-bare-metal) boots the target.
The bundle carries the pinned system, Disko script and Python runtime.
The live session needs Nix and enough writable store space for the import.
It can run the bundle without a checkout or Devenv. Keep the live USB
connected. Reserve an empty, unmounted `/mnt` for the installed system.

On both machines set `bundle` to the exact printed store directory,
omitting `/bin/luxnix-install`. If you built in this live session, skip the
transfer. Otherwise use trusted, writable data media for the Nix cache.
The guide exports to `luxnix-cache` under the mount point. Use a simple
absolute mount path without spaces and set `media` to it on each machine.
The paths can differ.

1. **Controller.** Use **Export the installer cache** or run the first
   command manually. Keep the sorted path list for comparison.

   ```sh
   nix copy --to "file://${media:?Set media}/luxnix-cache" "${bundle:?Set bundle}"
   nix-store -qR "$bundle" | LC_ALL=C sort
   ```

2. **Live target, root shell.** After safely ejecting the cache drive on
   the controller, mount it outside `/mnt`. Set `media` and `bundle` again.
   Follow the approved signing and trust process for local builds. Export
   alone does not sign a bundle. Stop on any import or trust failure.

   ```sh
   nix --extra-experimental-features nix-command copy --from "file://${media:?Set media}/luxnix-cache" "${bundle:?Set bundle}"
   nix-store -qR "$bundle" | LC_ALL=C sort
   ```

3. Compare the full lists before continuing. Matching names alone cannot
   authenticate the contents. Keep signature checks enabled. After a live
   reboot, check the bundle again and repeat the import if needed.

### Stage the required credentials

The guide lists the required paths. Repeat the list from the same bundle
without opening credentials or probing disks.

```sh
"${bundle:?Set bundle}/bin/luxnix-install" --list-credentials
```

For a new administrator password, leave both the admin hash and its optional
source absent. Keep the private encrypted credential directory even if empty.
After you choose to proceed, the installer prompts twice, verifies the password and saves
the matching hashes there before erasure approval. Cancelling leaves the hashes
in place for a retry. See [first password setup](admin-passwords.md#6-install-on-a-new-machine).

Compare the list with the [machine secrets checklist](machine-secrets-checklist.md).
Place the evaluated account and application credentials on independent encrypted
media, in a private directory that mirrors their target paths: root-owned files
with mode 0400 or 0600. Provision application identities through their usual
workflow. Mirror absolute paths below the credential directory, without
symlinks. When supplying a boot hash with a separate source, supply identical
validated bytes at both paths. Include the client's hash when enabled.
The installer reads every declared input, including application directories
with their contents. An empty directory cannot satisfy a credential requirement.
Never put credentials in the bundle, profile or Nix store.

Use a separate private, persistent state directory on independent media.
Keep its parent root-owned and mode 0700. Use a new state location for a new
attempt and retain it across interruptions. Never replace a failed journal
to force another erase.

The examples use `/recovery` for the journal parent and `/custody` for
encrypted credentials. Both must be independent of all disks to erase.
They can share an encrypted drive if you use separate directories and
adjust the commands consistently. In a live root shell, unlock the
credential media and check the mounts before previewing.

### Live installation wizard

On the target, run the command printed by the controller. On the host ISO
use `sudo luxnix-install --guide`. With a transferred bundle use
`sudo "${bundle:?Set bundle}/bin/luxnix-install" --guide` from the live session.

1. Compare the displayed host, revision and serials against the hardware
   record. The wizard checks UEFI, the live session and hardware identities.
2. Press **p** to change the journal and credential directories. Use absolute
   paths without symlinks. Keep them separate. Press **Enter** to check them.
   Validation can tighten private permissions on these media. If a check
   fails, correct the reported problem and retry. **q** exits.
3. With a fresh journal location the wizard validates the selected disks,
   independent media and staged credentials. Check the erase list. **c**
   starts password setup or verification and the existing approval workflow.
   Only typing the displayed erasure phrase allows formatting.
4. An existing journal selects recovery. The wizard verifies the checkpoint
   and mounted layout before offering to continue without formatting.
   For a completed journal it offers verification only. If you expected a
   journal and none appears, stop and [restore the original mounts](#continue-an-interrupted-fresh-installation).

Do not add `--apply` or `--resume` to `--guide`. After success follow the
[first boot checks](getting-started.md#first-boot-and-registration).

### Enable encrypted study transfers after first boot

Once encrypted storage, recovery and login are verified, administrators of
participating LX-Annotate sites can [enroll the machine with the hub](vault-hub-machine-enrollment.md#enroll-a-configured-site).
Use **Hub transfers → Enroll one site** or the same controller command in
that guide. Keep disk passphrases, recovery material and the application
master key out of the enrollment bundle. The installer does not need a
live hub, enrollment token or transfer certificate.

After acceptance, use [Hub Export or the operator CLI](vault-hub-machine-enrollment.md#send-from-an-enrolled-site).
The site handles mTLS and payload encryption. No media passes through the
controller.

### Manual preview and installation

To use explicit paths without the wizard, run the preview in a live root shell.

```sh
"${bundle:?Set bundle}/bin/luxnix-install" --state /recovery/install-state --credentials /custody/credentials
```

Compare the host, revision, by-id paths, serials, byte counts and any
arrays with your hardware record. The preview checks the live environment
and target disks only. Verify the journal and credential filesystems
separately.

**Only if every listed disk can be erased**, run the following command.
It rechecks the target, validates state and credentials, verifies the
administrator password and asks for typed erasure approval.

```sh
"${bundle:?Set bundle}/bin/luxnix-install" --state /recovery/install-state --credentials /custody/credentials --apply
```

Disko then asks for the disk passphrase. Keep it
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

After a reboot, restore the original journal and credential mounts, unlock
the existing mappings and mount every required filesystem under `/mnt`,
including root subvolumes, EFI and any data mounts, exactly as declared.
Do this before the recovery preview, without Disko.

Preview with the original bundle, journal and credential media in the live session.

```sh
"${bundle:?Set bundle}/bin/luxnix-install" --state /recovery/install-state --credentials /custody/credentials --resume
```

The preview checks the bundle, hardware, disk and filesystem identities,
and existing credentials. Only after a verified checkpoint, approve copying
missing credentials and retrying the same installation without formatting.

```sh
"${bundle:?Set bundle}/bin/luxnix-install" --state /recovery/install-state --credentials /custody/credentials --resume --apply
```

If the journal already records completion, both commands require every credential
to match the original media. A missing or conflicting file stops verification
even with `--apply`. Preserve the journal and investigate the discrepancy.
Neither command repairs a completed installation.

Without a verified storage checkpoint, formatting may have stopped part-way. Keep
the journal and have an administrator inspect that disk from trusted media; a new
destructive installation is a separate, reviewed operation.

Fresh installation discards the old contents only. Keep every key, identity and
dataset still needed elsewhere. The profile selects the intended disks.
Only typed approval in the live installer authorizes erasure.

## Preserve an existing installation

In-place conversion is outside routine support. Retain it for reviewed
preservation cases where replacement is impractical and for interrupted
conversions. Stop if custody, independent restore, console access or the
exact layout rehearsal is missing. Never start a new plan over a journal.

Stop here for [storage arrays](storage-arrays.md). The migration workflow
cannot convert arrays. The existing multi-device Btrfs `/archive` on gs-02
requires its own verified backup and restore plan before any disk changes.

### Continue with the wizard

On the installed target, from its clean checkout, run:

```sh
devenv shell luxnix wizard encrypt
```

The wizard reads the saved progress and shows one next action. Press Enter to
accept it, `d` for details, `o` for the [named steps](#choose-an-encryption-step)
or `q` to stop. Run the same command again after every pause or reboot of the
installed system. In the RAM environment use `luxnix-migration run --apply`.

| Detected state | Next action |
| --- | --- |
| Recovery drive not mounted | Choose a drive, mount it and read its progress |
| No plan, or an outdated plan that has not started | Prepare recovery, then offer RAM boot |
| Ready, or encryption interrupted | Schedule the RAM boot |
| Installed, not accepted | Check the cold-booted system |
| Accepted, old containers remain | Preview their removal |
| Complete | Inspect the encrypted storage |

Before conversion the wizard asks whether to save a local application copy. With
Secure Boot it points to [signed staging](migration-environment.md#3-build)
instead of offering RAM boot. Every disk change keeps its own typed approval.
The host must already be [configured for migration](boot-storage-migration.md#selecting-a-host-for-migration).

Progress is stored on the recovery drive. Without it, the wizard reports progress
as unknown. If you started before, connect that same drive instead of another.
The drive list shows model, serial and size, and says why other disks cannot be
used. Press `f` there to [erase and prepare a USB stick](#prepare-a-disposable-usb-stick).

### Prepare a disposable USB stick

**This optional step destroys every partition on the selected stick.** Use it
only for disposable media, such as a NixOS installer you no longer need. Keep
any required rescue installer and existing recovery records on separate media.
Skip this step if you already have a suitable recovery filesystem.

On the installed target, open **Setup → Encrypt in place → Prepare recovery USB**
or run the following from the reviewed checkout. You can also press `f` in the
wizard's drive list.

```sh
lsblk -p -o PATH,TRAN,RM,RO,MODEL,SERIAL,SIZE,FSTYPE,MOUNTPOINTS
ls -l /dev/disk/by-id/usb-*
devenv shell luxnix wizard encrypt --step format-usb
```

1. Match the size and serial, then enter the drive's number from the list. You can
   also supply the **whole** `/dev/disk/by-id/usb-…` link without a `-part1`
   suffix, in the terminal, the Recovery device field or via `--device`. A marked
   drive may hold saved progress. No drive is selected automatically. Use a removable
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
4. From the wizard's drive list, the new partition is used automatically. Otherwise
   use the **partition** path printed on success for the next step. For example,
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
with the verified path. The first continues from the saved progress. The second selects the step
directly and offers a separately confirmed RAM boot.

```sh
devenv shell luxnix wizard encrypt --device /dev/sdb1
devenv shell luxnix wizard encrypt --step start-no-backup --device /dev/sdb1 --launch-ram
```

In **Setup → Encrypt in place**, enter the same path in **Recovery device**.
The field and `--device` apply to `continue`, `check`, `start`,
`start-no-backup` and `resume`. Leave them empty for `status` and `verify`. Without a path, `continue`
asks you to choose a drive. The other steps
select a single eligible filesystem or reuse the eligible one already mounted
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

[Continue](#continue-with-the-wizard) covers the usual path. To run one step
yourself, press `o` in the wizard, which hides steps that no longer apply. Use `--host <host>` if local detection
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

   **Resuming?** Run `devenv shell luxnix migrate --launch-ram` without `--backup`.
   If you saw `already has a boot entry scheduled`, `Armed` or `LoaderEntryOneShot`, check
   [one-shot boot recovery](migration-environment.md#one-shot-boot-recovery)
   before retrying or restarting.

   The guide checks hardware and credentials, records recovery evidence, then
   offers a [PostgreSQL and file copy](boot-storage-migration.md#local-application-copies)
   using free space under your home directory. Supply `--backup /absolute/directory`
   to choose another filesystem. Keep an independently tested backup off the
   target disk. To skip the extra copy on the first run, use
   `devenv shell luxnix wizard encrypt --step start-no-backup --launch-ram`
   instead.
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
