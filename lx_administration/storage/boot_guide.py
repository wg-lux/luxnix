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
from dataclasses import dataclass
from pathlib import Path

from lx_administration.storage import boot_migration as migration
from lx_administration.storage import boot_setup as setup
from lx_administration.storage import (
    migration_data,
    recovery_custody,
    recovery_media,
    secret_preflight,
)
from lx_administration.storage.boot_migration import Stopped
from lx_administration.utils.file_operations import atomic_write_file

ANSWERS = migration.RECOVERY_CHECKS
GUIDED_NOTES = "recovery-notes-guided.txt"
AUTOMATED_NOTES = "recovery-automated.json"
ANSWER_LIFETIME = 24 * 3600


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
                "An unlocked secrets backup belongs to a different file",
                fix="use the original recovery drive, or reboot the installed "
                f"system to release {self.device} and rerun",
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
        try:
            self.mount_filesystem()
        except migration.MigrationError as error:
            raise migration.MigrationError(
                f"Could not open the filesystem inside the secrets backup {self.image}",
                fix="rerun with the original drive. If the filesystem is damaged, "
                "preserve the backup file and use an existing encrypted directory "
                "on a separate disk with "
                "`devenv shell luxnix migrate --custody <directory>`",
            ) from error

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
                        f"The encrypted secrets backup was not created at {self.image}",
                        fix="keep that file for inspection and use an encrypted "
                        "directory on a separate disk with "
                        "`devenv shell luxnix migrate --custody <directory>`",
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


PHYSICAL_INSTRUCTIONS = {
    "luxnix_recovery_usb_booted": (
        "Boot the LuxNix recovery USB from the firmware menu, check it, boot back "
        "and rerun this command. It remembers your answers."
    ),
    "minimal_usb_booted": (
        "Boot the NixOS Minimal USB from the firmware menu, check it, boot back "
        "and rerun this command. It remembers your answers."
    ),
}


def load_answers(state: Path, step: setup.NextStep) -> dict:
    path = state / ANSWERS
    if not path.exists():
        return {}
    saved = json.loads(path.read_text())
    if saved.get("plan_id") != step.plan_id:
        return {}
    now = time.time()
    return {
        check: answer
        for check, answer in saved["checks"].items()
        if check in step.required_checks
        and 0 <= now - answer["confirmed_at"] < ANSWER_LIFETIME
    }


def ask_checks(state: Path, step: setup.NextStep) -> dict:
    answers = load_answers(state, step)
    remaining = sorted(
        set(step.required_checks) - answers.keys(),
        key=tuple(PHYSICAL_INSTRUCTIONS).index,
    )
    if not remaining:
        return answers
    descriptions = setup.guidance()
    for check in remaining:
        print(f"\n{descriptions[check]}")
        print(PHYSICAL_INSTRUCTIONS[check])
    if (
        input(
            "Type VERIFIED if you completed the checks shown above, "
            "or press Enter to pause: "
        )
        != "VERIFIED"
    ):
        raise Stopped(
            "The checklist is still pending. Previously saved answers are retained."
        )
    answers.update(dict.fromkeys(remaining, {"confirmed_at": time.time()}))
    migration.atomic_json(state / ANSWERS, {"plan_id": step.plan_id, "checks": answers})
    return answers


def write_notes(state: Path, answers: dict) -> Path:
    notes = state / GUIDED_NOTES
    lines = []
    for check, answer in sorted(answers.items()):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(answer["confirmed_at"]))
        lines.append(f"{when} {check}: confirmed.")
    atomic_write_file(
        destination=notes,
        content=[("\n".join(lines) + "\n").encode()],
        file_mode=0o600,
    )
    return notes


def credential_preflight(spec: dict, state: Path, custody: Path | None) -> None:
    volume = CustodyVolume(state.parent, spec["host"]) if custody is None else None
    directory = volume.ensure() if volume is not None else custody
    assert directory is not None
    if not setup.preflight_passed(state):
        plan = migration.load_plan(state)
        secret_preflight.require_custody_directory(directory, plan)
        for path in secret_preflight.restore_lost_salts(state, directory):
            print(f"Restored {path} from custody.")
        fill_custody(state, directory, volume)
        secret_preflight.run(state, directory, prepare_controller=True)
    else:
        print("The saved credential preflight is still current.")


def recovery_stage(spec: dict, state: Path, custody: Path | None) -> None:
    print("\nPreparing and verifying encrypted credential custody.")
    credential_preflight(spec, state, custody)
    step = setup.next_step(state)
    if not step.required_checks:
        notes = state / AUTOMATED_NOTES
        migration.atomic_json(
            notes,
            {
                "plan_id": step.plan_id,
                "checks": ["secret-preflight"],
                "recorded_at": time.time(),
            },
        )
        setup.record_review(
            state, step, migration.AUTOMATED_ASSESSOR, notes, kind="automated-check"
        )
        return
    answers = ask_checks(state, step)
    assessor = os.environ.get("USER") or input("Name of the operator: ").strip()
    setup.record_review(
        state,
        step,
        assessor,
        write_notes(state, answers),
        artifacts=(state / ANSWERS,),
    )


