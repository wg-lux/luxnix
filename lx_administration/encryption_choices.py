"""One set of reviewed choices for the Go interview and graphical launchers."""

import re

DEVICE_HINT = (
    "Connect an external recovery drive even without an application backup. "
    "Use the ext4 or Btrfs path from lsblk -fp on the target, e.g. /dev/sdb1. Leave blank for auto-selection."
)

STEPS = {
    "status": ("Show saved progress and evidence.", ("status",)),
    "check": ("Set up recovery media and check saved disks and custody.", ("migrate", "--preflight-only")),
    "start": ("Prepare recovery and save a local database and file copy under home.", ("migrate", "--backup")),
    "resume": ("Continue without making another application copy.", ("migrate",)),
    "verify": ("Check the disk against the saved plan.", ("verify",)),
    "start-no-backup": ("Skip the local database and file copy. Recovery checks still run.", ("migrate",)),
}
RAM_STEPS = {"start", "resume", "start-no-backup"}
RAM_HINT = "Offer one-shot RAM boot and a separately confirmed reboot. Leave off for Secure Boot."


def device_args(step: str | None, device: str | None) -> list[str]:
    if device is None:
        return []
    if step is not None and STEPS[step][1][0] != "migrate":
        raise ValueError("--device applies to check, start, start-no-backup or resume. Leave it empty for status or verify.")
    if not re.fullmatch(r"/dev/(?:[A-Za-z0-9_][A-Za-z0-9_.+-]*/)*[A-Za-z0-9_][A-Za-z0-9_.+-]*", device):
        raise ValueError("Use the recovery filesystem path from lsblk on the target, for example /dev/sdb1.")
    return ["--device", device]
