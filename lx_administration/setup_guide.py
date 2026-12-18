"""Resume fresh machine setup from evidence and offer its one next step.

Steps are done when their result exists and still matches the release, never
because someone ticked them off. The guide stops at the installer: only the
prepared bundle can erase a disk, after its own checks and typed approval.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

from lx_administration.encryption_choices import LX_ROOT_GUIDANCE
from lx_administration.storage import boot_migration as migration
from lx_administration.storage import fresh_install
from lx_administration.utils.file_operations import atomic_write_file

SYSTEMS = Path("systems/x86_64-linux")
VAULT = Path("~/.lxv")
CACHE = "luxnix-cache"
QUIT = {"q", ":q"}


class Back(Exception):
    """The operator left a question; nothing was started."""


@dataclass
class Context:
    host: str
    checkout: Path
    profile: Path
    skipped: set[str] = field(default_factory=set)

    @property
    def receipt(self) -> Path:
        base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
        return Path(base).expanduser() / "luxnix/setup" / f"{self.host}.json"

    def load(self) -> dict:
        """Receipts only save time; a damaged one means the step runs again."""
        try:
            saved = json.loads(self.receipt.read_text())
        except (OSError, ValueError):
            return {}
        return saved if isinstance(saved, dict) else {}

    def record(self, **values) -> None:
        self.receipt.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        content = json.dumps(self.load() | values, indent=2).encode()
        atomic_write_file(destination=self.receipt, content=[content], file_mode=0o600)

    def release(self) -> dict:
        return migration.source_identity(self.checkout)

    def build_input(self) -> dict:
        digest = hashlib.sha256(self.profile.read_bytes()).hexdigest()
        return {"source": self.release(), "profile_sha256": digest}


@dataclass(frozen=True)
class Status:
    done: bool
    note: str


@dataclass(frozen=True)
class Step:
    key: str
    label: str
    check: Callable[[Context], Status]
    run: Callable[[Context], None] | None = None
    optional: bool = False


def ask(prompt: str) -> str:
    answer = input(prompt).strip()
    if answer.lower() in {"b", *QUIT}:
        raise Back
    return answer


def is_target(host: str) -> bool:
    return socket.gethostname().split(".", 1)[0] == host


def check_generated(context: Context) -> Status:
    path = SYSTEMS / context.host / "default.nix"
    if path.is_file():
        return Status(True, f"{path}. Regenerate after every inventory edit.")
    return Status(False, "Autoconf has not rendered this host yet.")


def run_generated(context: Context) -> None:
    from lx_administration import wizard

    wizard.autoconf_offer()


def check_disks(context: Context) -> Status:
    path = SYSTEMS / context.host / "disks.nix"
    if path.is_file() and "/dev/disk/by-id/" in path.read_text():
        return Status(True, str(path))
    if path.exists() or path.is_symlink():
        return Status(False, f"Review {path} by hand. The guide never overwrites an existing disk declaration.")
    return Status(False, f"Declare one fresh UEFI system disk for {context.host} in {path}. No disk writes.")


def run_disks(context: Context) -> None:
    from lx_administration import wizard

    target = SYSTEMS / context.host / "disks.nix"
    if target.exists() or target.is_symlink():
        raise ValueError(f"Review the existing {target} instead of replacing it")
    print(f"Target: {context.host}. This computer: {socket.gethostname()}. Check the serial on the target.")
    print('On a separate target, run: devenv shell luxnix wizard --probe "$HOME/target.json"')
    print("Transfer that report privately. For arrays see docs/storage-arrays.md.")
    answer = ask("Report path, 'here' on the target, or 'manual' for a plain live USB [b = back]: ")
    if answer == "here":
        report = wizard.hw.probe()
    elif answer == "manual":
        print("""On the target console, run:
  test -d /sys/firmware/efi && echo UEFI
  lsblk -b -o PATH,TYPE,TRAN,RM,RO,SERIAL,SIZE,FSTYPE,PTTYPE,MOUNTPOINTS
  ls -l /dev/disk/by-id/
  sudo cat /sys/class/dmi/id/product_uuid
