"""One set of reviewed choices for the Go interview and graphical launchers."""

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
