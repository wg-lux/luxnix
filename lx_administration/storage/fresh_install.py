"""Fresh installation is separate from preservation migration and its journals.

Only an explicit fresh/disposable profile can reach Disko. A started attempt is
never reformatted on retry. Runtime storage checks remain the final authority.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import UUID
import warnings

import yaml

from lx_administration.secret_storage import encrypted_storage
from lx_administration.storage import boot_migration as migration
from lx_administration.storage.cutover import atomic_json
from lx_administration.utils.file_operations import atomic_create_file
from lx_administration.yaml import load_unique_yaml_file


Error = migration.MigrationError
# Supported RAID levels, as offered by luxnix.storage.arrays.
MINIMUM_MEMBERS = {1: 2, 10: 4}


def validate_profile(spec: dict) -> None:
    if isinstance(spec, dict) and (
        type(spec.get("schema_version")) is not int
        or not isinstance(spec.get("installation"), str)
        or not isinstance(spec.get("source_retention"), str)
    ):
        raise Error(
            "Use integer schema_version and text installation and source_retention"
        )
    migration.validate_spec(spec)
    if spec.get("installation") not in {"fresh", "disposable"}:
        raise Error(
            "Select a fresh or disposable profile; use migrate to preserve data"
        )

    if (
        not isinstance(spec["checkout"], str)
        or not Path(spec["checkout"]).is_absolute()
    ):
        raise Error("Specify an absolute checkout path")
    if str(UUID(spec["hardware_uuid"])) != spec["hardware_uuid"].lower():
        raise Error("Use a canonical hardware UUID")
    if any(d["path"].split("/")[-1] in {"", ".", ".."} for d in spec["disks"]):
        raise Error("Select a disk by its full by-id name")


def read_profile(profile: Path) -> dict:
    try:
        spec = load_unique_yaml_file(profile)
    except (yaml.YAMLError, TypeError) as error:
        mark = getattr(error, "problem_mark", None)
        where = f" on line {mark.line + 1}" if mark else ""
        raise Error(f"Invalid YAML{where}. Check syntax and duplicate keys") from None
    if not isinstance(spec, dict):
        raise Error("Expected a YAML mapping for the server profile")
    validate_profile(spec)
    return spec


def profile_main(argv: list[str]) -> None:
    """Observe only the disks declared by the selected host on this machine."""
    from lx_administration.storage.boot_setup import observe

    parser = argparse.ArgumentParser(prog="luxnix profile", description=profile_main.__doc__, allow_abbrev=False)
    parser.add_argument("host")
    parser.add_argument("--hardware-uuid", help="Target DMI UUID if access is restricted")
    parser.add_argument("--output", type=Path, required=True, help="New private YAML file outside the checkout")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--new-disks", dest="selection", action="store_const", const=("fresh", "new-disks"))
    mode.add_argument(
        "--discard-approved", dest="selection", action="store_const", const=("disposable", "discard-approved")
    )
    args = parser.parse_args(argv)
    checkout = Path.cwd()
    try:
        if args.output.resolve().is_relative_to(checkout):
            parser.error("Keep hardware profiles outside the release checkout")
        spec = observe(checkout, args.host, *args.selection, hardware_uuid=args.hardware_uuid)
        write_profile(args.output, spec)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Profile creation stopped: {error}\n")


def write_profile(output: Path, spec: dict) -> None:
    if output.resolve().is_relative_to(Path.cwd()):
        raise Error("Keep hardware profiles outside the release checkout")
    validate_profile(spec)
    atomic_create_file(
        destination=output,
        content=[yaml.safe_dump(spec, sort_keys=False).encode()],
        file_mode=0o600,
    )
    print(f"Review {output} for {spec['host']} ({len(spec['disks'])} disks). No installer built.")


def declared_arrays(config: dict) -> dict:
    return config.get("in_place", {}).get("array_members", {})


def validate_config(config: dict) -> None:
    migration.validate_in_place(config, allow_arrays=True)
    layout = config["in_place"]
    arrays = declared_arrays(config)
    members = [m for array in arrays.values() for m in array["members"]]
    if (
        set(arrays) != set(layout["arrays"])
        or len(set(members)) != len(members)
        or not set(members) <= set(config["disks"].values())
        or any(a["level"] not in MINIMUM_MEMBERS for a in arrays.values())
        or any(len(a["members"]) < MINIMUM_MEMBERS[a["level"]] for a in arrays.values())
    ):
        raise Error(
            "Declare arrays in luxnix.storage.arrays: level 1 with two or level 10 "
            "with four distinct disks (docs/storage-arrays.md)"
        )
    if config["secure_boot"] or config["remote_unlock"]["enable"]:
        raise Error(
            "Console unlock only; signed/remote installation needs a separate profile"
        )
    resume = config["resume_device"]
    if resume and resume not in config["swap_devices"]:
        # A resume device that is not swap stalls or breaks the first boot; the
        # first s-01 installation hung on a stale by-label value (2026-12-16).
        raise Error(
            f"resumeDevice {resume} is not a configured swap device. "
            'Set generic_settings.linux.resumeDevice to "" in host_vars and regenerate'
        )
    if any(m["fsType"] in {"none", "tmpfs"} for m in config["mounts"].values()):
        raise Error(
            "The fresh profile must use root subvolumes and ESP, without extra mounts"
        )
    if (
        config["secret_contract"]["vault_server"]
        or config["secret_contract"]["openbao"]
    ):
        raise Error("Vault/OpenBao server recovery belongs to a preservation workflow")
    admin = config["admin"]
    if (
        not admin
        or not admin["normal"]
        or not admin["wheel"]
        or not admin["hash_file"]
    ):
        raise Error("Prepare a normal administrator with sudo and a password file")
    if not admin["keys"]:
        print("Console access only. Add a verified public key before remote administration.", file=sys.stderr)


def nix_string(value: str) -> str:
    return json.dumps(value).replace("${", "\\${")


def prepare(profile: Path, *, iso: bool = False) -> str:
    spec = read_profile(profile)
    checkout = Path(spec["checkout"])
    source = migration.source_identity(checkout)
    config = migration.evaluate(checkout, spec["host"])
    validate_config(config)
    selected = {d["path"] for d in spec["disks"]}
    if selected != set(config["disks"].values()) or len(selected) != len(config["disks"]):
        raise Error("Select every evaluated installation disk by its exact path")
    plan = {"spec": spec, "source": source, "config": config}
    # Nix owns the closure, Disko script and Python runtime in one retained bundle.
    expression = f"""let
      f = builtins.getFlake {nix_string("git+file://" + str(checkout))};
      h = f.nixosConfigurations.{spec["host"]};
    in import (f.outPath + "/lx_administration/storage/fresh-installer.nix") {{
      pkgs = h.pkgs; source = f.outPath;
      {"isoNixpkgs = f.inputs.nixpkgs;" if iso else ""}
      inherit (h.config.system.build) diskoScript;
      disks = h.config.disko.devices.disk;
      arrays = h.config.disko.devices.mdadm;
      closure = h.config.system.build.toplevel;
      plan = builtins.fromJSON {nix_string(json.dumps(plan))};
    }}"""
    limits = ("--max-jobs", "1", "--cores", "1", "--option", "max-substitution-jobs", "1")
    result = migration.run(
        "nix",
        "build",
        *(limits if iso else ()),
        "--impure",
        "--no-update-lock-file",
        "--no-link",
        "--print-out-paths",
        "--expr",
        expression,
        timeout=7200,
    )
    if migration.source_identity(checkout) != source:
        raise Error(
            "Release changed while preparing the installer; discard this result"
        )
    return result


def prepare_iso(profile: Path) -> Path:
    output = Path(prepare(profile, iso=True)) / "iso"
    images = list(output.glob("*.iso"))
    if len(images) != 1 or not images[0].is_file() or not images[0].stat().st_size:
        raise Error("Expected one nonempty bootable ISO in the build output")
    return images[0]


def describe_iso(image: Path) -> None:
    print(f"Installer ISO: {image} ({image.stat().st_size} bytes)")
    print(f"SHA256: {migration.file_digest(image)}")
    print("No USB written. Verify the image and write it to a disposable USB with an image writer.")
    print("Boot in UEFI mode. Keep the journal and encrypted credentials on separate persistent media.")


def load_plan(path: Path) -> dict:
    # Bundles are executable releases, not editable operator journals.
    if not str(path).startswith("/nix/store/") or not path.is_file():
        raise Error("Use the immutable plan shipped in the prepared installer bundle")
    plan = json.loads(path.read_text())
    validate_profile(plan["spec"])
    validate_config(plan["config"])
    return plan


def independent(path: Path, disks: set[int]) -> None:
    record = json.loads(
        migration.run(
            "findmnt", "--json", "--target", str(path), "--output", "SOURCE,FSTYPE,UUID"
        )
    )["filesystems"][0]
    if record["fstype"] == "tmpfs":
        raise Error(
            "Keep installer state and credentials on independent persistent media"
        )
    source = record["source"].split("[", 1)[0]
    if (
        not source.startswith("/dev/")
        or migration.device_disks(source) & disks
        or any(
            migration.device_disks(member) & disks
            for member in migration.filesystem_devices(record)
        )
    ):
        raise Error(
            "Installer state or credentials are not on independent physical media"
        )


def require_encrypted(path: Path) -> None:
    if encrypted_storage(path):
        raise Error("Provisioning requires encrypted storage")


def credential_paths(plan: dict) -> list[str]:
    """The public input list shared by the installer and its staging checklist."""
    required = {item["path"] for item in plan["config"]["secret_contract"]["items"]}
    admin = plan["config"]["admin"]
    required.update(admin_paths(admin))
    for name in required:
        path = Path(name)
        if (
            not path.is_absolute()
            or name.startswith("//")
            or str(path) != name
            or ".." in path.parts
            or path == Path("/")
            or path.is_relative_to("/nix")
        ):
            raise Error("Invalid credential destination in the evaluated profile")
    return sorted(required)


def admin_paths(admin: dict) -> set[str]:
    return {admin["hash_file"], admin["source"] or admin["hash_file"]}


def initialize_admin(plan: dict, credentials: Path) -> dict[str, bytes]:
    """Stage only a new account hash, never a password or a replacement."""
    from lx_administration.storage.operator_migration import RETIRED_ACCOUNT_HASH_DIGESTS
    from lx_administration.storage.secret_preflight import verify_admin_password

    admin = plan["config"]["admin"]
    targets = {name: credentials / name.lstrip("/") for name in admin_paths(admin)}
    for path in targets.values():
        require_encrypted(path)
        parent = next(directory for directory in path.parents if directory.exists())
        if parent.stat().st_uid != os.geteuid():
            raise Error("Use operator-owned credential directories")
        migration.private_path(parent, directory=True)
        if path.resolve() != path or path.exists():
            raise Error("Administrator credential path is occupied or linked")
    if not sys.stdin.isatty():
        raise Error("Setting an administrator password requires a private terminal")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        warnings.simplefilter("error", getpass.GetPassWarning)
        import crypt

        print(
            f"Set the initial password for {admin['name']} on {plan['spec']['host']}. "
            "Enter it twice. The hash stays on encrypted media if you cancel."
        )
        password = getpass.getpass("New administrator password (at least 12 bytes): ")
        if len(password.encode()) < 12:
            raise Error("Administrator password must be at least 12 bytes")
        # Same public legacy salt as the installed luxnix-admin-password command.
        legacy = crypt.crypt(password, "$6$yC9hyVoZEYLlzjbZ$")
        if (
            not legacy or not legacy.startswith("$6$")
            or hashlib.sha256(legacy.encode()).hexdigest() in RETIRED_ACCOUNT_HASH_DIGESTS
        ):
            raise Error("Choose a unique administrator password")
        hashed = crypt.crypt(password, crypt.METHOD_SHA512)
        del password
        if not hashed or not hashed.startswith("$6$"):
            raise Error("Could not hash the administrator password")
        value = hashed.encode()
        verify_admin_password(value)

    for target in targets.values():
        require_encrypted(target)
        atomic_create_file(destination=target, content=[value], file_mode=0o600)
    return dict.fromkeys(targets, value)


def credential_files(
    plan: dict, credentials: Path, *, allow_new_admin: bool = False
) -> dict[str, bytes]:
    """Read only explicitly declared inputs; never discover secrets on the old root."""
    require_encrypted(credentials)
    migration.private_path(credentials, directory=True)
    admin = plan["config"]["admin"]
    values = {}
    names = credential_paths(plan)
    if allow_new_admin and all(
        not os.path.lexists(credentials / name.lstrip("/")) for name in admin_paths(admin)
    ):
        names = [name for name in names if name not in admin_paths(admin)]
    for name in names:
        source = credentials / name.lstrip("/")
        if not os.path.lexists(source):
            missing = [n for n in names if not os.path.lexists(credentials / n.lstrip("/"))]
            raise FileNotFoundError(f"Missing staged credentials under {credentials}: {', '.join(missing)}")
        migration.private_path(source, directory=source.is_dir())
        sources = sorted(source.rglob("*")) if source.is_dir() else [source]
        found = False
        for item in sources:
            migration.private_path(item, directory=item.is_dir())
            if item.is_dir():
                continue
            require_encrypted(item)
            value = item.read_bytes()
            if not value:
                raise Error(f"Empty provisioning credential: {name}")
            values["/" + str(item.relative_to(credentials))] = value
            found = True
        if not found:
            raise Error(f"Empty provisioning credential directory: {name}")
    account_paths = {
        item["path"]
        for item in plan["config"]["secret_contract"]["items"]
        if item.get("kind") == "account"
    } | {admin["hash_file"]}
    for name in account_paths.intersection(names):
        migration.account_hash(credentials / name.lstrip("/"))
    if admin["source"] and values.get(admin["source"]) != values.get(admin["hash_file"]):
        raise Error("Administrator source and boot hash differ")
    return values


def verify_credential_copies(
    values: dict[str, bytes], *, allow_missing: bool = False
) -> dict[Path, bytes]:
    """Check all destinations before creating any missing files."""
    missing = {}
    for name, value in values.items():
        target = Path("/mnt") / name.lstrip("/")
        if target.resolve() != target:
            raise Error("Credential destination contains a symbolic link")
        require_encrypted(target)
        if not target.exists():
            if not allow_missing:
                raise Error(f"Missing provisioned credential: {name}")
            missing[target] = value
        elif migration.target_private(name, encrypted=False).read_bytes() != value:
            raise Error(f"Existing credential differs from provisioning media: {name}")
    return missing


def publish_credentials(values: dict[str, bytes]) -> None:
    for target, value in verify_credential_copies(values, allow_missing=True).items():
        require_encrypted(target)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_create_file(destination=target, content=[value], file_mode=0o600)
    verify_credential_copies(values)


def show_target(plan: dict, operation: str) -> None:
    spec = plan["spec"]
    print(f"Install {spec['host']} from revision {plan['source']['revision']}")
    for disk in spec["disks"]:
        print(
            f"{operation} {disk['path']} — serial {disk['serial']} "
            f"— {disk['size_bytes']} bytes"
        )
    for name, array in declared_arrays(plan["config"]).items():
        print(
            f"Array {name}: RAID{array['level']} over {len(array['members'])} disks: "
            + ", ".join(array["members"])
        )


def confirm(plan: dict, resume: bool = False) -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise Error("Installation requires a private interactive terminal")
    spec = plan["spec"]
    operation = "RESUME" if resume else "ERASE"
    show_target(plan, operation)
    if resume:
        print("Continue installation on the verified existing layout; no formatting.")
    else:
        print("All disk contents will be lost. Use migrate to preserve data.")
    print("Keep the disk passphrase off this computer; it is your recovery access.")
    expected = (
        operation
        + " "
        + spec["host"]
        + " "
        + " ".join(d["serial"] for d in spec["disks"])
    )
    if input(f"Type {expected} to authorize this installation: ") != expected:
        raise Error("Installation cancelled before this command changed the target")


def verify_named_devices(plan: dict, disks: set[int]) -> None:
    """Disko's partition labels and mapper names must not select another disk."""
    paths = set(plan["partition_devices"])
    paths.update(m["device"] for m in plan["config"]["mounts"].values())
    for path in paths:
        if path.startswith("/dev/") and os.path.exists(path):
            if not migration.device_disks(path) <= disks:
                raise Error("A partition label or mapper name belongs to another disk")


