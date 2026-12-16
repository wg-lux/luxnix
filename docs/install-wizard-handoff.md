# Install wizard handoff

Contributor notes for `luxnix wizard`.

See the [operator guide](getting-started.md#inventory-wizard) for the current
wizard. It supports target reports, standalone setup, inventory preview or
application, guarded execution and [storage arrays](storage-arrays.md).

## Implementation

| Part | State |
| --- | --- |
| Wizard: `lx_administration/wizard.py`, `machine-purposes.yml`, `packages/lux-wizard/` | Drafts host, groups, roles and the study receiver. |
| Wizard disks: `wizard_hardware.py`, `systems/x86_64-linux/fresh-layout.nix` | Reads a target report and drafts a root disk plus an optional `archive` array. |
| Array options and monitoring: `modules/nixos/luxnix/storage-arrays/` | Defines array requirements and schedules scrub checks. |
| Shared disk layout: `systems/x86_64-linux/encrypted-layout.nix` | Adds declared arrays to the host's disks. |
| Installer: `lx_administration/storage/fresh_install.py`, `fresh-installer.nix` | Accepts RAID1 and RAID10, names each array before erasure and rejects incomplete arrays. |
| gs-01 | `/archive` is declared as a two-disk RAID1. The declaration alone does not provision disks. |
| VM test: `boot-storage-fresh-array` | Exercises a fresh installation and degraded boot on disposable disks. |

## Validation

1. Run the VM test when no other large job is running:

   ```bash
   nix build .#checks.x86_64-linux.boot-storage-fresh-array --no-link -L
   ```

   It installs on a system disk with a separate mirrored pair, boots with
   one member missing and tests the replacement procedure from the array guide. Until it passes, do not install an
   array on a real machine.

2. Check the startup timeout. Generated `crypttab` entries wait 30 seconds for
   `/dev/md/<array>`. mdadm may also wait about 30 seconds before it starts an
   array with a missing disk. The VM test uses its own `crypttab` entry without
   this limit, so it cannot detect the race. Likely fix: a longer timeout for
   array devices in `modules/nixos/luxnix/operator-unlocked-storage/boot.nix`.

3. Run the existing `boot-storage-fresh-multidisk` VM test. The array variant
   changed its shared test file.

## Wizard storage checks

The [hardware interview](getting-started.md#hardware-and-raid) uses a target
report and explicit disk selection. It declares the system disk through
`fresh-layout.nix` and puts only the array declaration into inventory.
See `tests/test_install_wizard.py`. If the operator defers storage, the later
`setup_guide.py` disk step handles only a single system disk. The live
installer verifies device identities before formatting.

## Other open work

- **Alerts:** array failures reach only the journal. Decide who receives them.
- **gs-01:** erasing its disks is not approved. Backup, restore rehearsal and
  keys come first; see `systems/x86_64-linux/gs-01/storage-node-rollout.yml`.
  The live installer's confirmed `--apply` erases the system disk too, while
  phase 4 of that plan keeps it. Resolve this before scheduling the work.
- **gs-02:** its Btrfs `/archive` holds data and needs its own plan.

## Checks

Run these before handing back:

```bash
python -m pytest -q tests/test_storage_arrays.py tests/test_fresh_install.py tests/test_install_wizard.py
python scripts/python-quality.py
python scripts/python-quality.py --storage-types
python scripts/nix-quality.py
python scripts/lint_structure.py
```

Run one large Nix job at a time. This workstation ran out of memory on
2026-12-15 when several ran together.
