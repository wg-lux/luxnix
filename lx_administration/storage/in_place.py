"""Encrypt an existing Btrfs root partition in place with LUKS2, keeping its data.

Runs from trusted installer media with the target unmounted. The filesystem keeps
its identity and contents. Data in existing containers is copied to its normal paths
on the now encrypted root and compared; the containers are only ever opened read-only
and stay until retired separately after acceptance. Nothing here formats a data
partition. The only erased area is a plaintext swap partition, which holds no durable
data and may hold secrets.

An interrupted conversion is resumed from the LUKS2 header, never restarted.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import tempfile

from lx_administration.storage import boot_password
from lx_administration.storage.cutover import atomic_json
from lx_administration.utils.file_operations import (
    atomic_create_file,
    atomic_write_file,
)

# Twice the default LUKS2 header size, as cryptsetup recommends for encrypting.
HEADER_RESERVE = 32 * 1024**2
MIN_PASSPHRASE_LENGTH = 12
# Unaffected by the US/German layout difference; other characters can differ between
# the boot prompt, which uses the kernel default layout, and a desktop terminal.
SPACE_MARGIN = 1024**3
# Separate from boot_password.STATE, which must stay private and exactly as it expects.
CONSOLIDATION_STATE = Path("/var/lib/luxnix-in-place")
LAYOUT_SAFE = re.compile(r"[a-xA-X0-9 ]+")
PLAINTEXT, ENCRYPTING, ENCRYPTED = "plaintext", "encrypting", "encrypted"
_operation_locks: ContextVar[tuple[int, ...]] = ContextVar(
    "operation_locks", default=()
)


class InPlaceError(ValueError):
    pass


@contextmanager
def operation_locks(*fds: int):
    """Keep orchestration locks alive in children after controller termination."""
    token = _operation_locks.set(tuple(dict.fromkeys((*_operation_locks.get(), *fds))))
    try:
        yield
    finally:
        _operation_locks.reset(token)


def run(*args: str, pass_fds=(), timeout: int | None = 600) -> str:
    # Never relay diagnostics; they can name private paths.
    result = subprocess.run(
        args,
        text=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        pass_fds=tuple(dict.fromkeys((*pass_fds, *_operation_locks.get()))),
        timeout=timeout,
        check=False,
    )
    if result.returncode:
        raise InPlaceError(
            f"{Path(args[0]).name} {args[1] if len(args) > 1 else ''} failed "
            f"(exit {result.returncode}); the target may be partially modified. "
            "Preserve the journal and inspect/resume from trusted installer media; "
            "never format to retry"
        )
    return result.stdout.strip()


def with_key(
    passphrase: bytes, action: str, *arguments: str, timeout: int | None = 600
) -> str:
    """Run cryptsetup with the passphrase on a private descriptor, never in argv."""
    with boot_password.key_fd(passphrase) as fd:
        return run(
            "cryptsetup",
            action,
            "--key-file",
            f"/proc/self/fd/{fd}",
            *arguments,
            pass_fds=(fd,),
            timeout=timeout,
        )


def check_passphrase(value: bytes) -> None:
    """Refuse a passphrase that could differ when typed at the boot prompt."""
    text = value.decode("utf-8", errors="replace")
    if len(value) < MIN_PASSPHRASE_LENGTH:
        raise InPlaceError(
            f"The root passphrase needs at least {MIN_PASSPHRASE_LENGTH} characters"
        )
    if not LAYOUT_SAFE.fullmatch(text):
        raise InPlaceError(
            "Use only letters a-x, digits and spaces. Other characters, including y "
            "and z, can differ at the boot prompt and would lock you out"
        )


def root_state(device: str) -> str:
    """Classify the partition from its own metadata; nothing else is trusted."""
    kind = run("blkid", "-p", "-o", "value", "-s", "TYPE", device)
    if kind == "btrfs":
        return PLAINTEXT
    if kind != "crypto_LUKS":
        raise InPlaceError(
            "The root partition is neither plaintext Btrfs nor LUKS; stop and inspect"
        )
    metadata = json.loads(run("cryptsetup", "luksDump", "--dump-json-metadata", device))
    required = metadata.get("config", {}).get("requirements", {}).get("mandatory", [])
    return ENCRYPTING if any("reencrypt" in r for r in required) else ENCRYPTED


def filesystem_uuid(device: str) -> str:
    return run("blkid", "-p", "-o", "value", "-s", "UUID", device)


@contextmanager
def mounted(device: str, *options: str):
    directory = tempfile.mkdtemp(prefix="luxnix-in-place-", dir="/run")
    run("mount", "-o", ",".join(options), device, directory)
    try:
        yield Path(directory)
    finally:
        run("umount", directory)
        os.rmdir(directory)


def subvolume_path(mounts: dict, path: str) -> str:
    """Translate a target path to its location below the Btrfs top level."""
    owner = max(
        (m for m in mounts if m == "/" or path == m or path.startswith(m + "/")),
        key=len,
    )
    option = next(
        (o for o in mounts[owner]["options"] if o.startswith("subvol=")), "subvol=/"
    )
    relative = path if owner == "/" else path[len(owner) :]
    return option.removeprefix("subvol=").strip("/") + relative


@contextmanager
def opened_container(path: Path, container: dict, passphrase: bytes):
    """Open a container read-only; this workflow never writes to one."""
    name = f"luxnix-consolidate-{container['name']}"
    with_key(passphrase, "open", "--type", "luks2", "--readonly", str(path), name)
    try:
        with mounted(f"/dev/mapper/{name}", "ro") as point:
            yield point
    finally:
        run("cryptsetup", "close", name)


def free_bytes(top: Path) -> int:
    usage = run("btrfs", "filesystem", "usage", "-b", str(top))
    match = re.search(r"Free \(estimated\):\s+(\d+)", usage)
    if not match:
        raise InPlaceError("Could not determine free space on the root filesystem")
    return int(match.group(1))


def bind_sources(container: dict, binds: dict) -> dict:
    return {t: b for t, b in binds.items() if b["volume"] == container["name"]}


def verify_containers_before_change(
    device: str,
    mounts: dict,
    containers: list[dict],
    binds: dict,
    passphrases: dict[str, bytes],
) -> None:
    """Prove the data can be opened and fits, while the disk is still untouched."""
    needed = 0
    with mounted(device, "ro", "subvolid=5") as top:
        for container in containers:
            path = top / subvolume_path(mounts, container["container"])
            if not path.is_file():
                raise InPlaceError(f"Missing container: {container['container']}")
            if not boot_password.accepts(str(path), passphrases[container["name"]]):
                raise InPlaceError(
                    f"That passphrase does not open {container['name']}. Nothing has "
                    "been changed. Its data cannot be reached without it"
                )
            with opened_container(
                path, container, passphrases[container["name"]]
            ) as point:
                for target, bind in bind_sources(container, binds).items():
                    source = point / bind["directory"]
                    if not source.is_dir():
                        raise InPlaceError(
                            f"{container['name']} has no {bind['directory']} for "
                            f"{target}; its layout does not match the configuration"
                        )
                    needed += int(run("du", "-sb", str(source)).split()[0])
        if free_bytes(top) < needed + SPACE_MARGIN:
            raise InPlaceError(
                "The root filesystem lacks the free space to hold the container data "
                "while the old containers still exist. Nothing has been changed"
            )


# Root-only and in RAM: check output can name files, so it is never relayed.
CHECK_LOGS = Path("/run/luxnix-migration")
_checked: set[str] = set()


def check_filesystem(device: str) -> None:
    """Read-only Btrfs check, once per device; the full report stays in a private log.

    Runs before any prompt, so a filesystem that cannot be converted stops the
    workflow before the operator has typed approvals and passphrases.
    """
    if device in _checked:
        return
    CHECK_LOGS.mkdir(mode=0o700, parents=True, exist_ok=True)
    log = CHECK_LOGS / f"btrfs-check-{Path(device).name}.log"
    print(
        f"Checking the filesystem on {device} read-only; a large disk can take a "
        "long time. Nothing is changed.",
        flush=True,
    )
    modes = [[], ["--mode=lowmem"]]
    for position, mode in enumerate(modes):
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as report:
            try:
                status = subprocess.run(
                    ["btrfs", "check", "--readonly", *mode, device],
                    stdin=subprocess.DEVNULL,
                    stdout=report,
                    stderr=subprocess.STDOUT,
                    pass_fds=_operation_locks.get(),
                    timeout=7200,
                    check=False,
                ).returncode
            except subprocess.TimeoutExpired:
                raise InPlaceError(
                    f"The filesystem check on {device} did not finish within two "
                    f"hours. Nothing has been changed. Its report so far: {log}"
                ) from None
        if status == 0:
            _checked.add(device)
            return
        if status != -signal.SIGKILL or position + 1 == len(modes):
            break
        print(
            "The check was killed, usually for lack of memory. Repeating it in "
            "low-memory mode, which is slower.",
            flush=True,
        )
    reason = (
        f"was stopped by signal {-status}" if status < 0 else f"failed (exit {status})"
    )
    raise InPlaceError(
        f"The read-only filesystem check on {device} {reason}. Nothing has been "
        f"changed. Its full report is in {log} (in RAM: read it before a reboot). "
        "The filesystem must pass btrfs check before it can be encrypted in place"
    )


def single_device_size(device: str) -> int:
    metadata = run("btrfs", "inspect-internal", "dump-super", device)
    fields = re.findall(
        r"^(num_devices|dev_item\.total_bytes)\s+(\d+)$", metadata, re.M
    )
    values = dict(fields)
    size = int(values.get("dev_item.total_bytes", "0"))
    if len(fields) != 2 or values.get("num_devices") != "1" or not size:
        raise InPlaceError("Cannot verify a single-device Btrfs filesystem")
    return size


def shrink_filesystem(device: str) -> None:
    """Reserve header space once, even if interrupted before LUKS initialization."""
    check_filesystem(device)
    capacity = int(run("blockdev", "--getsize64", device))
    target = capacity - HEADER_RESERVE
    current = single_device_size(device)
    if target <= 0 or current > capacity:
        raise InPlaceError("Inconsistent Btrfs and partition sizes")
    if current <= target:
        return
    with mounted(device, "subvolid=5") as top:
        run("btrfs", "filesystem", "resize", str(target), str(top), timeout=7200)
        run("sync")
    if single_device_size(device) > target:
        raise InPlaceError("Btrfs did not reserve enough space for the LUKS header")


def encrypt(device: str, passphrase: bytes, *, resume: bool) -> None:
    """Start or resume. After a crash LUKS2 requires repair before it will resume."""
    arguments = (
        ["--resume-only"]
        if resume
        else [
            "--encrypt",
            "--type",
            "luks2",
            "--reduce-device-size",
            str(HEADER_RESERVE),
            "--batch-mode",
        ]
    )
    if resume:
        with_key(passphrase, "repair", "--batch-mode", device, timeout=None)
    with_key(passphrase, "reencrypt", *arguments, device, timeout=None)


def open_root(device: str, passphrase: bytes) -> None:
    with_key(passphrase, "open", "--type", "luks2", device, "cryptroot")


def erase_plaintext_swap(partitions: list[str]) -> tuple[list[str], list[str]]:
    """Swap can hold secrets in clear; erasing it loses nothing durable.

    Root is already encrypted here, so a failure is reported for the operator to finish
    rather than ending the conversion. blkid exits 2 when a partition has no signature.
    """
    erased, unchecked = [], []
    for partition in partitions:
        probe = subprocess.run(
            ["blkid", "-p", "-o", "value", "-s", "TYPE", partition],
            text=True,
            capture_output=True,
            check=False,
        )
        if probe.returncode not in {0, 2}:
            unchecked.append(partition)
        elif probe.stdout.strip() == "swap":
            try:
                run("blkdiscard", "--force", "--zeroout", partition, timeout=7200)
                erased.append(partition)
            except (InPlaceError, subprocess.SubprocessError):
                unchecked.append(partition)
    return erased, unchecked


def mount_target(mounts: dict, root: Path) -> None:
    """Mount the evaluated Btrfs graph and EFI at the install root."""
    for mount in sorted(mounts, key=lambda m: m.count("/") if m != "/" else 0):
        entry = mounts[mount]
        if entry["fsType"] in {"none", "tmpfs"}:
            continue
        target = root / mount.lstrip("/") if mount != "/" else root
        if not target.is_relative_to(root) or target.resolve() != target:
            raise InPlaceError(f"Unsafe mount path {target}; review the target layout")
        target.mkdir(parents=True, exist_ok=True)
        options = [o for o in entry["options"] if not o.startswith("x-systemd")]
        options = [o for o in options if o not in {"nofail", "noauto"}]
        command = ["mount", "-t", entry["fsType"]]
        if options:
            command += ["-o", ",".join(options)]
        run(*command, entry["device"], str(target))


COPYING = b"copying\n"
CONSOLIDATED = b"consolidated\n"


def consolidation_marker(state: Path, target: str) -> Path:
    return state / target.strip("/").replace("/", "__")


def _record(path: Path) -> bytes | None:
    if path.resolve() != path.absolute():
        raise InPlaceError("Unsafe consolidation path")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > len(CONSOLIDATED):
        raise InPlaceError("Invalid consolidation record")
    return path.read_bytes()


def consolidation_complete(marker: Path, destination: Path) -> bool:
    record = _record(marker)
    if record is None:
        return False
    if (
        record not in (CONSOLIDATED, CONSOLIDATED.rstrip())
        or _record(marker.parent / ".publishing" / marker.name) is not None
        or destination.resolve() != destination.absolute()
        or not destination.is_dir()
    ):
        raise InPlaceError(f"Invalid consolidation evidence for {destination}")
    return True


def consolidate_target(
    source: Path, destination: Path, marker: Path, *, subvolume: bool = False
) -> None:
    """Copy, compare, then publish, so an interruption never leaves half a directory."""
    staging = destination.with_name(destination.name + ".consolidating")
    aside = destination.with_name(destination.name + ".pre-consolidation")
    if consolidation_complete(marker, destination):
        return
    ready = marker.parent / ".publishing" / marker.name
    phase = _record(ready)
    if (
        destination.resolve() != destination.absolute()
        or staging.is_symlink()
        or aside.is_symlink()
    ):
        raise InPlaceError("Unsafe consolidation path")
    if phase not in (None, COPYING, CONSOLIDATED):
        raise InPlaceError("Missing or unsafe consolidation copy")
    publishing = phase == CONSOLIDATED
    if (
        destination.exists()
        and any(destination.iterdir())
        and aside.exists()
        and (not publishing or staging.exists())
    ):
        raise InPlaceError(f"{aside} already exists; inspect it, do not overwrite")
    if publishing:
        # A rename may have completed before the final marker was committed.
        # Compare again before trusting either side of that rename.
        candidate = staging if staging.exists() else destination
        if not candidate.is_dir():
            raise InPlaceError("Missing or unsafe consolidation copy")
    else:
        if phase is None:
            if staging.exists():
                raise InPlaceError(
                    f"Untracked staging path {staging}; keep it for inspection"
                )
            marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            ready.parent.mkdir(mode=0o700, exist_ok=True)
            atomic_create_file(destination=ready, content=[COPYING], file_mode=0o600)
            run("sync")
        elif staging.exists():
            run("rm", "-rf", "--one-file-system", str(staging))
        destination.parent.mkdir(parents=True, exist_ok=True)
        if subvolume:
            run("btrfs", "subvolume", "create", str(staging))
        origin = str(source) + ("/." if subvolume else "")
        run("cp", "-a", "--preserve=all", origin, str(staging), timeout=None)
        candidate = staging
    run("diff", "-r", "--no-dereference", str(source), str(candidate), timeout=None)
    if not publishing:
        atomic_write_file(destination=ready, content=[CONSOLIDATED], file_mode=0o600)
        run("sync")
    if candidate == staging:
        if destination.is_dir() and not any(destination.iterdir()):
            destination.rmdir()
        elif destination.exists():
            # Never silently lose what the old root held under this mount point.
            os.rename(destination, aside)
        os.rename(staging, destination)
        run("sync")
    os.rename(ready, marker)
    run("sync")


def consolidate_containers(
    containers: list[dict], binds: dict, passphrases: dict[str, bytes], root: Path
) -> list[str]:
    """Move container data to its normal paths on the encrypted root.

    Containers are opened read-only and left in place: removing them is a separate
    step after acceptance. Targets publish parents first across every container,
    because a nested target can come from a different container than its parent.
    """
    state = root / CONSOLIDATION_STATE.relative_to("/")
    by_name = {c["name"]: c for c in containers}
    done = []
    for target in sorted(binds, key=lambda t: t.count("/")):
        bind = binds[target]
        container = by_name[bind["volume"]]
        marker = consolidation_marker(state, target)
        destination = root / target.lstrip("/")
        done.append(target)
        if consolidation_complete(marker, destination):
            continue
        path = root / container["container"].lstrip("/")
        with opened_container(path, container, passphrases[container["name"]]) as point:
            consolidate_target(point / bind["directory"], destination, marker)
    return done


def retire_containers(
    containers: list[dict], binds: dict, mounts: dict | None = None
) -> list[str]:
    """Delete container files once their data lives on the encrypted root."""
    for container in containers:
        path = Path(container["container"])
        if run("losetup", "--noheadings", "-j", str(path)):
            raise InPlaceError(f"{path} is still attached; close it first")
        for target in bind_sources(container, binds):
            marker = consolidation_marker(CONSOLIDATION_STATE, target)
            content = Path(target)
            if mounts and target in mounts:
                from lx_administration.storage import boot

                entry = mounts[target]
                boot.verify_mount(
                    target,
                    entry["device"],
                    entry["fsType"],
                    next(
                        (o for o in entry["options"] if o.startswith("subvol=")), None
                    ),
                )
            elif os.path.ismount(content):
                raise InPlaceError(f"{target} is still a legacy mount; keeping {path}")
            if not consolidation_complete(marker, content):
                raise InPlaceError(
                    f"{target} was not consolidated onto the encrypted root; "
                    f"keeping {path}"
                )
    removed = []
    for container in containers:
        path = Path(container["container"])
        if path.exists():
            path.unlink()
            removed.append(str(path))
    run("sync")
    return removed


def write_boot_receipt(device: str, passphrase: bytes, root: Path) -> None:
    """Record that this passphrase opens this header, for the installed verifier."""
    if not boot_password.accepts(device, passphrase):
        raise InPlaceError("The root passphrase no longer opens the converted disk")
    state = root / boot_password.STATE.relative_to("/")
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    machine = (root / "etc/machine-id").read_text().strip()
    atomic_json(
        state / "cryptroot.json",
        {
            "version": 1,
            "machine": machine,
            "uuid": run("cryptsetup", "luksUUID", device),
            "header_sha256": boot_password.header_digest(device),
        },
    )


def secondary_key(name: str, root: Path, *, create: bool) -> Path:
    from lx_administration.storage import boot

    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise InPlaceError("Unsafe secondary mapping name")
    key = root / "etc/luks-keys" / f"{name}.key"
    if key.resolve() != key:
        raise InPlaceError("Secondary key path contains a symbolic link")
    boot.encrypted_storage(key)
    if not key.exists():
        if not create:
            raise InPlaceError(f"Restore the existing {name} key from backup before continuing")
        key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_create_file(destination=key, content=[os.urandom(64)], file_mode=0o600)
    boot.verify_key(str(key))
    if key.stat().st_size != 64:
        raise InPlaceError("Secondary key must contain 64 random bytes")
    return key


def planned_swap(config: dict, *, optional_only: bool = False) -> str | None:
    """Only enable swap declared by both disko and the installed crypttab."""
    partitions = config.get("in_place", {}).get("swap_partitions", [])
    optional = False
    swap = None
    for line in config.get("crypttab", "").splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] != "cryptswap" and not (len(fields) > 1 and fields[1] in partitions):
            continue
        if (
            swap is not None
            or len(fields) != 4
            or fields[0] != "cryptswap"
            or fields[1] not in partitions
            or fields[2] != "/etc/luks-keys/cryptswap.key"
        ):
            raise InPlaceError("Encrypted swap does not match the planned partition and key")
        swap = fields[1]
        optional = {"luks", "nofail"} <= set(fields[3].split(",")) and config.get(
            "optional_swap", False
        )
    return swap if optional or not optional_only else None


def swap_kind(device: str) -> str:
    if run("lsblk", "-nr", "-o", "TYPE,MOUNTPOINTS", device) != "part":
        raise InPlaceError("Swap must be an unused partition without child mappings")
    kind = run("blkid", "-p", "-o", "value", "-s", "TYPE", device)
    if kind not in {"swap", "crypto_LUKS"}:
        raise InPlaceError("Expected a swap or LUKS signature. No swap was formatted")
    return kind


def prepare_swap(device: str, root: Path, *, approved_kind: str = "crypto_LUKS") -> None:
    """Format only confirmed plaintext swap. Resume by key, never by reformatting."""
    from lx_administration.storage import boot

    mapping = "/dev/mapper/cryptswap"
    if Path(mapping).exists() or swap_kind(device) != approved_kind:
        raise InPlaceError("Swap changed or is already open. Inspect the mapping")
    fresh = approved_kind == "swap"
    key = str(secondary_key("cryptswap", root, create=fresh))
    if fresh:
        # Exclusive zeroing removes old plaintext memory, including the swap header.
        run("blkdiscard", "--zeroout", device, timeout=7200)
        run("cryptsetup", "luksFormat", "--type", "luks2", "--batch-mode", "--key-file", key, device)
    run("cryptsetup", "open", "--type", "luks2", "--key-file", key, device, "cryptswap")
    try:
        boot.verify_unlock({"device": device, "mapping": "cryptswap", "path": key})
        if fresh:
            run("mkswap", mapping)
        if run("blkid", "-p", "-o", "value", "-s", "TYPE", mapping) != "swap":
            raise InPlaceError("The unlocked cryptswap mapping has no swap signature")
    except BaseException:
        run("cryptsetup", "close", "cryptswap")
        raise


def enroll_secondary_keys(
    volumes: list[dict], root: Path, passphrase: bytes | None = None
) -> None:
    """Keep data keys on encrypted root; reuse and verify them after interruption."""
    for volume in volumes:
        device = volume["device"]
        key = secondary_key(volume["name"], root, create=True)
        value = key.read_bytes()
        if not boot_password.accepts(device, value):
            credential = (
                passphrase
                if passphrase is not None
                else boot_password.secret(
                    f"Existing disk passphrase for {volume['name']}: "
                )
            )
            with_key(credential, "luksAddKey", device, str(key))
        if not boot_password.accepts(device, value):
            raise InPlaceError("Secondary key enrollment did not verify")


def filesystem_owner(mounts: dict, path: str) -> str:
    return max(
        (m for m in mounts if m == "/" or path == m or path.startswith(m + "/")),
        key=len,
    )


@contextmanager
def volume_tops(volumes: list[dict], passphrase: bytes):
    """Mount each independent filesystem once, including partially converted plans."""
    with ExitStack() as stack:
        tops = {}
        for volume in volumes:
            device = volume["device"]
            if root_state(device) != PLAINTEXT:
                name = "luxnix-inspect-" + volume["name"]
                with_key(
                    passphrase, "open", "--type", "luks2", "--readonly", device, name
                )
                stack.callback(run, "cryptsetup", "close", name)
                device = f"/dev/mapper/{name}"
            top = stack.enter_context(mounted(device, "ro", "subvolid=5"))
            # Resizing a multi-device Btrfs filesystem would require a different plan.
            if not re.search(
                r"Total devices\s+1\b", run("btrfs", "filesystem", "show", str(top))
            ):
                raise InPlaceError(
                    "In-place conversion requires one Btrfs member per volume"
                )
            tops[f"/dev/mapper/{volume['name']}"] = top
        yield tops


def preflight_volumes(
    volumes: list[dict],
    layout: dict,
    mounts: dict,
    passphrase: bytes,
    container_passphrases: dict[str, bytes],
) -> None:
    with volume_tops(volumes, passphrase) as tops:
        needed = {device: 0 for device in tops}
        for container in layout["containers"]:
            owner = filesystem_owner(mounts, container["container"])
            top = tops[mounts[owner]["device"]]
            path = top / subvolume_path(mounts, container["container"])
            if not path.is_file():
                raise InPlaceError(f"Missing container: {container['container']}")
            with opened_container(
                path, container, container_passphrases[container["name"]]
            ) as point:
                for target, bind in bind_sources(container, layout["binds"]).items():
                    source = point / bind["directory"]
                    if not source.is_dir():
                        raise InPlaceError(f"Missing container directory for {target}")
                    device = mounts[filesystem_owner(mounts, target)]["device"]
                    needed[device] += int(run("du", "-sb", str(source)).split()[0])
        for device, top in tops.items():
            if free_bytes(top) < needed[device] + SPACE_MARGIN:
                raise InPlaceError(
                    "A destination filesystem lacks space to retain its containers "
                    "and copied data"
                )


def convert_multiple(
    layout: dict,
    mounts: dict,
    passphrase: bytes,
    container_passphrases: dict[str, bytes],
    root: Path,
) -> dict:
    volumes = [
        {"name": "cryptroot", "device": layout["root_device"]},
        *layout["secondary"],
    ]
    # Finish interrupted reencryptions before mounting their filesystem; never start
    # another plaintext partition until all readable sources and capacities pass.
    for volume in volumes:
        if root_state(volume["device"]) == ENCRYPTING:
            encrypt(volume["device"], passphrase, resume=True)
    if any(root_state(v["device"]) == PLAINTEXT for v in volumes):
        preflight_volumes(volumes, layout, mounts, passphrase, container_passphrases)
    for volume in volumes:
        device = volume["device"]
        if root_state(device) == PLAINTEXT:
            check_passphrase(passphrase)
            identity = filesystem_uuid(device)
            shrink_filesystem(device)
            encrypt(device, passphrase, resume=False)
            with volume_tops([volume], passphrase):
                if (
                    filesystem_uuid(f"/dev/mapper/luxnix-inspect-{volume['name']}")
                    != identity
                ):
                    raise InPlaceError("Filesystem identity changed during encryption")
    for volume in volumes:
        if root_state(volume["device"]) != ENCRYPTED:
            raise InPlaceError("Encryption did not complete; rerun to resume it")
        with_key(
            passphrase, "open", "--type", "luks2", volume["device"], volume["name"]
        )
    # Consolidate below the filesystem top levels before mounting the target graph.
    # This permits new application subvolumes without copying data onto system root.
    with ExitStack() as stack:
        tops = {
            f"/dev/mapper/{v['name']}": stack.enter_context(
                mounted(f"/dev/mapper/{v['name']}", "subvolid=5")
            )
            for v in volumes
        }
        root_top = tops["/dev/mapper/cryptroot"]
        state = root_top / subvolume_path(mounts, str(CONSOLIDATION_STATE))
        by_name = {c["name"]: c for c in layout["containers"]}
        for target in sorted(layout["binds"], key=lambda t: t.count("/")):
            bind = layout["binds"][target]
            container = by_name[bind["volume"]]
            marker = consolidation_marker(state, target)
            source_top = tops[
                mounts[filesystem_owner(mounts, container["container"])]["device"]
            ]
            destination_top = tops[mounts[filesystem_owner(mounts, target)]["device"]]
            path = source_top / subvolume_path(mounts, container["container"])
            destination = destination_top / subvolume_path(mounts, target)
            if consolidation_complete(marker, destination):
                continue
            if path.resolve() != path or destination.resolve() != destination:
                raise InPlaceError(
                    "Consolidation paths must not contain symbolic links"
                )
            with opened_container(
                path, container, container_passphrases[container["name"]]
            ) as point:
                consolidate_target(
                    point / bind["directory"],
                    destination,
                    marker,
                    subvolume=target in mounts,
                )
    erased, unchecked = erase_plaintext_swap(layout["swap_partitions"])
    mount_target(mounts, root)
    enroll_secondary_keys(layout["secondary"], root, passphrase)
    write_boot_receipt(layout["root_device"], passphrase, root)
    return {
        "filesystem_uuid": filesystem_uuid("/dev/mapper/cryptroot"),
        "consolidated": list(layout["binds"]),
        "swap_erased": erased,
        "swap_unchecked": unchecked,
    }


def convert(
    layout: dict,
    mounts: dict,
    *,
    root_passphrase: bytes,
    container_passphrases: dict[str, bytes],
    root: Path = Path("/mnt"),
) -> dict:
    """Run or resume the conversion and leave the encrypted target mounted at root."""
    if layout.get("secondary"):
        return convert_multiple(
            layout, mounts, root_passphrase, container_passphrases, root
        )
    device = layout["root_device"]
    state = root_state(device)
    containers = layout["containers"]
    original = None
    if state == PLAINTEXT:
        check_passphrase(root_passphrase)
        original = filesystem_uuid(device)
        verify_containers_before_change(
            device, mounts, containers, layout["binds"], container_passphrases
        )
        shrink_filesystem(device)
        encrypt(device, root_passphrase, resume=False)
    elif state == ENCRYPTING:
        encrypt(device, root_passphrase, resume=True)
    if root_state(device) != ENCRYPTED:
        raise InPlaceError("Encryption did not complete; rerun to resume it")
    open_root(device, root_passphrase)
    converted = filesystem_uuid("/dev/mapper/cryptroot")
    if original is not None and converted != original:
        raise InPlaceError("The filesystem identity changed during encryption; stop")
    run("btrfs", "check", "--readonly", "/dev/mapper/cryptroot", timeout=7200)
    erased, unchecked = erase_plaintext_swap(layout["swap_partitions"])
    mount_target(mounts, root)
    consolidated = consolidate_containers(
        containers, layout["binds"], container_passphrases, root
    )
    write_boot_receipt(device, root_passphrase, root)
    return {
        "filesystem_uuid": converted,
        "consolidated": consolidated,
        "swap_erased": erased,
        "swap_unchecked": unchecked,
    }
