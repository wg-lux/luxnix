"""Mount existing external recovery media; never partition, format or erase it."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from pydantic import BaseModel, ConfigDict

from lx_administration.storage import boot_migration as migration
from lx_administration.storage.migration_boot import RECOVERY_FILESYSTEMS

MOUNT = Path("/recovery")
STATE_ROOT = MOUNT / "luxnix-state"
MIN_FREE = 1024**3  # Metadata headroom, not an application-backup size estimate.
FILESYSTEMS = set(RECOVERY_FILESYSTEMS)


class Medium(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    device: str
    uuid: str
    filesystem: str
    serial: str
    size_bytes: int


class Drive(BaseModel):
    """One connected disk with its usable filesystems, or why it has none."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    model: str
    serial: str
    size_bytes: int
    media: list[Medium]
    reason: str

    def describe(self) -> str:
        return f"{self.model}, serial {self.serial}, {self.size_bytes / 1024**3:.1f} GiB"


def block_tree() -> list[dict]:
    return json.loads(
        migration.run(
            "lsblk",
            "--json",
            "--bytes",
            "--paths",
            "--tree=NAME",
            "--output",
            "NAME,TYPE,SIZE,FSTYPE,UUID,TRAN,RM,RO,SERIAL,MOUNTPOINTS,DISK-SEQ,MODEL,PARTN,LABEL",
        )
    )["blockdevices"]


def discover(
    spec: dict, device: str | None = None, *, tree: list[dict] | None = None
) -> list[Medium]:
    tree = block_tree() if tree is None else tree
    excluded = {d["serial"] for d in spec["disks"]}
    rows = list(migration.walk(tree))
    media = []
    for disk in tree:
        if (
            disk["type"] != "disk"
            or disk["ro"]
            or not disk["serial"]
            or disk["serial"] in excluded
            or not (disk["tran"] == "usb" or disk["rm"])
        ):
            continue
        descendants = list(migration.walk([disk]))
        if any(
            m in {"/", "/boot", "/nix", "/nix/store", "/home", "[SWAP]"}
            for row in descendants
            for m in row["mountpoints"]
        ):
            continue
        for row in descendants:
            if row["fstype"] not in FILESYSTEMS:
                if row["name"] == device:
                    detected = row["fstype"] or "no detected filesystem"
                    raise migration.MigrationError(
                        f"{device} has {detected}. RAM boot requires an ext4 or Btrfs recovery filesystem.",
                        fix="run `lsblk -fp` on the target and use --device with an existing "
                        "ext4 or Btrfs filesystem on a separate USB drive. No formatting was attempted.",
                    )
                continue
            if (
                row["ro"]
                or not row["uuid"]
                or sum(r["uuid"] == row["uuid"] for r in rows) != 1
            ):
                continue
            media.append(
                Medium(
                    device=row["name"],
                    uuid=row["uuid"],
                    filesystem=row["fstype"],
                    serial=disk["serial"],
                    size_bytes=row["size"],
                )
            )
    return media


def unusable_reason(spec: dict, disk: dict) -> str:
    """Explain why discover() found no usable filesystem on a disk."""
    rows = list(migration.walk([disk]))
    mounted = {mount for row in rows for mount in row["mountpoints"] if mount}
    if disk["serial"] in {d["serial"] for d in spec["disks"]}:
        return "encryption target"
    if mounted & {"/", "/boot", "/nix", "/nix/store", "/home", "[SWAP]"}:
        return "used by the running system"
    if not (disk["tran"] == "usb" or disk["rm"]):
        return "internal disk"
    if disk["ro"]:
        return "read-only"
    if not disk["serial"]:
        return "no serial number, cannot be identified"
    if any(row["fstype"] in FILESYSTEMS for row in rows):
        return "its filesystem is read-only or has no unique UUID"
    found = sorted({row["fstype"] for row in rows if row["fstype"]})
    return f"needs ext4 or Btrfs, found {', '.join(found) or 'no filesystem'}"


def survey(spec: dict) -> list[Drive]:
    """Describe every connected disk; discover() alone decides eligibility."""
    tree = block_tree()
    usable = discover(spec, tree=tree)
    drives = []
    for disk in tree:
        # Virtual disks such as zram report type disk without any transport.
        if disk["type"] != "disk" or not (disk["tran"] or disk["serial"]):
            continue
        names = {row["name"] for row in migration.walk([disk])}
        media = [medium for medium in usable if medium.device in names]
        drives.append(
            Drive(
                name=disk["name"],
                model=(disk.get("model") or "unknown model").strip(),
                serial=disk["serial"] or "missing",
                size_bytes=disk["size"],
                media=media,
                reason="" if media else unusable_reason(spec, disk),
            )
        )
    return drives


def select(media: list[Medium], device: str | None) -> Medium:
    chosen = media if device is None else [m for m in media if m.device == device]
    if len(chosen) != 1:
        candidates = ", ".join(f"{m.device} ({m.serial}, {m.filesystem})" for m in media)
        reason = f"{device} is unavailable or ineligible." if device else "Select exactly one recovery filesystem."
        raise migration.MigrationError(
            f"{reason} Candidates: {candidates or 'none'}.",
            fix="run `lsblk -fp` and select a writable USB/removable ext4 or Btrfs filesystem "
            "with --device. Check the drive serial and unique filesystem UUID.",
        )
    return chosen[0]


