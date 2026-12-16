"""In-place LUKS2 root setup: preview by default; no formatting executor."""

from __future__ import annotations

import argparse
from enum import StrEnum
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import time
import sys
from typing import Literal, TextIO
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
import yaml

from lx_administration.autoconf.config import AutoconfConfig, DEFAULT_CONFIG_PATH
from lx_administration.storage import boot_migration as migration
from lx_administration.storage import migration_lifecycle as lifecycle
from lx_administration.utils.file_operations import (
    atomic_create_file,
    atomic_write_file,
)
from lx_administration.yaml import load_unique_yaml_file


RETIRE_HINT = "To remove old containers: devenv shell luxnix retire-containers"
PLAN_SAVED = (
    "The plan is saved. This only records what to do; nothing on the disk has changed."
)


class Phase(StrEnum):
    PLANNED = "planned"
    RUNNING = "running"
    INTERRUPTED = "interrupted"
    COMPLETE = "complete"


class Action(StrEnum):
    ASSESS = "assess"
    PREPARE = "prepare"
    PROVISION = "provision"
    RECOVER = "recover"
    PREPARE_ACCESS = "prepare-access"
    INSTALL = "install"
    INSTALL_RECOVERY = "install-recovery"
    ACCEPT = "acceptance"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BlockDevice(Contract):
    path: str
    type: str
    size: int = Field(ge=0, strict=True)
    serial: str | None
    fstype: str | None
    uuid: str | None
    mountpoints: list[str | None]
    children: list[BlockDevice] = Field(default_factory=list)


class DiskTree(Contract):
    blockdevices: list[BlockDevice] = Field(min_length=1, max_length=1)


class MountIdentity(Contract):
    uuid: str | None
    fsroot: str | None
    source: str


class Journal(Contract):
    schema_version: Literal[1] = 1
    plan_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    phase: Phase = Phase.PLANNED
    before: list[BlockDevice] = Field(default_factory=list)
    mounts: dict[str, MountIdentity] = Field(default_factory=dict)
    recovered_by: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def consistent(self) -> Journal:
        if self.phase != Phase.PLANNED and not self.before:
            raise ValueError("An attempted provision requires its disk snapshot")
        if self.phase == Phase.COMPLETE and not {"/", "/boot"} <= self.mounts.keys():
            raise ValueError("Completed provisioning requires root and EFI identities")
        if self.phase != Phase.COMPLETE and (self.mounts or self.recovered_by):
            raise ValueError("Only completed provisioning can record accepted mounts")
        return self


class NextStep(Contract):
    action: Action
    host: str
    plan_id: str
    reason: str
    required_checks: list[str] = Field(default_factory=list)
    stage: str | None = None


def inspect_disk(path: str, *, children: bool = True) -> BlockDevice:
    tree = DiskTree.model_validate_json(
        migration.run(
            "lsblk",
            "--json",
            "--bytes",
            "--paths",
            # Without a NAME column, util-linux 2.42 prints a flat list; keep the tree.
            "--tree=PATH",
            *([] if children else ["--nodeps"]),
            "--output",
            "PATH,TYPE,SERIAL,SIZE,FSTYPE,UUID,MOUNTPOINTS",
            path,
        )
    )
    disk = tree.blockdevices[0]
    if disk.type != "disk":
        raise migration.MigrationError("Configured target is not a whole disk")
    return disk


def observe(
    checkout: Path,
    host: str,
    installation: str,
    retention: str,
    *,
    hardware_uuid: str | None = None,
) -> dict:
    """Collect a specification on the target; never select substitute disks."""
    if not migration.HOST.fullmatch(host):
        raise migration.MigrationError("Invalid inventory host name")
    if hardware_uuid is None:
        try:
            hardware_uuid = migration.DMI_UUID.read_text().strip()
        except PermissionError as error:
            raise migration.MigrationError(
                "Read the UUID with sudo cat /sys/class/dmi/id/product_uuid, "
                "then pass --hardware-uuid to observe as your normal user; "
                "do not run Devenv with sudo"
            ) from error
    source = migration.source_identity(checkout)
    config = migration.evaluate(checkout, host)
    disks = []
    for path in config["disks"].values():
        disk = inspect_disk(path, children=False)
        disks.append({"path": path, "serial": disk.serial, "size_bytes": disk.size})
    spec = {
        "schema_version": 1,
        "host": host,
        "checkout": str(checkout),
        "hardware_uuid": hardware_uuid,
        "root_encryption": "luks2",
        "installation": installation,
        "source_retention": retention,
        "disks": disks,
    }
    migration.validate_spec(spec)
    if migration.source_identity(checkout) != source:
        raise migration.MigrationError("Release changed during observation")
    return spec


def journal_path(state: Path) -> Path:
    return state / "provision.json"


def load_journal(state: Path, plan: dict) -> Journal:
    path = journal_path(state)
    migration.private_path(path)
    record = Journal.model_validate_json(path.read_bytes())
    if record.plan_id != plan["plan_id"]:
        raise migration.MigrationError("Provision journal belongs to another plan")
    return record


def save_journal(state: Path, record: Journal, **changes: object) -> Journal:
    # Validate every transition at the persistence boundary, including updates.
    record = Journal.model_validate(record.model_dump() | changes)
    atomic_write_file(
        destination=journal_path(state),
        content=[record.model_dump_json(indent=2).encode() + b"\n"],
        file_mode=0o600,
    )
    print(
        json.dumps(
            {
                "event": "root_provision_journal",
                "plan_id": record.plan_id,
                "phase": record.phase.value,
            }
        ),
        file=sys.stderr,
    )
    return record


def prepare(state: Path) -> None:
    with migration.locked_state(state):
        plan = migration.load_plan(state)
        migration.require_in_place(plan["spec"])
        migration.verify_source(plan, state)
        migration.load_progress(state, plan)
        if journal_path(state).exists():
            load_journal(state, plan)  # Preserve all existing attempt history.
            return
        save_journal(state, Journal(plan_id=plan["plan_id"]))


def snapshot_disks(plan: dict) -> list[BlockDevice]:
    result = []
    for disk in plan["spec"]["disks"]:
        observed = inspect_disk(disk["path"])
        if observed.serial != disk["serial"] or observed.size != disk["size_bytes"]:
            raise migration.MigrationError("Disk snapshot differs from the plan")
        result.append(observed)
    return result


def show_target(spec: dict, *, stream: TextIO | None = None) -> None:
    print(f"\nTARGET COMPUTER: {spec['host']}", file=stream)
    print(
        "Selected disks (check the serial numbers, not just their names):", file=stream
    )
    for disk in spec["disks"]:
        print(
            f"  {disk['path']} | serial={disk['serial']} | "
            f"{disk['size_bytes'] / 1024**3:.1f} GiB ({disk['size_bytes']} bytes)",
            file=stream,
        )
    migration.require_in_place(spec)
    mode = "in-place"
    message = (
        "Keep existing data. Encryption changes the selected disk in place. "
        "Hardware failure can damage data. "
        "Only generations with a matching LUKS2 initrd can unlock encrypted root. "
        "Root unlock does not depend on disk swap."
    )
    print(f"Data policy ({mode}): {message}", file=stream)
    print(
        "The guide verifies independent credential custody before encryption.",
        file=stream,
    )


def confirmation(plan: dict, *, recover: bool = False) -> None:
    migration.require_in_place(plan["spec"])
    if recover:
        verb = "ACCEPT EXISTING LAYOUT"
    else:
        verb = "ENCRYPT IN PLACE"
    serials = ",".join(d["serial"] for d in plan["spec"]["disks"])
    phrase = f"{verb} {plan['spec']['host']} {plan['plan_id'][:12]} {serials}"
    # A pipe or sudo's password channel cannot supply destructive approval.
    if not sys.stdin.isatty():
        raise migration.MigrationError(
            "Use a private interactive installer terminal", fix=migration.TERMINAL_FIX
        )
    with (
        open("/dev/tty", "w", encoding="utf-8") as terminal,
        open("/dev/tty", "r", encoding="utf-8") as response,
    ):
        if not terminal.isatty():
            raise migration.MigrationError(
                "A real controlling terminal is required", fix=migration.TERMINAL_FIX
            )
        terminal.write(
            "\n"
            + (
                "Verify the existing layout; no formatter will run.\n"
                if recover
                else "Encrypt the root partition below in place. A tested backup "
                "is your only protection against "
                "hardware failure during the conversion.\n"
            )
        )
        if not recover:
            from lx_administration.storage import in_place

            for device in plan["config"]["in_place"]["swap_partitions"]:
                action = (
                    "erase plaintext swap and create encrypted swap"
                    if device == in_place.planned_swap(plan["config"])
                    else "erase plaintext swap"
                )
                terminal.write(f"{device}: {action} if plaintext. Existing LUKS is preserved.\n")
        show_target(plan["spec"], stream=terminal)
        terminal.write(
            "A plaintext-only generation cannot unlock encrypted root. "
            "Keep independent credentials and recovery media.\nType exactly: "
            + phrase
            + "\n> "
        )
        terminal.flush()
        if response.readline().rstrip("\n") != phrase:
            raise migration.MigrationError("Cancelled; no next action ran")