def verify_existing_arrays(plan: dict, disks: set[int]) -> None:
    """Formatting stops old arrays; never stop one that also uses another disk."""
    for disk in plan["spec"]["disks"]:
        tree = json.loads(
            migration.run(
                "lsblk", "--json", "--paths", "--output", "NAME,TYPE", disk["path"]
            )
        )["blockdevices"]
        for device in migration.walk(tree):
            if device["type"].startswith(("raid", "md")) and not (
                migration.device_disks(device["name"]) <= disks
            ):
                raise Error(
                    "An existing array on a selected disk also uses an unselected disk; "
                    "review the hardware"
                )


def verify_created_arrays(plan: dict, sysfs: Path = Path("/sys/block")) -> None:
    """Require every declared member in the running array, not only a mounted filesystem."""
    for name, array in declared_arrays(plan["config"]).items():
        device = Path("/dev/md") / name
        state = sysfs / device.resolve(strict=True).name / "md"
        expected = {os.stat(member).st_rdev for member in array["members"]}
        if (
            migration.device_disks(str(device)) != expected
            or (state / "level").read_text().strip() != f"raid{array['level']}"
            or int((state / "raid_disks").read_text()) != len(expected)
            or int((state / "degraded").read_text()) != 0
        ):
            raise Error(f"Array {name} differs from its declaration or is degraded")


