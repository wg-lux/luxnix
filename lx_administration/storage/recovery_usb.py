"""Explicit, attended preparation of disposable recovery USB media."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import sys

from lx_administration.encryption_choices import usb_path
from lx_administration.storage import boot_migration as migration, recovery_media as media

LABEL = "LX_RECOVERY"
LAYOUT = "label: gpt\ntype=linux\n"
TOOLS = ("umount", "wipefs", "udevadm", "sfdisk", "mkfs.ext4", "e2fsck")


@dataclass(frozen=True)
class Drive:
    name: str
    serial: str
    size: int
    sequence: int


def inspect(link: Path, excluded: set[int], *, prepared: bool = False) -> tuple[Drive, list[dict]]:
    name = str(link.resolve(strict=True))
    tree = media.block_tree()
    matches = [d for d in tree if d["name"] == name]
    if len(matches) != 1:
        raise ValueError("Select exactly one whole USB disk, never a partition.")
    disk = matches[0]
    serial = disk["serial"]
    if (
        disk["type"] != "disk"
        or disk["tran"] != "usb"
        or not disk["rm"]
        or not serial
        or not serial.isprintable()
        or not serial.strip()
        or sum(d["serial"] == serial for d in tree) != 1
        or not disk["disk-seq"]
        or disk["size"] <= media.MIN_FREE
        or migration.device_disks(name) & excluded
    ):
        raise ValueError(
            "Expected a uniquely identified removable USB stick separate from all system and target disks."
        )
    rows = [{k: v for k, v in row.items() if k != "children"} for row in migration.walk([disk])]
    for row in rows:
        if row["ro"] or row["type"] not in {"disk", "part"} or (not prepared and row["label"] == LABEL):
            raise ValueError("Refusing read-only, mapped or already prepared recovery media.")
        for mount in filter(None, row["mountpoints"]):
            if not Path(mount).is_relative_to("/run/media") or len(Path(mount).parts) != 5:
                raise ValueError("Drive in use outside a desktop automount. Check mounts and swap.")
    return Drive(name, serial, disk["size"], disk["disk-seq"]), rows


def pick(spec: dict) -> str | None:
    """List removable USB disks by identity; the operator selects one to erase."""
    drives = {drive.name: drive for drive in media.survey(spec)}
    links: dict[str, Path] = {}
    for path in sorted(Path("/dev/disk/by-id").glob("usb-*")):
        name = str(path.resolve())
        if "-part" not in path.name and name in drives and drives[name].reason != "encryption target":
            links.setdefault(name, path)
    choices = list(links.items())
    print("\nUSB drives that could be erased:")
    for number, (name, path) in enumerate(choices, 1):
        drive = drives[name]
        note = " · has a usable filesystem and may hold saved progress" if drive.media else ""
        print(f"  {number}  {name}  {drive.describe()}{note}\n     {path}")
    if not choices:
        print("  none connected")
        return None
    while True:
        answer = input("Number or whole USB by-id path to erase (Enter cancels): ").strip()
        if not answer.isascii() or not answer.isdigit():
            return answer or None
        if 1 <= int(answer) <= len(choices):
            return str(choices[int(answer) - 1][1])
        print("Choose a listed number. USB unchanged.")


def prepare(spec: dict, device: str | None) -> str | None:
    """Return the verified partition, or None when the operator cancels."""
    if not sys.stdin.isatty():
        raise ValueError("USB erasure requires an interactive terminal.")
    if device is None:
        device = pick(spec)
        if device is None:
            return None
    link = Path(usb_path(device))
    for tool in TOOLS:
        if not os.access(Path("/run/current-system/sw/bin") / tool, os.X_OK):
            raise ValueError(f"Missing system tool {tool}. USB unchanged.")
    excluded = media.excluded_disks(spec)
    drive, rows = inspect(link, excluded)
    print(f"ERASE ENTIRE USB on {spec['host']}: {link} ({drive.size} bytes, serial {drive.serial})")
    print("Model:", repr(rows[0].get("model")))
    for row in rows:
        print(row["name"], row["size"], row["fstype"], row["mountpoints"])
    print("Unmount desktop volumes, erase all partitions and create one GPT ext4 partition labelled LX_RECOVERY.")
    phrase = f"ERASE USB {spec['host']} {drive.serial}"
    if input(f"Type {phrase} to continue: ") != phrase:
        print("Cancelled. USB unchanged.")
        return None

    def recheck(*, mounted: bool = False, prepared: bool = False) -> list[dict]:
        current, observed = inspect(link, excluded, prepared=prepared)
        if current != drive or (not mounted and any(any(r["mountpoints"]) for r in observed)):
            raise ValueError("USB identity or mounts changed. Stop and inspect the drive.")
        return observed

    if media.excluded_disks(spec) != excluded or recheck(mounted=True) != rows:
        raise ValueError("USB layout changed during confirmation.")
    for row in rows:
        if any(row["mountpoints"]):
            media.privileged("umount", "--", row["name"])
    if [dict(row, mountpoints=[]) for row in recheck()] != [dict(row, mountpoints=[]) for row in rows]:
        raise ValueError("USB layout changed after unmounting.")
    media.privileged("wipefs", "--lock=yes", "--all", str(link))
    media.privileged("udevadm", "settle", "--timeout=15")
    recheck()
    media.privileged("sfdisk", "--lock=yes", "--wipe", "always", "--wipe-partitions", "always", str(link), stdin=LAYOUT)
    media.privileged("udevadm", "settle", "--timeout=15")
    media.privileged("sfdisk", "--verify", str(link))
    partition = Path(f"{link}-part1")

    def partition_matches(name: str) -> bool:
        try:
            return name == str(partition.resolve(strict=True))
        except OSError:
            return False

    layout = recheck()
    if (
        len(layout) != 2
        or layout[1]["partn"] != 1
        or layout[1]["fstype"]
        or not partition_matches(layout[1]["name"])
        or layout[1]["size"] <= media.MIN_FREE
    ):
        raise ValueError("Unexpected USB partition layout. No filesystem created.")
    media.privileged("mkfs.ext4", "-L", LABEL, "-m", "1", str(partition), stdin="")
    media.privileged("udevadm", "settle", "--timeout=15")
    final = recheck(prepared=True)
    if (
        len(final) != 2
        or final[1]["label"] != LABEL
        or final[1]["fstype"] != "ext4"
        or not partition_matches(final[1]["name"])
    ):
        raise ValueError("Unexpected USB filesystem after formatting.")
    media.privileged("e2fsck", "-fn", str(partition))
    result = media.select(media.discover(spec), layout[1]["name"])
    if result.serial != drive.serial or result.filesystem != "ext4":
        raise ValueError("USB verification failed. Check identity and filesystem.")
    print(
        f"Verified {LABEL} on {result.device}. Use --device {result.device} for migration. Encryption has not started."
    )
    return result.device