def provision(
    state: Path, *, apply: bool = False, recover_by: str | None = None
) -> None:
    from lx_administration.storage import in_place

    with (
        migration.installer_lock() as install_fd,
        migration.locked_state(state) as state_fd,
        in_place.operation_locks(install_fd, state_fd),
    ):
        plan = migration.load_plan(state)
        migration.require_in_place(plan["spec"])
        migration.verify_source(plan, state)
        progress = migration.load_progress(state, plan)
        record = load_journal(state, plan)
        if progress["install"]["status"] != "pending":
            raise migration.MigrationError(
                "Installation started; provisioning is closed"
            )
        if record.phase == Phase.COMPLETE:
            print("Provisioning already completed; formatting will not repeat.")
            return
        recovery = recover_by is not None
        if recovery:
            if (
                not recover_by.strip()
                or len(recover_by) > 200
                or any(ord(c) < 32 for c in recover_by)
            ):
                raise migration.MigrationError(
                    "Name the administrator reviewing recovery"
                )
            if record.phase not in {Phase.RUNNING, Phase.INTERRUPTED}:
                raise migration.MigrationError("No uncertain provisioning to recover")
        disks = migration.check_gates(plan, progress, "provision", state)
        migration.verify_independent_state(state, progress, disks)
        if recovery:
            identities = migration.verify_layout(plan, disks)
            if not apply:
                print("Existing layout verified; --apply still requires confirmation.")
                return
            confirmation(plan, recover=True)
            if (
                migration.check_gates(plan, progress, "provision", state) != disks
                or migration.verify_layout(plan, disks) != identities
            ):
                raise migration.MigrationError(
                    "Target changed during recovery approval"
                )
            migration.verify_independent_state(state, progress, disks)
            save_journal(
                state,
                record,
                phase=Phase.COMPLETE,
                mounts=identities,
                recovered_by=recover_by,
            )
            lifecycle.advance(
                state,
                plan["plan_id"],
                lifecycle.Stage.VERIFYING,
                detail=f"interrupted layout accepted by {recover_by}",
                initial=migration.lifecycle_position(state, plan, progress),
            )
            return
        encrypt_in_place(state, plan, progress, record, disks, apply=apply)


def prepare_planned_swap(config: dict, device: str, root: Path, kind: str) -> None:
    from lx_administration.storage import in_place

    if (
        kind == "crypto_LUKS"
        and in_place.planned_swap(config, optional_only=True)
        and not (root / "etc/luks-keys/cryptswap.key").exists()
    ):
        print("Warning: optional swap key unavailable. Leaving swap closed.", file=sys.stderr)
        return
    in_place.prepare_swap(device, root, approved_kind=kind)


def encrypt_in_place(
    state: Path, plan: dict, progress: dict, record: Journal, disks: set, *, apply: bool
) -> None:
    from lx_administration.storage import boot_password, in_place

    config = plan["config"]
    layout = config["in_place"]
    swap = in_place.planned_swap(config)
    optional = in_place.planned_swap(config, optional_only=True)
    if swap:
        # Never pass managed swap to the legacy plaintext eraser, even if deferred.
        layout = dict(layout, swap_partitions=[p for p in layout["swap_partitions"] if p != swap])
    for device in [
        layout["root_device"],
        *layout["swap_partitions"],
        *(v["device"] for v in layout.get("secondary", [])),
    ]:
        if not migration.device_disks(device) <= disks:
            raise migration.MigrationError("An evaluated partition is outside the selected disks")
    migration.verify_unmounted_targets(plan)
    swap_target = None
    if swap:
        try:
            swap_device = str(Path(swap).resolve(strict=True))
            if not migration.device_disks(swap_device) <= disks:
                raise migration.MigrationError("Swap is outside the selected disks")
            swap_target = swap_device, in_place.swap_kind(swap_device)
        except (FileNotFoundError, in_place.InPlaceError) as error:
            if not optional:
                raise
            print(f"Warning: leaving optional swap untouched: {error}", file=sys.stderr)
    before = snapshot_disks(plan)
    condition = in_place.root_state(layout["root_device"])
    # The slow read-only check comes first: a filesystem that cannot be converted
    # stops here, before any typed approval or passphrase.
    for device in [
        layout["root_device"],
        *(v["device"] for v in layout.get("secondary", [])),
    ]:
        if in_place.root_state(device) == in_place.PLAINTEXT:
            in_place.check_filesystem(device)
    if not apply:
        print(
            f"In-place checks passed; the root partition is {condition}. No disk "
            "writes. Use --apply for typed approval."
        )
        return
    require_staged_boot(plan)
    require_mains_power()
    confirmation(plan)
    if (
        migration.check_gates(plan, progress, "provision", state) != disks
        or snapshot_disks(plan) != before
        or in_place.root_state(layout["root_device"]) != condition
    ):
        raise migration.MigrationError("Target changed during approval")
    migration.verify_independent_state(state, progress, disks)
    if condition == in_place.PLAINTEXT:
        print(
            "Choose the root passphrase. Use only letters a-x, digits and spaces: "
            "other characters can differ at the boot prompt."
        )
        passphrase = boot_password.secret("New root disk passphrase: ")
        if boot_password.secret("Confirm root disk passphrase: ") != passphrase:
            raise migration.MigrationError("Passphrases do not match; nothing changed")
        in_place.check_passphrase(passphrase)
    else:
        passphrase = boot_password.secret("Existing root disk passphrase: ")
    containers = {
        c["name"]: boot_password.secret(f"Existing passphrase for {c['name']}: ")
        for c in layout["containers"]
    }
    initial = migration.lifecycle_position(state, plan, progress)
    hold = hold_boot(state, plan, initial)
    # Publish validated durable intent before any disk change.
    lifecycle.advance(
        state,
        plan["plan_id"],
        lifecycle.Stage.MIGRATING,
        detail="encryption started",
        initial=initial,
    )
    record = save_journal(state, record, phase=Phase.RUNNING, before=before)
    try:
        result = in_place.convert(
            layout,
            plan["config"]["mounts"],
            root_passphrase=passphrase,
            container_passphrases=containers,
        )
        if migration.probe_disks(plan) != disks:
            raise migration.MigrationError("Disk identity changed during encryption")
        identities = migration.verify_layout(plan, disks)
        if swap and swap_target:
            swap_device, swap_kind = swap_target
            if str(Path(swap).resolve(strict=True)) != swap_device or not migration.device_disks(swap_device) <= disks:
                raise migration.MigrationError("Swap partition changed during encryption")
            prepare_planned_swap(config, swap_device, Path("/mnt"), swap_kind)
        save_journal(state, record, phase=Phase.COMPLETE, mounts=identities)
        lifecycle.advance(
            state,
            plan["plan_id"],
            lifecycle.Stage.VERIFYING,
            detail="encryption finished",
        )
    except BaseException as error:
        save_journal(state, record, phase=Phase.INTERRUPTED)
        lifecycle.fail(state, plan["plan_id"], type(error).__name__)
        keep_or_release_hold(hold, layout["root_device"])
        raise
    print(
        f"Root encrypted in place and mounted; moved: {result['consolidated']}. Old "
        "containers are untouched. Installation has not run and nothing rebooted."
    )
    if hold["held"]:
        print(
            "Until the encrypted system is installed, every reboot returns to this "
            "migration environment. Continue here; do not boot the old system."
        )
    keep_header_backup(state, plan, layout["root_device"])
    for partition in result["swap_unchecked"]:
        print(
            f"WARNING: could not check or erase {partition}, which may hold plaintext "
            f"swap. After confirming it is that partition, run: blkdiscard --force "
            f"--zeroout {partition}"
        )