Choose one blank internal disk with no partitions, mounts or signatures. Exclude all USB media.""")
        if ask("Boot mode printed on the target [b = back]: ").upper() != "UEFI":
            raise ValueError("Boot the target in UEFI mode first")
        path = ask("Whole /dev/disk/by-id/ path: ")
        if path.startswith("/dev/disk/by-id/usb-"):
            raise ValueError("Exclude the installer and other USB media")
        serial = ask("Exact disk serial: ")
        size = ask("Disk size in bytes: ")
        try:
            report = wizard.hw.DiskReport(uefi=True, disks=[dict(path=path, serial=serial, size=int(size))])
        except ValueError:
            raise ValueError("Check the whole-disk by-id path, serial and positive byte count") from None
    else:
        path = Path(answer).expanduser()
        if not path.is_absolute():
            raise ValueError("Choose an absolute path to the target JSON report")
        try:
            report = wizard.hw.Hardware.model_validate_json(path.read_bytes())
        except wizard.ValidationError:
            raise ValueError("Invalid or ambiguous target hardware report") from None
    if not report.uefi or not report.disks:
        raise ValueError("No blank UEFI disk candidates. Check target boot mode and docs/hardware-setup.md")
    for number, disk in enumerate(report.disks, 1):
        print(f"  {number}  {disk.label()}")
    choice = "1" if answer == "manual" else ask("System disk number [b = back]: ")
    if not choice.isascii() or not choice.isdigit() or not 1 <= int(choice) <= len(report.disks):
        raise ValueError("Choose a listed disk number")

    def draft():
        return wizard.plan_disks(context.host, report, [int(choice)], 0, {})

    patch = draft()
    spec = None
    if answer == "manual" and os.path.lexists(context.profile):
        raise ValueError(f"Existing profile at {context.profile}. Review it before declaring disks.")
    if answer != "here" and not (context.profile.exists() or context.profile.is_symlink()):
        print(f"Use this disk and the target's DMI UUID to create a private profile at {context.profile}.")
        hint = "required" if answer == "manual" else "Enter to measure later"
        uuid = ask(f"Target /sys/class/dmi/id/product_uuid [{hint}]: ")
        if uuid or answer == "manual":
            if context.profile.resolve().is_relative_to(context.checkout):
                raise ValueError("Keep hardware profiles outside the release checkout")
            disk = report.disks[int(choice) - 1]
            spec = {
                "schema_version": 1, "host": context.host, "checkout": str(context.checkout),
                "hardware_uuid": uuid, "installation": "fresh", "source_retention": "new-disks",
                "disks": [{"path": disk.path, "serial": disk.serial, "size_bytes": disk.size}],
            }
            fresh_install.validate_profile(spec)
    if wizard.apply_reviewed(patch, lambda: patch == draft()) and spec:
        fresh_install.write_profile(context.profile, spec)
        context.record(profile=str(context.profile))


def check_credentials(context: Context) -> Status:
    """Presence only: validating the pair needs the vault key and its own command."""
    name = f"admin@{context.host}"
    directory = VAULT.expanduser() / "secrets/password/local" / name
    if all((directory / f"{name}_{kind}").is_file() for kind in ("password", "password_hash")):
        return Status(True, "Administrator pair found. `validate-admin-passwords` checks that it matches.")
    return Status(
        False,
        "Set up the local Ansible Vault on the trusted controller for managed installation. "
        "Press Enter there to run vault-bootstrap (~/.lxv, master key ~/.lxv.key). "
        "Press s to set the first admin password in the live installer or use another controller. "
        "See docs/vault-setup.md.",
    )


def run_credentials(context: Context) -> None:
    from lx_administration import wizard

    addresses, _ = wizard.parse_inventory(wizard.HOSTS)
    # An unregistered controller is the first machine setting up itself.
    known = socket.gethostname().split(".", 1)[0] in addresses
    print("This synchronizes the whole inventory into the local vault, not just this host.")
    wizard.run_stage(["bootstrap", *([] if known else ["--local-hostname", context.host])])


def check_release(context: Context) -> Status:
    try:
        source = context.release()
    except migration.MigrationError as error:
        fix = f" {error.fix}" if error.fix else ""
        return Status(False, f"{error}.{fix} Review git status --short and commit the new host and generated files.")
    return Status(True, f"clean at {source['revision'][:12]}")


def check_evaluated(context: Context) -> Status:
    if context.load().get("evaluated") == context.release():
        return Status(True, "This release evaluates and fits the fresh installer.")
    return Status(False, "Evaluate this release before touching the target. No build, no changes.")


def run_evaluated(context: Context) -> None:
    source = context.release()
    attribute = f".#nixosConfigurations.{context.host}.config.system.build.toplevel.drvPath"
    # Show Nix diagnostics here; the shared evaluator keeps them private.
    subprocess.run(["nix", "eval", "--no-update-lock-file", attribute], check=True)
    fresh_install.validate_config(migration.evaluate(context.checkout, context.host))
    if context.release() != source:
        raise migration.MigrationError("Release changed during evaluation")
    context.record(evaluated=source)


def read_profile(context: Context, path: Path) -> dict:
    spec = fresh_install.read_profile(path)
    if spec["host"] != context.host:
        raise migration.MigrationError(f"{path} belongs to {spec['host']}, not {context.host}")
    if Path(spec["checkout"]) != context.checkout:
        raise migration.MigrationError(
            f"{path} names checkout {spec['checkout']}",
            fix=f"set checkout to {context.checkout} once both hold the same reviewed revision",
        )
    return spec


def check_profile(context: Context) -> Status:
    if not context.profile.exists():
        return Status(False, f"No hardware profile at {context.profile}.")
    try:
        spec = read_profile(context, context.profile)
    except (ValueError, KeyError, OSError) as error:
        fix = getattr(error, "fix", None)
        return Status(False, f"{error}." + (f" Fix: {fix}." if fix else ""))
    disks = ", ".join(f"{d['serial']} ({d['size_bytes'] / 1024**3:.0f} GiB)" for d in spec["disks"])
    return Status(True, f"{context.profile}, {spec['installation']}: {disks}. Compare with the hardware record.")


def hardware_uuid() -> str:
    try:
        return migration.DMI_UUID.read_text().strip()
    except PermissionError:
        print("Reading the hardware UUID needs administrator access.")
        result = subprocess.run(
            ["sudo", "--", "cat", str(migration.DMI_UUID)], check=True, text=True, stdout=subprocess.PIPE
        )
        return result.stdout.strip()


def run_profile(context: Context) -> None:
    print(f"\nThe profile must be measured on {context.host} itself. This computer is {socket.gethostname()}.")
    print("  1  This is the target, its disks are new and empty")
    print("  2  This is the target, erasing its existing contents was already approved")
    print("  3  Use a profile measured on the target")
    while (choice := ask("Choose 1, 2 or 3 [b = back]: ")) not in {"1", "2", "3"}:
        print("No profile created.")
    if choice == "3":
        path = Path(ask("Absolute profile path [b = back]: ")).expanduser()
        if not path.is_absolute():
            raise ValueError("Use an absolute profile path")
        read_profile(context, path)
        context.profile = path
        context.record(profile=str(path))
        return
    if context.profile.exists():
        raise migration.MigrationError(
            f"{context.profile} already exists and is never overwritten",
            fix="move it aside, or choose 3 with another path",
        )
    mode = "--new-disks" if choice == "1" else "--discard-approved"
    fresh_install.profile_main(
        [context.host, mode, "--hardware-uuid", hardware_uuid(), "--output", str(context.profile)]
    )


def current_bundle(context: Context) -> Path | None:
    """The bundle for exactly this release and profile, while the store keeps it."""
    saved = context.load()
    bundle = saved.get("bundle")
    if not isinstance(bundle, str) or not bundle.startswith("/nix/store/"):
        return None
    if saved.get("build_input") != context.build_input() or not (Path(bundle) / "bin/luxnix-install").is_file():
        return None
    return Path(bundle)


def require_bundle(context: Context) -> Path:
    bundle = current_bundle(context)
    if bundle is None:
        raise migration.MigrationError("Build the installer for this release and profile first")
    return bundle


def check_bundle(context: Context) -> Status:
    bundle = current_bundle(context)
    if bundle is not None:
        return Status(True, str(bundle))
    return Status(False, "Build the installer for this release and profile. This can take long and erases nothing.")


def run_bundle(context: Context) -> None:
    build_input = context.build_input()
    bundle = fresh_install.prepare(context.profile)
    if context.build_input() != build_input:
        raise migration.MigrationError("Release or profile changed during the build; build again")
    context.record(bundle=bundle, build_input=build_input)


def current_export(context: Context, bundle: Path | None) -> dict:
    saved = context.load().get("export")
    if bundle is None or not isinstance(saved, dict) or saved.get("bundle") != str(bundle):
        return {}
    if "iso" in saved:
        image = saved["iso"]
        if not isinstance(image, str) or not re.fullmatch(r"/nix/store/[\w.-]+/iso/[\w.-]+\.iso", image):
            return {}
        if not Path(image).is_file():
            return {}
    return saved


def check_export(context: Context) -> Status:
    saved = current_export(context, current_bundle(context))
    if "iso" in saved:
        return Status(True, f"Installer ISO: {saved['iso']}")
    if "cache" in saved:
        return Status(True, f"Copied to {saved['cache']}. Compare the path list on the installer.")
    return Status(False, "Build a bootable ISO, export a cache for a separate NixOS USB, or skip if already on target.")


def closure(*store: str, bundle: Path) -> set[str]:
    return set(migration.run("nix", "path-info", *store, "--recursive", str(bundle), timeout=600).splitlines())


def run_iso(context: Context) -> None:
    bundle = require_bundle(context)
    image = fresh_install.prepare_iso(context.profile)
    if require_bundle(context) != bundle:
        raise migration.MigrationError("Release or profile changed during the ISO build")
    context.record(export={"bundle": str(bundle), "iso": str(image)})


def run_export(context: Context) -> None:
    bundle = require_bundle(context)
    mount = Path(ask("Mounted cache media, absolute path [b = back]: "))
    if not mount.is_absolute() or mount.resolve() != mount or not mount.is_mount() or mount == Path("/"):
        raise ValueError("Choose the mount point of separate media, as shown by findmnt")
    if not re.fullmatch(r"(/[A-Za-z0-9._-]+)+", str(mount)):
        raise ValueError("Mount the media at a path without spaces or special characters")
    if mount.stat().st_dev in {Path("/").stat().st_dev, Path("/nix/store").stat().st_dev}:
        raise ValueError("Choose media separate from this system")
    destination = mount / CACHE
    if destination.is_symlink() or destination.is_mount():
        raise ValueError("The cache must be a directory on the selected media")
    cache = f"file://{destination}"
    subprocess.run(["nix", "copy", "--to", cache, str(bundle)], check=True)
    if closure("--store", cache, bundle=bundle) != closure(bundle=bundle):
        raise migration.MigrationError("The copied path list differs from this installer. Do not use this media")
    subprocess.run(["sync", "-f", str(mount)], check=True)
    context.record(export={"bundle": str(bundle), "cache": str(destination)})


ISO_STEP = Step("iso", "Build bootable ISO", check_export, run_iso)
EXPORT_STEP = Step("export", "Export the installer cache", check_export, run_export, optional=True)


STEPS = (
    Step("generate", "Render the system with Autoconf", check_generated, run_generated),
    Step("disks", "Declare the target disks", check_disks, run_disks),
    Step("credentials", "Prepare administrator credentials", check_credentials, run_credentials, optional=True),
    Step("release", "Review and commit the release", check_release),
    Step("evaluate", "Evaluate the host", check_evaluated, run_evaluated),
    Step("profile", "Measure the target hardware", check_profile, run_profile),
    Step("build", "Build the installer", check_bundle, run_bundle),
    EXPORT_STEP,
)


def survey(context: Context, *, details: bool = False) -> tuple[Step | None, Status]:
    """Show progress up to the first open step; later steps depend on it."""
    print(f"\n{context.host} · controller preparation · {context.checkout}")
    current, found = None, Status(True, "")
    for step in STEPS:
        if current is not None:
            print(f"  ·  {step.label}")
            continue
        status = step.check(context)
        if status.done:
            print(f"  ✓  {step.label}")
            if details:
                print(f"     {status.note}")
        elif step.optional and (step.key in context.skipped or (details and step.key == "credentials")):
            print(f"  -  {step.label} (optional)")
            if details:
                print("     You can set the administrator password in the live installer.")
        else:
            current, found = step, status
            print(f"  →  {step.label}")
    return current, found


def handoff(context: Context) -> None:
    """Everything left happens in the installer, which alone may erase disks."""
    bundle = require_bundle(context)
    installer = f"{bundle}/bin/luxnix-install"
    export = current_export(context, bundle)
    if "iso" in export:
        fresh_install.describe_iso(Path(export["iso"]))
    elif "cache" in export:
        print(f"""