def live_disks(plan: dict) -> set[int]:
    disks = migration.probe_disks(plan)
    migration.verify_installer(disks)
    return disks


def check_target(plan: dict) -> set[int]:
    """Shared by the read-only preview and both checks around erase approval."""
    disks = live_disks(plan)
    migration.verify_unmounted_targets(plan)
    verify_existing_arrays(plan, disks)
    verify_named_devices(plan, disks)
    root = Path("/mnt")
    if root.is_symlink() or root.is_mount() or (
        root.exists() and (not root.is_dir() or any(root.iterdir()))
    ):
        raise Error("/mnt must be an unused installer mountpoint")
    return disks


def preflight(
    plan: dict, state: Path, credentials: Path, *, allow_new_admin: bool = False
) -> tuple[set[int], dict[str, bytes]]:
    disks = check_target(plan)
    independent(state, disks)
    independent(credentials, disks)
    return disks, credential_files(plan, credentials, allow_new_admin=allow_new_admin)


def recovery_check(
    plan: dict, state: Path, credentials: Path
) -> tuple[dict, set[int], dict[str, bytes]]:
    if (state / "plan.json").exists():
        raise Error("Migration state cannot be reused for fresh installation")
    journal = state / "fresh-install.json"
    migration.private_path(journal)
    record = json.loads(journal.read_text())
    if not isinstance(record, dict) or record.get("plan_id") != migration.digest(plan):
        raise Error(
            "Recovery journal belongs to another prepared installer; "
            "use its original bundle"
        )
    if (
        record.get("status")
        not in {
            "storage-ready",
            "installing",
            "interrupted",
            "installed-awaiting-cold-boot",
        }
        or not isinstance(record.get("mounts"), dict)
        or not record["mounts"]
    ):
        raise Error(
            "No verified storage checkpoint exists; formatting may be incomplete. "
            "Keep this journal and have an administrator inspect the selected disk "
            "from trusted media; --resume never reruns Disko"
        )
    disks = live_disks(plan)
    independent(state, disks)
    independent(credentials, disks)
    verify_named_devices(plan, disks)
    if migration.verify_layout(plan, disks) != record["mounts"]:
        raise Error("Mounted filesystems differ from the recorded storage checkpoint")
    verify_created_arrays(plan)
    values = credential_files(plan, credentials)
    verify_credential_copies(
        values, allow_missing=record["status"] != "installed-awaiting-cold-boot"
    )
    return record, disks, values


