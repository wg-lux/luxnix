"""Read-only EFI generation diagnostics for the wizard and offline repair kit."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

from lx_administration.storage import root_guard as guard


def describe(root: Path, system: str, host: str, partition: str, luks_uuid: str) -> str:
    """Compare a retained generation's own initrd declaration with the mounted root."""
    if not guard.CLOSURE.fullmatch(system):
        return "unknown system closure"
    try:
        contract = guard.contract_path(system, root).resolve(strict=True)
        if not (
            contract.is_relative_to(root / "nix/store") and contract.is_file() and contract.stat().st_size <= 1024**2
        ):
            return "unverified root contract location"
        spec = json.loads(contract.read_text())
        if spec["version"] != 1 or spec["host"] != host:
            return "different host or unknown contract version"
        initrd = spec["initrd"]
        if spec["layout"] != "boot-luks" or initrd["unlocks_root"] is not True:
            return "no declared LUKS root unlock"
        target = spec["root"]
        if (
            initrd["systemd"] is not True
            or target["mapping"] != "cryptroot"
            or target["partition"] != partition
            or target["expected_luks_uuid"] not in (None, luks_uuid)
            or spec["mounts"]["/"]["device"] != "/dev/mapper/cryptroot"
        ):
            return "root unlock settings differ from this target"
        if initrd["plaintext_bridge"] is True:
            return "LUKS2 unlock configured (bridge checks LUKS2 first)"
        return "LUKS2 unlock configured"
    except (OSError, KeyError, TypeError, ValueError):
        return "missing or unreadable root contract"


def report(plan: dict, root: Path) -> None:
    """Diagnostic only. Never authorize installation or change the boot default."""
    try:
        partition = plan["config"]["in_place"]["root_device"]
        if not (root / "boot").is_mount() or guard.mounted_root_state(root) != guard.ENCRYPTED:
            print("Generation check needs a fully encrypted mounted root and its EFI partition.")
            return
        luks_uuid, _, _ = guard.boot.key_device(partition, "cryptroot")
        entries = guard.esp_generations(root / "boot")
        print("Retained EFI entries (declared root unlock only, boot unverified)")
        if not entries:
            print("No NixOS entries with identifiable boot files found.")
        for number, system in sorted(entries.items(), reverse=True):
            label = (
                describe(root, system, plan["spec"]["host"], partition, luks_uuid) if system else "unknown EFI image"
            )
            planned = " (planned system)" if system == plan["config"]["closure"] else ""
            print(f"  Generation {number}{planned}: {label}")
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Cannot determine retained root unlock settings: {error}")