POWER_SUPPLIES = Path("/sys/class/power_supply")


def require_mains_power() -> None:
    """A battery alone can run out mid-conversion; resuming then needs a recovery."""
    batteries, external = [], []
    for supply in sorted(POWER_SUPPLIES.glob("*")):
        try:
            kind = (supply / "type").read_text().strip()
            if kind == "Battery":
                batteries.append(supply.name)
            elif kind in {"Mains", "USB"}:
                external.append((supply / "online").read_text().strip() == "1")
        except OSError:
            continue
    if batteries and not any(external):
        raise migration.MigrationError(
            "This machine runs on battery; nothing on the disk changed",
            fix="connect the power supply, then rerun",
        )


def keep_header_backup(state: Path, plan: dict, device: str) -> None:
    """Save the converted header beside the state; it does not replace a backup."""
    from lx_administration.storage import boot_password

    try:
        backup = boot_password.backup_header(device, state, "header-after-conversion-")
    except (ValueError, OSError) as error:
        print(
            f"WARNING: no LUKS header backup was saved ({error}). Make one before "
            f"reboot: cryptsetup luksHeaderBackup {device} --header-backup-file "
            "<private file on independent encrypted media>"
        )
        return
    lifecycle.record_evidence(
        state,
        plan["plan_id"],
        "luks_header_backup",
        {"path": str(backup), "sha256": migration.file_digest(backup)},
    )
    print(
        f"LUKS header backup saved: {backup}. Copy it into encrypted custody. "
        "Together with a passphrase valid now it opens this disk, even after that "
        "passphrase is removed, so keep it as protected as the passphrase."
    )


STAGED_BOOT_FIX = (
    "from the installed system run "
    "`devenv shell migration-boot prepare --allow-unverified-boot --apply`, "
    "boot the migration entry at the screen, then run `luxnix-migration run --apply`"
)


def require_staged_boot(plan: dict) -> None:
    """Refuse, before any approval or disk write, to convert outside the staged entry.

    Only for hosts whose admission requires it; others keep the warning below.
    """
    from lx_administration.storage import migration_boot

    if migration.admission(plan["spec"])["staged_boot"] != "required":
        return
    host = plan["spec"]["host"]
    selected = migration_boot.loader_variable("LoaderEntrySelected") or ""
    if not re.fullmatch(
        rf"{re.escape(migration_boot.MIGRATION_PREFIX + host)}-[0-9a-f]{{16}}\.conf",
        selected,
    ):
        raise migration.MigrationError(
            f"{host} requires conversion from its staged migration boot entry, so a "
            "reboot before installation returns to recovery; this environment was "
            f"started from {selected or 'an unknown entry'}. Nothing was changed",
            fix=STAGED_BOOT_FIX,
        )


def hold_boot(state: Path, plan: dict, initial: dict) -> dict:
    """Before the root changes, point the boot default back at this environment.

    A bridge generation can unlock a completed LUKS2 root, but an interrupted
    conversion must return to the migration environment.
    """
    from lx_administration.storage import migration_boot

    hold = migration_boot.hold_for_migration(plan["spec"]["host"])
    lifecycle.record_evidence(
        state, plan["plan_id"], "boot_default_hold", hold, initial=initial
    )
    if not hold["held"] and (
        migration.admission(plan["spec"])["staged_boot"] == "required"
    ):
        raise migration.MigrationError(
            "The boot default could not be held on the staged migration entry; "
            "nothing on the disk was changed",
            fix=STAGED_BOOT_FIX,
        )
    if not hold["held"]:
        print(
            "WARNING: this environment was not started from the staged LuxNix "
            "migration boot entry, so a reboot before installation finishes will "
            "try the previous system before its compatibility is verified. Do not "
            "reboot until the install step reports the new boot default."
        )
    return hold


def keep_or_release_hold(hold: dict, device: str) -> None:
    """Return the old default only when the root is still plain and bootable."""
    from lx_administration.storage import in_place, migration_boot

    try:
        if in_place.root_state(device) == in_place.PLAINTEXT:
            migration_boot.release_hold(hold)
            if hold["held"]:
                print("The root is unchanged; the previous boot default is restored.")
            return
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"WARNING: could not restore the previous boot default: {error}")
        return
    if hold["held"]:
        print(
            "The root is partly or fully encrypted; reboots return to this migration "
            "environment. Rerun this step to resume."
        )


def verify_hardware(state: Path) -> dict:
    """Read the real disk against the planned encrypted root without state writes."""
    with migration.locked_state(state):
        plan = migration.load_plan(state)
        migration.load_progress(state, plan)
        root = Path("/mnt") if os.path.ismount("/mnt") else Path("/")
        result = migration.verify_root_guard(plan, root, action="dry-activate")
    from lx_administration.storage import generation_check

    print(f"The disk matches the planned encrypted root: {json.dumps(result)}")
    generation_check.report(plan, root)
    return result


def retire_containers(state: Path, *, apply: bool = False) -> None:
    """Delete old containers on the installed system, only after acceptance."""
    from lx_administration.storage import in_place

    with migration.locked_state(state):
        plan = migration.load_plan(state)
        progress = migration.load_progress(state, plan)
    if not migration.encrypts_in_place(plan["spec"]):
        raise migration.MigrationError("This plan did not consolidate any containers")
    if progress["install"]["status"] != "complete":
        raise migration.MigrationError("Installation is not complete")
    migration.check_attestation("acceptance", plan, progress, fresh=False)
    if socket.gethostname().split(".", 1)[0] != plan["spec"]["host"]:
        raise migration.MigrationError(f"Run this on {plan['spec']['host']}")
    if os.geteuid() != 0:
        raise migration.MigrationError("Run this as root on the installed system")
    migration.boot_verify_root()
    layout = plan["config"]["in_place"]
    for container in layout["containers"]:
        print(f"Would delete: {container['container']}")
    if not apply:
        print("Preview only. Use --apply for typed approval.")
        return
    phrase = f"DELETE CONTAINERS {plan['spec']['host']} {plan['plan_id'][:12]}"
    if not sys.stdin.isatty():
        raise migration.MigrationError(
            "Use a private interactive terminal", fix=migration.TERMINAL_FIX
        )
    print(
        "This permanently removes the old containers. Their data now lives only on "
        "the encrypted target filesystems and in your backups."
    )
    if input(f"Type exactly: {phrase}\n> ") != phrase:
        raise migration.MigrationError("Cancelled; nothing was deleted")
    removed = in_place.retire_containers(
        layout["containers"], layout["binds"], plan["config"]["mounts"]
    )
    print(f"Deleted: {removed}")
    success("The old containers are removed. Reboot once and confirm services start.")