def preview_recovery(plan: dict, state: Path, credentials: Path) -> bool:
    with migration.locked_state(state):
        record, _, _ = recovery_check(plan, state, credentials)
    complete = record["status"] == "installed-awaiting-cold-boot"
    if complete:
        print("Installation recorded as complete. Verify the installed system before cold boot.")
    else:
        print("Recovery checkpoint verified. Continue without formatting or replacing credentials.")
    return complete


def guided_install(plan: dict) -> None:
    """The live console selects media and previews exactly one guarded operation."""
    if not sys.stdin.isatty() or not sys.stdout.isatty() or os.geteuid() != 0:
        raise Error("Run sudo luxnix-install --guide at the live console")
    if not Path("/sys/firmware/efi").is_dir():
        raise Error("Boot this installer in UEFI mode before continuing")
    show_target(plan, "PLANNED")
    live_disks(plan)
    print("Live session and disk identities verified. Compare the serials above with your record.")
    print("Required paths under the credential directory:")
    for name in credential_paths(plan):
        print(f"  {name}")
    print("For a new administrator password, leave all of these absent:", *sorted(admin_paths(plan["config"]["admin"])))
    print("Use the original media after an interruption. Keep the installation disks separate.")
    print("Mount the journal drive and unlock the encrypted credential drive before checking.")
    state, credentials = Path("/recovery/install-state"), Path("/custody/credentials")
    resume = False
    while True:
        print(f"\nJournal directory   {state}\nCredentials         {credentials}")
        print("Checks may restrict file permissions on these media. No formatting during checks.")
        choice = input("[Enter] check   [p] change paths   [q] quit  ").strip().lower()
        if choice == "q":
            return
        if choice == "p":
            if not resume:
                state = Path(input("Absolute journal directory [Enter keeps current]: ").strip() or state)
            credentials = Path(input("Absolute credential directory [Enter keeps current]: ").strip() or credentials)
            continue
        if choice:
            print("Choose a listed option.")
            continue
        try:
            for path in (state, credentials):
                if not path.is_absolute() or path.resolve() != path or path == Path("/"):
                    raise Error("Use absolute directories without symbolic links")
            if state == credentials or state in credentials.parents or credentials in state.parents:
                raise Error("Use separate directories for the journal and credentials")
            resume = resume or os.path.lexists(state / "fresh-install.json")
            if os.path.lexists(state / "plan.json"):
                raise Error("This is migration state. Use the original migration workflow")
            if not state.parent.is_dir():
                raise Error(f"Mount the journal drive and prepare its private directory at {state.parent}")
            if not credentials.is_dir():
                raise Error(f"Unlock the credential drive and prepare the private directory at {credentials}")
            if resume:
                print("Existing journal selected. Only recovery is available. Formatting is disabled.")
                if not (state / "fresh-install.json").is_file():
                    raise Error("Reconnect the original journal media. Recovery cannot start without it")
                complete = preview_recovery(plan, state, credentials)
                action = "verify the completed installation" if complete else "resume without formatting"
            else:
                print("No journal found here. Stop if this is a retry of an interrupted installation.")
                if state.exists() and not state.is_dir():
                    raise Error("The journal path must be a directory")
                _, values = preflight(
                    plan, state if state.exists() else state.parent, credentials, allow_new_admin=True
                )
                print("Hardware, independent media and staged credentials checked.")
                if plan["config"]["admin"]["hash_file"] in values:
                    print("Administrator hash staged. Your password will be verified.")
                else:
                    print("You will set the first administrator password on encrypted media.")
                del values
                show_target(plan, "WOULD ERASE")
                action = "prepare installation and review the erase confirmation"
        except (ValueError, OSError) as error:
            print(f"Check stopped. {error}")
            if resume:
                print("Keep the original media and verify the existing mounts under /mnt. Do not format.")
            continue
        answer = input(f"[c] {action}   [Enter] back   [q] quit  ").strip().lower()
        if answer == "q":
            return
        if answer == "c":
            # Never loop back into a new attempt after a mutating operation.
            install(plan, state, credentials, apply=True, resume=resume)
            return


