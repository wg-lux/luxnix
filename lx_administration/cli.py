"""Encrypted installation by default; preservation is an explicit operation."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import cast

USAGE = """\
Usage: luxnix [--profile <file.yml>] | <command> [options]

  setup              Show machine setup workflows and boot-LUKS helpers (default)
  transfer MANIFEST  Preview local vault handoff (--apply to publish, --verify to check)
  wizard             Review configuration, --apply it or run a setup stage
  wizard network     Plan Ethernet, manage fleet addressing or connect this installer
  wizard encrypt     Review disks and choose an in-place encryption step
  backup             Plan, list, verify or free local migration copies
  prepare            Save the migration plan (changes no disk; safe to repeat)
  status             Show migration stage and evidence (read-only; safe to repeat)
  inspect            Verify existing encrypted storage (HOST)
  profile HOST       Draft installer YAML from the configured disks on this machine
  install            Start or resume guided fresh installation (--profile builds directly)
  install --profile FILE --iso  Build a bootable host ISO without writing a USB
  migrate            Encrypt root in place, step by step (resumes; safe to rerun)
  migrate --launch-ram  Guide recovery, then offer one-shot RAM boot and reboot
  ram push HOST      Prepare the RAM image on HOST without typing a store path
  ram [HOST]         Preview RAM startup; --apply retains typed confirmation
  verify             Check the real disk against the plan (read-only; safe to repeat)
  recover            Show the recovery procedure for this disk (--partition <path>);
                     with --assessor, accept the layout after interrupted encryption
  retire-containers  Remove the old containers after acceptance (--apply deletes)
  storage <action>   Any boot-storage-setup action, for administrators

Inside the devenv shell run `luxnix ...`; from outside, `devenv shell luxnix ...`.
"""

# What each command changes, shown before it runs.
EFFECTS = {
    "prepare": "Writes the plan to recovery media; no disk changes. Safe to repeat.",
    "status": (
        "Reads saved migration state; only tightens permissions of its own state "
        "files. Safe to repeat."
    ),
    "migrate": (
        "Guides each step and asks before any disk change. Safe to rerun; it resumes."
    ),
    "verify": (
        "Reads the disk against the saved plan; only tightens permissions of its "
        "own state files. Safe to repeat."
    ),
    "recover": (
        "Read-only without --assessor; with --assessor --apply it accepts the "
        "existing layout and never formats."
    ),
}

# Each operator command is one existing boot-storage-setup action.
COMMANDS = {
    "prepare": ["plan"],
    "status": ["status"],
    "migrate": ["guide"],
    "verify": ["verify"],
    "recover": ["recover"],
    "retire-containers": ["retire-containers"],
    "storage": [],
}


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    command, *rest = argv or ["setup"]
    if command in {"-h", "--help", "help"}:
        print(USAGE, end="")
        return
    if command.startswith("-"):
        command, rest = "install", argv
    if command == "setup":
        if rest not in ([], ["-h"], ["--help"]):
            sys.exit("Usage: luxnix setup")
        from lx_administration.storage import fresh_install
        from lx_administration.yaml import load_unique_yaml_file

        catalog_path = Path(__file__).resolve().parents[1] / "devenv/commands.yml"
        catalog = cast(dict, load_unique_yaml_file(catalog_path))
        print("Machine setup and inventory: docs/getting-started.md")
        print("Credential preparation: docs/machine-secrets-checklist.md")
        print("Installation and recovery: docs/boot-storage-quickstart.md\n")
        fresh_install.main([])
        print("\nInstalled boot-LUKS host commands:")
        for entry in catalog["native_commands"]:
            if entry.get("installed_layout") == "boot-luks":
                print(f"  {entry['usage']}\n    {entry['summary']}")
        return
    if command in {"wizard", "transfer"}:
        from lx_administration import wizard

        (wizard.main if command == "wizard" else wizard.transfer)(rest)
        return
    if command == "profile":
        from lx_administration.storage import fresh_install

        fresh_install.profile_main(rest)
        return
    if command == "backup":
        from lx_administration.storage import migration_data

        migration_data.main(rest)
        return
    if command == "ram":
        from lx_administration.storage import ram_boot

        ram_boot.main(rest)
        return
    if command == "install" and not rest and sys.stdin.isatty():
        from lx_administration import setup_guide

        setup_guide.main([])
        return
    if command in {"install", "inspect"}:
        from lx_administration.storage import fresh_install

        fresh_install.main(["--inspect", *rest] if command == "inspect" else rest)
        return
    if command not in COMMANDS:
        sys.exit(f"Unknown command: {command}\n\n{USAGE}")
    if command in EFFECTS:
        print(EFFECTS[command], file=sys.stderr)
    if command == "recover" and "--assessor" not in rest:
        from lx_administration.storage import root_recovery

        root_recovery.main(["classify", *rest])
        return
    from lx_administration.storage import boot_setup

    boot_setup.main([*COMMANDS[command], *rest])


if __name__ == "__main__":
    main()
