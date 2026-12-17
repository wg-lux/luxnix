"""Publish and verify the static, read-only LX package channel (lx-package-channel/1).

Standard library only: the channel host needs no application runtime, web
framework or YAML parser. Full knowledge-base validation remains with the
consuming application's existing package import.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import stat
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

# Shipped beside this script from LuxNix's existing typed filesystem helper.
from channel_file_operations import (
    advisory_file_lock,
    atomic_create_file,
    atomic_write_file,
)

CHANNEL_SCHEMA = "lx-package-channel/1"
PACKAGE_SCHEMA = "lx-package/1"
PACKAGE_KINDS = ("terminology", "report_templates", "study", "application_data")
MAX_ZIP_BYTES = 64 * 1024 * 1024
MAX_UNPACKED_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_MANIFEST_BYTES = 65536
IDENTITY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}")
CHANNEL_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
DIGEST_PATTERN = re.compile(r"[a-f0-9]{64}")
TIMESTAMP_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
ENTRY_KEYS = {
    "name",
    "version",
    "package_kind",
    "sha256",
    "size",
    "path",
    "published_at",
}
CHANNEL_KEYS = {"schema", "channel", "generated_at", "packages"}
PACKAGE_KEYS = {"schema", "name", "version", "package_kind"}
FILE_MODE = 0o644
DIR_MODE = 0o755


class ChannelError(ValueError):
    """The package or channel state violates the lx-package-channel/1 contract."""


def log_event(status: str, **fields: object) -> None:
    """Emit one structured JSON line for every channel mutation and failure."""
    record = {"event": "lx_package_channel", "status": status, **fields}
    print(json.dumps(record, sort_keys=True), file=sys.stderr)


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_members(content: bytes) -> dict[str, bytes]:
    """Read ZIP members without extracting them, rejecting unsafe archives."""
    files: dict[str, bytes] = {}
    directories: set[str] = set()
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as error:
        raise ChannelError("Package is not a readable ZIP archive") from error
    with archive:
        entries = archive.infolist()
        if len(entries) > MAX_ENTRIES:
            raise ChannelError("Package ZIP has too many entries")
        remaining = MAX_UNPACKED_BYTES
        for entry in entries:
            raw = entry.orig_filename
            path = PurePosixPath(raw)
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in raw
                or "\0" in raw
                or not path.parts
                or stat.S_ISLNK(entry.external_attr >> 16)
            ):
                raise ChannelError(f"Unsafe ZIP member path: {raw!r}")
            if entry.is_dir():
                continue
            name = path.as_posix()
            parents = {parent.as_posix() for parent in path.parents if parent.parts}
            if name in files or name in directories or parents.intersection(files):
                raise ChannelError(f"Conflicting ZIP member path: {name}")
            directories.update(parents)
            if entry.file_size > remaining:
                raise ChannelError("Package ZIP expands beyond the size limit")
            data = archive.read(entry)
            remaining -= len(data)
            if remaining < 0:
                raise ChannelError("Package ZIP expands beyond the size limit")
            files[name] = data
    return files


def _package_root(files: dict[str, bytes]) -> str:
    """Return the prefix holding config.yaml: the root or one enclosing folder."""
    if "config.yaml" in files:
        return ""
    roots = {name.split("/", 1)[0] for name in files}
    if len(roots) == 1 and all("/" in name for name in files):
        prefix = f"{next(iter(roots))}/"
        if f"{prefix}config.yaml" in files:
            return prefix
    raise ChannelError("Package ZIP requires a root config.yaml")


def _top_level_scalars(config: bytes) -> dict[str, str]:
    """Read plain top-level `key: value` scalars; anything else is left unread."""
    if len(config) > MAX_MANIFEST_BYTES:
        raise ChannelError("Root config.yaml is too large")
    try:
        text = config.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ChannelError("Root config.yaml is not UTF-8") from error
    values: dict[str, str] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"(name|version|package_kind):[ \t]*(.*?)[ \t]*", line)
        if not match:
            continue
        key, value = match.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key in values:
            raise ChannelError(f"Root config.yaml declares {key} more than once")
        values[key] = value
    return values


def read_package_identity(content: bytes) -> dict[str, str]:
    """Validate a package ZIP and return its declared lx-package/1 identity."""
    if len(content) > MAX_ZIP_BYTES:
        raise ChannelError("Package ZIP exceeds 64 MiB")
    files = _read_members(content)
    prefix = _package_root(files)
    manifest_bytes = files.get(f"{prefix}lx-package.json")
    if manifest_bytes is None:
        raise ChannelError(
            "Channel packages require lx-package.json; "
            "share legacy ZIPs directly instead"
        )
    if len(manifest_bytes) > MAX_MANIFEST_BYTES:
        raise ChannelError("lx-package.json is too large")
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ChannelError("lx-package.json is not valid UTF-8 JSON") from error
    if not isinstance(manifest, dict) or set(manifest) != PACKAGE_KEYS:
        raise ChannelError(
            f"lx-package.json must contain exactly {sorted(PACKAGE_KEYS)}"
        )
    if manifest["schema"] != PACKAGE_SCHEMA:
        raise ChannelError(
            f"Unsupported lx-package.json schema: {manifest['schema']!r}"
        )
    identity = {key: manifest[key] for key in ("name", "version", "package_kind")}
    _validate_identity(identity)

    declared = _top_level_scalars(files[f"{prefix}config.yaml"])
    for key, value in identity.items():
        if declared.get(key) != value:
            raise ChannelError(
                f"config.yaml {key} {declared.get(key)!r} does not match "
                f"lx-package.json {value!r}"
            )
    return identity


def _validate_identity(identity: dict[str, object]) -> None:
    for key in ("name", "version"):
        value = identity.get(key)
        if not isinstance(value, str) or not IDENTITY_PATTERN.fullmatch(value):
            raise ChannelError(f"Invalid package {key}: {value!r}")
    if identity.get("package_kind") not in PACKAGE_KINDS:
        raise ChannelError(f"Invalid package_kind: {identity.get('package_kind')!r}")


def _validate_entry(entry: object) -> dict[str, object]:
    if not isinstance(entry, dict) or set(entry) != ENTRY_KEYS:
        raise ChannelError(f"Channel entries must contain exactly {sorted(ENTRY_KEYS)}")
    _validate_identity(entry)
    digest = entry["sha256"]
    if not isinstance(digest, str) or not DIGEST_PATTERN.fullmatch(digest):
        raise ChannelError(f"Invalid sha256 for {entry['name']} {entry['version']}")
    if entry["path"] != f"packages/{digest}.zip":
        raise ChannelError(f"Invalid path for {entry['name']} {entry['version']}")
    size = entry["size"]
    if (
        not isinstance(size, int)
        or isinstance(size, bool)
        or not 0 < size <= MAX_ZIP_BYTES
    ):
        raise ChannelError(f"Invalid size for {entry['name']} {entry['version']}")
    if not isinstance(entry["published_at"], str) or not TIMESTAMP_PATTERN.fullmatch(
        entry["published_at"]
    ):
        raise ChannelError(
            f"Invalid published_at for {entry['name']} {entry['version']}"
        )
    return entry


def load_channel(root: Path, channel: str) -> list[dict[str, object]]:
    """Load and validate channel.json; a missing index is an empty channel."""
    index = root / "channel.json"
    if not index.exists():
        return []
    try:
        document = json.loads(index.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ChannelError("channel.json is not valid UTF-8 JSON") from error
    if not isinstance(document, dict) or set(document) != CHANNEL_KEYS:
        raise ChannelError(f"channel.json must contain exactly {sorted(CHANNEL_KEYS)}")
    if document["schema"] != CHANNEL_SCHEMA:
        raise ChannelError(f"Unsupported channel schema: {document['schema']!r}")
    if document["channel"] != channel:
        raise ChannelError(
            f"channel.json belongs to channel {document['channel']!r}, not {channel!r}"
        )
    if not isinstance(document["packages"], list):
        raise ChannelError("channel.json packages must be a list")
    entries = [_validate_entry(entry) for entry in document["packages"]]
    identities = [(entry["name"], entry["version"]) for entry in entries]
    if len(set(identities)) != len(identities):
        raise ChannelError("channel.json lists a package identity more than once")
    return entries


def _write_channel(root: Path, channel: str, entries: list[dict[str, object]]) -> None:
    document = {
        "schema": CHANNEL_SCHEMA,
        "channel": channel,
        "generated_at": utc_now(),
        "packages": sorted(
            entries, key=lambda entry: (entry["name"], entry["version"])
        ),
    }
    payload = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
    atomic_write_file(
        destination=root / "channel.json",
        content=[payload],
        required_bytes=len(payload),
        file_mode=FILE_MODE,
        dir_mode=DIR_MODE,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def publish(root: Path, channel: str, archive: Path) -> dict[str, object]:
    """Publish one package ZIP; identical republication is a no-op."""
    content = archive.read_bytes()
    identity = read_package_identity(content)
    digest = hashlib.sha256(content).hexdigest()
    with advisory_file_lock(lock_path=root / ".publish.lock"):
        entries = load_channel(root, channel)
        for entry in entries:
            if (entry["name"], entry["version"]) != (
                identity["name"],
                identity["version"],
            ):
                continue
            if (
                entry["sha256"] != digest
                or entry["package_kind"] != identity["package_kind"]
            ):
                raise ChannelError(
                    f"{identity['name']} {identity['version']} is already "
                    "published with "
                    "different content; increase the version"
                )
            log_event("unchanged", **identity, sha256=digest)
            return entry

        target = root / "packages" / f"{digest}.zip"
        if target.exists():
            # A previous run may have stopped after writing the package file.
            if _sha256_file(target) != digest:
                raise ChannelError(
                    f"Existing package file does not match its digest: {target}"
                )
        else:
            atomic_create_file(
                destination=target,
                content=[content],
                required_bytes=len(content),
                file_mode=FILE_MODE,
                dir_mode=DIR_MODE,
            )
        entry = {
            **identity,
            "sha256": digest,
            "size": len(content),
            "path": f"packages/{digest}.zip",
            "published_at": utc_now(),
        }
        _write_channel(root, channel, [*entries, entry])
    log_event("published", **identity, sha256=digest, size=len(content))
    return entry


def verify(root: Path, channel: str) -> list[dict[str, object]]:
    """Check that the index and package files agree; report every problem."""
    entries = load_channel(root, channel)
    problems: list[str] = []
    listed = set()
    for entry in entries:
        path = root / str(entry["path"])
        listed.add(path.name)
        if not path.is_file() or path.is_symlink():
            problems.append(f"missing package file {entry['path']}")
            continue
        if path.stat().st_size != entry["size"]:
            problems.append(f"size mismatch for {entry['path']}")
        elif _sha256_file(path) != entry["sha256"]:
            problems.append(f"digest mismatch for {entry['path']}")
    packages = root / "packages"
    if packages.is_dir():
        for path in sorted(packages.iterdir()):
            if path.name.startswith("."):
                problems.append(f"leftover temporary file packages/{path.name}")
            elif path.name not in listed:
                problems.append(f"unlisted package file packages/{path.name}")
    if problems:
        raise ChannelError("; ".join(problems))
    return entries


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", required=True, type=Path, help="Channel root directory"
    )
    parser.add_argument("--channel", required=True, help="Channel name, e.g. gs-02")
    commands = parser.add_subparsers(dest="command", required=True)
    publish_command = commands.add_parser("publish", help="Publish one package ZIP")
    publish_command.add_argument("archive", type=Path)
    commands.add_parser("verify", help="Verify index and package files")
    commands.add_parser("list", help="Print the validated index entries")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not CHANNEL_PATTERN.fullmatch(args.channel):
        log_event("failed", command=args.command, error="Invalid channel name")
        return 2
    if not args.root.is_absolute():
        log_event("failed", command=args.command, error="Channel root must be absolute")
        return 2
    try:
        if args.command == "publish":
            result: object = publish(args.root, args.channel, args.archive)
        elif args.command == "verify":
            result = {"verified": len(verify(args.root, args.channel))}
            log_event("verified", count=result["verified"])
        else:
            result = load_channel(args.root, args.channel)
    except (ChannelError, OSError, TimeoutError) as error:
        log_event("failed", command=args.command, error=str(error))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
