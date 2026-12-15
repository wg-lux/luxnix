"""Optional, encrypted local safety copies for an attended in-place migration."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import socket
import subprocess
import time
from typing import Any
import uuid

from lx_administration.storage import boot_migration as migration
from lx_administration.storage import migration_archive as archive
from lx_administration.storage import recovery_custody as custody
from lx_administration.storage import recovery_media
from lx_administration.yaml import load_unique_yaml_file

POLICY = Path(__file__).with_name("migration-data.yml")
GIB = 1024**3
DATABASE = "postgresql.sql.age"
FILES = "files.tar.age"
RECEIPT = "receipt.json"
BIN = "/run/current-system/sw/bin/"


def load_policy() -> dict[str, Any]:
    policy = load_unique_yaml_file(POLICY)
    if not isinstance(policy, dict):
        raise ValueError("The migration data policy must be a mapping")
    return policy


def location(base: Path, host: str) -> Path:
    if not base.is_absolute() or base.resolve(strict=True) != base or not base.is_dir():
        raise ValueError("Select an existing absolute backup directory without links")
    if base.is_relative_to(recovery_media.MOUNT):
        raise ValueError("Keep application copies off the recovery drive")
    return base / f".luxnix-backup-{host}"


def describe(base: Path, host: str) -> None:
    root = location(base, host)
    policy = load_policy()
    print("1. Pause writes. Copy local PostgreSQL including Endoreg and roles.")
    print("2. Pair it with application files. Candidate roots:")
    for path in policy["file_candidates"]:
        print(f"   {path}")
    print("3. Test an isolated restore. Losing the disk can destroy local copies.")
    print(
        f"{root}  {shutil.disk_usage(base).free / GIB:.1f} GiB free, "
        f"{policy['reserve_gib']} GiB reserved. Use --backup [DIR] with migrate."
    )


def capture(
    plan: dict, directory: Path, base: Path, extra: list[Path], files_only: bool
) -> None:
    host = plan["spec"]["host"]
    root = location(base, host)
    if base.is_relative_to(directory) or directory.is_relative_to(root):
        raise ValueError("Keep the backup separate from its recovery key")
    custody.independent(base, directory)
    policy = load_policy()
    reserve = policy["reserve_gib"] * GIB
    if shutil.disk_usage(base).free <= reserve:
        raise ValueError(
            "Insufficient backup space. Select another directory with --backup DIR"
        )
    sources = []
    subprocess.run(["sudo", "-v"], check=True)
    for path in map(Path, policy["file_candidates"]):
        # A sudo error must never look like an absent directory.
        if (
            subprocess.run(
                ["sudo", "-n", "--", BIN + "test", "-e", str(path)]
            ).returncode
            == 0
        ):
            sources.append(path)
        else:
            subprocess.run(
                ["sudo", "-n", "--", BIN + "test", "!", "-e", str(path)], check=True
            )
    sources = list(dict.fromkeys([*sources, *extra]))
    commands = {}
    if not files_only:
        commands[DATABASE] = [
            "sudo",
            "-n",
            "-u",
            "postgres",
            "--",
            BIN + "pg_dumpall",
            "--no-password",
            "--host=/run/postgresql",
        ]
    if sources:
        for path in sources:
            if (
                directory.is_relative_to(path)
                or path.is_relative_to(directory)
                or any(
                    path != other and path.is_relative_to(other) for other in sources
                )
                or not path.is_absolute()
                or ".." in path.parts
                or path == Path("/")
                or root.is_relative_to(path)
                or path.is_relative_to(root)
                or path.is_relative_to(recovery_media.MOUNT)
            ):
                raise ValueError("Unsafe or overlapping backup source")
            if recovery_media.privileged("realpath", "-e", "--", str(path)) != str(
                path
            ):
                raise ValueError("Select the resolved application path without links")
        commands[FILES] = [
            "sudo",
            "-n",
            "--",
            BIN + "tar",
            "--create",
            "--acls",
            "--xattrs",
            "--numeric-owner",
            "--exclude=var/lib/lx-annotate/data/hub/backup",
            "-C",
            "/",
            "--",
            *(str(path.relative_to("/")) for path in sources),
        ]
    if not commands:
        raise ValueError("No files selected for a files-only copy")
    print(f"Capture order: {', '.join(commands)}")
    print(f"File roots: {', '.join(map(str, sources)) or 'none'}")
    print("Pause writes until completion. Existing hub backups are excluded.")
    if input(f"Type BACKUP {host} to start: ").strip() != f"BACKUP {host}":
        raise migration.Stopped("Backup declined. No RAM launch.")
    identity = directory / f"{host}-migration-data.agekey"
    custody.create_identity(identity)
    recipient = custody.recipient(identity)
    root.mkdir(mode=0o700, exist_ok=True)
    archive.private_directory(root)
    run = root / uuid.uuid4().hex
    print(f"Backup {run} uses the recovery key at {identity}", flush=True)
    receipt = {
        "host": host,
        "plan": plan["plan_id"],
        "created": int(time.time()),
        "expected": list(commands),
        "components": {},
    }
    with migration.state_lock(run):
        run.mkdir(mode=0o700)
        archive.save_receipt(run / RECEIPT, receipt)
        for name, command in commands.items():
            subprocess.run(["sudo", "-v"], check=True)
            print(f"Saving {name} to {run}", flush=True)
            result = archive.transfer(
                None, command, run / name, recipient, identity, reserve=reserve
            )
            receipt["components"][name] = result
            archive.save_receipt(run / RECEIPT, receipt)
            print(f"Authenticated {name} ({result['compressed_bytes']} bytes).")
    print(
        "Test an isolated restore. After acceptance preview cleanup with "
        f"luxnix backup free {run.name} --directory {base}"
    )


def inspect_run(
    root: Path, run_id: str, host: str, action: str, apply: bool, identity: Path | None
) -> None:
    if not re.fullmatch("[a-f0-9]{32}", run_id):
        raise ValueError("Select the exact backup ID from luxnix backup list")
    run = root / run_id
    archive.private_directory(run)
    record = archive.read_receipt(run / RECEIPT)
    if (
        not record
        or record["host"] != host
        or not record["expected"]
        or not set(record["expected"]) <= {DATABASE, FILES}
    ):
        raise ValueError("Unknown backup receipt")
    files = list(run.iterdir())
    allowed = {
        RECEIPT,
        *(name + suffix for name in record["expected"] for suffix in ("", ".partial")),
    }
    for path in files:
        if path.name not in allowed:
            raise ValueError("Unexpected content. No cleanup permitted")
        with archive.private_open(path):
            pass
    components = record["components"]
    if not set(components) <= set(record["expected"]):
        raise ValueError("Unexpected component in backup receipt")
    print(
        f"{run}  {sum(p.stat().st_size for p in files)} bytes  "
        f"{time.ctime(record['created'])}  "
        f"completed {list(components)} of {record['expected']}"
    )
    if action == "verify":
        if set(components) != set(record["expected"]) or identity is None:
            raise ValueError("Verification needs a complete backup and --identity")
        custody.recipient(identity)
        for name in components:
            archive.verify_archive(
                run / name, identity, components[name]["sha256_compressed_stream"]
            )
        print("All streams authenticated. Restore has not been tested.")
    if action == "free":
        if not apply:
            print("Preview only. Add --apply after restore testing and acceptance.")
        elif (
            input(f"Type FREE {run.name} to remove this copy: ").strip()
            == f"FREE {run.name}"
        ):
            for path in files:
                if path.name != RECEIPT:
                    path.unlink()
            (run / RECEIPT).unlink()
            run.rmdir()
            archive.sync_directory(run.parent)
            print(f"Removed {run}")
        else:
            print("Confirmation declined. No files removed.")


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["plan", "list", "verify", "free"], nargs="?", default="plan"
    )
    parser.add_argument("id", nargs="?")
    parser.add_argument("--directory", type=Path, default=Path.home())
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--identity", type=Path)
    args = parser.parse_args(argv)
    if (args.id is not None) != (args.action in {"free", "verify"}) or (
        args.apply and args.action != "free"
    ):
        parser.error("Only free and verify require an ID. Only free accepts --apply")
    host = socket.gethostname().split(".")[0]
    try:
        root = location(args.directory, host)
        if args.action == "plan":
            describe(args.directory, host)
            return
        if not root.exists() and args.action == "list":
            print(f"No local copies in {root}")
            return
        archive.private_directory(root)
        with migration.state_lock(root / "operation"):
            ids = (
                sorted(p.name for p in root.iterdir())
                if args.action == "list"
                else [args.id]
            )
            for run_id in ids:
                inspect_run(root, run_id, host, args.action, args.apply, args.identity)
    except (
        ValueError,
        KeyError,
        OSError,
        EOFError,
        subprocess.SubprocessError,
    ) as error:
        parser.exit(1, f"Backup operation stopped: {error}\n")