The exported cache is data. Boot the target from a trusted NixOS USB in UEFI mode.
In a live root shell, set media to the cache drive's absolute mount point outside /mnt.
  nix --extra-experimental-features nix-command copy --from "file://${{media:?Set media}}/{CACHE}" {bundle}
  nix-store -qR {bundle} | LC_ALL=C sort
Compare the sorted paths with the same query on the controller.
Stop on any trust error or mismatch. Never disable signature checks.""")
    print("\nController build complete. The target has not been installed by this guide.")
    print("Stage these files on independent encrypted media under /custody/credentials.")
    subprocess.run([installer, "--list-credentials"], check=True)
    live = "luxnix-install" if "iso" in export else installer
    print(f"""
For a new admin password, leave all identified admin hash paths absent. Stage every other required file.
Import the password you choose into the controller vault before syncing secrets. See docs/admin-passwords.md.

On {context.host}, start the live console wizard:
  sudo {live} --guide
It checks hardware and media. Typed approval then ERASES the listed disks.
After an interruption, supply the original journal. The wizard detects recovery automatically.
For manual recovery, use --resume alone before --resume --apply. Never repeat formatting.
Details: docs/boot-storage-quickstart.md#live-installation-wizard

After the first cold boot, on {context.host}: devenv shell luxnix inspect {context.host}
For remote access, read the SSH registration steps on the controller:
  devenv shell luxnix wizard --guide {context.host}""")


def perform(context: Context, step: Step) -> None:
    """Report a stopped step and return to the overview, which checks it again."""
    if step.run is None:
        return
    try:
        step.run(context)
    except Back:
        print("Nothing started.")
    except SystemExit as stop:
        if stop.code:
            print("The step stopped. Review the message above.")
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        reason = "A command failed. Review its output above." if isinstance(
            error, subprocess.CalledProcessError
        ) else str(error)
        print(f"\nSTOPPED: {reason}")
        if fix := getattr(error, "fix", None):
            print(f"Next: {fix}")


def show_all(context: Context, current: Step | None) -> None:
    """Repeat a finished step, for example after editing inventory."""
    reached = STEPS if current is None else STEPS[: STEPS.index(current) + 1]
    for number, step in enumerate(reached, 1):
        status = step.check(context)
        print(f"  {number}  {step.label}\n     {status.note}")
    try:
        answer = ask("Repeat a step by number, or Enter to go back: ")
    except Back:
        return
    if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(reached):
        step = reached[int(answer) - 1]
        if step.run is None:
            print("This step is done by hand. Follow the note above.")
        perform(context, step)
    elif answer:
        print("Choose a listed number.")


def drive(context: Context) -> None:
    while True:
        step, status = survey(context)
        if step is None:
            handoff(context)
            answer = input("[Enter] finish   [i] build ISO   [e] export cache   [o] review steps  ").strip().lower()
            if not answer or answer in QUIT:
                return
            if answer == "o":
                show_all(context, None)
                continue
            if answer not in {"i", "e"}:
                print("Choose a listed option.")
                continue
            perform(context, ISO_STEP if answer == "i" else EXPORT_STEP)
            continue
        print(f"\n{status.note}")
        enter = "[Enter] check again" if step.run is None else f"[Enter] {step.label.lower()}"
        skip = "   [s] skip for now" if step.optional else ""
        image = "   [i] build bootable ISO" if step.key == "export" else ""
        answer = input(f"{enter}{image}{skip}   [o] all steps   [q] quit: ").strip().lower()
        if answer in QUIT:
            return
        if answer == "o":
            show_all(context, step)
        elif answer == "i" and step.key == "export":
            perform(context, ISO_STEP)
        elif answer == "s" and step.optional:
            context.skipped.add(step.key)
        elif answer:
            print("Use one of the listed keys. Nothing started.")
        else:
            perform(context, step)


def choose_host(hosts: list[str]) -> str | None:
    for number, host in enumerate(hosts, 1):
        print(f"  {number:>2}  {host}")
    print("   +  Register a new machine")
    while True:
        answer = ask("Fresh installation · name, number or + [q = quit]: ")
        if answer == "+":
            return None
        if answer in hosts:
            return answer
        if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(hosts):
            return hosts[int(answer) - 1]
        print("Choose a listed machine or + to register one.")


def main(argv: list[str]) -> None:
    from lx_administration import cli, wizard
    from lx_administration.storage import boot_setup

    parser = argparse.ArgumentParser(
        prog="luxnix wizard continue",
        description="Resume a fresh installation at its next open step. Stops before any disk erasure.",
    )
    parser.add_argument("host", nargs="?", help="Inventory hostname (default: choose from a list)")
    parser.add_argument("--profile", type=Path, help="Hardware profile (default: last used, then $HOME/HOST.yml)")
    parser.add_argument("--status", action="store_true", help="Report saved preparation evidence for HOST")
    args = parser.parse_args(argv)
    if args.status and not args.host:
        parser.error("--status requires a registered host")
    if not args.status and not sys.stdin.isatty():
        parser.error("Use an interactive terminal or run luxnix wizard continue HOST --status")
    print(LX_ROOT_GUIDANCE)
    try:
        addresses, _ = wizard.parse_inventory(wizard.HOSTS)
        hosts = sorted(h for h in addresses if wizard.HOST_PATTERN.fullmatch(h))
        host = args.host or choose_host(hosts)
        if host is None:
            if args.profile:
                parser.error("Register the machine before specifying a profile")
            wizard.main(["--apply"], registering=True)
            return
        if host not in hosts:
            parser.error(f"{host} is not in the inventory. Define it first with luxnix wizard --apply")
        context = Context(host, Path.cwd(), Path.home() / f"{host}.yml")
        profile = args.profile or context.load().get("profile")
        if profile:
            context.profile = Path(profile).expanduser().absolute()
        if args.status:
            step, status = survey(context, details=True)
            if step:
                print(f"Next: {status.note}")
            else:
                print("Controller preparation complete. Verify media and run the live installer on the target.")
            print(f"Continue in a terminal: devenv shell luxnix wizard continue {host}")
            return
        if is_target(host) and boot_setup.live_root_is_luks2():
            print(f"{host} is this computer and its root is already encrypted. A fresh installation would erase it.")
            if wizard.confirm("Inspect the encrypted storage instead?"):
                cli.main(["inspect", host])
            return
        drive(context)
    except (Back, EOFError, KeyboardInterrupt):
        pass
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"\nSTOPPED: {error}\nNext: {getattr(error, 'fix', None) or 'fix this and run it again'}\n")
    print("Resume preparation with devenv shell luxnix install.", file=sys.stderr)
