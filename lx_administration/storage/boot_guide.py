"""One resumable command for root encryption on the current host.

It measures what it can and records human evidence separately from risk decisions.
Storage changes retain the installer's explicit target checks and confirmation.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from lx_administration.storage import boot_migration as migration
from lx_administration.storage import boot_setup as setup
from lx_administration.storage import (
    host_backup,
    recovery_custody,
    recovery_media,
    secret_preflight,
)
from lx_administration.storage.boot_migration import Stopped
from lx_administration.utils.file_operations import atomic_write_file

ANSWERS = migration.RECOVERY_CHECKS
GUIDED_NOTES = "recovery-notes-guided.txt"
ANSWER_LIFETIME = 24 * 3600
BACKUP_CHECK = "in_place_backup_acknowledged"
# Measured checks first, so a reboot for the physical tests comes last.
CHECK_ORDER = (
    BACKUP_CHECK,
    "plaintext_remnants_reviewed",
    "independent_credentials_tested",
    "vault_recovery_tested",
    "console_boot_tested",
    "luxnix_recovery_usb_booted",
    "minimal_usb_booted",
    "trusted_installer_tested",
)
PATIENT_DATA_PATTERNS = (
    "*.mp4", "*.avi", "*.mov", "*.mkv", "*.dcm", "*.dicom", "*.nii", "*.nii.gz",
    "*.sql", "*.sql.gz", "*.dump", "*.pdf",
)  # fmt: skip
SCAN_ROOTS = ("/", "/home", "/persist", "/var/log", "/tmp", "/var/tmp")


def interactive(*command: str) -> None:
    """Run with the real terminal, so cryptsetup can ask for its passphrase."""
    result = subprocess.run([*secret_preflight.root_prefix(), *command], check=False)
    if result.returncode:
        raise migration.MigrationError(
            f"{Path(command[0]).name} failed (exit {result.returncode}); "
            "it may have partially completed. Preserve the custody file and "
            "journal before retrying."
        )


def quiet(*command: str) -> bool:
    return secret_preflight.privileged(*command).returncode == 0


@dataclass(frozen=True)
class CustodyVolume:
    root: Path
    host: str

    @property
    def mapping(self) -> str:
        return f"luxnix-custody-{self.host}"

    @property
    def image(self) -> Path:
        return self.root / f"{self.mapping}.luks"

    @property
    def mount(self) -> Path:
        return Path("/run") / self.mapping

    @property
    def directory(self) -> Path:
        return self.mount / "custody"

    @property
    def device(self) -> Path:
        return Path("/dev/mapper") / self.mapping

    def verify_mapping(self) -> None:
        status = secret_preflight.privileged("cryptsetup", "status", self.mapping)
        backing = [
            line.split(":", 1)[1].strip()
            for line in status.stdout.decode().splitlines()
            if line.strip().startswith("device:")
        ]
        if (
            status.returncode
            or len(backing) != 1
            or recovery_custody.loop_backing_file(backing[0]) != self.image
        ):
            raise migration.MigrationError(
                f"{self.device} does not open {self.image}; stop and inspect custody"
            )

    def mount_filesystem(self) -> None:
        interactive("mkdir", "-p", str(self.mount))
        interactive(
            "mount", "-o", "nosuid,nodev,noexec", str(self.device), str(self.mount)
        )

    def open(self) -> None:
        if not self.device.exists():
            print(f"Enter the custody passphrase for {self.image}.")
            interactive("cryptsetup", "open", str(self.image), self.mapping)
        self.verify_mapping()
        self.mount_filesystem()

    def close(self) -> None:
        interactive("umount", str(self.mount))
        interactive("cryptsetup", "close", self.mapping)

    def create(self) -> None:
        if self.image.exists() or self.image.is_symlink() or self.device.exists():
            raise migration.MigrationError(
                f"Custody already exists at {self.image} or {self.device}; "
                "refusing to format"
            )
        print(
            f"Create encrypted credential custody for {self.host} at {self.image}. "
            "Choose a new custody passphrase and keep it outside this computer."
        )
        if input("Type CREATE CUSTODY to continue: ") != "CREATE CUSTODY":
            raise Stopped("Custody was not created.")
        # Exclusive creation protects existing custody and overlapping runs.
        fd = os.open(self.image, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as image:
            image.truncate(2 * 1024**3)
        interactive(
            "cryptsetup",
            "luksFormat",
            "--type",
            "luks2",
            "--batch-mode",
            "--verify-passphrase",
            str(self.image),
        )
        interactive("cryptsetup", "open", str(self.image), self.mapping)
        self.verify_mapping()
        interactive("mkfs.ext4", "-q", str(self.device))
        self.mount_filesystem()
        setup.success(f"Custody created at {self.directory}.")

    def ensure(self) -> Path:
        if not quiet("mountpoint", "-q", str(self.mount)):
            if self.image.exists() or self.image.is_symlink():
                migration.private_path(self.image)
                if not quiet("cryptsetup", "isLuks", str(self.image)):
                    raise migration.MigrationError(
                        f"{self.image} is not a LUKS file; preserve it and inspect "
                        "the interrupted custody setup"
                    )
                self.open()
            else:
                self.create()
        else:
            migration.private_path(self.image)
            self.verify_mapping()
            source = secret_preflight.privileged(
                "findmnt", "-rn", "-M", str(self.mount), "-o", "SOURCE"
            )
            if source.returncode or (
                Path(source.stdout.decode().strip()).resolve() != self.device.resolve()
            ):
                raise migration.MigrationError(f"Unexpected filesystem at {self.mount}")
        if not secret_preflight.is_directory(self.directory):
            interactive(
                "install",
                "-d",
                "-m",
                "0700",
                "-o",
                str(os.getuid()),
                "-g",
                str(os.getgid()),
                str(self.directory),
            )
        return self.directory


def fill_custody(state: Path, custody: Path, volume: CustodyVolume | None) -> None:
    missing = secret_preflight.missing_copies(state, custody)
    if not missing:
        return
    print(f"Copying {len(missing)} required credential files into {custody}.")
    for live, copy in missing:
        secret_preflight.copy_to_custody(live, copy)
    if volume is not None:
        print("Reopen the custody volume to verify the passphrase.")
        volume.close()
        volume.open()


def scan_for_patient_data() -> tuple[int, list[str]]:
    """Count likely patient files outside the containers; never list their names."""
    names: list[str] = []
    for pattern in PATIENT_DATA_PATTERNS:
        names += ["-o", "-iname", pattern]
    # find does not dedupe start points, so keep one root per filesystem.
    present = (r for r in reversed(SCAN_ROOTS) if Path(r).exists())
    roots = list({os.stat(r).st_dev: r for r in present}.values())
    result = secret_preflight.privileged(
        "find", *roots, "-xdev", "-type", "f", "(", *names[1:], ")", "-printf", "%h\n"
    )
    folders = Counter(
        "/".join(line.split("/")[:4]) or "/"
        for line in result.stdout.decode(errors="replace").splitlines()
    )
    lines = [f"{count:7} {folder}" for folder, count in folders.most_common(20)]
    return sum(folders.values()), lines


def measure_size(path: Path) -> str:
    try:
        output = secret_preflight.privileged("du", "-sh", str(path)).stdout
    except subprocess.SubprocessError:
        return "not measured (it took too long)"
    return output.decode(errors="replace").split("\t")[0].strip() or "not measured"


def root_used() -> str:
    result = subprocess.run(
        ["df", "-h", "--output=used", "/"], capture_output=True, text=True, check=False
    )
    return result.stdout.split()[-1] if result.stdout.split() else "not measured"


def automatic_backup(spec: dict, state: Path, custody: Path) -> dict | None:
    """Update the encrypted backup on the recovery drive before asking about it."""
    try:
        backup = host_backup.run(spec, state, custody)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"\nThe automatic backup did not complete: {error}")
        print("You can name another backup, or rerun later to retry it.")
        return None
    setup.success("The encrypted backup on the recovery drive is up to date.")
    return backup


def ask_backup(spec: dict, automatic: dict | None = None) -> dict:
    if migration.admission(spec)["backup"] == "restore-tested":
        return ask_restore_tested_backup(spec, automatic)
    if automatic is not None:
        print(backup_detail(automatic))
        choice = input(
            "Press Enter to use it, or type the absolute path of another backup: "
        ).strip()
        if not choice:
            return automatic
        location = choice
    else:
        location = input(
            "Absolute path of the mounted backup, or Enter if you are going without "
            "one: "
        ).strip()
    if not location:
        name = input("Going without a backup. Who accepts this risk? (name) ").strip()
        if not name:
            raise Stopped(
                "A tested backup or a named person accepting the risk is needed."
            )
        return {
            "status": "risk-accepted",
            "accepted_by": name,
            "location": None,
            "restore_test": None,
            "verification": "not-performed",
        }
    return restore_tested_backup(spec, location)


def ask_restore_tested_backup(spec: dict, automatic: dict | None) -> dict:
    """A host requiring a restore-tested backup accepts no waiver or copy alone."""
    print(
        "This host requires an independent backup whose restore you have tested. "
        "Going without one is not offered, and a verified copy alone does not count."
    )
    if automatic is not None:
        print(f"{backup_detail(automatic)} Name it below once you have restored it.")
    location = input("Absolute path of the restore-tested backup: ").strip()
    if not location:
        raise Stopped("This host converts only after a restore-tested backup.")
    return restore_tested_backup(spec, location)


def restore_tested_backup(spec: dict, location: str) -> dict:
    path = Path(location)
    if not path.is_absolute() or not secret_preflight.exists(path):
        raise migration.MigrationError(f"{location} is not an existing absolute path")
    selected = {os.path.realpath(d["path"]) for d in spec["disks"]}
    if recovery_custody.storage_disks(path.resolve()) & selected:
        raise migration.MigrationError(
            f"{location} is on the disk being encrypted, so it is not a backup"
        )
    print("Measuring the backup...")
    size = measure_size(path)
    print(f"Backup size: {size} | Space used on root: {root_used()}")
    print("The backup is on a different disk. Only you can prove it restores.")
    tested = input("How did you test restoring it? (no secrets) ").strip()
    if not tested:
        raise Stopped("A backup counts only once a restore has been tested.")
    return {
        "status": "restore-tested",
        "accepted_by": None,
        "location": location,
        "restore_test": tested,
        "verification": "operator-reported",
    }


def backup_detail(backup: dict) -> str:
    if backup["status"] == "copy-verified":
        return (
            f"Encrypted backup at {backup['location']}, updated from a consistent "
            "snapshot and verified file by file against it. No restore was tested."
        )
    if backup["status"] == "risk-accepted":
        return (
            f"No data backup. Risk accepted by: {backup['accepted_by']}. "
            "No data restoration has been verified."
        )
    return (
        f"Data backup at {backup['location']}. Restore test reported by the operator: "
        f"{backup['restore_test']}. This is human evidence, not automated verification."
    )


def measured_detail(
    check: str, spec: dict, state: Path, backup: dict | None = None
) -> str | dict:
    """Print and return what the machine can establish for one check."""
    if check == BACKUP_CHECK:
        return ask_backup(spec, backup)
    if check == "plaintext_remnants_reviewed":
        print("Searching the unencrypted root for likely patient files...")
        total, folders = scan_for_patient_data()
        print(f"Found {total} video, DICOM, database dump or PDF files, by folder:")
        print("\n".join(folders) or "  none")
        print(
            "This search goes by file type and cannot prove absence: it misses other "
            "formats, deleted files and paths hidden under mounts."
        )
        return f"File-type search of unencrypted root found {total} candidate files."
    if check in {"independent_credentials_tested", "vault_recovery_tested"}:
        receipt = json.loads((state / migration.PREFLIGHT_RECEIPT).read_text())
        verified = sum(i["status"] == "verified" for i in receipt["items"])
        detail = (
            f"Preflight verified {verified} of {len(receipt['items'])} required "
            f"secrets in {receipt['custody']}, outside the selected disks, and the "
            "admin password against its saved hash. This verifies credential custody "
            "only; no application-data backup or restore is established."
        )
        items = receipt["items"]
        fresh = [i["path"] for i in items if i["status"] == "salt-regenerated"]
        if fresh:
            detail += f" New salts will be created for: {', '.join(fresh)}."
        print(detail)
        if check == "independent_credentials_tested":
            print("Yours to confirm: the custody passphrase is off this computer.")
        return detail
    return ""


PHYSICAL_INSTRUCTIONS = {
    "console_boot_tested": "Do this at the machine with a keyboard and screen.",
    "luxnix_recovery_usb_booted": (
        "Boot the LuxNix recovery USB from the firmware menu, check it, boot back "
        "and rerun this command. It remembers your answers."
    ),
    "minimal_usb_booted": (
        "Boot the NixOS Minimal USB from the firmware menu, check it, boot back "
        "and rerun this command. It remembers your answers."
    ),
    "trusted_installer_tested": (
        "Reboot into the installer, check it sees both drives, boot back into this "
        "system, then rerun this same command. It remembers your answers."
    ),
}


def load_answers(state: Path, plan_id: str) -> dict:
    path = state / ANSWERS
    if not path.exists():
        return {}
    saved = json.loads(path.read_text())
    if saved.get("plan_id") != plan_id:
        return {}
    # An old answer would not satisfy the 24-hour review limit anyway.
    return {
        check: answer
        for check, answer in saved["checks"].items()
        if time.time() - answer["confirmed_at"] < ANSWER_LIFETIME
    }


def ask_checks(
    spec: dict, state: Path, step: setup.NextStep, automatic: dict | None = None
) -> dict:
    answers = load_answers(state, step.plan_id)
    descriptions = setup.guidance()
    remaining = sorted(
        (c for c in step.required_checks if c not in answers),
        key=lambda c: CHECK_ORDER.index(c) if c in CHECK_ORDER else len(CHECK_ORDER),
    )
    pending = {}
    for check in remaining:
        print(f"\n{check}")
        print(descriptions[check])
        detail = measured_detail(check, spec, state, automatic)
        backup = detail if check == BACKUP_CHECK and isinstance(detail, dict) else None
        if backup is not None:
            detail = backup_detail(backup)
            print(detail)
        if check in PHYSICAL_INSTRUCTIONS:
            print(PHYSICAL_INSTRUCTIONS[check])
        answer = {"detail": detail}
        if backup is not None:
            answer["backup"] = backup
            if backup["status"] == "risk-accepted":
                if (
                    input("Type ACKNOWLEDGED to record going without a backup: ")
                    != "ACKNOWLEDGED"
                ):
                    raise Stopped("No backup risk decision was recorded.")
                answers[check] = answer | {"confirmed_at": time.time()}
                continue
        pending[check] = answer
    if (
        pending
        and input(
            "Type VERIFIED if you completed this checklist, or press Enter to pause: "
        )
        != "VERIFIED"
    ):
        raise Stopped(
            "The checklist is still pending. Previously saved answers are retained."
        )
    confirmed_at = time.time()
    answers.update(
        {
            name: answer | {"confirmed_at": confirmed_at}
            for name, answer in pending.items()
        }
    )
    if remaining:
        migration.atomic_json(
            state / ANSWERS, {"plan_id": step.plan_id, "checks": answers}
        )
    return answers


def write_notes(state: Path, answers: dict) -> Path:
    notes = state / GUIDED_NOTES
    lines = []
    for check, answer in sorted(answers.items()):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(answer["confirmed_at"]))
        label = "confirmed"
        if check == BACKUP_CHECK:
            label = {
                "copy-verified": (
                    "encrypted copy verified by checksum; restore not tested"
                ),
                "risk-accepted": "risk accepted; backup not verified",
                "restore-tested": "restore test reported by operator",
            }.get(answer.get("backup", {}).get("status"), "backup verification unknown")
        lines.append(f"{when} {check}: {label}. {answer['detail']}".rstrip())
    atomic_write_file(
        destination=notes,
        content=[("\n".join(lines) + "\n").encode()],
        file_mode=0o600,
    )
    return notes


def credential_preflight(spec: dict, state: Path, custody: Path | None) -> Path:
    volume = CustodyVolume(state.parent, spec["host"]) if custody is None else None
    directory = volume.ensure() if volume is not None else custody
    assert directory is not None
    if not setup.preflight_passed(state):
        plan = migration.load_plan(state)
        secret_preflight.require_custody_directory(directory, plan)
        for path in secret_preflight.restore_lost_salts(state, directory):
            print(f"Restored {path} from custody.")
        fill_custody(state, directory, volume)
        secret_preflight.run(state, directory)
    return directory


def recovery_stage(spec: dict, state: Path, custody: Path | None) -> None:
    directory = credential_preflight(spec, state, custody)
    step = setup.next_step(state)
    automatic = None
    if BACKUP_CHECK in step.required_checks and BACKUP_CHECK not in load_answers(
        state, step.plan_id
    ):
        automatic = automatic_backup(spec, state, directory)
    answers = ask_checks(spec, state, step, automatic)
    assessor = os.environ.get("USER") or input("Name of the operator: ").strip()
    setup.record_review(
        state,
        step,
        assessor,
        write_notes(state, answers),
        artifacts=(state / ANSWERS,),
    )


def run(
    host: str, config: Path, *, device: str | None = None, custody: Path | None = None,
    preflight_only: bool = False,
) -> None:
    if not sys.stdin.isatty():
        raise migration.MigrationError(
            "Use a private interactive terminal", fix=migration.TERMINAL_FIX
        )
    spec, state = setup.target_spec(config, host)
    setup.show_target(spec)
    recovery_media.setup(spec, state, apply=True, device=device)
    if preflight_only:
        plan = setup.saved_plan(state)
        if plan is None or plan["spec"] != spec:
            raise migration.MigrationError(
                "Use the existing plan's staged checkout for preflight"
            )
        migration.verify_source(plan, state)
        setup.snapshot_disks(plan)
        setup.success("The target disks match the saved plan.")
        credential_preflight(spec, state, custody)
        step = setup.next_step(state)
        print(f"Next step: {step.stage or step.action.value}. {step.reason}")
        if step.stage == "recovery":
            print("Record the backup restore and boot checks before conversion.")
        return
    setup.refresh_plan(state, spec)
    if not (state / "plan.json").exists():
        setup.save_plan(spec, state)
    step = setup.next_step(state)
    if step.action == setup.Action.ASSESS and step.stage == "recovery":
        recovery_stage(spec, state, custody)
    setup.drive(state, config)
