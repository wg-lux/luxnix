"""Read-only version admission for the shared LX-Annotate wheel environment."""

from __future__ import annotations

import argparse
from email.parser import BytesParser
from importlib.metadata import PackageNotFoundError, distributions, version
import json
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile

# The installer already requires pip in the selected virtualenv. Its vendored
# PEP 440 implementation is available before application dependencies exist.
from pip._vendor.packaging.utils import canonicalize_name
from pip._vendor.packaging.version import Version

PROTECTED_PACKAGES = frozenset({"lx-annotate", "endoreg-db", "lx-dtypes"})


def installed_versions() -> dict[str, Version]:
    result = {}
    for name in PROTECTED_PACKAGES:
        try:
            result[name] = Version(version(name))
        except PackageNotFoundError:
            continue
    return result


def reject_downgrade(
    name: str, candidate: Version, installed: dict[str, Version]
) -> None:
    current = installed.get(name)
    if current is not None and candidate < current:
        raise ValueError(
            f"Refusing shared-runtime downgrade: {name} {current} -> {candidate}. "
            "Use an independently provisioned, schema-compatible release environment."
        )


def previous_versions(stamp: Path, legacy: Path | None) -> dict[str, Version]:
    """The legacy stamp contains just a hash. Store releases also persist protected versions."""
    if stamp.exists():
        raw = stamp.read_text()
        if not re.fullmatch(r"[a-f0-9]{64}\n?", raw):
            lines = raw.splitlines()
            if len(lines) != 2 or not re.fullmatch(r"store:/[^\s]+", lines[0]) or not raw.endswith("\n"):
                raise ValueError("Incomplete store release stamp")
            versions = json.loads(lines[1])
            if (
                not isinstance(versions, dict)
                or set(versions) != PROTECTED_PACKAGES
                or any(not isinstance(value, str) for value in versions.values())
                or json.dumps(versions, sort_keys=True) != lines[1]
            ):
                raise ValueError("Invalid store release stamp")
            return {name: Version(value) for name, value in versions.items()}
    if legacy is None or not (legacy / "pyvenv.cfg").exists():
        return {}
    sites = list(legacy.glob("lib/python*/site-packages"))
    if len(sites) != 1:
        raise ValueError("Cannot establish previous runtime versions")
    return {
        canonicalize_name(dist.name): Version(dist.version)
        for dist in distributions(path=[str(sites[0])])
        if canonicalize_name(dist.name) in PROTECTED_PACKAGES
    }


def admit_store(stamp: Path, legacy: Path, expected: str, *, check_only: bool) -> None:
    candidate = installed_versions()
    if set(candidate) != PROTECTED_PACKAGES or candidate["lx-annotate"] != Version(expected):
        raise ValueError("Incomplete or unexpected immutable release")
    previous = previous_versions(stamp, legacy)
    for name, value in candidate.items():
        reject_downgrade(name, value, previous)
    if check_only:
        return

    from wheel_guard_file_operations import atomic_write_file

    record = json.dumps({key: str(value) for key, value in candidate.items()}, sort_keys=True)
    atomic_write_file(
        destination=stamp, content=[f"store:{sys.prefix}\n{record}\n".encode()], file_mode=0o600
    )


def validate_wheel(wheel: Path, expected: str, installed: dict[str, Version]) -> None:
    with ZipFile(wheel) as archive:
        entries = [
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        ]
        if len(entries) != 1:
            raise ValueError(
                "Application wheel must contain exactly one package metadata record"
            )
        metadata = BytesParser().parsebytes(archive.read(entries[0]))
    if canonicalize_name(metadata.get("Name", "")) != "lx-annotate":
        raise ValueError("Configured application wheel does not contain lx-annotate")
    candidate = Version(metadata["Version"])
    if candidate != Version(expected):
        raise ValueError(
            "Application wheel version does not match configured packageVersion"
        )
    reject_downgrade("lx-annotate", candidate, installed)


def validate_report(
    report: object, installed: dict[str, Version]
) -> dict[str, Version]:
    if not isinstance(report, dict) or report.get("version") != "1":
        raise ValueError("Unsupported or missing pip installation report version")
    items = report.get("install")
    if not isinstance(items, list):
        raise ValueError("Missing pip installation plan")
    seen = set()
    selected = dict(installed)
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("metadata"), dict):
            raise ValueError("Malformed pip installation plan metadata")
        metadata = item["metadata"]
        if not isinstance(metadata.get("name"), str) or not metadata["name"]:
            raise ValueError("Missing pip candidate name")
        if not isinstance(metadata.get("version"), str):
            raise ValueError("Missing pip candidate version")
        name = canonicalize_name(metadata["name"])
        # Every candidate becomes a constraint line. Reject pip options, URLs and
        # line breaks even when the distribution has no downgrade policy.
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise ValueError("Invalid pip candidate name")
        if name in seen:
            raise ValueError("Duplicate package in pip installation plan")
        seen.add(name)
        candidate = Version(metadata["version"])
        if name in PROTECTED_PACKAGES:
            reject_downgrade(name, candidate, installed)
        selected[name] = candidate
    return selected