def launch(state: Path, step: setup.NextStep, controller: str | None) -> None:
    from lx_administration.storage import migration_boot as boot

    expected_entry = None

    def boot_stop(reason: str) -> migration.MigrationError:
        return migration.MigrationError(
            f"{reason}. The next boot may still be armed",
            fix="run `sudo bootctl status` and `devenv shell luxnix status`. "
            f"Do not restart unless both match:\n  plan_id: {step.plan_id}\n"
            f"  OneShot Entry: {expected_entry}\n"
            "See docs/migration-environment.md#one-shot-boot-recovery",
        )

    def verify_oneshot() -> None:
        try:
            entry = boot.loader_variable("LoaderEntryOneShot")
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            raise boot_stop("Cannot read LoaderEntryOneShot") from error
        if not entry or entry != expected_entry:
            raise boot_stop("LoaderEntryOneShot is missing or changed")

    def before_stage(image: dict, sha256: str) -> None:
        nonlocal expected_entry
        plan = setup.saved_plan(state)
        if (
            not plan
            or setup.next_step(state) != step
            or plan["plan_id"] != step.plan_id
        ):
            raise migration.MigrationError(
                "Plan or recovery review changed during build"
            )
        boot.check_plan_target(image, plan)
        if image["revision"] != plan["source"]["revision"]:
            raise migration.MigrationError(
                "RAM build differs from the planned revision"
            )
        migration.publish_source(state, plan)
        setup.snapshot_disks(plan)
        phrase = f"ARM UNVERIFIED {step.host}"
        print(
            f"Unsigned one-shot RAM boot for {step.host} at {image['revision'][:12]}. "
            f"Plan {step.plan_id}. Physical console approval required. No encryption starts on boot."
        )
        if input(f"Type {phrase} to schedule it: ").strip() != phrase:
            raise Stopped("No boot entry armed.")
        expected_entry = boot.entry_name(step.host, sha256)

    command = ["prepare", step.host, "--allow-unverified-boot", "--apply"]
    if controller:
        command.extend(["--controller-cidr", controller])
    elif (
        not os.environ.get("SSH_CONNECTION")
        and not boot.plan_settings(step.host).exists()
    ):
        command.extend(["--controller-cidr", "127.0.0.1/32"])
    try:
        with migration.state_lock(state):
            if boot.sb.firmware_enabled():
                raise migration.MigrationError(
                    "Secure Boot requires signed staging",
                    fix="see docs/migration-environment.md#3-build",
                )
            try:
                boot.main(command, before_stage=before_stage)
            except subprocess.CalledProcessError as error:
                if not expected_entry:
                    raise
                raise boot_stop("RAM staging failed") from error
            verify_oneshot()
            print(
                f"After restart, verify {step.host} on the console and follow its BOOT UNVERIFIED prompt. "
                f"At the RAM shell run `{setup.RAM_RUN}`. The image selects the host."
            )
            phrase = f"REBOOT {step.host}"
            if (
                input(f"Type {phrase} now or press Enter to leave it armed: ").strip()
                != phrase
            ):
                print(f"Before restarting, check `sudo bootctl status` for OneShot Entry {expected_entry}.")
                return
            if setup.next_step(state) != step:
                raise boot_stop("Migration plan changed. Reboot refused")
            verify_oneshot()
            try:
                recovery_media.privileged("systemctl", "reboot")
            except subprocess.CalledProcessError as error:
                raise boot_stop("Restart failed") from error
    except boot.sb.SecureBootError as error:
        raise migration.MigrationError(str(error)) from error


def run(
    host: str,
    config: Path,
    *,
    device: str | None = None,
    custody: Path | None = None,
    preflight_only: bool = False,
    launch_ram: bool = False,
    controller_cidr: str | None = None,
    backup: Path | None = None,
    include: list[Path] | None = None,
    files_only: bool = False,
) -> None:
    if not sys.stdin.isatty():
        raise migration.MigrationError(
            "Use a private interactive terminal", fix=migration.TERMINAL_FIX
        )
    spec, state = setup.target_spec(config, host)
    setup.show_target(spec)
    if backup is not None:
        migration_data.describe(backup, host)

    recovery_media.setup(spec, state, apply=True, device=device)
    if preflight_only:
        plan = setup.saved_plan(state)
        if plan is None or migration.current_spec(plan["spec"]) != spec:
            raise migration.MigrationError(
                "Use the existing plan's staged checkout for preflight"
            )
        migration.verify_source(plan, state)
        setup.snapshot_disks(plan)
        setup.success("The target disks match the saved plan.")
        credential_preflight(spec, state, custody)
        step = setup.next_step(state)
        print(f"Next: {setup.next_command(step, state) or step.reason}")
        return
    if (state / "plan.json").exists():
        migration.restore_plan_lock(state)
    setup.refresh_plan(state, spec)
    plan = setup.saved_plan(state)
    if plan is None:
        setup.save_plan(spec, state)
    else:
        with migration.state_lock(state):
            plan = migration.load_plan(state)
            migration.publish_source(state, plan)
    step = setup.next_step(state)
    if step.action == setup.Action.ASSESS and step.stage == "recovery":
        if backup is None:
            print("Before conversion, preserve PostgreSQL first and application files "
                  "second. See `luxnix backup plan` or add `--backup [DIR]`.")
        with migration.state_lock(state):
            recovery_stage(spec, state, custody)
    if backup is not None:
        with migration.state_lock(state):
            plan = migration.load_plan(state)
            step = setup.next_step(state)
            if step.action != setup.Action.PROVISION or setup.plan_has_started(state):
                raise migration.MigrationError(
                    "Capture application data before conversion starts"
                )
            directory = custody or CustodyVolume(state.parent, host).ensure()
            secret_preflight.require_custody_directory(directory, plan)
            migration_data.capture(plan, directory, backup, include or [], files_only)
    if launch_ram and not migration.installer_environment():
        step = setup.next_step(state)
        if step.action in {
            setup.Action.PROVISION,
            setup.Action.PREPARE_ACCESS,
            setup.Action.INSTALL,
        }:
            launch(state, step, controller_cidr)
            return
    setup.drive(state, config)