def next_step(state: Path) -> NextStep:
    with migration.locked_state(state):
        plan = migration.load_plan(state)
        migration.require_in_place(plan["spec"])
        migration.verify_source(plan, state)
        progress = migration.load_progress(state, plan)
        base = {"host": plan["spec"]["host"], "plan_id": plan["plan_id"]}
        if progress["install"]["status"] == "complete":
            return NextStep(
                **base,
                action=Action.ACCEPT,
                stage="acceptance",
                reason="Cold boot and unlock at the console, log in, then rerun "
                "luxnix migrate: it checks the booted system, encrypted root, mounts, "
                "unlocked volumes and failed units. Keep recovery copies.",
                required_checks=sorted(migration.required_checks("acceptance", plan)),
            )
        if progress["install"]["status"] in {"running", "interrupted"}:
            return NextStep(
                **base,
                action=Action.INSTALL_RECOVERY,
                stage="install-recovery",
                required_checks=sorted(
                    migration.required_checks("install-recovery", plan)
                ),
                reason="Use migration install recovery; never repartition.",
            )
        record = load_journal(state, plan) if journal_path(state).exists() else None
        if (
            record
            and record.phase in {Phase.RUNNING, Phase.INTERRUPTED}
            and migration.encrypts_in_place(plan["spec"])
        ):
            return NextStep(
                **base,
                action=Action.PROVISION,
                reason="Encryption was interrupted. Rerun to resume it; progress is "
                "kept in the disk header. Do not format or restart it.",
            )
        # Approvals that authorized starting the conversion never expire it.
        started = migration.conversion_started(state)
        for stage in migration.stage_order(plan):
            if stage == "prepared":
                break
            try:
                migration.check_attestation(
                    stage, plan, progress, fresh=not (started and stage == "recovery")
                )
            except (ValueError, OSError) as error:
                return NextStep(
                    **base,
                    action=Action.ASSESS,
                    stage=stage,
                    reason=f"Record actual {stage} evidence: {error}",
                    required_checks=sorted(migration.required_checks(stage, plan)),
                )
        if record is None:
            return NextStep(
                **base,
                action=Action.PREPARE,
                reason="Initialize the pinned provision journal on the controller.",
            )
        if record.phase == Phase.PLANNED:
            return NextStep(
                **base,
                action=Action.PROVISION,
                reason="Boot tested installer media; retain state independently. "
                "Provision only after identity checks and typed approval.",
            )
        try:
            migration.check_attestation("prepared", plan, progress)
        except (ValueError, OSError) as error:
            return NextStep(
                **base,
                action=Action.PREPARE_ACCESS,
                stage="prepared",
                reason="Root encryption is complete. Preserve credentials and run "
                "the automatic review before installation."
                + (f" Rechecking prior evidence: {error}" if "prepared" in progress["attestations"] else ""),
                required_checks=sorted(migration.required_checks("prepared", plan)),
            )
        return NextStep(
            **base,
            action=Action.INSTALL,
            reason="Validate the full prepared target and confirm install-only.",
        )


def prepared_mounts(state: Path) -> dict:
    """Reuse the recorded target, opening it again after a restart into RAM."""
    from lx_administration.storage import boot_password, in_place

    with migration.locked_state(state):
        plan = migration.load_plan(state)
        record = load_journal(state, plan)
        if record.phase != Phase.COMPLETE:
            raise migration.MigrationError("Disk encryption has not finished")
        recorded = record.model_dump(mode="json")["mounts"]
    root = Path("/mnt")
    if migration.installer_environment() and not os.path.ismount(root):
        with (
            migration.installer_lock() as install_fd,
            migration.locked_state(state) as state_fd,
            in_place.operation_locks(install_fd, state_fd),
        ):
            plan = migration.load_plan(state)
            record = load_journal(state, plan)
            if (
                record.phase != Phase.COMPLETE
                or record.model_dump(mode="json")["mounts"] != recorded
            ):
                raise migration.MigrationError("The saved target changed during this run")
            progress = migration.load_progress(state, plan)
            disks = migration.check_gates(plan, progress, "provision", state)
            migration.verify_independent_state(state, progress, disks)
            migration.verify_unmounted_targets(plan)
            if root.resolve() != root or (root.exists() and any(root.iterdir())):
                raise migration.MigrationError(
                    "The temporary install directory /mnt already contains files",
                    fix="boot the temporary migration system again, then run "
                    "`luxnix-migration run --apply`",
                )
            layout = plan["config"]["in_place"]
            secondary = layout.get("secondary", [])
            for device in [layout["root_device"], *(v["device"] for v in secondary)]:
                if not migration.device_disks(device) <= disks:
                    raise migration.MigrationError(
                        "An encrypted partition is outside the plan"
                    )
            passphrase = boot_password.secret(
                "Passphrase you chose for the encrypted disk: "
            )
            in_place.open_root(layout["root_device"], passphrase)
            root_uuid = in_place.filesystem_uuid("/dev/mapper/cryptroot")
            if root_uuid != recorded["/"]["uuid"]:
                raise migration.MigrationError(
                    "The reopened root filesystem has a different identity",
                    fix="keep the recovery drive connected and have an administrator "
                    "compare this disk against `luxnix-migration status`",
                )
            for volume in secondary:
                in_place.with_key(
                    passphrase, "open", "--type", "luks2",
                    volume["device"], volume["name"],
                )
            in_place.mount_target(plan["config"]["mounts"], root)
            if migration.verify_layout(plan, disks) != recorded:
                raise migration.MigrationError(
                    "The reopened filesystems differ from the saved plan",
                    fix="keep the recovery drive connected and have an administrator "
                    "compare the disks with `luxnix-migration status` before retrying",
                )
            swap = in_place.planned_swap(plan["config"])
            if swap:
                optional = in_place.planned_swap(plan["config"], optional_only=True)
                if optional and not Path(swap).exists():
                    print("Warning: optional swap partition is absent.", file=sys.stderr)
                else:
                    if not migration.device_disks(swap) <= disks:
                        raise migration.MigrationError("Swap is outside the selected disks")
                    prepare_planned_swap(plan["config"], swap, root, "crypto_LUKS")
            success("Reopened the encrypted filesystems from the saved plan.")
    return recorded


def advance(
    state: Path, *, apply: bool = False, retry_install: bool = False
) -> NextStep:
    step = next_step(state)
    if not apply:
        return step
    if step.action == Action.INSTALL_RECOVERY and retry_install:
        migration.install(
            state, retry_interrupted=True, expected_mounts=prepared_mounts(state)
        )
        return next_step(state)
    match step.action:
        case Action.PREPARE:
            prepare(state)
        case Action.PROVISION:
            provision(state, apply=True)
            success("Disk encryption finished and the filesystems were checked.")
        case Action.PREPARE_ACCESS:
            migration.prepare_access(state, expected_mounts=prepared_mounts(state))
            success("Login and unlock files are ready.")
            report = migration.prepared_review(state)
            success(f"The prepared filesystems passed the automatic checks ({report}).")
        case Action.INSTALL:
            migration.install(state, expected_mounts=prepared_mounts(state))
        case Action.ASSESS | Action.RECOVER | Action.INSTALL_RECOVERY | Action.ACCEPT:
            raise migration.MigrationError(step.reason, fix=next_command(step, state))
    return next_step(state)


def save_plan(spec: dict, state: Path, *, active: Path | None = None) -> None:
    plan = migration.plan_spec(spec, state)
    prepare(state)
    if not migration.installer_environment():
        migration.publish_source(active or state, plan)
    if active is None:
        success(PLAN_SAVED)


SELECTING_DOC = "docs/boot-storage-migration.md#selecting-a-host-for-migration"
REMOTE_UNLOCK_DOC = "docs/boot-storage-migration.md#remote-ssh-root-unlock"


def inventory_layout(config: AutoconfConfig, host: str) -> tuple[Path, str | None]:
    """The storage layout the host inventory selects explicitly, if any.

    This only gives an early, specific stop; the evaluated host configuration
    remains authoritative when the plan is made.
    """
    path = config.source_layout.inventory.host_vars_dir / f"{host}.yml"
    if not path.is_file():
        return path, None
    values = (load_unique_yaml_file(path) or {}).get("host_luxnix") or {}
    layout = values.get("storage.operatorUnlocked.layout")
    return path, layout.strip('"') if isinstance(layout, str) else None


def readiness_problems(config: AutoconfConfig, host: str) -> list[tuple[str, str]]:
    """Every configuration step still missing before this host can be planned."""
    problems = []
    host_vars, layout = inventory_layout(config, host)
    if layout == "legacy-containers":
        problems.append(
            (
                f"{host} is still set to legacy-containers storage",
                f"set storage.operatorUnlocked.layout to '\"boot-luks\"' in "
                f"{host_vars}, then run devenv tasks run autoconf:check and "
                "devenv tasks run autoconf:generate. Until the conversion finishes, "
                f"normal rebuilds of {host} are refused (root-not-luks)",
            )
        )
    if host not in config.boot_storage.hosts:
        problems.append(
            (
                f"{host} has no boot storage entry",
                f"add boot_storage.hosts.{host} to {config.source} with facts read "
                f"on {host}: hardware_uuid from sudo cat "
                "/sys/class/dmi/id/product_uuid, and for every disk its "
                f"systems/x86_64-linux/{host}/disks.nix declares, the by-id path, "
                "serial and size_bytes (lsblk -bdno SERIAL,SIZE <by-id path>)",
            )
        )
    return problems