def privileged(program: str, *args: str, stdin: str | None = None) -> str:
    command = [f"/run/current-system/sw/bin/{program}", *args]
    result = subprocess.run(
        ([] if os.geteuid() == 0 else ["sudo", "--"]) + command,
        input=stdin,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    # Password prompts stay on the terminal; no credentials are captured/logged.
    print(
        json.dumps({"event": "recovery_media_command", "program": program}), flush=True
    )
    return result.stdout.strip()


def mounts() -> list[dict]:
    return json.loads(
        migration.run(
            "findmnt",
            "--json",
            "--list",
            "--output",
            "TARGET,SOURCE,FSTYPE,UUID,OPTIONS",
        )
    )["filesystems"]


def verify_mount(medium: Medium, excluded: set[int]) -> int:
    records = [r for r in mounts() if r["target"] == str(MOUNT)]
    if len(records) != 1:
        raise migration.MigrationError("Recovery mount is missing or ambiguous")
    record = records[0]
    if (
        record["uuid"] != medium.uuid
        or record["fstype"] != medium.filesystem
        or "ro" in record["options"].split(",")
    ):
        raise migration.MigrationError(
            f"The drive mounted at {MOUNT} is not the selected writable recovery drive",
            fix="connect the original recovery drive. If another drive is mounted at "
            f"{MOUNT}, close programs using it and unmount it before rerunning",
        )
    if any(
        migration.device_disks(d) & excluded
        for d in migration.filesystem_devices(record)
    ):
        raise migration.MigrationError(
            "The recovery drive shares a disk with the system or an encryption target",
            fix="connect a separate USB drive and rerun",
        )
    usage = os.statvfs(MOUNT)
    available = usage.f_bavail * usage.f_frsize
    if available < MIN_FREE:
        raise migration.MigrationError(
            "Recovery filesystem needs at least 1 GiB free for setup metadata",
            fix="free space on the recovery drive, or use another drive with --device",
        )
    return available


def excluded_disks(spec: dict) -> set[int]:
    if (
        privileged("cat", str(migration.DMI_UUID)).lower()
        != spec["hardware_uuid"].lower()
    ):
        raise migration.MigrationError(
            "This is not the selected host's hardware",
            fix="run it on that machine itself, or rerun with the right --host",
        )
    excluded = set().union(*(migration.device_disks(d["path"]) for d in spec["disks"]))
    root = next(r for r in mounts() if r["target"] == "/")
    if root["source"].startswith("/dev/"):
        for member in migration.filesystem_devices(root):
            excluded.update(migration.device_disks(member))
    return excluded


def setup(spec: dict, state: Path, *, apply: bool, device: str | None = None) -> None:
    if state.parent != STATE_ROOT:
        raise migration.MigrationError(
            "setup-media requires boot_storage.state_root: /recovery/luxnix-state"
        )
    candidates = discover(spec, device)
    if device is None and len(candidates) > 1:
        mounted_uuids = {r["uuid"] for r in mounts() if r["target"] == str(MOUNT)}
        mounted_candidates = [
            medium for medium in candidates if medium.uuid in mounted_uuids
        ]
        if len(mounted_candidates) == 1:
            device = mounted_candidates[0].device
    medium = select(candidates, device)
    print(
        f"Recovery drive: {medium.device} (serial {medium.serial}, "
        f"{medium.filesystem}, {medium.size_bytes / 1024**3:.1f} GiB)"
    )
    if not apply:
        print(
            "Preview only. --apply mounts the existing filesystem, "
            "checks free space and creates the plan."
        )
        return
    migration.source_identity(Path(spec["checkout"]))
    excluded = excluded_disks(spec)
    if migration.device_disks(medium.device) & excluded:
        raise migration.MigrationError(
            "Recovery device overlaps a target or running-system disk"
        )
    if MOUNT.resolve() != MOUNT or (MOUNT.exists() and not MOUNT.is_dir()):
        raise migration.MigrationError("Unsafe /recovery path")
    mounted = any(r["target"] == str(MOUNT) for r in mounts())
    if not mounted:
        if MOUNT.exists() and any(MOUNT.iterdir()):
            raise migration.MigrationError(
                "Refusing to hide existing files under /recovery",
                fix="inspect `ls -la /recovery` and move those files somewhere safe "
                "before rerunning",
            )
        if any(r["target"].startswith(str(MOUNT) + "/") for r in mounts()):
            raise migration.MigrationError("Refusing to cover nested recovery mounts")
        privileged("mkdir", "-p", str(MOUNT))
        if select(discover(spec), medium.device) != medium:
            raise migration.MigrationError(
                "External drive identity changed; no mount attempted"
            )
        privileged("mount", "-o", "nosuid,nodev", "--", medium.device, str(MOUNT))
    if select(discover(spec), medium.device) != medium:
        raise migration.MigrationError(
            "External drive identity changed; no state prepared"
        )
    available = verify_mount(medium, excluded)
    print(f"Recovery free space: {available // 1024**2} MiB")
    if STATE_ROOT.exists() or STATE_ROOT.is_symlink():
        migration.private_path(STATE_ROOT, directory=True)
    else:
        # Never recursively chown an existing recovery directory or its contents.
        privileged(
            "install",
            "-d",
            "-m",
            "0700",
            "-o",
            str(os.geteuid()),
            "-g",
            str(os.getegid()),
            str(STATE_ROOT),
        )
        migration.private_path(STATE_ROOT, directory=True)
    verify_mount(medium, excluded)