def install(
    plan: dict, state: Path, credentials: Path, *, apply: bool, resume: bool = False
) -> None:
    if not apply:
        if resume:
            preview_recovery(plan, state, credentials)
            return
        check_target(plan)
        show_target(plan, "WOULD ERASE")
        print("No changes made. State and credential media have not been checked.")
        return
    with (
        migration.installer_lock() as lock,
        migration.locked_state(state, create=not resume) as state_lock,
    ):
        lock_fds = tuple(
            dict.fromkeys(fd for fd in (lock, state_lock) if fd is not None)
        )
        if (state / "plan.json").exists():
            raise Error("Migration state cannot be reused for fresh installation")
        journal = state / "fresh-install.json"
        if journal.exists() and not resume:
            raise Error(
                "Attempt already started. Use this bundle with --resume to inspect "
                "recovery; never rerun formatting"
            )
        from lx_administration.storage.secret_preflight import verify_admin_password

        admin_hash = plan["config"]["admin"]["hash_file"]
        record: dict
        if resume:
            record, disks, values = recovery_check(plan, state, credentials)
            if record["status"] == "installed-awaiting-cold-boot":
                migration.verify_target(plan, disks)
                if (
                    str(Path("/mnt/nix/var/nix/profiles/system").resolve())
                    != plan["config"]["closure"]
                ):
                    raise Error("Installed system differs from the prepared release")
                print(
                    "Installation already completed; "
                    "cold-boot acceptance is still pending."
                )
                return
            verify_admin_password(values[admin_hash])
            confirm(plan, True)
            if recovery_check(plan, state, credentials) != (record, disks, values):
                raise Error(
                    "Recovery target or credentials changed during confirmation"
                )
        else:
            disks, values = preflight(plan, state, credentials, allow_new_admin=True)
            if admin_hash in values:
                verify_admin_password(values[admin_hash])
            else:
                values.update(initialize_admin(plan, credentials))
            confirm(plan)
            if preflight(plan, state, credentials) != (disks, values):
                raise Error("Target or credentials changed during confirmation")
            record = {"plan_id": migration.digest(plan), "status": "formatting"}
            atomic_json(journal, record)
        # Pass the lock to each mutating child. A crash never authorizes a new erase.
        try:
            if not resume:
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if k not in {"IN_DISKO_TEST", "password", "password_check"}
                }
                subprocess.run(
                    [plan["disko_script"]], check=True, env=env, pass_fds=lock_fds
                )
                identities = migration.verify_layout(plan, disks)
                verify_created_arrays(plan)
                # Durable identity precedes credentials and system installation.
                record.update(status="storage-ready", mounts=identities)
                atomic_json(journal, record)
            identities = record["mounts"]
            publish_credentials(values)
            from lx_administration.storage.in_place import (
                enroll_secondary_keys,
                operation_locks,
            )

            with operation_locks(*lock_fds):
                enroll_secondary_keys(
                    plan["config"].get("in_place", {}).get("secondary", []),
                    Path("/mnt"),
                )
            migration.verify_target(plan, disks)
            record.update(status="installing", mounts=identities)
            atomic_json(journal, record)
            subprocess.run(
                [
                    "nixos-install",
                    "--root",
                    "/mnt",
                    "--system",
                    plan["config"]["closure"],
                    "--no-root-passwd",
                ],
                check=True,
                pass_fds=lock_fds,
            )
            if (
                str(Path("/mnt/nix/var/nix/profiles/system").resolve())
                != plan["config"]["closure"]
            ):
                raise Error("Installed system differs from the prepared release")
            if migration.verify_target(plan, disks) != identities:
                raise Error("Installed storage identity changed")
            verify_credential_copies(values)
            record["status"] = "installed-awaiting-cold-boot"
            atomic_json(journal, record)
        except BaseException:
            record["status"] = "interrupted"
            atomic_json(journal, record)
            raise
    print(
        "Encrypted installation verified. Reboot, unlock and log in; "
        "cold-boot acceptance is still pending."
    )


