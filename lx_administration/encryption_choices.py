"""One set of reviewed choices for the Go interview and graphical launchers."""

import re

LX_ROOT_GUIDANCE = (
    "Clinical LX-Annotate requires verified LUKS2 root encryption. "
    "Run devenv shell luxnix setup to prepare or inspect the host."
)

DEVICE_HINT = (
    "For migration, use an external ext4 or Btrfs filesystem (e.g. /dev/sdb1) or leave blank for discovery. "
    "For format-usb only, specify the whole /dev/disk/by-id/usb-… drive or choose it in the terminal."
)

STEPS = {
    "continue": ("Detect the current state and offer the next action.", ("migrate",)),
    "status": ("Show saved progress and evidence.", ("status",)),
    "check": ("Set up recovery media and check saved disks and custody.", ("migrate", "--preflight-only")),
    "start": ("Prepare recovery and save a local database and file copy under home.", ("migrate", "--backup")),
    "resume": ("Continue without making another application copy.", ("migrate",)),
    "verify": ("Check the disk against the saved plan.", ("verify",)),
    "start-no-backup": ("Skip the local database and file copy. Recovery checks still run.", ("migrate",)),
    "format-usb": (
        "Erase a disposable USB drive and verify one ext4 partition. Stops before encryption.",
        ("storage", "format-usb"),
    ),
}
RAM_STEPS = {"start", "resume", "start-no-backup"}
RAM_HINT = "Offer one-shot RAM boot and a separately confirmed reboot. Leave off for Secure Boot."


def usb_path(device: str) -> str:
    if not re.fullmatch(r"/dev/disk/by-id/usb-[A-Za-z0-9._:+@-]+", device) or re.search(r"-part[0-9]+$", device):
        raise ValueError("Choose a whole USB drive by its /dev/disk/by-id/usb-… path, without -partN.")
    return device


def device_args(step: str | None, device: str | None) -> list[str]:
    if device is None or (not device.strip() and (step is None or STEPS[step][1][0] == "migrate")):
        return []
    if step == "format-usb":
        return ["--device", usb_path(device)]
    if step is not None and STEPS[step][1][0] != "migrate":
        raise ValueError(
            "--device applies to continue, check, start, start-no-backup or resume. "
            "Leave it empty for status or verify."
        )
    if not re.fullmatch(r"/dev/(?:[A-Za-z0-9_][A-Za-z0-9_.+-]*/)*[A-Za-z0-9_][A-Za-z0-9_.+-]*", device):
        raise ValueError("Use the recovery filesystem path from lsblk on the target, for example /dev/sdb1.")
    return ["--device", device]
