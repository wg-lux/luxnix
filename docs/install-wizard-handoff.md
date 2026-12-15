# Install wizard handoff

For the agent or contributor who continues `luxnix wizard`. Written 2026-12-15.

See the [operator guide](getting-started.md#inventory-wizard) for the current
wizard. It supports target reports, standalone setup, inventory preview or
application, guarded execution and [storage arrays](storage-arrays.md).

## Current state

| Part | State |
| --- | --- |
| Wizard: `lx_administration/wizard.py`, `machine-purposes.yml`, `packages/lux-wizard/` | Drafts host, groups, roles and the study receiver. |
| Wizard disks: `wizard_hardware.py`, `systems/x86_64-linux/fresh-layout.nix` | Reads a target report and drafts a root disk plus an optional `archive` array. |
| Array options and monitoring: `modules/nixos/luxnix/storage-arrays/` | Done. Focused tests pass. |
| Shared disk layout: `systems/x86_64-linux/encrypted-layout.nix` | Adds declared arrays to the host's disks. |
| Installer: `lx_administration/storage/fresh_install.py`, `fresh-installer.nix` | Accepts RAID1 and RAID10, names each array before erasure and rejects incomplete arrays. |
| gs-01 | `/archive` is declared as a two-disk RAID1. The host evaluates without failed assertions. Its real disks are unchanged. |
| VM test: `boot-storage-fresh-array` | Written, **never run or evaluated**. |

All of this is uncommitted on the shared `prototype` checkout. The array and
wizard changes belong to separate work; commit them separately.

## Do first

1. Run the VM test when no other large job is running:

   ```bash
   nix build .#checks.x86_64-linux.boot-storage-fresh-array --no-link -L
   ```

   It installs on two mirrored disks, boots with one missing, then replaces it
   with the commands from the array guide. Until it passes, do not install an
   array on a real machine.

2. Check the startup timeout. Generated `crypttab` entries wait 30 seconds for
   `/dev/md/<array>`. mdadm may also wait about 30 seconds before it starts an
   array with a missing disk. The VM test uses its own `crypttab` entry without
   this limit, so it cannot detect the race. Likely fix: a longer timeout for
   array devices in `modules/nixos/luxnix/operator-unlocked-storage/boot.nix`.

3. Run the existing `boot-storage-fresh-multidisk` VM test. The array variant
   changed its shared test file.

## Wizard storage checks

The wizard takes a target report and requires explicit disk selection. It
creates one system disk declaration through `fresh-layout.nix` and puts
only the array declaration into inventory. See `tests/test_install_wizard.py`.
The operator can defer storage. The guarded fresh installer performs all
formatting and confirms the device identities separately.

## Other open work

- **Alerts:** array failures reach only the journal. Decide who receives them.
- **gs-01:** erasing its disks is not approved. Backup, restore rehearsal and
  keys come first; see `systems/x86_64-linux/gs-01/storage-node-rollout.yml`.
  `luxnix install` erases the system disk too, while phase 4 of that plan keeps
  it. Resolve this before scheduling the work.
- **gs-02:** its Btrfs `/archive` holds data and needs its own plan.
- **`CLAUDE.md`:** it lacks the array and wizard rules added to `AGENTS.md`.

Known failing tests that predate the array work:

| Test | Cause |
| --- | --- |
| `test_documentation_contract.py`: superseded root guides | `BRANCHING.md` is missing from the allowed list |
| `test_devenv_command_catalog.py`: native host commands | The expected list lacks `local-account-password` |
| `test_boot_storage.py`: gc-10 MD array | Outdated; gc-10 no longer declares an array |
| `test_boot_storage.py`: gc-02 authentication | Inventory sets `allowOffline: true`; the test expects false |
| `test_boot_storage.py`: gs-02 startup gates | `.identity-salt-recovery` has no filesystem type under `boot-luks` |
| `test_boot_storage.py`: fleet boot contract | Cause unknown; it also timed out under memory pressure |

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
