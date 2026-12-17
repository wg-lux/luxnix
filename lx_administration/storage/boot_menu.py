"""Publish manually selected LuxNix systemd-boot entries on a mounted ESP."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from . import root_guard
else:
    import root_guard


ACCEPTED = "luxnix-accepted"
RECOVERY = "luxnix-local-recovery"
GCROOTS = Path("/nix/var/nix/gcroots")
OPTIONS = re.compile(r"\binit=(/nix/store/[^/\s]+)/init\b")


def publish_file(target: Path, source: Path | None, text: str = "") -> None:
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as pending:
        temporary = Path(pending.name)
        try:
            if source is None:
                pending.write(text.encode())
            else:
                with source.open("rb") as stream:
                    shutil.copyfileobj(stream, pending)
            pending.flush()
            os.fsync(pending.fileno())
            os.replace(temporary, target)
            fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temporary.unlink(missing_ok=True)


def entry_fields(entry: Path) -> dict[str, str]:
    fields = {}
    for line in entry.read_text().splitlines():
        content = line.strip()
        if not content or content.startswith("#"):
            continue
        name, value = content.split(None, 1)
        if name in fields:
            raise ValueError(f"Repeated {name} field in {entry.name}")
        fields[name] = value
    return fields


def publish_entry(
    esp: Path,
    name: str,
    title: str,
    kernel: Path,
    initrd: Path,
    options: str,
    *,
    closure: Path | None = None,
    gcroots: Path = GCROOTS,
) -> None:
    # Each entry alternates between two owned slots. Publish the new entry only
    # after its complete payload and GC root are durable.
    entry = esp / "loader/entries" / f"{name}.conf"
    active = None
    if entry.exists():
        active = re.fullmatch(
            rf"/EFI/luxnix/{name}-([ab])/kernel\.efi",
            entry_fields(entry).get("linux", ""),
        )
        if active is None:
            raise ValueError(f"Unexpected payload path in {entry.name}")
    old = active[1] if active else None
    slot = "b" if old == "a" else "a"
    relative = Path("EFI/luxnix") / f"{name}-{slot}"
    payload = esp / relative
    payload.mkdir(parents=True, exist_ok=True)
    for filename in ("kernel.efi", "initrd.efi"):
        (payload / filename).unlink(missing_ok=True)
    required = kernel.stat().st_size + initrd.stat().st_size + root_guard.ESP_MARGIN
    if shutil.disk_usage(esp).free < required:
        raise ValueError(f"EFI partition needs {required} bytes free for {title}")
    if closure is not None:
        root = gcroots / f"{name}-{slot}"
        root.unlink(missing_ok=True)
        root.symlink_to(closure)
        subprocess.run(["sync", "-f", str(gcroots)], check=True)
    publish_file(payload / "kernel.efi", kernel)
    publish_file(payload / "initrd.efi", initrd)
    publish_file(entry, None,
                 f"title {title}\nsort-key zz-luxnix\nlinux /{relative}/kernel.efi\n"
                 f"initrd /{relative}/initrd.efi\noptions {options}\n")
    if old is not None:
        previous = esp / "EFI/luxnix" / f"{name}-{old}"
        for filename in ("kernel.efi", "initrd.efi"):
            (previous / filename).unlink(missing_ok=True)
        if closure is not None:
            (gcroots / f"{name}-{old}").unlink(missing_ok=True)


def accept(esp: Path) -> None:
    closure = Path("/run/booted-system").resolve(strict=True)
    if closure != Path("/run/current-system").resolve(strict=True):
        raise ValueError("The live system differs from the cold-booted generation")
    spec = json.loads((closure / "etc/luxnix/root-storage.json").read_text())
    if spec["bootloader"]["kind"] != "systemd-boot":
        raise ValueError("This retention command requires systemd-boot")
    if esp != Path(spec["bootloader"]["esp"]):
        raise ValueError("EFI mount does not match the booted storage contract")
    seen = root_guard.observe(spec, system=str(closure))
    result = root_guard.assess(
        spec, seen, action="dry-activate", system=str(closure)
    )
    if result:
        root_guard.report(result)
        raise ValueError("The booted generation did not pass storage preflight")
    if root_guard.mounted_root_state(Path("/")) != root_guard.classify_root(
        seen["signature"], seen["luks"]
    ):
        raise ValueError("Cannot verify the mounted root")
    profile = Path("/") / root_guard.PROFILE_DIR / "system"
    if profile.resolve(strict=True) != closure:
        raise ValueError("The persistent system profile differs from the booted system")
    generation = re.fullmatch(r"system-(\d+)-link", os.readlink(profile))
    if generation is None or root_guard.esp_generations(esp).get(
        int(generation[1])
    ) != str(closure):
        raise ValueError("No matching normal boot entry for the running generation")
    normal = f"nixos-generation-{generation[1]}.conf"
    fields = entry_fields(esp / "loader/entries" / normal)
    if "devicetree" in fields:
        raise ValueError("Device-tree boot entries are unsupported")
    response = input("Type ACCEPT COLD BOOT after application acceptance: ")
    if response != "ACCEPT COLD BOOT":
        raise ValueError("Acceptance cancelled")
    publish_entry(
        esp, ACCEPTED, "LuxNix last accepted system",
        esp / fields["linux"].lstrip("/"), esp / fields["initrd"].lstrip("/"),
        fields["options"], closure=closure,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--esp", type=Path, default=Path("/boot"))
    parser.add_argument("--recovery-bundle", type=Path)
    args = parser.parse_args()
    try:
        if os.geteuid() or not os.isatty(0):
            raise ValueError("Use sudo from an operator terminal")
        esp = args.esp.resolve(strict=True)
        subprocess.run(
            ["findmnt", "--mountpoint", str(esp), "--types", "vfat", "--noheadings"],
            check=True, stdout=subprocess.DEVNULL,
        )
        if not (esp / "loader/entries").is_dir():
            raise ValueError("No systemd-boot entries on the EFI partition")
        secure = Path("/sys/firmware/efi/efivars")
        flags = list(secure.glob("SecureBoot-*"))
        if len(flags) != 1 or flags[0].read_bytes()[4:] != b"\0":
            raise ValueError("This command requires UEFI with Secure Boot disabled")
        fd = os.open("/run/lock/luxnix-boot-menu.lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.recovery_bundle is None:
                accept(esp)
            else:
                bundle = args.recovery_bundle.resolve(strict=True)
                options = (bundle / "kernel-params").read_text().strip()
                if not OPTIONS.search(options) or "\n" in options:
                    raise ValueError("Invalid local recovery bundle")
                if not stat.S_ISREG((bundle / "kernel").stat().st_mode):
                    raise ValueError("Invalid recovery kernel")
                publish_entry(
                    esp, RECOVERY, "LuxNix local recovery",
                    bundle / "kernel", bundle / "initrd", options,
                )
        print("Boot menu entry published. The default was preserved.")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Could not publish boot entry: {error}\n")


if __name__ == "__main__":
    main()