def resolver_failure_summary(stderr: str) -> str:
    """Allowlisted facts only: pip output may contain credentials and URLs."""
    missing = re.findall(
        r"^ERROR: No matching distribution found for "
        r"([A-Za-z0-9][A-Za-z0-9_.-]{0,99}(?:\[[A-Za-z0-9_,.-]+\])?"
        r"(?:===?|~=|>=?|<=?|!=)[0-9][A-Za-z0-9.*+!_-]*(?:\.[A-Za-z0-9*+!_-]+)*)$",
        stderr,
        re.MULTILINE,
    )
    # Transport failures can also end with a misleading 'no matching' error.
    if "CERTIFICATE_VERIFY_FAILED" in stderr:
        return "category=tls_verification_failed; check the configured index trust"
    if any(
        token in stderr
        for token in (
            "ProxyError",
            "NameResolutionError",
            "ConnectionError",
            "NewConnectionError",
            "ReadTimeoutError",
            "ConnectTimeoutError",
        )
    ):
        return (
            "category=index_unreachable; "
            "check DNS, connectivity and proxy configuration"
        )
    if missing:
        requirements = ",".join(sorted(set(missing))[:5])
        return (
            f"category=distribution_unavailable; requirements={requirements}; "
            "publish or supply the compatible release "
            "in the configured index/wheelhouse"
        )
    if "ResolutionImpossible" in stderr:
        return "category=dependency_conflict; review the release dependency constraints"
    if "No matching distribution found" in stderr:
        return (
            "category=distribution_unavailable; "
            "review wheel compatibility and index contents"
        )
    if "No space left on device" in stderr:
        return "category=storage_full; check runtime and temporary storage capacity"
    if "Permission denied" in stderr:
        return (
            "category=permission_denied; "
            "check service-user access to runtime and package inputs"
        )
    return "category=resolver_error; inspect package inputs and index configuration"


def check_plan(
    requirements: list[str],
    pip_args: list[str],
    installed: dict[str, Version],
    *,
    no_deps: bool = False,
    phase: str = "application",
) -> dict[str, Version]:
    command = [sys.executable, "-m", "pip", "install", "--upgrade"]
    if no_deps:
        command.extend(["--no-deps", "--force-reinstall"])
    command.extend([*pip_args, *requirements, "--dry-run", "--report", "-", "--quiet"])
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode:
        # Never echo raw stdout/stderr: even dependency errors may include
        # authenticated indexes, direct URLs, local paths or build output.
        raise ValueError(
            f"pip candidate resolution failed (exit {result.returncode}, "
            f"phase={phase}); "
            f"{resolver_failure_summary(result.stderr)}; no packages installed"
        )
    return validate_report(json.loads(result.stdout), installed)


def write_constraints(destination: Path, selected: dict[str, Version]) -> None:
    # Shipped beside this script from LuxNix's existing typed filesystem helper;
    # installing constraints must not depend on an installed application package.
    from wheel_guard_file_operations import atomic_write_file

    content = "".join(
        f"{name}=={value}\n" for name, value in sorted(selected.items())
    ).encode()
    atomic_write_file(destination=destination, content=[content], file_mode=0o600)
    print(
        json.dumps(
            {
                "event": "lx_annotate.wheel_constraints_published",
                "path": str(destination),
            }
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--previous-stamp", type=Path)
    parser.add_argument("--publish-store", type=Path, metavar="LEGACY_VENV")
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--overrides-json", default="[]")
    parser.add_argument("--application-constraints", type=Path)
    parser.add_argument("--override-constraints", type=Path)
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Validate without publishing a stamp, writing constraints or installing packages",
    )
    parser.add_argument("pip_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.publish_store is not None:
        if not args.previous_stamp or args.wheel:
            parser.error("store admission requires a stamp and cannot resolve wheels")
        admit_store(args.previous_stamp, args.publish_store, args.expected_version, check_only=args.check_only)
        return
    if not args.wheel:
        parser.error("--wheel is required for resolution")
    if not args.check_only and (
        args.application_constraints is None or args.override_constraints is None
    ):
        parser.error("constraint destinations are required unless --check-only is used")
    installed = installed_versions()
    previous = previous_versions(args.previous_stamp, None) if args.previous_stamp else {}
    validate_wheel(args.wheel, args.expected_version, installed)
    reject_downgrade("lx-annotate", Version(args.expected_version), previous)
    overrides = json.loads(args.overrides_json)
    if not isinstance(overrides, list) or not all(
        isinstance(value, str) for value in overrides
    ):
        raise ValueError("Dependency overrides must be a list of requirements")
    pip_args = args.pip_args[1:] if args.pip_args[:1] == ["--"] else args.pip_args
    application_plan = check_plan([str(args.wheel)], pip_args, installed)
    # Compare against what pip would actually install, including dependencies it
    # leaves unchanged in the mutable environment after a store generation.
    for name in previous:
        if name not in application_plan:
            raise ValueError("Missing protected package in transition to mutable release")
        reject_downgrade(name, application_plan[name], previous)
    override_plan = dict(application_plan)
    if overrides:
        # Compare overrides against both the original environment and the
        # app-step plan; do not permit a transient upgrade followed by downgrade.
        override_plan = check_plan(
            overrides, pip_args, application_plan, no_deps=True, phase="overrides"
        )
    if not args.check_only:
        write_constraints(args.application_constraints, application_plan)
        write_constraints(args.override_constraints, override_plan)
    print(
        json.dumps(
            {
                "event": "lx_annotate.wheel_downgrade_guard_passed",
                "protected_packages": sorted(PROTECTED_PACKAGES),
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