def live_root_is_luks2() -> bool:
    """Whether this machine's mounted root already sits on a LUKS2 mapping.

    Reads the kernel mount table and udev only: no privileges, no changes. Any
    doubt answers False, which leaves the ordinary planning stops in charge.
    """
    try:
        source = subprocess.run(
            ["findmnt", "-nvo", "SOURCE", "/"],
            capture_output=True, text=True, check=True, timeout=10,
        ).stdout.strip()  # fmt: skip
        tree = subprocess.run(
            ["lsblk", "-sJo", "NAME,TYPE,FSTYPE,FSVER", source],
            capture_output=True, text=True, check=True, timeout=10,
        ).stdout  # fmt: skip
        (mapping,) = json.loads(tree)["blockdevices"]
        return mapping["type"] == "crypt" and any(
            parent["fstype"] == "crypto_LUKS" and parent["fsver"] == "2"
            for parent in mapping.get("children", [])
        )
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return False


class AlreadyEncrypted(migration.MigrationError):
    """The local root is LUKS2 and there is no configured conversion to resume."""


def refuse_encrypted_root(host: str) -> None:
    """Stop before planning a conversion for a host with nothing to convert."""
    if socket.gethostname().split(".", 1)[0] != host or not live_root_is_luks2():
        return
    raise AlreadyEncrypted(
        f"Root on {host} is already LUKS2-encrypted and it has no migration plan. "
        "No conversion needed.",
        fix=f"devenv shell luxnix inspect {host} verifies the encrypted mounts, "
        "secondary keys and administrator hash without changing anything. For "
        f"unlocking without a console see {REMOTE_UNLOCK_DOC}",
    )


def target_spec(config_path: Path, host: str) -> tuple[dict, Path]:
    if not migration.HOST.fullmatch(host):
        raise migration.MigrationError("Invalid inventory host name")
    config = AutoconfConfig.load(config_path)
    settings = config.boot_storage
    if host not in settings.hosts:
        refuse_encrypted_root(host)
    if problems := readiness_problems(config, host):
        if len(problems) == 1:
            ((reason, fix),) = problems
            raise migration.MigrationError(
                f"{reason}; nothing was planned",
                fix=f"an administrator: {fix} ({SELECTING_DOC})",
            )
        raise migration.MigrationError(
            f"{host} is not configured for migration yet; nothing was planned:\n"
            + "\n".join(
                f"  {i}. {reason}" for i, (reason, _) in enumerate(problems, 1)
            ),
            fix="an administrator, in this order:\n"
            + "\n".join(f"  {i}. {fix}" for i, (_, fix) in enumerate(problems, 1))
            + f"\n  See {SELECTING_DOC}",
        )
    # An unset admission block stays out of the spec, so existing plans keep
    # their identity.
    spec = settings.hosts[host].model_dump(mode="json", exclude_none=True) | {
        "schema_version": 1,
        "host": host,
        "checkout": str(config.nix_output),
    }
    migration.validate_spec(spec)
    if settings.state_root is None:
        raise migration.MigrationError(
            "No recovery location is configured",
            fix=f"an administrator sets boot_storage.state_root in {config.source} "
            "to /recovery/luxnix-state",
        )
    return spec, settings.state_root / host


def saved_plan(state: Path) -> dict | None:
    if not (state / "plan.json").exists():
        return None
    with migration.locked_state(state):
        return migration.load_plan(state)


def plan_has_started(state: Path) -> bool:
    with migration.locked_state(state):
        plan = migration.load_plan(state)
        return migration.load_progress(state, plan)["install"][
            "status"
        ] != "pending" or (
            journal_path(state).exists()
            and load_journal(state, plan).phase != Phase.PLANNED
        )


def stopped_before_any_change(state: Path) -> bool:
    """A conversion that stopped before encryption began left every target as it was.

    The journal records the attempt, but each partition's own metadata decides:
    all planned targets must still be plaintext Btrfs, and installation pending.
    """
    from lx_administration.storage import secret_preflight

    with migration.locked_state(state):
        plan = migration.load_plan(state)
        if migration.load_progress(state, plan)["install"]["status"] != "pending":
            return False
        if not journal_path(state).exists() or load_journal(state, plan).phase not in {
            Phase.RUNNING,
            Phase.INTERRUPTED,
        }:
            return False
    layout = plan.get("config", {}).get("in_place")
    if not layout:
        return False
    for device in [
        layout["root_device"],
        *(v["device"] for v in layout.get("secondary", [])),
    ]:
        probe = secret_preflight.privileged(
            "blkid", "-p", "-o", "value", "-s", "TYPE", device
        )
        if probe.returncode or probe.stdout.decode().strip() != "btrfs":
            return False
    return True


def refresh_plan(state: Path, spec: dict) -> None:
    """Replace an outdated plan that changed no disk; any other is never replaced."""
    with migration.state_lock(state):
        _refresh_plan(state, spec)


def _refresh_plan(state: Path, spec: dict) -> None:
    from lx_administration.storage.migration_boot import SETTINGS_FILE

    plan = saved_plan(state)
    if plan is None:
        return
    saved_spec = migration.current_spec(plan["spec"])
    changed = sorted(
        key for key in saved_spec.keys() | spec.keys()
        if saved_spec.get(key) != spec.get(key)
    )
    started = plan_has_started(state)
    untouched = started and stopped_before_any_change(state)
    if started and not untouched:
        if changed:
            raise migration.MigrationError(
                f"Autoconf changed {', '.join(changed)} after this plan started; "
                "a started plan is never replaced",
                fix=f"restore boot_storage.hosts.{spec['host']} in Autoconf to the "
                f"values saved in {state / 'plan.json'}, then rerun",
            )
        # Only the checkout moved; steps that need the planned revision say so.
        return
    if not changed and (
        migration.source_identity(Path(spec["checkout"])) == plan["source"]
    ):
        return
    # Build beside the active plan. The exchange publishes plan, progress and
    # journal together and leaves the previous evidence in private history.
    history = state.parent / ".plan-history"
    history.mkdir(mode=0o700, exist_ok=True)
    migration.private_path(history, directory=True)
    candidate = history / f"{state.name}-{plan['plan_id'][:12]}-{uuid4().hex[:8]}"
    save_plan(spec, candidate, active=state)
    settings = state / SETTINGS_FILE
    if not changed and settings.exists():
        migration.private_path(settings)
        atomic_create_file(
            destination=candidate / SETTINGS_FILE, content=[settings.read_bytes()], file_mode=0o600
        )
    migration.run("mv", "--exchange", "--no-copy", "-T", "--", str(candidate), str(state))
    reason = "The earlier run stopped before any disk change. " if untouched else ""
    success(f"{reason}Updated the plan at {state}. Recovery checks will run again.")


def configured_target(config_path: Path, host: str) -> tuple[dict, Path]:
    spec, state = target_spec(config_path, host)
    refresh_plan(state, spec)
    return spec, state


class OperatorEvidence(Contract):
    schema_version: Literal[1] = 1
    plan_id: str
    stage: str
    checks: dict[str, bool]
    artifacts: list[str] = Field(min_length=1)


def guidance() -> dict[str, str]:
    return load_unique_yaml_file(Path(__file__).with_name("boot-setup-guidance.yml"))


def success(message: str) -> None:
    """Say plainly that a command worked; stderr keeps --json output parseable."""
    sys.stdout.flush()
    print(f"\nSUCCESS: {message}", file=sys.stderr, flush=True)


def preflight_passed(state: Path) -> bool:
    try:
        migration.require_preflight(state)
    except (ValueError, OSError):
        return False
    return True


def acceptance_recorded(state: Path) -> bool:
    with migration.locked_state(state):
        plan = migration.load_plan(state)
        progress = migration.load_progress(state, plan)
        try:
            migration.check_attestation("acceptance", plan, progress, fresh=False)
        except (ValueError, OSError):
            return False
    return True