def inspect(host: str, checkout: Path) -> None:
    """Inspect current storage, without creating a migration or install plan."""
    import socket
    from lx_administration.storage import boot

    if socket.gethostname().split(".", 1)[0] != host:
        raise Error("Inspection must run on the named host")
    if not migration.HOST.fullmatch(host):
        raise Error("Invalid host name")
    config = migration.evaluate(checkout, host)
    for path, expected in config["mounts"].items():
        subvolume = next(
            (o for o in expected["options"] if o.startswith("subvol=")), None
        )
        boot.verify_mount(
            path,
            expected["device"],
            expected["fsType"],
            subvolume,
            encrypted=path != "/boot",
            allow_plaintext_bridge=False,
        )
    for line in config["crypttab"].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split()
        if len(fields) != 4:
            raise Error("Unexpected secondary-key contract")
        boot.verify_unlock(
            {"path": fields[2], "device": fields[1], "mapping": fields[0]}
        )
    if config["mounts"].get("/", {}).get("fsType") in (None, "tmpfs"):
        raise Error("No persistent root mount to verify. Run devenv shell luxnix setup")
    migration.verify_accounts({"config": config}, Path("/"))
    print("Encrypted storage and administrator hash verified; no changes made.")


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(
            "Fresh encrypted installation (default):\n"
            "  Start or resume in a terminal: devenv shell luxnix install\n"
            "  The guide prepares the installer. Only the live installer can erase disks.\n"
            "Existing encrypted machine: luxnix inspect HOST\n"
            "Preserve existing contents: luxnix migrate\n"
            "No disks changed. Installation requires explicit target approval."
        )
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", metavar="HOST")
    parser.add_argument("--checkout", type=Path)
    parser.add_argument(
        "--profile",
        type=Path,
        help="Prepare a release bundle from an administrator YAML profile",
    )
    parser.add_argument(
        "--iso", action="store_true", help="With --profile, build a bootable installer ISO without writing a USB"
    )
    parser.add_argument(
        "--check-profile",
        type=Path,
        help="Validate profile YAML offline without building or inspecting disks",
    )
    parser.add_argument(
        "--list-credentials",
        action="store_true",
        help="List required paths from this installer bundle without reading credentials",
    )
    parser.add_argument("--guide", action="store_true", help="Check media and guide a live install or recovery")
    parser.add_argument("--plan", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--credentials", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Continue a journaled installation without formatting existing storage",
    )
    args = parser.parse_args(argv)
    if args.iso and (not args.profile or args.checkout):
        parser.error("Use --iso with --profile alone")
    installer_options = any(
        (args.plan, args.apply, args.state, args.credentials, args.resume)
    )
    try:
        if args.guide:
            if not args.plan or any(v for k, v in vars(args).items() if k not in {"plan", "guide"}):
                parser.error("Run the prepared bundle with --guide alone")
            guided_install(load_plan(args.plan))
        elif args.list_credentials:
            if not args.plan or any(v for k, v in vars(args).items() if k not in {"plan", "list_credentials"}):
                parser.error("Run the prepared bundle with --list-credentials alone")
            plan = load_plan(args.plan)
            print(*credential_paths(plan), sep="\n")
            print(
                "To set the first administrator password during --apply, leave "
                "these paths absent on encrypted credential media:",
                *sorted(admin_paths(plan["config"]["admin"])), file=sys.stderr,
            )
        elif args.check_profile:
            if args.inspect or args.profile or args.checkout or installer_options:
                parser.error("--check-profile must run separately")
            spec = read_profile(args.check_profile)
            print(
                f"Valid profile for {spec['host']} ({spec['installation']}). "
                f"Disk count: {len(spec['disks'])}. Release and hardware unchecked."
            )
        elif args.inspect:
            if args.profile or installer_options:
                parser.error("Inspection cannot be combined with installation")
            args.checkout = args.checkout or Path.cwd()
            if os.geteuid() != 0:
                os.execvp(
                    "sudo",
                    [
                        "sudo",
                        sys.executable,
                        "-m",
                        "lx_administration.storage.fresh_install",
                        "--inspect",
                        args.inspect,
                        "--checkout",
                        str(args.checkout),
                    ],
                )
            inspect(args.inspect, args.checkout)
        elif args.profile:
            if installer_options:
                parser.error(
                    "--profile prepares a bundle; run that installer separately"
                )
            if args.iso:
                describe_iso(prepare_iso(args.profile))
            else:
                print(prepare(args.profile) + "/bin/luxnix-install")
        else:
            if not args.plan or not args.state or not args.credentials:
                parser.error(
                    "Prepare with --profile; the bundle needs --state and --credentials"
                )
            install(
                load_plan(args.plan),
                args.state,
                args.credentials,
                apply=args.apply,
                resume=args.resume,
            )
    except (ValueError, OSError, EOFError, getpass.GetPassWarning, subprocess.SubprocessError) as error:
        print(
            f"STOPPED: {error}. Preserve the journal and provisioning media.",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
