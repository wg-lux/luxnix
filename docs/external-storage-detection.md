# External storage detection

**Schema version:** 1

**Service:** `endoreg-mount-persisting-storage.service`

**Timer:** `endoreg-mount-persisting-storage.timer`

**Scope:** Local external-storage discovery and verification; no data migration or device enrollment.

## Detection

**Inventory:** JSON block-device inventory from `lsblk`.

**Candidates:** Physical disks marked USB, removable, or hot-pluggable.

**Interval:** 30 seconds after each check; 1-second timer accuracy.

**Timeout:** 30 seconds per check

## States

**Absent:** No enrolled identity or external disk; idle success.

**Enrollment required:** Disks detected without an enrolled identity; report candidates without mounting.

**Configured device absent:** Enrolled partition disconnected and target unmounted; idle success.

**Verified:** Mounted device matches the enrolled identity before and after the operation.

**Unverified existing mount:** Target is mounted without an enrolled identity; fail and preserve it.

**Lost:** Device disappeared, changed identity, or differs from the mount; fail and preserve the mount.

**Mount failed:** Preserve the command's exit status and report failure.

## Enrollment

**Source:** Canonical host inventory YAML. Regenerate and review with Autoconf.

### Options

- `roles.endoreg-client.paths.storagePersistingDeviceId`
- `roles.endoreg-client.paths.storagePersistingDevicePart`
- `roles.endoreg-client.paths.storagePersistingMountPoint`

**Identity:** Verify the exact `/dev/disk/by-id` basename and partition on the host.

**Protection:** Verify encryption and authorized use before enrollment. Discovery does not authorize plaintext storage or raw-media export.

**Prohibited:** Automatically select, format, unlock, unmount, or replace unknown disks.

## Diagnostics

- journalctl -u endoreg-mount-persisting-storage.service --since today
- systemctl status endoreg-mount-persisting-storage.timer
- lsblk --json --paths --output NAME,TYPE,TRAN,RM,HOTPLUG

**Logging:** Decisions and mount attempts emit `endoreg.external_storage` JSON events.