def show_step(
    step: NextStep, state: Path, config: Path, *, as_json: bool = False
) -> None:
    if as_json:
        print(step.model_dump_json(indent=2))
        return

    def command(action: str) -> str:
        installer = step.action in {
            Action.PROVISION,
            Action.PREPARE_ACCESS,
            Action.INSTALL,
            Action.RECOVER,
        }
        return shlex.join(
            (
                ["python", "-m", "lx_administration.storage.boot_setup"]
                if installer
                else ["devenv", "shell", "luxnix", "storage"]
            )
            + [action]
            + ([] if config == DEFAULT_CONFIG_PATH else ["--config", str(config)])
        )

    print(f"\nHost: {step.host} | Saved plan: {step.plan_id}\nRecovery state: {state}")
    print(f"Next step: {step.stage or step.action.value}\n{step.reason}")
    print(
        "A saved plan is not proof of encryption. "
        "Use luxnix inspect HOST to verify storage."
    )
    print("Do not guess or mark it VERIFIED if a check is unclear or fails.")
    next_action = next_command(step, state)
    if next_action:
        print(f"Recommended next action: {next_action}")
    if step.stage == "recovery":
        if preflight_passed(state):
            print("Secret preflight has passed. Its receipt lasts 24 hours.")
        else:
            print("First prove the required secrets survive the conversion:")
            print(command("preflight") + " --custody /run/luxnix-custody/custody")
        print(f"Do this next: run {MIGRATE}")
    if step.required_checks:
        descriptions = guidance()
        for index, check in enumerate(step.required_checks, 1):
            print(f"{index}. {descriptions[check]}\n   Evidence check: {check}")
        report = state / f"{step.stage}-notes.txt"
        print(f"Record dated results in {report} (0600); no secrets or patient data.")
        print(
            f'{command("review")} --assessor "$USER" '
            f"--report {shlex.quote(str(report))}"
        )
        print("Confirm only checks actually performed; review is not automatic proof.")
    if step.action == Action.ASSESS:
        print("Rerunning plan will not complete the review.")
    if step.action in {
        Action.PREPARE,
        Action.PROVISION,
        Action.PREPARE_ACCESS,
        Action.INSTALL,
    }:
        print(command("advance") + " --apply")
        if step.action != Action.PREPARE:
            print(
                "Run from trusted installer media; "
                "existing data and credentials are preserved."
            )
    elif step.action == Action.RECOVER:
        print(command("recover") + ' --assessor "$USER" --apply')
    elif step.action == Action.INSTALL_RECOVERY:
        print(
            "Review partial installation before install --retry-interrupted; "
            "never rerun Disko."
        )


def review(state: Path, assessor: str, report: Path) -> None:
    if not sys.stdin.isatty():
        raise migration.MigrationError(
            "Review requires an interactive terminal and actual completed checks"
        )
    step = next_step(state)
    if step.stage is None or not step.required_checks:
        raise migration.MigrationError("No human assessment is currently requested")
    if step.stage == "recovery":
        # Before anyone types VERIFIED: this check is measured, not asserted.
        migration.require_preflight(state)
    migration.private_path(report)
    if not report.read_text().strip():
        raise migration.MigrationError(
            "Write the actual test results in the report first"
        )
    report_hash = migration.file_digest(report)
    descriptions = guidance()
    for check in step.required_checks:
        print(descriptions[check])
        if (
            input("Type VERIFIED only if you performed/reviewed this successfully: ")
            != "VERIFIED"
        ):
            raise migration.MigrationError(
                "Review cancelled; no assessment was recorded"
            )
    if next_step(state) != step or migration.file_digest(report) != report_hash:
        raise migration.MigrationError(
            "Plan, requested checks or report changed during review"
        )
    record_review(state, step, assessor, report)


def record_review(
    state: Path,
    step: NextStep,
    assessor: str,
    report: Path,
    *,
    artifacts: tuple[Path, ...] = (),
    kind: str = "human-attestation",
) -> None:
    """Record checks the operator confirmed in this terminal, or automated evidence."""
    if step.stage is None:
        raise migration.MigrationError("No assessment is currently requested")
    evidence = state / f"{step.stage}-review-{uuid4().hex}.json"
    payload = OperatorEvidence(
        plan_id=step.plan_id,
        stage=step.stage,
        checks=dict.fromkeys(step.required_checks, True),
        artifacts=[str(report), *(str(path) for path in artifacts)],
    )
    atomic_create_file(
        destination=evidence,
        content=[payload.model_dump_json().encode()],
        file_mode=0o600,
    )
    print(
        json.dumps({"event": "operator_review_created", "path": str(evidence)}),
        file=sys.stderr,
    )
    migration.attest(state, step.stage, evidence, assessor, kind=kind)
    if kind == "automated-check":
        success(f"{step.stage} checks passed and were recorded.")
        return
    success(
        f"{step.stage} review recorded. This is human evidence, "
        "not an automated recovery test."
    )


def storage_check_is_advisory(unit: str) -> bool:
    prefix = "luxnix-storage-check-"
    if not unit.startswith(prefix) or not unit.endswith(".service"):
        return False
    service = unit.removeprefix(prefix)
    dependencies = subprocess.run(
        ["systemctl", "show", "--property=Wants,Requires", "--", service],
        text=True,
        capture_output=True,
        check=False,
    )
    if dependencies.returncode:
        return False
    properties = dict(
        line.split("=", 1) for line in dependencies.stdout.splitlines() if "=" in line
    )
    return unit in properties.get("Wants", "").split() and unit not in properties.get(
        "Requires", ""
    ).split()


