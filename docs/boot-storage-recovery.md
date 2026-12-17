# Boot storage recovery

**Interrupted a fresh installation?** Keep the original bundle, journal and
credential media. Follow [fresh installation recovery](boot-storage-quickstart.md#continue-an-interrupted-fresh-installation).
The migration journal and recovery ISO cannot replace the original bundle.

Use this page when a host stops in emergency mode after a storage change, a
rebuild is refused by the root-storage preflight, or a migration was interrupted.
Classifying and previewing only read. `restore --apply` changes the system profile
and boot entries; resuming encryption continues the migration. Recovery keeps the
existing data and keys.

## Build recovery media first

Build this before migrating and keep it with the recovery drive:

```bash
nix build .#luxnix-recovery-iso
```

Write the ISO from `result/iso/` to a separate disposable stick with an image
writer. Check the destination first. The writer overwrites the stick, so keep
the recovery drive containing migration state disconnected during this step.
The image includes storage tools and `luxnix-boot-recover` independently of the
installed system. Before changing the disk, boot the media on the target using
its firmware menu. Verify that the keyboard and display work and that the image
can identify the target partition and read the separate recovery drive. Keep a
tested NixOS Minimal USB as a second way to reach a console and inspect the disks
if the LuxNix image fails to boot.

On the Linux recovery console, load the keyboard layout used when the passphrase
was created. On NixOS Minimal, enter `loadkeys de` for a German keyboard and
check the layout with sample characters before entering the actual passphrase.

## Keep an accepted generation in the boot menu

After an attended cold boot and application acceptance on a systemd-boot host,
build `nix build --no-link --print-out-paths .#luxnix-boot-menu` from the reviewed
release and run the resulting `bin/luxnix-boot-menu` with sudo. For a nonstandard
EFI mount pass `--esp /path/to/esp`. The command checks the running and booted
generation against its live storage contract and requires typed acceptance.

Select **LuxNix last accepted system** from the boot menu when a subsequent
generation fails. Its boot files and Nix closure are retained independently
of normal generation pruning. The entry does not become the default. Review
application and database rollback compatibility before booting it. Replace it
after a later accepted cold boot to avoid retaining old software indefinitely.
A plaintext generation cannot boot the disk after in-place encryption.

## Install a standalone local recovery entry

This opt-in path supports UEFI systemd-boot with Secure Boot disabled. It starts
a minimal NixOS system in RAM without mounting the installed root or starting
network services. Authorize one dedicated Ed25519 public key. Keep its private
key on an independent operator device. Build from the reviewed checkout:

```bash
LUXNIX_RECOVERY_PUBLIC_KEY=/absolute/path/recovery.pub nix build --impure --no-link --print-out-paths --expr '
  let f = builtins.getFlake ("git+file://" + toString ./.);
  in f.lib.localRecovery {
    system = "x86_64-linux";
    publicKey = builtins.readFile (builtins.getEnv "LUXNIX_RECOVERY_PUBLIC_KEY");
    keymap = "de";
  }
'
```

Use the reviewed `luxnix-boot-menu` executable as above with
`--recovery-bundle /nix/store/<printed-recovery-bundle>`. It checks free EFI space
before staging the replacement. Select **LuxNix local recovery** from the
boot menu. Set `serialConsole = true;` in the build expression for a wired
`ttyS0` console at 115200 baud. At the console, copy the displayed challenge and
sign the exact text without a trailing newline on the independent device:

```bash
printf '%s' '<displayed challenge>' |
  ssh-keygen -Y sign -f /absolute/path/recovery -n luxnix-recovery |
  base64 -w0
```

Enter the resulting line at the recovery console. For hardware consoles,
verify that the available console supports pasting or budget for manual entry.
A successful signature opens a root shell in the RAM system. The LUKS passphrase
is still required to open the installed disk. The recovery image contains the
public key and does not store a password verifier. Anyone able to rewrite
unsigned EFI boot files can replace this image, so protect the EFI partition
and retain separately bootable trusted recovery media.

Before converting a production disk, rehearse this entry on the actual hardware
with a spare disk. Verify a wrong or replayed signature is refused, unlock a
test root, and recover from a broken generation. Keep the production disk
unchanged until that rehearsal and the independent restore test pass.

## Identify the disk state

The partition itself is the proof of its state:

```bash
luxnix-boot-recover classify --partition /dev/disk/by-partlabel/nixos_root
```

Use the root partition named in the host profile or migration plan; the label above
is an example. This only reads and is safe to repeat. On a running host,
`devenv shell luxnix recover --partition <path>` prints the same procedure.

| State | Bootable generations | Next step |
| --- | --- | --- |
| `plaintext` | Those that mount the partition directly | [Select a generation](#select-a-matching-generation) |
| `encrypting` | None until encryption finishes | [Resume encryption](#resume-interrupted-encryption) |
| `encrypted` | Those that mount `/dev/mapper/cryptroot` | Unlock, then [select a generation](#select-a-matching-generation) |
| `unknown` | None | [Unrecognized partition](#unrecognized-partition) |

Selection proceeds only when every probe succeeds and the layout matches; a cold
boot then confirms the choice.

## Select a matching generation

On an encrypted disk, unlock first:

```bash
cryptsetup open --type luks2 /dev/disk/by-partlabel/nixos_root cryptroot
```

Mount the root subvolumes and the EFI partition, from the mapper device when
encrypted or the partition when plaintext:

```bash
device=/dev/mapper/cryptroot    # or /dev/disk/by-partlabel/nixos_root
mount -o subvol=root "$device" /mnt
mount -o subvol=nix "$device" /mnt/nix
mount -o subvol=home "$device" /mnt/home
mount -o subvol=persist "$device" /mnt/persist
mount -o subvol=log "$device" /mnt/var/log
mount /dev/disk/by-partlabel/boot /mnt/boot
```

List the generations, preview a choice, then add `--apply` to select it:

```bash
luxnix-boot-recover generations --root /mnt
luxnix-boot-recover restore --root /mnt --generation <N>
```

`restore` accepts only generations that match the disk and changes only the system
profile and boot entries. Reboot when it finishes.

## Resume interrupted encryption

The LUKS2 header keeps the progress. Leave the partition as it is. When conversion
started from the staged LuxNix migration entry, that entry stays the firmware
default until the installer verifies that the installed entry and
`loader.conf` select the planned encrypted system. Boot the migration entry
and run in its root terminal:

```bash
luxnix-migration run --apply
```

To accept a layout an administrator has already reviewed, use
`luxnix-migration recover --assessor <name> --apply`.

## When the RAM environment has a black screen

The RAM environment is the minimal NixOS profile with a compressed read-only
store; it loads no desktop, applications or host closure, and the loader checks
memory before copying. It boots with basic graphics (`nomodeset`), visible kernel
messages, and the selected console last, so on `tty1` errors and the approval
prompt appear on the attached screen (a `ttyS0` build uses the serial console).

A blank screen alone does not mean RAM ran out. Follow
[If the screen stays black](migration-environment.md#if-the-screen-stays-black):
switch to the first console, rebuild images made before the console fix, and use
SSH after a remote start. Keep the existing system and recovery entries, and
report whether the screen went blank before or after the first kernel messages.
The UEFI VM test covers boot and keyboard approval with 5 GiB RAM; each physical
display is confirmed on the host.

## Unrecognized partition

Compare the partition with the disk identity in the migration plan, keep the disk
unchanged, and take a full-disk image before any repair. Restore a LUKS2 header
backup only to the exact partition the plan names.

## When a rebuild is refused

The preflight runs on the host for `nixos-rebuild switch`, `boot`, `test` and
`dry-activate`, `nho`, `nhb`, Ansible, `luxnix-safe-activate` and `nixos-install`.
A refusal names each cause, leaves disks and boot entries as they were, and removes
the refused generation from the boot menu. Compare at any time (read-only):

```bash
luxnix-root-preflight status
```

| Code | Meaning | Fix |
| --- | --- | --- |
| `root-not-luks` | Configuration expects encryption; the disk is plaintext | Complete the [preservation migration](boot-storage-quickstart.md#preserve-an-existing-installation); compatibility requires existing encrypted containers |
| `root-is-luks` | Configuration expects plaintext; the disk is encrypted | Select `boot-luks` for this host |
| `root-reencrypting` | Encryption is still in progress | [Resume encryption](#resume-interrupted-encryption) |
| `mapping-missing`, `mapping-identity` | `cryptroot` is closed or backed by another device | Boot the matching generation and check the disk |
| `partition-identity`, `disk-missing`, `partition-missing` | The partition is not on the declared disk | Check the host's disk facts against the real hardware |
| `luks-uuid` | The header differs from the pinned UUID | Treat it as a replaced disk or header until confirmed |
| `mount-*`, `subvolume` | Mounts differ from the configuration | Align the layout and the configuration |
| `recovery-credential` | No tested passphrase matches this header | Run `sudo luxnix-setup-boot-password` (repeatable) |
| `esp-capacity`, `esp` | The EFI partition lacks space for this generation | Remove old generations |
| `no-fallback-generation` | Warning only, never a refusal: no other boot entry matches this disk | Keep recovery media ready until a second generation is installed. Remove profile generations that never received a boot entry (see [switching the live generation](deployment-guide.md#switching-the-live-generation-without-a-restart)). No restart is needed on a running encrypted host |

### gc-05: rebuild refused before conversion

gc-05's inventory selects `boot-luks`, and `autoconf/config.yml` supplies its
in-place migration profile. These describe the target; they do not encrypt the
installed disk. If preflight reports Btrfs on `nixos_root`, the new generation
cannot boot and is withdrawn from the system profile. Rebooting therefore keeps
the previous generation. Repeated rebuilds cannot complete conversion.

From the reviewed clean checkout **on gc-05**, run `luxnix-root-preflight status`
to inspect the installed contract, then follow the preservation workflow with
`devenv shell luxnix migrate`. It requires independent recovery storage, verified
backups and credentials, and explicit approval before conversion in RAM. The
profile's disk identity must match the attached hardware. gc-05 has no legacy
encrypted containers; selecting `legacy-containers` with empty volumes is invalid.

The obsolete host-specific LX-Annotate 1.2.2 pin has also been removed: it fails
the current build's runtime-path contract. gc-05 now inherits the shared release.
Build the complete candidate before migration; successful Nix evaluation alone
does not run the wheel's build checks.

`luxnix-admin-password` changes the account credential only. Keep the newly
installed hash and import the matching credential pair into controller custody
as described in [admin passwords](admin-passwords.md); the disk passphrase is
separate. After conversion, complete the migration's installation and cold-boot
acceptance before relying on the new generation. An override cannot admit a
physical root mismatch.

### Audited override

Physical mismatches always stop. For other findings, an administrator at a root
terminal can allow one activation of one exact system:

```bash
sudo luxnix-root-preflight override --system <closure> --operator <name> --reason <text>
```

The override lasts 15 minutes, is used once, and is recorded in
`/var/lib/luxnix/root-guard-audit.jsonl` and the system journal.

The preflight also runs when `NIXOS_NO_CHECK=1` is set: `sudo` drops the variable,
and `switch-to-configuration` checks and logs its use itself. Root can still write
the EFI partition directly, so root access remains the trust boundary.

## After encryption

Once `devenv shell luxnix verify` passes and the host has cold-booted, set
`boot-luks` and pin the UUID that `verify` reports, in
`ansible/inventory/host_vars/<host>.yml`, then regenerate:

```yaml
host_luxnix:
  storage.operatorUnlocked.layout: '"boot-luks"'
  storage.operatorUnlocked.rootIdentity.luksUUID: '"<uuid>"'
```

Plaintext generations stay in the boot menu without booting the encrypted disk.
Generations built before the guard carry no `root-storage.json`; recover them
manually with this page.

## What the fallback check proves

For systemd-boot it confirms an entry's kernel and initrd exist and that the entry
boots its generation. For Secure Boot images it confirms the file name, because
the image is signed as one file. A cold boot on the machine is the final proof.
