# Hardware Setup

This document covers hardware prerequisites and host-specific files required before deployment.

## Prerequisites

- An `x86_64-linux` target supported by the selected host configuration
- UEFI for fresh installations
- A whole system disk with a verified by-id path, serial and size
- For a [fresh installation](getting-started.md#start-on-bare-metal), a
  trusted live USB, the prepared installer closure, persistent state and
  encrypted credential storage independent of the selected disks

First boot uses the root passphrase. A USB unlock key is an optional later
enrollment. Keep the installation media separate from any unlock key.

Check UEFI mode:

```bash
[ -d /sys/firmware/efi ] && echo "UEFI" || echo "BIOS"
```

## Choose the host files

`systems/x86_64-linux/<host>/default.nix` is the only file required for every
exported host. It is a generated output; change inventory inputs or templates
and regenerate it instead of editing it directly.

The optional Home Manager output is also generated:

- `homes/x86_64-linux/<user>@<host>/default.nix`: Required only when the host
  has a Home Manager configuration. Configure it through
  `ansible/inventory/home-hosts.yml` and
  `ansible/inventory/host_vars/home/<host>.yml`.

Only the adjacent hardware files below are maintained beside the generated
system entry point:

| File | When it is needed |
| --- | --- |
| `disks.nix` | Required when the host entry point imports it for a disko-based installation. |
| `hardware-configuration.nix` | Required only when the host entry point imports generated hardware configuration. |

Inspect the imports in the generated `default.nix` before creating either
adjacent file. An unused hardware file makes ownership less clear and does not
affect evaluation.

## Fresh installation without Devenv

On a plain live USB, collect the [hardware record](boot-storage-quickstart.md#fresh-installation)
at the target console. The target needs no checkout for this route.
On the controller, [register and render the host](getting-started.md#continue-a-fresh-installation).
At **Declare the target disks**, press Enter and type `manual`. Use this
route for one new, empty internal disk only.

1. Run the displayed checks on the target. Confirm UEFI boot. Exclude USB
   devices, partitions, mounted or read-only disks and disks with signatures.
2. On the controller enter the whole by-id path, exact serial, byte count and
   DMI product UUID. Compare the displayed disk with the target console.
3. Review the proposed `disks.nix` diff. Approval writes the declaration and a
   private mode-0600 profile outside Git. Existing files are never replaced.
   Commit the declaration with the host changes. Keep the profile private.

The live installer checks the measurements again. For multiple disks,
use the [full hardware profile](boot-storage-quickstart.md#prepare-a-profile-manually)
and review the [array requirements](storage-arrays.md) where applicable.

`fresh-layout.nix` creates no disk swap and no `nixos` filesystem label. It
enables zram swap (20% of RAM) and forces
`luxnix.generic-settings.linux.resumeDevice` to `""`, so the inventory default
`/dev/disk/by-label/nixos` cannot make boot wait for a device that never
appears. A host that needs hibernation must declare encrypted disk swap and its
resume device in its own `disks.nix`.

## Adaptive RAM limits for background services

The `gpu_client` inventory enables the balancer when LX-Annotate and its
frontend request throttle are enabled. FFmpeg, HLS and the other background
workers share the existing `lx-annotate-background.slice`. The daemon targets
15% available host RAM. The web service and PostgreSQL stay outside this
budget. The request throttle still controls CPU and I/O, and FFmpeg retains
its own memory limits. This controls host RAM only. For GPU servers see
[training and inference modes](guides/llm-configuration.md#gpu-server-modes).

On a client, check the effective limit during a transcode and again after
the machine becomes idle. Inspect the kernel value because the daemon adjusts
it independently of the initial systemd percentage.

```bash
group=$(systemctl show -P ControlGroup lx-annotate-background.slice)
cat "/sys/fs/cgroup$group"/memory.{current,high,events}
journalctl -u luxnix-memory-balancer.service -n 20
```

Override `luxnix.memoryBalancer.reservePercent` in `host_services` to change
the reserve. Leave `services` unset for this target. Disabling the frontend
throttle also removes its shared slice and the automatic RAM controller.

On hosts outside the client group, the balancer is off by default. To protect
interactive work during builds, merge these settings into `host_services`.

```yaml
host_services:
  luxnix.memoryBalancer.enable: true
  luxnix.memoryBalancer.services: [nix-daemon]
  luxnix.memoryBalancer.reservePercent: 15
```

List existing `systemd.services` names without the `.service` suffix. Choose
only delay-tolerant services that have no other slice assignment. They share
one budget, so a busy service can use capacity left idle by others. Existing
per-service limits still apply. User sessions, the [gc-02 batch launcher](guides/gc-02-memory-protection.md),
OOM policy and swap configuration stay separate.

Every two seconds the daemon estimates the slice's working set by subtracting
inactive file cache from current usage. It adds available RAM, caps the sum
at usable RAM and subtracts the reserve (5–50% of usable RAM).
It adds five percentage points of headroom when less
than 10% of configured swap is free or the ten-second full memory stall average
reaches 2%. Without kernel pressure data it uses RAM and swap readings alone.
Swap and compressed zram never increase the RAM budget.

The [cgroup v2 soft limit](https://docs.kernel.org/admin-guide/cgroup-v2.html#memory-interface-files)
tightens immediately, down to the smaller of 256 MiB or a quarter of RAM.
After three readings with spare capacity it rises by up to 5% of RAM per
sample. Jobs can slow down or exceed the limit. The daemon sends no kill
signals and cannot guarantee free RAM or prevent an OOM kill.

Follow the [Autoconf workflow](autoconf.md) and review the generated changes
before [deployment](deployment-guide.md). Changing slice membership can
restart selected services. Check the actual kernel limit and recent decisions
on the host after activation.

```bash
systemctl show nix-daemon.service -p ControlGroup
cat /sys/fs/cgroup/system.slice/system-luxwork.slice/memory.{current,high}
journalctl -u luxnix-memory-balancer.service -n 20
```

Invalid readings stop the daemon without raising the last limit. Systemd
retries after five seconds. A normal stop restores the static limit of RAM minus
the configured reserve. Set `luxnix.memoryBalancer.enable: false`, regenerate
and redeploy to remove the adaptive limit. The client's existing worker
slice remains in place while the frontend throttle is enabled.

## Hardware-configuration workflow

Use this workflow only when the selected host imports
`hardware-configuration.nix`:

On the target, inspect the hardware configuration without writing files.

```bash
sudo nixos-generate-config --show-hardware-config
```

Review the required hardware drivers for
`systems/x86_64-linux/<host>/hardware-configuration.nix`. Exclude the live
USB's mounts and swap. Disko owns the installed filesystem layout.

Do not add that file solely because `nixos-generate-config` produced one; the
host entry point must import it for the file to be effective.

## Disk setup validation

When `default.nix` imports `disks.nix`, inspect the target machine before
deployment:

```bash
lsblk
```

Then verify:

- Device paths in `disks.nix` are correct
- Partitioning/encryption layout matches your intent

## Mount configured persistent storage

For a machine whose persistent-storage provider, expected drive serial, and
mount point are already configured, the cataloged local helper is:

```bash
devenv shell mount-persisting-storage
```

Inspect `lsblk` first and confirm the selected device. The helper reads
sensitive storage settings and may mount a local device, so treat it as a
confirmation-required operation; do not pass credentials on the command line.

## First boot and later changes

Complete the [first boot and registration checks](getting-started.md#first-boot-and-registration)
after installation. For subsequent changes follow the [deployment guide](deployment-guide.md).
Remote activation requires [safe-switch](deployment-guide.md#safe-remote-activation).

## Password/secret path note

If your setup uses managed admin passwords, follow [Admin Password Creation and Rotation](./admin-passwords.md).
Do not rely on undocumented local paths like `etc/user-password/files`.

## Boot decryption setup

For the optional filesystem key on an installed boot-LUKS host, follow
[USB key unlock](boot-storage-migration.md#usb-key-unlock-experimental).
The instructions below apply only to the separate reserved-partition module.

LuxNix provides the opt-in `boot-decryption-stick` enrollment command and
compatibility command names for gs-01 and gs-02. They share one implementation.
The old ext4/raw-offset layout is unsafe and is no longer accepted. Do not rerun
an old setup command, format an existing stick, or remove an enrolled keyslot to
migrate it. Retain the old stick and independently tested recovery credentials
until a separately prepared replacement has passed a real cold-boot test.

Prepare a **separate, dedicated GPT Linux-reserved partition** through a reviewed
operator partitioning procedure. Its type GUID must be
`8DA63339-0007-60C0-C436-083AC8230908`, its partition label `luxnix-boot-key`,
and its selected key region all zero. It must have no filesystem/signatures,
mounts or device holders. Enrollment never partitions, formats or mounts a disk.
Never repurpose a filesystem partition by changing only its type or label.
The stick contains an unencrypted unlock credential: physically protect it and
keep independent recovery custody. A dedicated partition reserves the key bytes
from filesystem allocation; it does not conceal those bytes.

After enabling the appropriate module and rebuilding through the reviewed
workflow, run its command as root with
`--key-partition /dev/disk/by-partuuid/<reviewed-PARTUUID>`. Review the LUKS
partition labels configured by that module and choose a new
`configurationOutputPath`; existing output is preserved. Confirm the displayed
PARTUUID explicitly. All swap must be disabled during enrollment. The key lives
only in an anonymous RAM descriptor, is written and read back on the reserved
partition, enrolled into each LUKS target and tested before configuration
publication. It is never written to the invoking directory. The key length is
exactly `bs * count` bytes; offsets are exact bytes within the reserved partition
and never rounded by block size. `offsetM` now defaults to zero. An interrupted
enrollment retains both the partition and existing keyslots for operator review;
do not retry by replacing the key bytes. The pure renderer can reconstruct the
configuration from the recorded PARTUUID, byte offset and total key size.

For review-only rendering, use `luxnix-render-boot-decryption-config` with
`--key-partuuid`, `--offset-bytes`, `--keyfile-size` and `--luks-device`.
The removed `--usb-uuid` filesystem-offset contract fails closed. See
[Nix Quality](./nix-quality.md#generated-files) for a disposable render example.

The persisting-drive mount helper matches physical hardware serials exactly,
selects the unique unlocked encrypted filesystem below that device, rejects
ambiguous devices or multiple filesystem mappings and verifies the mounted block identity. It leaves filesystem
selection to the device instead of forcing ext4. Persistent secret storage must
also pass the shared encryption/swap verifier; unlock encrypted storage through
the established workflow first. A mountpoint already in use by another device
is an error, not successful setup.

## Manual recovery and provider templates

The legacy wipe-and-reinstall template has been removed. The remaining
recovery template is deliberately not exposed as a canonical command:

- `recover-files-live-boot.sh` is a site-specific `gc-06` live-boot recovery
  template with fixed devices, subvolumes, repository path, and host target.

Their machine-readable status and required review points live in the
[manual operations catalog](https://github.com/wg-lux/luxnix/blob/main/scripts/manual-operations.yml).
Do not stream the script into a privileged shell. Existing hosts use the
[in-place root encryption workflow](boot-storage-quickstart.md); recovery must
preserve the installed data and use the actual encrypted devices.

## Next steps

- Continue with [Deployment Guide](./deployment-guide.md)
- Run preflight checks from [Getting Started](./getting-started.md#preflight-checklist)