def acceptance_findings(plan: dict) -> list[str]:
    """What is wrong on the booted encrypted host; empty means accepted.

    The booted generation and encrypted root are checked by attest() through
    verify_booted(); this adds the declared mounts, unlocked secondary volumes and
    failed units. Storage checks configured as advice are shown as warnings.
    """
    from lx_administration.storage import in_place

    optional = in_place.planned_swap(plan["config"], optional_only=True)
    findings = []
    for mount, expected in plan["config"]["mounts"].items():
        if expected["fsType"] != "tmpfs" and not os.path.ismount(mount):
            findings.append(f"{mount} is not mounted")
    for line in plan["config"]["crypttab"].splitlines():
        if line.strip() and not Path("/dev/mapper", line.split()[0]).exists():
            if optional and line.split()[0] == "cryptswap":
                print("Warning: optional cryptswap is offline.", file=sys.stderr)
            else:
                findings.append(f"encrypted volume {line.split()[0]} is not unlocked")
    failed = subprocess.run(
        ["systemctl", "list-units", "--failed", "--plain", "--no-legend", "--no-pager"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if failed.returncode:
        findings.append("systemctl could not list failed units")
    for line in failed.stdout.splitlines():
        if line.strip():
            unit = line.split()[0]
            if (optional and unit in {
                "dev-mapper-cryptswap.swap", "systemd-cryptsetup@cryptswap.service"
            }) or storage_check_is_advisory(unit):
                print(
                    f"Storage warning: {unit}. "
                    f"See `journalctl -b -u {unit}` for details.",
                    file=sys.stderr,
                )
            else:
                findings.append(f"failed unit: {unit}")
    return findings


def accept_installed(state: Path) -> None:
    """Automated acceptance; only admission-required physical facts are asked."""
    step = next_step(state)
    with migration.locked_state(state):
        plan = migration.load_plan(state)
    migration.verify_booted(plan)
    findings = acceptance_findings(plan)
    if findings:
        raise migration.MigrationError(
            "Acceptance failed: " + "; ".join(findings),
            fix="fix the cause (journalctl -b -u <unit>), then rerun " + MIGRATE,
        )
    descriptions = guidance()
    for check in step.required_checks:
        print(descriptions[check])
        if input("Type VERIFIED only if this happened: ") != "VERIFIED":
            raise migration.MigrationError("Acceptance not recorded")
    report = state / f"acceptance-automated-{uuid4().hex}.json"
    migration.atomic_json(
        report,
        {
            "schema_version": 1,
            "plan_id": plan["plan_id"],
            "closure": plan["config"]["closure"],
            "checks": ["booted-planned-system", "encrypted-root", "mounts",
                       "unlocked-volumes", "no-blocking-unit-failures"],
            "human_checks": list(step.required_checks),
            "recorded_at": time.time(),
        },
    )  # fmt: skip
    evidence = state / f"acceptance-evidence-{uuid4().hex}.json"
    migration.atomic_json(
        evidence,
        {
            "schema_version": 1,
            "plan_id": plan["plan_id"],
            "stage": "acceptance",
            "checks": dict.fromkeys(step.required_checks, True),
            "artifacts": [str(report)],
        },
    )
    operator = os.environ.get("USER") or "unknown operator"
    migration.attest(
        state,
        "acceptance",
        evidence,
        f"{migration.AUTOMATED_ASSESSOR} (run by {operator})",
        kind="human-attestation" if step.required_checks else "automated-check",
    )


def current_host(config_path: Path) -> str:
    hosts = AutoconfConfig.load(config_path).boot_storage.hosts
    hostname = socket.gethostname().split(".", 1)[0]
    if hostname in hosts:
        return hostname
    refuse_encrypted_root(hostname)
    # Live installers often have a generic hostname; match recorded hardware.
    try:
        hardware = migration.DMI_UUID.read_text().strip().lower()
    except PermissionError as error:
        raise migration.MigrationError(
            f"This machine ({hostname}) is not recognised by name, and its hardware "
            "UUID needs root to read",
            fix="rerun with --host <host>, the host name in autoconf/config.yml",
        ) from error
    matches = [
        host
        for host, settings in hosts.items()
        if settings.hardware_uuid.lower() == hardware
    ]
    if len(matches) != 1:
        raise migration.MigrationError(
            f"This machine ({hostname}) matches {len(matches)} configured hosts "
            "by hardware UUID, not exactly one",
            fix="rerun with --host <host>, or have an administrator correct "
            "boot_storage.hosts.<host>.hardware_uuid",
        )
    return matches[0]


MIGRATE = "devenv shell luxnix migrate"
RAM_RUN = "luxnix-migration run --apply"
AFTER_INSTALL = (
    "Shut down the temporary migration system, then start the computer normally. "
    "At its screen, enter the new disk passphrase and log in. Then run "
    f"`{MIGRATE}` to check the installed system."
)
INSTALL_RETRY = "luxnix-migration run --apply --retry-install"
INSTALLER_STEP = (
    "For attended startup run `devenv shell luxnix migrate --launch-ram`. "
    "For separate staging on the installed system run "
    "`devenv shell migration-boot prepare --allow-unverified-boot --apply`. "
    "At the computer's screen, restart into the temporary LuxNix system and type "
    f"BOOT UNVERIFIED when prompted. Then run `{RAM_RUN}`. "
    "Keep the same recovery drive connected. "
    "(docs/migration-environment.md)"
)


def containers_left(state: Path) -> list[str]:
    plan = saved_plan(state)
    layout = (plan or {}).get("config", {}).get("in_place", {})
    return [
        c["container"]
        for c in layout.get("containers", [])
        if Path(c["container"]).exists()
    ]


def next_command(step: NextStep, state: Path) -> str | None:
    """The one thing to do next for a saved plan; None once nothing is left."""
    match step.action:
        case Action.PREPARE | Action.ASSESS:
            return MIGRATE
        case Action.PROVISION | Action.PREPARE_ACCESS | Action.INSTALL:
            return RAM_RUN if migration.installer_environment() else INSTALLER_STEP
        case Action.RECOVER:
            return (
            "Preview the existing disks with "
            "`luxnix-migration recover --assessor YOUR_NAME`."
        )
        case Action.INSTALL_RECOVERY:
            return (
                f"Run `{INSTALL_RETRY}` in the temporary system to review and "
                "retry only the interrupted installation."
            )
        case Action.ACCEPT if not acceptance_recorded(state):
            return (
                "Cold-boot the machine, unlock it, check that login and the "
                f"application work, then run: {MIGRATE}"
            )
    if containers_left(state):
        return "devenv shell luxnix retire-containers"
    return None


def write_notes(report: Path) -> bool:
    """Take the check results in this terminal, so no editor or reboot is needed."""
    if not sys.stdin.isatty():
        return False
    print(
        "Describe, with the date, the checks you actually performed and their "
        "results. No passwords or patient data. End with an empty line; an empty "
        "description pauses without recording anything."
    )
    lines = []
    while line := input("> ").rstrip():
        lines.append(line)
    if not lines:
        return False
    atomic_create_file(
        destination=report, content=["\n".join(lines).encode() + b"\n"], file_mode=0o600
    )
    return True


def run_workflow(
    spec: dict, state: Path, config: Path, *, apply: bool, device: str | None = None,
    retry_install: bool = False,
) -> None:
    from lx_administration.storage import recovery_media

    if apply and not sys.stdin.isatty():
        raise migration.MigrationError(
            "Apply requires a private interactive terminal", fix=migration.TERMINAL_FIX
        )
    show_target(spec)
    if not apply:
        if (state / "plan.json").exists():
            show_step(next_step(state), state, config)
        else:
            recovery_media.setup(spec, state, apply=False, device=device)
        print(f"Preview only. Run: {MIGRATE}")
        return
    if retry_install and not migration.installer_environment():
        raise migration.MigrationError(
            "Installation retry runs from the temporary system", fix=INSTALLER_STEP
        )
    recovery_media.setup(spec, state, apply=True, device=device)
    if migration.installer_environment():
        # The installer continues the plan saved on the host; it never replans.
        if not (state / "plan.json").exists():
            raise migration.MigrationError(
                "No saved plan on the recovery drive", fix=f"run {MIGRATE} first"
            )
    else:
        refresh_plan(state, spec)
        save_plan(spec, state)
    if retry_install:
        drive(state, config, retry_install=True)
    else:
        drive(state, config)


def drive(state: Path, config: Path, *, retry_install: bool = False) -> None:
    """Advance a saved plan until it needs the operator or the installer."""
    visited = set()
    in_ram = migration.installer_environment()
    while True:
        step = next_step(state)
        if retry_install and step.action not in {
            Action.INSTALL_RECOVERY, Action.ACCEPT
        }:
            raise migration.MigrationError(
                "There is no interrupted installation to retry",
                fix=next_command(step, state),
            )
        marker = (step.action, step.stage)
        if marker in visited:
            raise migration.MigrationError(
                f"Could not finish this step. {step.reason}",
                fix=next_command(step, state),
            )
        visited.add(marker)
        if step.action == Action.ASSESS and in_ram and step.stage == "recovery":
            print(
                "Recovery review is pending. Return to the installed system "
                f"and run `{MIGRATE}` to complete recovery preparation."
            )
            return
        if step.action in {Action.RECOVER, Action.INSTALL_RECOVERY}:
            print(step.reason)
            if step.action == Action.INSTALL_RECOVERY and in_ram and retry_install:
                prepared_mounts(state)
                if review_install_retry(state, step):
                    advance(state, apply=True, retry_install=True)
                    print(f"Installation finished. Next: {AFTER_INSTALL}")
                return
            print(f"Next: {next_command(step, state)}")
            return
        if step.action in {Action.PROVISION, Action.INSTALL, Action.PREPARE_ACCESS}:
            if not in_ram:
                print(f"Next: {INSTALLER_STEP}")
                return
            print(step.reason)
            advance(state, apply=True)
            if step.action == Action.INSTALL:
                print(f"Installation finished. Next: {AFTER_INSTALL}")
                return
        elif step.action == Action.PREPARE:
            prepare(state)
        elif step.action == Action.ACCEPT:
            if in_ram:
                print(f"Installation already finished. Next: {AFTER_INSTALL}")
                return
            if not acceptance_recorded(state):
                accept_installed(state)
            success(f"The installed system checks passed. {RETIRE_HINT}")
            return
        elif step.action == Action.ASSESS:
            from lx_administration.storage import boot_guide

            with migration.state_lock(state):
                spec = migration.load_plan(state)["spec"]
                boot_guide.recovery_stage(spec, state, None)


def review_install_retry(state: Path, step: NextStep) -> bool:
    """Gather the existing named review before an explicit install-only retry."""
    with migration.locked_state(state):
        plan = migration.load_plan(state)
        progress = migration.load_progress(state, plan)
        try:
            migration.check_attestation("prepared", plan, progress)
        except (ValueError, OSError):
            migration.prepared_review(state)
        try:
            migration.check_attestation("install-recovery", plan, progress)
        except (ValueError, OSError):
            pass
        else:
            print("Using the saved review for the interrupted installation.")
            return True
    for check in step.required_checks:
        print(guidance()[check])
    report = state / f"install-retry-{uuid4().hex}.txt"
    if not write_notes(report):
        print(f"Paused. Stay in this system. Next: `{INSTALL_RETRY}`.")
        return False
    assessor = input(
        "Name of the person who checked the interrupted installation: "
    ).strip()
    if not assessor:
        raise migration.Stopped("Enter your name to approve an install-only retry.")
    review(state, assessor, report)
    return True


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    observation = sub.add_parser(
        "observe", help="Read target identities as reviewable YAML"
    )
    observation.add_argument("--checkout", required=True, type=Path)
    observation.add_argument("--host", required=True)
    observation.add_argument(
        "--hardware-uuid", help="UUID read on the target; rechecked before provisioning"
    )
    observation.add_argument(
        "--installation",
        required=True,
        choices=["in-place"],
    )
    observation.add_argument(
        "--source-retention",
        required=True,
        choices=["in-place"],
    )
    for action in (
        "guide",
        "plan",
        "next",
        "advance",
        "recover",
        "attest",
        "status",
        "setup-media",
        "format-usb",
        "review",
        "run",
        "preflight",
        "retire-containers",
        "verify",
    ):
        command = sub.add_parser(action)
        # Without either option the host comes from this machine's identity.
        host_selection = command.add_mutually_exclusive_group()
        host_selection.add_argument("--host")
        host_selection.add_argument("--current-host", action="store_true")
        command.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
        if action == "format-usb":
            command.add_argument("--device", help="Disposable whole USB drive under /dev/disk/by-id/")
            continue
        command.add_argument(
            "--json",
            action="store_true",
            help="Print machine-readable next-step output",
        )
        if action in {"advance", "recover", "setup-media", "run", "retire-containers"}:
            command.add_argument("--apply", action="store_true")
        if action == "run":
            command.add_argument(
                "--retry-install", action="store_true",
                help="Review and retry an interrupted system installation only",
            )
        if action in {"setup-media", "run", "guide"}:
            command.add_argument(
                "--device", help="Select one detected external filesystem"
            )
        if action == "guide":
            command.add_argument(
                "--backup",
                nargs="?",
                const=Path.home(),
                type=Path,
                metavar="DIR",
                help="Save an authenticated local copy (default: home)",
            )
            command.add_argument(
                "--include",
                type=Path,
                action="append",
                default=[],
                help="Additional application file or directory to preserve",
            )
            command.add_argument(
                "--files-only", action="store_true", help="Explicitly skip PostgreSQL"
            )
            mode = command.add_mutually_exclusive_group()
            mode.add_argument(
                "--launch-ram",
                action="store_true",
                help="Offer one-shot console boot and a separately confirmed reboot",
            )
            command.add_argument(
                "--controller-cidr", help="RAM SSH controller IPv4/CIDR"
            )
            mode.add_argument(
                "--preflight-only",
                action="store_true",
                help="Check disks and custody without recording a recovery review",
            )
            command.add_argument(
                "--custody",
                type=Path,
                help="Already mounted encrypted directory to use for custody instead "
                "of the default file on the recovery drive",
            )
        if action in {"recover", "attest", "review"}:
            command.add_argument("--assessor", required=True)
        if action == "review":
            command.add_argument("--report", type=Path, required=True)
        if action == "preflight":
            command.add_argument(
                "--custody",
                type=Path,
                required=True,
                help="Private directory on independent encrypted media",
            )
            command.add_argument(
                "--vault-key-custody",
                type=Path,
                help="Optional: spare admin vault key copy on a separate "
                "encrypted USB stick; checked when given, recommended otherwise",
            )
            command.add_argument(
                "--accept-absent",
                action="append",
                default=[],
                metavar="ID",
                help="State that this required item never existed on this host",
            )
        if action == "attest":
            command.add_argument("--stage", choices=migration.STAGES, required=True)
            command.add_argument("--evidence", type=Path, required=True)
    if not argv:
        parser.print_help()
        return
    args = parser.parse_args(argv)
    if args.action == "guide" and (args.include or args.files_only) and not args.backup:
        parser.error("--include and --files-only require --backup")
    if args.action == "guide" and args.backup and args.preflight_only:
        parser.error("--backup cannot run in preflight-only mode")
    if args.action == "guide" and args.controller_cidr and not args.launch_ram:
        parser.error("--controller-cidr requires --launch-ram")
    if args.action == "retire-containers" and os.geteuid() != 0:
        module = "lx_administration.storage.boot_setup"
        os.execvp("sudo", ["sudo", sys.executable, "-m", module, *argv])
    os.umask(0o077)
    try:
        if args.action != "observe":
            host = args.host or current_host(args.config)
            if args.action == "guide":
                from lx_administration.storage import boot_guide

                boot_guide.run(
                    host, args.config, device=args.device, custody=args.custody,
                    preflight_only=args.preflight_only,
                    launch_ram=args.launch_ram, controller_cidr=args.controller_cidr,
                    backup=args.backup, include=args.include,
                    files_only=args.files_only,
                )
                return
            # Only explicit planning can replace a saved plan. Inspection and
            # applying an existing plan must never silently select another one.
            target = configured_target if args.action == "plan" else target_spec
            spec, state = target(args.config, host)
            if args.action == "format-usb":
                from lx_administration.storage import recovery_usb

                recovery_usb.prepare(spec, args.device)
                return
            if args.action not in {"run", "status"} and not args.json:
                show_target(spec)
        match args.action:
            case "observe":
                print(
                    yaml.safe_dump(
                        observe(
                            args.checkout,
                            args.host,
                            args.installation,
                            args.source_retention,
                            hardware_uuid=args.hardware_uuid,
                        ),
                        sort_keys=False,
                    ),
                    end="",
                )
                return
            case "run":
                run_workflow(
                    spec, state, args.config, apply=args.apply, device=args.device,
                    retry_install=args.retry_install,
                )
                return
            case "setup-media":
                from lx_administration.storage import recovery_media

                recovery_media.setup(spec, state, apply=args.apply, device=args.device)
                if not args.apply:
                    return
                save_plan(spec, state)
            case "plan":
                save_plan(spec, state)
            case "retire-containers":
                retire_containers(state, apply=args.apply)
                return
            case "preflight":
                from lx_administration.storage import secret_preflight

                secret_preflight.run(
                    state,
                    args.custody,
                    key_custody=args.vault_key_custody,
                    accept_absent=tuple(args.accept_absent),
                )
            case "review":
                review(state, args.assessor, args.report)
            case "attest":
                migration.attest(state, args.stage, args.evidence, args.assessor)
            case "status":
                print(json.dumps(migration.status(state), indent=2))
                return
            case "verify":
                verify_hardware(state)
                return
            case "next":
                pass
            case "advance":
                show_step(
                    advance(state, apply=args.apply),
                    state,
                    args.config,
                    as_json=args.json,
                )
                return
            case "recover":
                provision(state, apply=args.apply, recover_by=args.assessor)
                if args.apply:
                    success("The existing layout was accepted after the interruption.")
        show_step(next_step(state), state, args.config, as_json=args.json)
    except (migration.Stopped, EOFError, KeyboardInterrupt) as stop:
        retry = retry_command(args.action, argv)
        reason = str(stop) or "The terminal closed or you interrupted the command."
        message = f"\nPaused: {reason}\nNext: {retry}"
        if isinstance(stop, KeyboardInterrupt):
            parser.exit(130, message + "\n")
        print(message)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        retry = retry_command(args.action, argv)
        parser.exit(1, migration.explain_stop(error, retry=retry))


def retry_command(action: str, argv: list[str]) -> str:
    if action == "format-usb":
        return "inspect the USB with lsblk -fp before deciding whether to retry. Never repeat an erase blindly."
    if migration.installer_environment():
        # installer_handoff appends the image host and rejects it from users.
        if argv[-2:-1] == ["--host"]:
            argv = argv[:-2]
        command = shlex.join(["luxnix-migration", *argv])
        return f"stay in the temporary system, fix the issue above, then rerun `{command}`"
    if action == "guide":
        command = shlex.join(["devenv", "shell", "luxnix", "migrate", *argv[1:]])
    else:
        command = shlex.join(["devenv", "shell", "luxnix", "storage", *argv])
    return f"fix the issue above, then rerun `{command}`"


if __name__ == "__main__":
    main()
