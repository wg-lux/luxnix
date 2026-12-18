"""Detect where in-place encryption stands and offer its one next action.

Detection changes no disk. Like migrate, it recreates a missing plan lock file.
Accepting an action returns an existing luxnix command, which keeps its own
hardware checks and typed approvals.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import socket
import subprocess

from lx_administration import secure_boot as sb
from lx_administration.encryption_choices import STEPS
from lx_administration.storage import boot_migration as migration
from lx_administration.storage import boot_setup as setup
from lx_administration.storage import recovery_media, recovery_usb

SIGNED_STAGING = "docs/migration-environment.md#3-build"
FIRST_RUN = frozenset({"start", "start-no-backup"})


@dataclass(frozen=True)
class View:
    """What was detected, and the default action when there is a safe one."""

    state: str
    summary: str
    action: str = ""
    command: tuple[str, ...] = ()
    reason: str = ""
    connect: bool = False
    ask_copy: bool = False
    hidden: frozenset[str] = frozenset()
    step: setup.NextStep | None = None


@dataclass(frozen=True)
class Choice:
    """A complete command, or the steps to list when command is empty."""

    command: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()
    device: str | None = None


def local_root_encrypted(host: str) -> bool:
    return socket.gethostname().split(".", 1)[0] == host and setup.live_root_is_luks2()


def booted_root_hint(host: str) -> str:
    """Explain the running initrd independently of a new inventory or saved plan."""
    if socket.gethostname().split(".", 1)[0] != host:
        return ""
    try:
        contract = json.loads(Path("/run/booted-system/etc/luxnix/root-storage.json").read_text())
        if contract["host"] != host or contract["layout"] != "boot-luks":
            return ""
        initrd = contract["initrd"]
        if not (initrd["systemd"] and initrd["unlocks_root"] and initrd["plaintext_bridge"]):
            return ""
    except (OSError, ValueError, TypeError, KeyError):
        return ""
    if local_root_encrypted(host):
        return "Running on LUKS2. After acceptance, pin the root LUKS UUID and remove plaintextRootBridge."
    return (
        "Bridge enabled in the booted generation. The initrd checks LUKS2 first. "
        "After encryption, Plymouth can prompt for the root passphrase even without disk swap."
    )


def secure_boot() -> bool | None:
    """None means the firmware state could not be read."""
    try:
        return sb.firmware_enabled()
    except (sb.SecureBootError, OSError):
        return None


def connect_view(host: str, device: str | None, drives: list[recovery_media.Drive]) -> View:
    encrypted = local_root_encrypted(host)
    if encrypted:
        if device is None and not any(drive.media for drive in drives):
            return View(
                "encrypted-no-drive", "root is encrypted, migration progress unknown",
                "check the encrypted storage", ("inspect", host),
                "Connect the original recovery drive if acceptance is still pending.", hidden=FIRST_RUN,
            )
        summary = "root is encrypted, migration progress unknown"
    else:
        summary = "migration progress unknown until the recovery drive is mounted"
    return View(
        "no-drive", summary, "choose the recovery drive and read its progress", connect=True,
        hidden=FIRST_RUN if encrypted else frozenset(),
        reason="Progress is stored on the recovery drive. If you started before, connect that same drive.",
    )


def prepare_view(state: str, summary: str, reason: str, step: setup.NextStep | None = None) -> View:
    secure = secure_boot()
    command = ("migrate", "--launch-ram") if secure is False else ("migrate",)
    if secure is not False:
        reason += f" Secure Boot is {'on' if secure else 'unreadable'}: stage the RAM boot with {SIGNED_STAGING}."
    return View(
        state, summary, "prepare recovery and credentials" + (", then offer RAM boot" if secure is False else ""),
        command, reason, ask_copy=True, hidden=frozenset({"resume"}), step=step,
    )


def ram_view(state: str, summary: str, step: setup.NextStep, *, started: bool) -> View:
    secure = secure_boot()
    hidden = FIRST_RUN if started else frozenset({"resume"})
    if secure is not False:
        return View(
            state, summary, hidden=hidden, step=step,
            reason=f"Secure Boot is {'on' if secure else 'unreadable'}. Use signed staging: {SIGNED_STAGING}.",
        )
    purpose = "finish installation" if state == "install" else "resume encryption" if started else "begin encryption"
    return View(
        state, summary, f"schedule the RAM boot to {purpose}",
        ("migrate", "--launch-ram"), step.reason, ask_copy=not started, hidden=hidden, step=step,
    )


def plan_view(spec: dict, state: Path) -> View:
    host = spec["host"]
    migration.restore_plan_lock(state)
    plan = setup.saved_plan(state)
    assert plan is not None
    started = setup.plan_has_started(state)
    outdated = None
    if migration.current_spec(plan["spec"]) != spec:
        outdated = "The host configuration changed after this plan was saved."
    else:
        try:
            migration.verify_source(plan, state)
        except migration.MigrationError as error:
            outdated = str(error)
    if outdated and not started:
        return prepare_view(
            "outdated", "plan outdated, encryption not started", f"{outdated} The guide replaces an unstarted plan."
        )
    if outdated:
        # migrate alone decides whether a stopped attempt left the disks untouched.
        return View(
            "started-changed", "encryption attempted, then inputs changed",
            "let the guide review the saved plan", ("migrate",), outdated, hidden=FIRST_RUN,
        )

    step = setup.next_step(state)
    match step.action:
        case setup.Action.ASSESS if not started:
            return prepare_view("review", "plan saved, recovery checks pending", step.reason, step)
        case setup.Action.ASSESS | setup.Action.PREPARE:
            return View("review", f"{step.stage or 'setup'} pending", "continue the guide", ("migrate",),
                        step.reason, hidden=FIRST_RUN, step=step)
        case setup.Action.PROVISION if not started:
            return ram_view("ready", "recovery checks passed, encryption not started", step, started=False)
        case setup.Action.PROVISION:
            return ram_view("interrupted", "encryption interrupted", step, started=True)
        case setup.Action.PREPARE_ACCESS | setup.Action.INSTALL:
            return ram_view("install", "disk encrypted, system installation pending", step, started=True)
        case setup.Action.RECOVER | setup.Action.INSTALL_RECOVERY:
            return View("recovery", "interrupted, review required", hidden=FIRST_RUN, step=step,
                        reason=f"{step.reason}\n{setup.next_command(step, state)}")
    if not setup.acceptance_recorded(state):
        return View("installed", "installation finished, acceptance pending", "check the cold-booted system",
                    ("migrate",), step.reason, hidden=FIRST_RUN, step=step)
    if setup.containers_left(state):
        return View("accepted", "encryption accepted, old containers remain", "preview removing the old containers",
                    ("retire-containers",), "The preview deletes nothing.", hidden=FIRST_RUN, step=step)
    return View("complete", "encryption complete", "check the encrypted storage", ("inspect", host),
                hidden=FIRST_RUN, step=step)


def detect(spec: dict, state: Path, device: str | None, drives: list[recovery_media.Drive]) -> View:
    if migration.installer_environment():
        return View("ram", "running in the temporary RAM system", reason=f"Run `{setup.RAM_RUN}` here.")
    if not any(record["target"] == str(recovery_media.MOUNT) for record in recovery_media.mounts()):
        return connect_view(spec["host"], device, drives)
    if (state / "plan.json").exists():
        return plan_view(spec, state)
    if local_root_encrypted(spec["host"]):
        return View("encrypted-no-plan", "root is encrypted, no plan on this recovery drive",
                    "check the encrypted storage", ("inspect", spec["host"]),
                    "Connect the original recovery drive if acceptance is still pending.", hidden=FIRST_RUN)
    return prepare_view(
        "unplanned", "no plan on this recovery drive",
        "If you started with another drive, quit and connect that one.",
    )


def show_drives(drives: list[recovery_media.Drive]) -> list[recovery_media.Medium]:
    """Number the usable filesystems; say why every other disk is not offered."""
    media = []
    print("\nRecovery drives:")
    for drive in drives:
        for medium in drive.media:
            media.append(medium)
            print(f"  {len(media)}  {medium.device}  {medium.filesystem}  {drive.describe()}")
    if not media:
        print("  none usable")
    for drive in drives:
        if not drive.media:
            print(f"  -  {drive.name}  {drive.describe()}: {drive.reason}")
    return media


def pick_drive(spec: dict) -> str | None:
    """Return a filesystem the operator selected; never choose one for them."""
    while True:
        media = show_drives(recovery_media.survey(spec))
        answer = input("Drive number, [r] rescan, [f] erase and prepare a USB stick, [b] back: ").strip().lower()
        if answer in {"", "b", "q", ":q"}:
            return None
        if answer == "f":
            try:
                prepared = recovery_usb.prepare(spec, None)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                raise migration.MigrationError(
                    f"USB preparation stopped. {error}",
                    fix="inspect the USB with `lsblk -fp` before deciding whether to retry. "
                    "Never repeat an erase blindly",
                ) from error
            if prepared is not None:
                return prepared
        elif answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(media):
            return media[int(answer) - 1].device
        elif answer != "r":
            print("Choose a listed number, r, f or b.")


def ask_copy() -> bool | None:
    print("\nA local copy of PostgreSQL and application files shares the disk risk. Keep a tested independent backup.")
    while True:
        answer = input("Save a local copy first? [y/n, b = back]: ").strip().lower()
        if answer in {"b", "back", "q", ":q"}:
            return None
        if answer in {"y", "yes", "n", "no"}:
            return answer.startswith("y")


def show_details(view: View, state: Path, drives: list[recovery_media.Drive]) -> None:
    show_drives(drives)
    if view.step is not None:
        setup.show_step(view.step, state, setup.DEFAULT_CONFIG_PATH)


def choose(spec: dict, state: Path, device: str | None = None) -> Choice | None:
    """Show the detected state until the operator accepts an action or quits."""
    host = spec["host"]
    if hint := booted_root_hint(host):
        print(hint)
    while True:
        drives = recovery_media.survey(spec)
        view = detect(spec, state, device, drives)
        print(f"\n{host} · {view.summary}")
        if view.reason:
            print(view.reason)
        if view.action:
            print(f"Next: {view.action}")
        keys = ("[Enter] continue   " if view.action else "") + "[d] details   [o] other actions   [q] quit: "
        answer = input(keys).strip().lower()
        if answer in {"q", ":q"} or (not answer and not view.action):
            return None
        if answer == "d":
            show_details(view, state, drives)
            continue
        if answer == "o":
            steps = tuple(key for key in STEPS if key != "continue" and key not in view.hidden)
            return Choice(steps=steps, device=device)
        if answer:
            print("Use Enter, d, o or q. That key did not change anything.")
            continue
        if view.connect:
            selected = device or pick_drive(spec)
            if selected is not None:
                recovery_media.setup(spec, state, apply=True, device=selected)
                device = selected
            continue
        command = view.command
        if view.ask_copy:
            copy = ask_copy()
            if copy is None:
                continue
            if copy:
                command += ("--backup",)
        if command[0] == "inspect":
            return Choice(command)
        if command[0] == "migrate" and device is not None:
            command += ("--device", device)
        return Choice((*command, "--host", host))
