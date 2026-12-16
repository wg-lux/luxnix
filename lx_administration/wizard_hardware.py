"""Read-only target observations for fresh x86_64 installations."""

import json
from pathlib import Path
import platform
import re
import subprocess

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lx_administration.storage.fresh_install import MINIMUM_MEMBERS


class Disk(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(pattern=r"^/dev/disk/by-id/[A-Za-z0-9][A-Za-z0-9._:+@-]+$")
    serial: str = Field(pattern=r"^[ -~]{1,128}$")
    size: int = Field(gt=0)

    def label(self):
        return f"{self.path}  serial {self.serial}  {self.size} bytes"


class DiskReport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    uefi: bool
    disks: list[Disk]

    @model_validator(mode="after")
    def unique(self):
        for attr in ("path", "serial"):
            if len({getattr(d, attr).strip() for d in self.disks}) != len(self.disks):
                raise ValueError("Ambiguous disk identities")
        if any(not d.serial.strip() or re.search(r"-part[0-9]+$", d.path) for d in self.disks):
            raise ValueError("Expected whole disks with serials")
        return self


class Hardware(DiskReport):
    memory_mib: int = Field(gt=0)
    cpu_threads: int = Field(gt=0)
    nvidia: bool

    def advice(self):
        yield f"{self.cpu_threads} CPU threads, {self.memory_mib} MiB RAM, {len(self.disks)} blank disk candidates"
        if not self.uefi:
            yield "Boot the installer in UEFI mode before preparing a disk layout."
        if self.memory_mib < 8192 or self.cpu_threads < 4:
            yield "Use one build job or build the bundle on a larger controller."
        yield (
            "NVIDIA detected. Check PCI IDs, VRAM and driver support before choosing GPU roles."
            if self.nvidia
            else "No NVIDIA display controller detected. Prefer CPU roles or review approved inference offload."
        )
        if len(self.disks) >= 5:
            yield "Consider RAID10 for write-heavy data on four matched disks plus a separate root."
        elif len(self.disks) >= 3:
            yield "Consider RAID1 for two matched data disks plus a separate root."


def candidates(devices, links):
    for d in devices:
        if (
            d["type"] != "disk"
            or d["ro"]
            or d["rm"]
            or d["tran"] == "usb"
            or not d["serial"]
            or not d["size"]
            or d.get("children")
            or d["fstype"]
            or d["pttype"]
            or any(d["mountpoints"] or [])
            or d["path"] not in links
        ):
            continue
        yield Disk(path=links[d["path"]], serial=d["serial"], size=d["size"])


def probe():
    if platform.machine() != "x86_64":
        raise ValueError("The installer currently requires x86_64")
    import os

    links = {str(p.resolve()): str(p) for p in sorted(Path("/dev/disk/by-id").glob("*")) if p.is_symlink()}
    devices = json.loads(
        subprocess.check_output(
            ["lsblk", "-bJ", "--tree=PATH", "-o", "PATH,TYPE,SERIAL,SIZE,RO,RM,TRAN,FSTYPE,PTTYPE,MOUNTPOINTS"]
        )
    )["blockdevices"]
    return Hardware(
        memory_mib=int(Path("/proc/meminfo").read_text().split()[1]) // 1024,
        cpu_threads=len(os.sched_getaffinity(0)),
        uefi=Path("/sys/firmware/efi").is_dir(),
        nvidia=any(
            (p / "class").read_text().startswith("0x03") and (p / "vendor").read_text().strip() == "0x10de"
            for p in Path("/sys/bus/pci/devices").iterdir()
        ),
        disks=list(candidates(devices, links)),
    )


def layout(hardware, selection, level):
    settings = {}
    if not selection and not level:
        return "", settings
    if (
        hardware is None
        or not hardware.uefi
        or not isinstance(selection, list)
        or any(type(i) is not int or not 1 <= i <= len(hardware.disks) for i in selection)
        or len(set(selection)) != len(selection)
        or type(level) is not int
        or len(selection) != 1 + MINIMUM_MEMBERS.get(level, 0)
        or level not in (0, *MINIMUM_MEMBERS)
    ):
        raise ValueError("Invalid root or RAID selection")
    root, *members = [hardware.disks[i - 1].path for i in selection]
    if members:
        settings.update(
            {
                "storage.arrays.archive.level": level,
                "storage.arrays.archive.members": "[ " + " ".join(map(json.dumps, members)) + " ]",
                "storage.arrays.archive.subvolumes.storage": '"/archive"',
            }
        )
    layout_nix = f'{{ config, lib, ... }}:\nimport ../fresh-layout.nix {{ inherit config lib; device = "{root}"; }}\n'
    return layout_nix, settings
