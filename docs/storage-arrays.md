# Storage arrays

A storage array keeps data available when a disk fails. LuxNix builds each array
as Linux MD RAID, encrypts it with one LUKS2 mapping and puts one Btrfs
filesystem on top. An array is not a backup.

## Declare an array

For a new host, the [hardware interview](getting-started.md#hardware-and-raid)
can declare a separate system disk and a two-member RAID1 or four-member RAID10
archive. The regular install guide's disk step selects only the system disk.
For manual setup, add the array to `host_luxnix` in the host's inventory file.

```yaml
host_luxnix:
  storage.arrays.archive.level: 1
  storage.arrays.archive.members: '[
    "/dev/disk/by-id/<first-disk>"
    "/dev/disk/by-id/<second-disk>" ]'
  storage.arrays.archive.subvolumes.storage: '"/archive"'
```

| Level | Disks | Survives |
| --- | --- | --- |
| 1 | Two or more | Failure of all but one disk |
| 10 | Four or more | One failed disk; more only if they do not share data copies |

Members are whole disks that nothing else uses. The smallest disk limits the
capacity. The host must use the `boot-luks` layout, and its `disks.nix` must
apply `../encrypted-layout.nix` directly or through `../fresh-layout.nix`.
Then run Autoconf and evaluate the host.

The mapping is named after its role or mountpoint, for example
`/dev/mapper/luxnix-data-archive` for `/archive`.

## Install

Include the system disk and every member in the private hardware profile.
The controller's `luxnix install` prepares the bundle. **The live installer
erases every disk in the profile, including the system disk, after
`--apply` and typed confirmation.** Follow the
[fresh installation steps](boot-storage-quickstart.md#fresh-installation). The installer lists each
array and its members before you confirm the erasure. It stops if an old array
also uses a disk you did not select, or if the new array is incomplete.

`luxnix migrate` cannot create or convert arrays. To keep existing data, back it
up, verify a restore, install, then restore.

## Monitoring

- A failed or missing disk writes a critical message: `journalctl -t luxnix-array`.
  Nothing sends this message to a person yet.
- `luxnix-array-scrub-<name>.timer` compares all members every month. The service
  fails if they differ or the array is degraded.
- A monthly Btrfs scrub finds corrupted data. It cannot repair the data from the
  other disk, because Btrfs sees only one device. Restore from backup.

## Replace a failed disk

Use root on the host. The new disk must be blank and at least as large as the
old one. Check its by-id path twice: these commands write to it.

```bash
cat /proc/mdstat
mdadm --detail /dev/md/<array>
sgdisk --new=1:0:0 --typecode=1:FD00 --change-name=1:array-<array>-<position> /dev/disk/by-id/<new-disk>
udevadm settle
mdadm --manage /dev/md/<array> --add /dev/disk/by-partlabel/array-<array>-<position>
mdadm --wait /dev/md/<array>
```

`<position>` is the failed disk's place in `members`, counted from 1. If the
failed disk is still attached, first remove it:
`mdadm --manage /dev/md/<array> --fail <partition> --remove <partition>`.

Afterwards put the new by-id path at the same position in the inventory and
regenerate. Finish with `systemctl start luxnix-array-scrub-<array>`.
