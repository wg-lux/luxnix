"""Validate release assets without importing the application or initializing Django."""

import argparse
import ast
from importlib.metadata import PackageNotFoundError, distribution, distributions
import json
from pathlib import Path, PurePosixPath
import sys
import zipfile


def asset_path(value):
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or any(part in ("", ".", "..") for part in value.split("/"))
        or PurePosixPath(value).is_absolute()
    ):
        raise ValueError("invalid relative asset path")
    return value


def validate(read):
    manifest = json.loads(read(".vite/manifest.json"))
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError("manifest must be a nonempty object")
    main = manifest.get("src/main.ts")
    if not isinstance(main, dict) or main.get("isEntry") is not True:
        raise ValueError("manifest lacks the src/main.ts entry point")
    for entry in manifest.values():
        if not isinstance(entry, dict):
            raise ValueError("invalid manifest entry")
        files = [entry.get("file")]
        for field in ("css", "assets"):
            values = entry.get(field, [])
            if not isinstance(values, list):
                raise ValueError("invalid manifest asset list")
            files.extend(values)
        for value in files:
            if not read(asset_path(value)):
                raise ValueError("empty referenced asset")
        for field in ("imports", "dynamicImports"):
            values = entry.get(field, [])
            if not isinstance(values, list) or any(
                not isinstance(key, str) or key not in manifest for key in values
            ):
                raise ValueError("unresolved manifest import")


class RuntimePathContractError(ValueError):
    """The candidate predates the mandatory central runtime-path API."""


def validate_runtime_paths(source: bytes) -> None:
    tree = ast.parse(source)
    providers = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module == "endoreg_db.utils.paths"
        for alias in node.names
        if alias.name == "get_runtime_paths"
    }
    if not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in providers
        for node in ast.walk(tree)
    ):
        raise RuntimePathContractError


def check_wheel(path, *, require_central_paths=False):
    with zipfile.ZipFile(path) as wheel:
        names = wheel.namelist()
        if len(names) != len(set(names)):
            raise ValueError("duplicate wheel members")
        if require_central_paths:
            settings_member = "lx_annotate/settings/settings_base.py"
            if settings_member not in names:
                raise RuntimePathContractError
            validate_runtime_paths(wheel.read(settings_member))
        for root in ("lx_annotate/staticfiles/", "lx_annotate/static/"):
            if root + ".vite/manifest.json" in names:
                validate(lambda relative: wheel.read(root + relative))
                return
        raise ValueError("wheel has no packaged Vite manifest")


def check_installed():
    package = Path(distribution("lx-annotate").locate_file("lx_annotate")).resolve()
    for name in ("staticfiles", "static"):
        root = package / name
        if not (root / ".vite/manifest.json").is_file():
            continue

        def read(relative):
            path = (root / relative).resolve()
            if not path.is_relative_to(root.resolve()):
                raise ValueError("asset escapes packaged static root")
            return path.read_bytes()

        validate(read)
        # stdout is exclusively the shell-consumed directory, never app logs.
        print(root)
        return
    raise ValueError("installed wheel has no packaged Vite manifest")


def check_runtime_commands(path: Path, extra: list[str]) -> None:
    # Inspect the candidate alone. Never resolve commands from the running environment.
    packages = list(distributions(path=[str(path)]))
    if len(packages) != 1 or (packages[0].name or "").lower().replace("_", "-") != "lx-annotate":
        raise ValueError("expected one LX-Annotate distribution")
    scripts = packages[0].entry_points.select(group="console_scripts")
    for command in ("web", "manage", "migrate", "worker", "celery", *extra):
        entries = list(scripts.select(name=f"lx-annotate-{command}"))
        if len(entries) != 1 or not entries[0].attr:
            raise ValueError(f"missing or ambiguous command: lx-annotate-{command}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--wheel", type=Path)
    mode.add_argument("--installed", action="store_true")
    parser.add_argument("--require-central-paths", action="store_true")
    parser.add_argument("--require-runtime-commands", nargs="*", metavar="UNIT_COMMAND")
    args = parser.parse_args()
    if args.require_runtime_commands is not None and not args.wheel:
        parser.error("--require-runtime-commands requires --wheel")
    if args.require_central_paths and not args.wheel:
        parser.error("--require-central-paths requires --wheel")
    if args.require_runtime_commands is not None:
        try:
            check_runtime_commands(args.wheel, args.require_runtime_commands)
        except (AttributeError, OSError, ValueError, KeyError, zipfile.BadZipFile):
            print("ERROR: Invalid LX-Annotate service console commands.", file=sys.stderr)
            return 1
    try:
        if args.wheel:
            check_wheel(args.wheel, require_central_paths=args.require_central_paths)
        else:
            check_installed()
    except RuntimePathContractError:
        print(
            "ERROR: LX-Annotate wheel must use endoreg_db get_runtime_paths() "
            "and LX_RUNTIME_ROOT; upgrade the application before activation.",
            file=sys.stderr,
        )
        return 1
    except (
        OSError,
        ValueError,
        KeyError,
        PackageNotFoundError,
        zipfile.BadZipFile,
        SyntaxError,
    ) as error:
        # Do not log manifest contents or application-controlled exception text.
        print(
            "ERROR: LX-Annotate static asset validation failed "
            f"({type(error).__name__}).",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
