"""Guarded, local boot-storage migration evidence and install-only workflow.

Never partitions, formats, restores application data, creates volume keys,
activates, or reboots.
Human attestations are named as such; they are not automated restore proof.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import uuid

import yaml

from lx_administration.secret_storage import encrypted_storage, filesystem_devices
from lx_administration.storage import migration_lifecycle as lifecycle
from lx_administration.storage.cutover import atomic_json

# Human checks per stage: only decisions the tooling cannot measure. Everything
# measurable (secret preflight, disk identity, boot contract, password receipt,
# consolidation, booted system, mounts, failed units) is an automated gate.
# Console access and the installer seeing the drives are proven by booting the
# RAM environment itself. Fresh installation owns its own admission contract.
STAGES = {
    "recovery": (
        "in_place_backup_acknowledged",
        "plaintext_remnants_reviewed",
    ),
    "prepared": (),
    "acceptance": (),
    "install-recovery": ("partial_install_reviewed", "safe_to_retry_install_only"),
}
ORDER = ("recovery", "prepared")

# Per-host admission (boot_storage.hosts.<host>.admission); defaults keep the
# fleet contract above.
ADMISSION_DEFAULTS = {
    "backup": "any",
    "recovery_usb_boots": "not-required",
    "staged_boot": "advisory",
    "first_cold_boot": "any",
}
ADMISSION_VALUES = {
    "backup": {"any", "restore-tested"},
    "recovery_usb_boots": {"not-required", "both"},
    "staged_boot": {"advisory", "required"},
    "first_cold_boot": {"any", "console"},
}
# (setting, value) -> (stage, additional human checks)
ADMISSION_CHECKS = {
    ("recovery_usb_boots", "both"): (
        "recovery",
        ("luxnix_recovery_usb_booted", "minimal_usb_booted"),
    ),
    ("first_cold_boot", "console"): ("acceptance", ("first_cold_boot_attended",)),
}
ALL_CHECKS = frozenset(
    [c for checks in STAGES.values() for c in checks]
    + [c for _, checks in ADMISSION_CHECKS.values() for c in checks]
)

MAX_AGE = 24 * 60 * 60
ATTESTATION_KINDS = frozenset({"human-attestation", "automated-check"})
AUTOMATED_ASSESSOR = "luxnix automated checks"
DMI_UUID = Path("/sys/class/dmi/id/product_uuid")
INSTALL_LOCK = Path("/run/lock/luxnix-boot-install.lock")
_state_locks: ContextVar[tuple[tuple[tuple[int, int], int], ...]] = ContextVar(
    "state_locks", default=()
)
HOST = re.compile(r"[a-z][a-z0-9-]{0,62}")
CLOSURE = re.compile(r"/nix/store/[a-z0-9]{32}-nixos-system-[^/]+")
PREFLIGHT_RECEIPT = "secret-preflight.json"
RECOVERY_CHECKS = "recovery-checks.json"


STATUS_COMMAND = "devenv shell luxnix status"
PREFLIGHT_FIX = "devenv shell luxnix migrate  (reruns the secret preflight)"
TERMINAL_FIX = (
    "open a terminal window on this machine and run the command there directly, "
    "not through a pipe, script or task runner"
)


class MigrationError(ValueError):
    """A stop; `fix` names the one thing that resolves it, when that is known."""

    def __init__(self, message: str, *, fix: str | None = None) -> None:
        super().__init__(message)
        self.fix = fix


class Stopped(Exception):
    """The operator paused or must act first; this is not a failure."""


def explain_stop(error: BaseException, *, retry: str | None = None) -> str:
    """Every stop says what happened, what is kept, and the next thing to run."""
    fix = getattr(error, "fix", None) or retry or (
        f"run {STATUS_COMMAND} to read the saved progress, then use "
        "`devenv shell luxnix migrate` to continue from the installed system"
    )
    reason = str(error) or "The terminal closed or the command was interrupted."
    if isinstance(error, subprocess.CalledProcessError):
        reason = "A system command failed. Use the error printed above to fix the cause."
    return (
        f"\nSTOPPED: {reason}\n"
        "Keep the recovery drive connected and retain its saved progress and backups.\n"
        f"Next: {fix}\n"
    )


# Receipt item states that let a preflight pass; written and verified from this one set.
PREFLIGHT_PASSING = frozenset({"verified", "accepted-absent", "salt-regenerated"})


def run(*args: str, timeout: int = 120) -> str:
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        # Never relay subprocess diagnostics which may include private metadata.
        raise MigrationError(
            f"{Path(args[0]).name} failed (exit {result.returncode}); no next "
            f"step was started"
        )
    return result.stdout.strip()


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def file_digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def exact_keys(value: dict, keys: set[str], name: str) -> None:
    if not isinstance(value, dict) or set(value) != keys:
        raise MigrationError(f"{name} has missing or unknown fields")


INSTALLER_ROOT_FILESYSTEMS = {"tmpfs", "overlay", "squashfs"}
SOURCES = "sources"


def installer_environment() -> bool:
    """Root in a RAM installer, where the installed system's users do not run.

    The host stage creates state as the operator; the installer stage runs as
    root. No process can act as that operator inside the RAM environment.
    """
    if os.geteuid() != 0:
        return False
    try:
        return mount_record("/")["fstype"] in INSTALLER_ROOT_FILESYSTEMS
    except (MigrationError, OSError, ValueError, subprocess.SubprocessError):
        return False


def trusted_owner(uid: int) -> bool:
    return uid == os.geteuid() or installer_environment()


def private_path(path: Path, *, directory: bool = False) -> None:
    """Require an operator-owned private path; tighten read-only exposure in place.

    Group or other read/execute bits are removed, because that only narrows access.
    Write access by others, foreign ownership and writable parents are refused:
    another user could have changed the content, so it needs human review.
    """
    if not path.is_absolute() or path.resolve() != path:
        raise MigrationError(
            f"Use an absolute private path without symbolic links: {path}"
        )
    for parent in path.parents:
        if parent.stat().st_mode & 0o022:
            raise MigrationError(
                f"{parent} is writable by group or others, so {path} cannot be "
                "trusted. Restrict it (chmod go-w) or move the state elsewhere"
            )
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode):
        raise MigrationError(
            f"{path} must be a {'directory' if directory else 'regular file'}"
        )
    if not trusted_owner(info.st_uid):
        raise MigrationError(
            f"{path} is owned by uid {info.st_uid}, not the current operator "
            f"(uid {os.geteuid()}). It was probably created as another user, for "
            "example with sudo. Confirm its content is yours before changing its "
            "owner; on FAT/exFAT media ownership cannot be stored at all"
        )
    mode = stat.S_IMODE(info.st_mode)
    if mode & 0o022:
        raise MigrationError(
            f"{path} is writable by group or others (mode {mode:04o}), so another "
            "user may have changed it. Review its content, then run: "
            f"chmod go-rwx {path}"
        )
    if mode & 0o077:
        tightened = mode & ~0o077
        flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if directory else 0)
        fd = os.open(path, flags)
        try:
            opened = os.fstat(fd)
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise MigrationError(f"{path} changed while it was being checked")
            os.fchmod(fd, tightened)
            if stat.S_IMODE(os.fstat(fd).st_mode) & 0o077:
                raise MigrationError(
                    f"{path} cannot be made private: its filesystem does not store "
                    "permissions (for example FAT or exFAT). Use ext4 or Btrfs "
                    "recovery media"
                )
        finally:
            os.close(fd)
        print(f"Restricted {path} from {mode:04o} to {tightened:04o}", file=sys.stderr)


@contextmanager
def state_lock(state: Path):
    """Serialize state replacement with execution on an inode never renamed.

    The private parent directory is deliberately shared by sibling host states.
    Opening it creates no lockfile, including for read-only inspection.
    """
    private_path(state.parent, directory=True)
    fd = os.open(state.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    token = None
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISDIR(info.st_mode)
            or not trusted_owner(info.st_uid)
            or info.st_mode & 0o022
        ):
            raise MigrationError("Unsafe state parent lock")
        identity = (info.st_dev, info.st_ino)
        held = dict(_state_locks.get()).get(identity)
        if held is not None:
            yield held
            return
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise MigrationError(
                "Another operation is using this recovery location; "
                "wait for it to finish"
            ) from error
        token = _state_locks.set((*_state_locks.get(), (identity, fd)))
        yield fd
    finally:
        if token is not None:
            _state_locks.reset(token)
        os.close(fd)


@contextmanager
def locked_state(state: Path, *, create: bool = False):
    with state_lock(state) as stable_lock:
        with _locked_state(state, create=create):
            yield stable_lock


@contextmanager
def _locked_state(state: Path, *, create: bool = False):
    if create and not state.exists():
        private_path(state.parent, directory=True)
        state.mkdir(mode=0o700)
    private_path(state, directory=True)
    fd = os.open(
        state / ".lock",
        os.O_RDWR | (os.O_CREAT if create else 0) | os.O_NOFOLLOW,
        0o600,
    )
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or not trusted_owner(info.st_uid)
            or info.st_mode & 0o077
        ):
            raise MigrationError("Unsafe operation lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise MigrationError(
                "Another operation is using this plan; wait for it to finish"
            ) from error
        yield
    finally:
        os.close(fd)


def source_identity(checkout: Path) -> dict:
    if (
        not checkout.is_absolute()
        or checkout.resolve() != checkout
        or checkout == Path("/tmp")
        or Path("/tmp") in checkout.parents
    ):
        raise MigrationError(
            "Use a durable reviewed checkout outside /tmp without symbolic links"
        )
    git = ["git", "-C", str(checkout)]
    if installer_environment():
        # Root in the RAM installer reads the operator's copy; its identity is
        # compared with the plan below, and that copy is the code that runs.
        git = ["git", "-c", f"safe.directory={checkout}", "-C", str(checkout)]
    if run(*git, "status", "--porcelain", "--untracked-files=normal"):
        raise MigrationError(
            "The release checkout has uncommitted changes; review and retain "
            "a clean release first",
            fix=f"git -C {checkout} status  (commit or stash the changes, then rerun)",
        )
    return {
        "revision": run(*git, "rev-parse", "HEAD"),
        "lock_sha256": file_digest(checkout / "flake.lock"),
    }


def source_copy(state: Path, plan: dict) -> Path:
    """Where the plan's exact source waits for the RAM migration environment."""
    return state.parent / SOURCES / plan["source"]["revision"]


def plan_checkout(state: Path, plan: dict) -> Path:
    """The checkout this stage verifies: the copy, when the original is not here."""
    checkout = Path(plan["spec"]["checkout"])
    if installer_environment() and not checkout.exists():
        return source_copy(state, plan)
    return checkout


def publish_source(state: Path, plan: dict) -> Path:
    """Keep the plan's exact source beside its state on the recovery drive.

    The RAM migration environment cannot see the installed checkout before the
    root is converted, so it verifies and runs this copy. Safe to repeat.
    """
    target = source_copy(state, plan)
    if target.exists():
        private_path(target, directory=True)
        if source_identity(target) != plan["source"]:
            raise MigrationError(
                f"{target} does not match this plan's source; move it aside for "
                "review, then rerun"
            )
        return target
    root = target.parent
    if not root.exists():
        root.mkdir(mode=0o700)
    private_path(root, directory=True)
    partial = root / f".{target.name}.partial-{os.getpid()}"
    try:
        run(
            "git",
            "clone",
            "--quiet",
            "--depth",
            "1",
            f"file://{plan['spec']['checkout']}",
            str(partial),
            timeout=1800,
        )
        partial.chmod(0o700)
        if source_identity(partial) != plan["source"]:
            raise MigrationError(
                "The copied source does not match the plan; the checkout moved "
                "while it was copied",
                fix=f"git -C {plan['spec']['checkout']} checkout "
                f"{plan['source']['revision']}, then rerun",
            )
        partial.rename(target)
    except BaseException:
        subprocess.run(["rm", "-rf", "--one-file-system", str(partial)], check=False)
        raise
    print(f"Saved this plan's source for the migration environment: {target}")
    return target


def migration_target(checkout: Path, host: str) -> str:
    """Name the encrypted target; the host may still deploy its plaintext layout."""
    return (
        f"let f = builtins.getFlake {json.dumps('git+file://' + str(checkout))}; "
        f"in f.nixosConfigurations.{host}.extendModules {{ modules = [ {{ "
        "luxnix.storage.operatorUnlocked.layout = "
        'f.inputs.nixpkgs.lib.mkForce "boot-luks"; } ]; }'
    )


def evaluate(checkout: Path, host: str) -> dict:
    expression = """let c = (TARGET).config;
    in { host = c.networking.hostName;
      layout = c.luxnix.storage.operatorUnlocked.layout;
      enabled = c.luxnix.storage.operatorUnlocked.enable;
      closure = builtins.toString c.system.build.toplevel;
      disks = builtins.mapAttrs (_: d: d.device) c.disko.devices.disk;
      # Only Disko-owned filesystems belong to the installation target. External
      # noauto backup mounts stay configured but are never installed or encrypted.
      mounts = builtins.mapAttrs
        (_: v: { inherit (v) device fsType options; })
        (builtins.listToAttrs (map (name: { inherit name; value = c.fileSystems.${name}; })
          (builtins.filter (name: let v = c.fileSystems.${name}; in
            !(builtins.elem "noauto" v.options && builtins.elem "nofail" v.options))
            (builtins.attrNames c.fileSystems))));
      crypttab = c.environment.etc.crypttab.text or "";
      deferred_protected =
        !c.luxnix.storage.operatorUnlocked.autoStartProtectedServices;
      protected_mounts = (map (v: v.mountPoint)
        (builtins.attrValues c.luxnix.storage.operatorUnlocked.volumes))
        ++ builtins.attrNames c.luxnix.storage.operatorUnlocked.bindMounts;
      secure_boot = c.system.boot.secureBoot;
      remote_unlock = c.luxnix.storage.operatorUnlocked.remoteUnlock;
      admin = let name = c.user.admin.name; u = c.users.users.${name}; in {
        inherit name; hash_file = u.hashedPasswordFile;
        source = c.luxnix.storage.operatorUnlocked.migration
          .accountHashes.${u.hashedPasswordFile} or null;
        keys = u.openssh.authorizedKeys.keys;
        wheel = builtins.elem "wheel" u.extraGroups;
        normal = u.isNormalUser;
      };
      secret_contract = let
        l = c.services.luxnix.lxAnnotateLocal;
        vault = c.luxnix.vault.dir;
        item = kind: id: path: { inherit kind id path; };
        key = item "key";
        data = item "data";
        users = c.users.users;
        env = l.runtime.extraEnvironment;
        hub = c.services.luxnix.hubStorage.node;
        recipients = prefix: files: map
          (path: data "${prefix}-${baseNameOf path}" path) files;
      in {
        vault_server = c.luxnix.vault.server.enable;
        openbao = c.luxnix.openbao.enable;
        identity_directory = if l.enable then vault else null;
        identity_replica = if l.enable
          then "${l.runtime.encryptedDataDir}/.identity-salt-recovery" else null;
        items = builtins.filter (i: i.path != null) ([
          (item "account" "admin-password-hash"
            users.${c.user.admin.name}.hashedPasswordFile)
        ] ++ (if c.user.client.enable then [
          (item "account" "client-password-hash"
            users.${c.user.client.name}.hashedPasswordFile)
        ] else [ ]) ++ (if l.enable then [
          (data "lx-annotate-master-key" l.runtime.masterKeyFile)
          (data "master-keyring" (env.LX_ANNOTATE_MASTER_KEYRING_FILE or null))
          (data "identity-salt-keyring" l.django.identitySaltKeyringFile)
          (data "identity-salt-file" l.django.identitySaltFile)
          (data "identity-active" "${vault}/lx_annotate_identity_active")
          (data "identity-legacy-default"
            "${vault}/lx_annotate_identity_legacy_default")
          (data "identity-salt-recovery" "/var/lib/lx-annotate-identity-salts")
          (key "django-secret-key" "${vault}/django_secret_key")
        ] ++ (if l.hub.transferApi.enable then
          recipients "hub-recipient" l.hub.transferApi.recipientPrivateKeyFiles
        else [ ]) else [ ]) ++ (if hub.enable then
          recipients "hub-storage-recipient" hub.recipientPrivateIdentityFiles
        else [ ]) ++ (if builtins.attrNames c.sops.secrets != [ ] then
          [ (key "sops-age-key" c.sops.age.keyFile) ]
          ++ map (path: key "sops-ssh-identity-${baseNameOf path}" path)
            c.sops.age.sshKeyPaths
        else [ ]) ++ (if builtins.attrNames c.services.openvpn.servers != [ ] then [
          (key "openvpn-client-key" "/etc/openvpn/key.key")
          (key "openvpn-client-certificate" "/etc/openvpn/crt.crt")
          (key "openvpn-tls-auth" "/etc/openvpn/tls.pem")
          (key "openvpn-ca" "/etc/openvpn/ca.pem")
        ] else [ ]));
      };
      in_place = let
        o = c.luxnix.storage.operatorUnlocked;
        partitions = builtins.concatMap
          (d: builtins.attrValues (d.content.partitions or { }))
          (builtins.attrValues c.disko.devices.disk);
        luks = builtins.filter
          (p: (p.content or null) != null && p.content.type == "luks") partitions;
        isSwap = p: (p.content.content or null) != null
          && p.content.content.type == "swap";
        names = builtins.attrNames o.volumes;
      in {
        root_device = c.boot.initrd.luks.devices.cryptroot.device;
        root_fs_type = c.fileSystems."/".fsType;
        arrays = builtins.attrNames (c.disko.devices.mdadm or { });
        swap_partitions = map (p: p.device) (builtins.filter isSwap luks);
        other_encrypted = map (p: p.content.name) (builtins.filter
          (p: !isSwap p && !p.content.initrdUnlock) luks);
        secondary = map (p: {
          inherit (p.content) name;
          device = p.device;
          fs_type = if p.content.content == null then null else p.content.content.type;
        }) (builtins.filter (p: !isSwap p && !p.content.initrdUnlock) luks);
        containers = map (name: {
          inherit name;
          inherit (o.volumes.${name}) container mountPoint fsType;
        }) (builtins.filter (name: o.volumes.${name}.container != null) names);
        binds = o.bindMounts;
      };
      failures = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
    }""".replace("TARGET", migration_target(checkout, host))
    result = json.loads(
        run(
            "nix",
            "eval",
            "--no-update-lock-file",
            "--impure",
            "--json",
            "--expr",
            expression,
            timeout=600,
        )
    )
    if (
        result["host"] != host
        or not result["enabled"]
        or result["layout"] != "boot-luks"
        or result["failures"]
    ):
        raise MigrationError(
            "The reviewed host must evaluate without assertions and select "
            "boot-luks; legacy maintenance is a separate workflow",
            fix="select boot-luks in the host inventory, regenerate with Autoconf, "
            "and resolve every assertion of the host's evaluation "
            "(docs/boot-storage-migration.md#selecting-a-host-for-migration)",
        )
    if not CLOSURE.fullmatch(result["closure"]):
        raise MigrationError("Unexpected system closure path")
    return result


def boot_verify_root() -> None:
    """Refuse to act unless the running root really is the encrypted mapping."""
    from lx_administration.storage import boot

    boot.verify_mount("/", "/dev/mapper/cryptroot")


def encrypts_in_place(spec: dict) -> bool:
    return spec.get("installation", "migration") == "in-place"


def require_in_place(spec: dict) -> None:
    """Old plans remain readable evidence, but can never authorize erasure."""
    if (
        not isinstance(spec, dict)
        or spec.get("installation") != "in-place"
        or spec.get("source_retention") != "in-place"
        or spec.get("root_encryption", "luks2") != "luks2"
    ):
        raise MigrationError(
            "Only in-place LUKS2 encryption is supported. Destructive installation "
            "plans are retired; preserve their journals and recovery evidence."
        )


def validate_in_place(config: dict) -> None:
    """Refuse a layout this conversion would leave broken instead of guessing."""
    layout = config["in_place"]
    if layout["root_fs_type"] != "btrfs":
        raise MigrationError("In-place encryption supports a Btrfs root only")
    secondary = layout.get("secondary", [])
    if (
        layout["arrays"]
        or set(layout["other_encrypted"]) != {v["name"] for v in secondary}
        or any(v["fs_type"] != "btrfs" for v in secondary)
    ):
        raise MigrationError(
            "In-place encryption converts the Btrfs root and independent Btrfs data "
            "partitions only; this host also declares "
            f"{', '.join(layout['arrays'] + layout['other_encrypted'])}, which it "
            "cannot convert (MD arrays, multi-member Btrfs or other filesystems)",
            fix="declare each data disk as one independent Btrfs partition in the "
            "host's disks.nix, or keep the host on legacy-containers "
            "(docs/boot-storage-migration.md#selecting-a-host-for-migration)",
        )


def stage_order(plan: dict) -> tuple[str, ...]:
    require_in_place(plan["spec"])
    return ORDER


def validate_selection(spec: dict, config: dict) -> None:
    if spec.get("root_encryption", "luks2") != "luks2":
        raise MigrationError("New installations require root_encryption: luks2")
    if config.get("layout") != "boot-luks":
        raise MigrationError(
            "Root encryption selection differs from the reviewed host; "
            "create a matching explicit plan"
        )


def validate_spec(spec: dict) -> None:
    optional = (
        set(spec) & {"root_encryption", "installation", "admission"}
        if isinstance(spec, dict)
        else set()
    )
    exact_keys(
        spec,
        {
            "schema_version",
            "host",
            "checkout",
            "hardware_uuid",
            "source_retention",
            "disks",
        }
        | optional,
        "Operator specification",
    )
    if (
        spec["schema_version"] != 1
        or not isinstance(spec["host"], str)
        or not HOST.fullmatch(spec["host"])
    ):
        raise MigrationError("Unsupported specification version or host name")
    if spec.get("root_encryption", "luks2") != "luks2":
        raise MigrationError("New installations require root_encryption: luks2")
    if spec.get("installation", "migration") not in {
        "in-place",
        "migration",
        "fresh",
        "disposable",
    }:
        raise MigrationError(
            "Select installation: in-place, migration, fresh or disposable"
        )
    retention = {
        "in-place": {"in-place"},
        "migration": {"old-disks", "whole-disk-image"},
        "fresh": {"new-disks"},
        "disposable": {"discard-approved"},
    }[spec.get("installation", "migration")]
    if spec["source_retention"] not in retention:
        raise MigrationError(
            "In-place requires in-place; fresh requires new-disks; disposable "
            "requires discard-approved; migration requires old-disks or "
            "whole-disk-image"
        )
    if not isinstance(spec["hardware_uuid"], str) or not re.fullmatch(
        r"[a-fA-F0-9-]{36}", spec["hardware_uuid"]
    ):
        raise MigrationError(
            "Record the target hardware DMI UUID from its trusted inventory"
        )
    if not isinstance(spec["disks"], list) or not spec["disks"]:
        raise MigrationError("Select the exact target disks")
    for disk in spec["disks"]:
        exact_keys(disk, {"path", "serial", "size_bytes"}, "Disk selection")
        if (
            not isinstance(disk["path"], str)
            or not disk["path"].startswith("/dev/disk/by-id/")
            or "/" in disk["path"].removeprefix("/dev/disk/by-id/")
            or not isinstance(disk["serial"], str)
            or not disk["serial"].strip()
            or type(disk["size_bytes"]) is not int
            or disk["size_bytes"] <= 0
        ):
            raise MigrationError(
                "Every disk needs a stable by-id path, exact serial and byte size"
            )
    if len({d["path"] for d in spec["disks"]}) != len(spec["disks"]) or len(
        {d["serial"] for d in spec["disks"]}
    ) != len(spec["disks"]):
        raise MigrationError("Duplicate target disk identity")
    if "admission" in spec:
        policy = spec["admission"]
        exact_keys(policy, set(ADMISSION_VALUES), "Admission policy")
        if spec.get("installation") != "in-place" or any(
            policy[k] not in values for k, values in ADMISSION_VALUES.items()
        ):
            raise MigrationError("Unsupported admission policy for this host")


def create_plan(spec_path: Path, state: Path) -> dict:
    private_path(spec_path)
    return plan_spec(yaml.safe_load(spec_path.read_text()), state)


def plan_spec(spec: dict, state: Path) -> dict:
    """Plan from validated operator input, with the same private state guards."""
    require_in_place(spec)
    validate_spec(spec)
    with locked_state(state, create=True):
        if (state / "plan.json").exists():
            existing = load_plan(state)
            if existing["spec"] != spec:
                raise MigrationError(
                    "This plan is immutable; use a new private state "
                    "directory for a different target or release"
                )
            verify_source(existing)
            if not (state / "progress.json").exists():
                raise MigrationError(
                    "Plan initialization was interrupted; retain this "
                    "directory and create a new private state directory"
                )
            load_progress(state, existing)
            return existing
        source = source_identity(Path(spec["checkout"]))
        config = evaluate(Path(spec["checkout"]), spec["host"])
        validate_selection(spec, config)
        validate_in_place(config)
        if config["secure_boot"]:
            raise MigrationError(
                "Controller-signed first installation is not supported by "
                "this installer gate; do not disable Secure Boot to bypass it"
            )
        if set(config["disks"].values()) != {d["path"] for d in spec["disks"]}:
            raise MigrationError(
                "Selected disks do not exactly match the evaluated host layout"
            )
        target = migration_target(Path(spec["checkout"]), spec["host"])
        built = run(
            "nix",
            "build",
            "--no-update-lock-file",
            "--no-link",
            "--print-out-paths",
            "--impure",
            "--expr",
            f"({target}).config.system.build.toplevel",
            timeout=3600,
        )
        if (
            built != config["closure"]
            or source_identity(Path(spec["checkout"])) != source
        ):
            raise MigrationError(
                "Release or output changed during build; no plan was published"
            )
        payload = {
            "schema_version": 1,
            "spec": spec,
            "source": source,
            "config": config,
        }
        plan = payload | {"plan_id": digest(payload)}
        atomic_json(state / "plan.json", plan)
        atomic_json(
            state / "progress.json",
            {
                "plan_id": plan["plan_id"],
                "attestations": {},
                "install": {"status": "pending"},
            },
        )
        return plan


def load_plan(state: Path) -> dict:
    private_path(state / "plan.json")
    plan = json.loads((state / "plan.json").read_text())
    exact_keys(plan, {"schema_version", "spec", "source", "config", "plan_id"}, "Plan")
    if plan["schema_version"] != 1 or plan["plan_id"] != digest(
        {k: v for k, v in plan.items() if k != "plan_id"}
    ):
        raise MigrationError("Plan content changed; do not reuse its evidence")
    validate_spec(plan["spec"])
    return plan


def load_progress(state: Path, plan: dict) -> dict:
    private_path(state / "progress.json")
    progress = json.loads((state / "progress.json").read_text())
    exact_keys(progress, {"plan_id", "attestations", "install"}, "Progress")
    if progress["plan_id"] != plan["plan_id"] or not isinstance(
        progress["attestations"], dict
    ):
        raise MigrationError("Progress belongs to another plan")
    if progress["install"].get("status") not in {
        "pending",
        "running",
        "interrupted",
        "complete",
    }:
        raise MigrationError("Unknown install state; retain evidence for review")
    return progress


def verify_source(plan: dict, state: Path | None = None) -> None:
    checkout = plan_checkout(state, plan) if state else Path(plan["spec"]["checkout"])
    if source_identity(checkout) != plan["source"]:
        raise MigrationError(
            "The checkout or flake.lock changed after this plan started",
            fix=f"git -C {plan['spec']['checkout']} checkout "
            f"{plan['source']['revision']}  (the plan's revision), then rerun",
        )


def required_checks(stage: str, plan: dict) -> set[str]:
    require_in_place(plan["spec"])
    if stage not in STAGES:
        raise MigrationError("This stage does not apply to in-place preservation")
    checks = set(STAGES[stage])
    policy = admission(plan["spec"])
    for (setting, value), (added_stage, added) in ADMISSION_CHECKS.items():
        if added_stage == stage and policy[setting] == value:
            checks.update(added)
    return checks


def admission(spec: dict) -> dict:
    """The host's admission settings, with fleet defaults for unset ones."""
    return ADMISSION_DEFAULTS | (spec.get("admission") or {})


def require_restore_tested_backup(state: Path, plan: dict, progress: dict) -> None:
    """Refuse conversion without the reviewed, restore-tested backup a host requires."""
    if admission(plan["spec"])["backup"] != "restore-tested":
        return
    outcome = data_recovery(state, plan, progress)["status"]
    if outcome != "restore-tested":
        raise MigrationError(
            f"{plan['spec']['host']} requires an independent, restore-tested data "
            f"backup before conversion; the reviewed backup outcome is {outcome}",
            fix="restore the backup to an isolated target, then rerun the guide "
            "and name that backup with how its restore was tested",
        )


def check_attestation(
    stage: str, plan: dict, progress: dict, *, fresh: bool = True
) -> None:
    require_in_place(plan["spec"])
    record = progress["attestations"].get(stage)
    if not record or record["plan_id"] != plan["plan_id"]:
        raise MigrationError(
            f"Stop: the {stage} step needs a named operator assessment"
        )
    age = time.time() - record["recorded_at"]
    if fresh and not 0 <= age <= MAX_AGE:
        raise MigrationError(
            f"The {stage} assessment is older than 24 hours or has an invalid "
            f"clock; reassess it"
        )
    exact_keys(
        record,
        {"plan_id", "kind", "assessor", "recorded_at", "artifacts", "checks"},
        "Assessment",
    )
    if (
        record["kind"] not in ATTESTATION_KINDS
        or not set(record["checks"]) >= required_checks(stage, plan)
        or not record["artifacts"]
    ):
        raise MigrationError("Invalid assessment record")
    for artifact in record["artifacts"]:
        path = Path(artifact["path"])
        private_path(path)
        if file_digest(path) != artifact["sha256"]:
            raise MigrationError(
                f"The {stage} evidence changed; reassess this step and all "
                f"following steps"
            )
    if stage == "recovery":
        verify_preflight_artifacts(record["artifacts"], plan, fresh=fresh)


def secret_contract(plan: dict) -> dict:
    contract = plan["config"].get("secret_contract")
    if contract is None:
        raise MigrationError(
            "This plan has no evaluated secret contract; create a new plan"
        )
    return contract


def is_salt_id(item_id: str) -> bool:
    return item_id.startswith("identity-")


def verify_preflight_receipt(path: Path, plan: dict, *, fresh: bool = True) -> None:
    """Accept only a current machine-written proof that this plan's secrets survive."""
    contract = secret_contract(plan)
    try:
        private_path(path)
        receipt = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise MigrationError(
            "The secret preflight has not verified this host's secrets yet",
            fix=PREFLIGHT_FIX,
        ) from error
    exact_keys(
        receipt,
        {
            "schema_version",
            "kind",
            "plan_id",
            "host",
            "recorded_at",
            "custody",
            "items",
            "controller",
            "admin_password_verified",
        },
        "Secret preflight receipt",
    )
    statuses = {item["id"]: item["status"] for item in receipt["items"]}
    if any(
        status == "salt-regenerated" and not is_salt_id(key)
        for key, status in statuses.items()
    ):
        raise MigrationError(
            "Only a salt can be regenerated; rerun preflight", fix=PREFLIGHT_FIX
        )
    if (
        receipt["schema_version"] != 1
        or receipt["kind"] != "secret-preflight"
        or receipt["plan_id"] != plan["plan_id"]
        or receipt["host"] != plan["spec"]["host"]
        or receipt["admin_password_verified"] is not True
        or not {item["id"] for item in contract["items"]} <= set(statuses)
        or set(statuses.values()) - PREFLIGHT_PASSING
    ):
        raise MigrationError(
            "The secret preflight receipt does not prove this plan; rerun preflight",
            fix=PREFLIGHT_FIX,
        )
    if fresh and not 0 <= time.time() - receipt["recorded_at"] <= MAX_AGE:
        raise MigrationError(
            "The secret preflight is older than 24 hours or has an invalid clock; "
            "rerun preflight",
            fix=PREFLIGHT_FIX,
        )


def verify_preflight_artifacts(
    artifacts: list[dict], plan: dict, *, fresh: bool = True
) -> None:
    receipts = [
        Path(a["path"]) for a in artifacts if Path(a["path"]).name == PREFLIGHT_RECEIPT
    ]
    if len(receipts) != 1:
        raise MigrationError(
            "The recovery assessment has no secret preflight receipt",
            fix=PREFLIGHT_FIX,
        )
    verify_preflight_receipt(receipts[0], plan, fresh=fresh)


def preflight_artifacts(state: Path, plan: dict) -> list[str]:
    path = state / PREFLIGHT_RECEIPT
    verify_preflight_receipt(path, plan)
    return [str(path)]


def require_preflight(state: Path) -> None:
    with locked_state(state):
        preflight_artifacts(state, load_plan(state))


def attest(
    state: Path,
    stage: str,
    evidence_path: Path,
    assessor: str,
    *,
    kind: str = "human-attestation",
) -> None:
    if kind not in ATTESTATION_KINDS:
        raise MigrationError(f"Unknown assessment kind {kind}")
    if (
        not assessor.strip()
        or len(assessor) > 200
        or any(ord(c) < 32 for c in assessor)
    ):
        raise MigrationError(
            "Name the person who actually performed or reviewed these checks"
        )
    with locked_state(state):
        plan = load_plan(state)
        require_in_place(plan["spec"])
        progress = load_progress(state, plan)
        verify_source(plan, state)
        private_path(evidence_path)
        evidence = json.loads(evidence_path.read_text())
        exact_keys(
            evidence,
            {"schema_version", "plan_id", "stage", "checks", "artifacts"},
            "Human evidence",
        )
        if (
            evidence["schema_version"] != 1
            or evidence["plan_id"] != plan["plan_id"]
            or evidence["stage"] != stage
        ):
            raise MigrationError("Evidence does not name this exact plan and step")
        checks = required_checks(stage, plan)
        if (
            not isinstance(evidence["checks"], dict)
            or set(evidence["checks"]) != checks
            or any(v is not True for v in evidence["checks"].values())
        ):
            raise MigrationError(
                "Every required check needs an explicit successful human assessment: "
                + ", ".join(sorted(checks))
            )
        if (
            not isinstance(evidence["artifacts"], list)
            or not evidence["artifacts"]
            or any(not isinstance(p, str) for p in evidence["artifacts"])
        ):
            raise MigrationError(
                "Attach private evidence reports or manifests; an assertion "
                "without evidence is insufficient"
            )
        order = stage_order(plan)
        started = conversion_started(state)
        if stage in order:
            for prior in order[: order.index(stage)]:
                # A started conversion keeps its recovery approval (check_gates).
                check_attestation(
                    prior, plan, progress, fresh=not (started and prior == "recovery")
                )
        elif stage == "acceptance" and progress["install"]["status"] != "complete":
            raise MigrationError(
                "Complete installation before recording physical acceptance"
            )
        elif (
            stage == "install-recovery"
            and progress["install"]["status"] != "interrupted"
        ):
            raise MigrationError("There is no interrupted installation to review")
        if stage == "acceptance":
            verify_booted(plan)
        artifacts = []
        receipt = preflight_artifacts(state, plan) if stage == "recovery" else []
        for path in dict.fromkeys(
            [str(evidence_path), *evidence["artifacts"], *receipt]
        ):
            private_path(Path(path))
            artifacts.append({"path": path, "sha256": file_digest(Path(path))})
        previous = progress["attestations"].get(stage)
        if (
            previous
            and previous["artifacts"] == artifacts
            and previous["assessor"] == assessor
        ):
            check_attestation(stage, plan, progress)
            return
        if progress["install"]["status"] == "complete" and stage != "acceptance":
            raise MigrationError(
                "Completed installation evidence is immutable; create a new "
                "plan for a new operation"
            )
        if stage in order:
            for later in order[order.index(stage) + 1 :]:
                progress["attestations"].pop(later, None)
            progress["attestations"].pop("install-recovery", None)
        progress["attestations"][stage] = {
            "plan_id": plan["plan_id"],
            "kind": kind,
            "assessor": assessor,
            "recorded_at": time.time(),
            "artifacts": artifacts,
            "checks": sorted(checks),
        }
        atomic_json(state / "progress.json", progress)
        if stage == "acceptance":
            lifecycle.advance(
                state,
                plan["plan_id"],
                lifecycle.Stage.COMPLETED,
                detail=f"accepted by {assessor}",
                initial=lifecycle_position(state, plan, progress),
            )


@contextmanager
def installer_lock():
    if os.geteuid() != 0:
        raise MigrationError(
            "Run the install-only action as root from trusted installer media"
        )
    fd = os.open(INSTALL_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            raise MigrationError("Unsafe global installer lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise MigrationError(
                "Another installer operation is active on this machine"
            ) from error
        # The child retains this lock if the controller process terminates.
        yield fd
    finally:
        os.close(fd)


def verify_independent_state(state: Path, progress: dict, disks: set[int]) -> None:
    paths = [
        state,
        *(
            Path(a["path"])
            for r in progress["attestations"].values()
            for a in r["artifacts"]
        ),
    ]
    for path in paths:
        mount = json.loads(
            run(
                "findmnt",
                "--json",
                "--target",
                str(path),
                "--output",
                "SOURCE,FSTYPE,UUID",
            )
        )["filesystems"][0]
        source = mount["source"].split("[", 1)[0]
        members = filesystem_devices(mount)
        if not source.startswith("/dev/") or any(
            device_disks(m) & disks for m in members
        ):
            raise MigrationError(
                "Keep the plan and every evidence file on independent "
                "storage, outside all target disks"
            )


def walk(devices: list[dict]):
    for device in devices:
        yield device
        yield from walk(device.get("children", []))


def probe_disks(plan: dict) -> set[int]:
    if DMI_UUID.read_text().strip().lower() != plan["spec"]["hardware_uuid"].lower():
        raise MigrationError(
            "This is not the hardware selected by the operator; no install will run"
        )
    devices = set()
    for disk in plan["spec"]["disks"]:
        rows = json.loads(
            run(
                "lsblk",
                "--json",
                "--bytes",
                "--nodeps",
                "--output",
                "PATH,TYPE,SERIAL,SIZE",
                disk["path"],
            )
        )["blockdevices"]
        if (
            len(rows) != 1
            or rows[0]["type"] != "disk"
            or rows[0]["serial"] != disk["serial"]
            or int(rows[0]["size"]) != disk["size_bytes"]
        ):
            raise MigrationError(
                "A target disk serial or size differs from the plan; stop and "
                "review the hardware"
            )
        info = os.stat(disk["path"])
        if not stat.S_ISBLK(info.st_mode) or info.st_rdev in devices:
            raise MigrationError(
                "Target disks are missing, aliased or not block devices"
            )
        devices.add(info.st_rdev)
    return devices


def device_disks(device: str) -> set[int]:
    tree = json.loads(
        run("lsblk", "--json", "--paths", "--inverse", "--output", "NAME,TYPE", device)
    )["blockdevices"]
    disks = {os.stat(d["name"]).st_rdev for d in walk(tree) if d["type"] == "disk"}
    if not disks:
        raise MigrationError(
            "Unable to identify physical disks for a mounted filesystem"
        )
    return disks


def mount_record(path: str) -> dict:
    rows = json.loads(
        run(
            "findmnt",
            "--json",
            "--mountpoint",
            path,
            "--output",
            "SOURCE,FSTYPE,UUID,FSROOT",
        )
    )["filesystems"]
    if len(rows) != 1:
        raise MigrationError(f"Required mount is missing or ambiguous: {path}")
    return rows[0]


def verify_installer(disks: set[int]) -> None:
    if os.geteuid() != 0:
        raise MigrationError(
            "Installation checks must run as root on the selected machine "
            "from trusted recovery media"
        )
    current = mount_record("/")
    if current["fstype"] not in {"tmpfs", "overlay", "squashfs"}:
        raise MigrationError(
            "The running root is not a live recovery environment; boot the "
            "tested installer first"
        )
    # A selected target must never be the backing store of the running installer.
    store = json.loads(
        run("findmnt", "--json", "--target", "/nix/store", "--output", "SOURCE")
    )["filesystems"][0]["source"].split("[", 1)[0]
    if store.startswith("/dev/") and device_disks(store) & disks:
        raise MigrationError(
            "The installer is using a target disk; boot independent recovery media"
        )
    if run("swapon", "--show", "--noheadings", "--output", "NAME"):
        raise MigrationError("Disable installer swap before handling restored secrets")


def verify_layout(plan: dict, disks: set[int]) -> dict:
    # Reuse the same mount, Btrfs member, LUKS2 and key checks used at runtime.
    from lx_administration.storage import boot

    identities = {}
    for mount, expected in plan["config"]["mounts"].items():
        if not mount.startswith("/") or ".." in Path(mount).parts:
            raise MigrationError("Unsafe evaluated mountpoint")
        path = "/mnt" + (mount if mount != "/" else "")
        if Path(path).resolve() != Path(path):
            raise MigrationError("A prepared target mount contains a symbolic link")
        record = mount_record(path)
        source = record["source"].split("[", 1)[0]
        if expected["fsType"] == "tmpfs":
            if record["fstype"] != "tmpfs":
                raise MigrationError("Unexpected temporary filesystem")
            continue
        expected_device = expected["device"]
        if not expected_device.startswith("/dev/"):
            expected_device = "/mnt" + expected_device
        if mount == "/boot":
            if (
                record["fstype"] != "vfat"
                or os.stat(source).st_rdev != os.stat(expected_device).st_rdev
            ):
                raise MigrationError("Wrong EFI filesystem")
        else:
            subvolume = next(
                (o for o in expected["options"] if o.startswith("subvol=")), None
            )
            boot.verify_mount(
                path,
                expected_device,
                None if expected["fsType"] == "none" else expected["fsType"],
                subvolume,
            )
        if not device_disks(source) <= disks:
            raise MigrationError(
                "A prepared mount uses a disk outside the operator selection"
            )
        if any(
            not device_disks(member) <= disks for member in filesystem_devices(record)
        ):
            raise MigrationError(
                "A filesystem member is outside the selected target disks"
            )
        identities[mount] = {
            "uuid": record["uuid"],
            "fsroot": record.get("fsroot"),
            "source": source,
        }
    if "/" not in identities or "/boot" not in identities:
        raise MigrationError("The complete root and EFI mount graph is required")
    return identities


def verify_target(plan: dict, disks: set[int]) -> dict:
    from lx_administration.storage import boot

    identities = verify_layout(plan, disks)
    for line in plan["config"]["crypttab"].splitlines():
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 4 or not fields[2].startswith("/etc/luks-keys/"):
            raise MigrationError("Unexpected secondary-key contract")
        key = "/mnt" + fields[2]
        boot.verify_unlock({"path": key, "device": fields[1], "mapping": fields[0]})
        if not device_disks(fields[1]) <= disks:
            raise MigrationError("A secondary key targets a disk outside the plan")
    verify_accounts(plan)
    if plan["config"].get("remote_unlock", {}).get("enable"):
        verify_unlock_identity(plan)
    return identities


def target_private(
    path: str, root: Path = Path("/mnt"), *, encrypted: bool = True
) -> Path:
    if (
        not path.startswith("/")
        or ".." in Path(path).parts
        or path.startswith("/nix/store/")
    ):
        raise MigrationError("Invalid restored access credential path")
    target = root / path.lstrip("/")
    if target.resolve() != target:
        raise MigrationError("Restored access credentials must not use symbolic links")
    if encrypted:
        encrypted_storage(target)
    info = target.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != 0
        or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
    ):
        raise MigrationError(
            "Restored access credentials require root ownership and mode 0400 or 0600"
        )
    return target


def account_hash(path: Path) -> bytes:
    from lx_administration.storage import operator_migration

    try:
        return operator_migration.account_hash(path)
    except operator_migration.MigrationError as exc:
        raise MigrationError(
            "Restored administrator hash is missing, locked, malformed or retired"
        ) from exc


def verify_accounts(plan: dict, root: Path = Path("/mnt")) -> None:
    admin = plan["config"].get("admin")
    if not admin or not admin["normal"] or not admin["wheel"] or not admin["hash_file"]:
        raise MigrationError(
            "Plan must contain an evaluated normal administrator account "
            "with sudo access and a password file"
        )
    credential = target_private(admin["hash_file"], root)
    account_hash(credential)
    if not admin["keys"] or not all(
        isinstance(k, str) and "\n" not in k for k in admin["keys"]
    ):
        raise MigrationError(
            "The reviewed administrator must retain explicit SSH public keys"
        )


def verify_unlock_identity(plan: dict, root: Path = Path("/mnt")) -> str:
    path = target_private(plan["config"]["remote_unlock"]["hostKey"], root)
    public = run("ssh-keygen", "-y", "-P", "", "-f", str(path))
    if not public.startswith("ssh-ed25519 "):
        raise MigrationError(
            "Early-boot SSH must use its dedicated Ed25519 host identity"
        )
    return public


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def prepare_access(
    state: Path, root: Path = Path("/mnt"), *, expected_mounts: dict | None = None
) -> dict:
    """Restore a missing boot hash and create only the dedicated SSH host identity."""
    import tempfile

    with installer_lock(), locked_state(state):
        plan = load_plan(state)
        progress = load_progress(state, plan)
        disks = check_gates(plan, progress, "provision", state)
        verify_independent_state(state, progress, disks)
        from lx_administration.storage import boot

        if (
            expected_mounts is not None
            and verify_layout(plan, disks) != expected_mounts
        ):
            raise MigrationError("Provisioned filesystem identities changed")
        root_config = plan["config"]["mounts"]["/"]
        root_device = "/dev/mapper/cryptroot"
        boot.verify_mount(str(root), root_device, root_config["fsType"])
        if not device_disks(root_device) <= disks:
            raise MigrationError("Prepared root is outside the selected disks")
        admin = plan["config"].get("admin")
        if not admin or not admin["hash_file"]:
            raise MigrationError(
                "Create a new plan containing the evaluated administrator contract"
            )
        target = root / admin["hash_file"].lstrip("/")
        changed = False
        if not target.exists():
            if not admin["source"]:
                raise MigrationError(
                    "No restored authoritative administrator hash source is configured"
                )
            content = account_hash(target_private(admin["source"], root))
            parent = target.parent
            if parent.resolve() != parent:
                raise MigrationError("Unsafe administrator credential directory")
            encrypted_storage(parent)
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(
                target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
            )
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            sync_directory(parent)
            changed = True
        verify_accounts(plan, root)
        remote = plan["config"].get("remote_unlock", {})
        public = None
        if remote.get("enable"):
            if remote["hostKey"] != "/etc/luxnix/initrd-ssh/ssh_host_ed25519_key":
                raise MigrationError("Refusing a non-dedicated SSH host key path")
            key = root / remote["hostKey"].lstrip("/")
            if not key.exists():
                if key.parent.resolve() != key.parent:
                    raise MigrationError("Unsafe SSH identity directory")
                encrypted_storage(key.parent)
                key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(
                    prefix=".prepare-", dir=key.parent
                ) as directory:
                    temporary = Path(directory) / "host-key"
                    run(
                        "ssh-keygen",
                        "-q",
                        "-t",
                        "ed25519",
                        "-N",
                        "",
                        "-f",
                        str(temporary),
                    )
                    # Publish exclusively; never replace an existing identity.
                    with temporary.open("rb") as stream:
                        os.fsync(stream.fileno())
                    os.link(temporary, key)
                    sync_directory(key.parent)
                    changed = True
            public = verify_unlock_identity(plan, root)
        return {
            "changed": changed,
            "host": plan["spec"]["host"],
            "unlock_host_public_key": public,
            "next": (
                "Pin this public host key on the operator computer before "
                "the first remote unlock. Existing credentials were never replaced."
            ),
        }


def conversion_started(state: Path) -> bool:
    """Whether disk changes began, so pre-conversion approvals were consumed."""
    journal = state / "provision.json"
    if not journal.exists():
        return False
    private_path(journal)
    return json.loads(journal.read_text()).get("phase") != "planned"


def check_gates(
    plan: dict, progress: dict, stage: str, state: Path | None = None
) -> set[int]:
    require_in_place(plan["spec"])
    verify_source(plan, state)
    validate_selection(plan["spec"], plan["config"])
    # The recovery review authorizes starting the conversion. Once the disk is
    # changing, its 24-hour age must not block finishing the matching install:
    # that would leave an encrypted disk with no generation that can unlock it.
    started = state is not None and conversion_started(state)
    order = stage_order(plan)
    for prior in order[:-1] if stage == "provision" else order:
        check_attestation(
            prior, plan, progress, fresh=not (started and prior == "recovery")
        )
    # Before the first disk write only: a started conversion must still finish.
    if stage == "provision" and state is not None and not started:
        require_restore_tested_backup(state, plan, progress)
    if plan["config"]["secure_boot"]:
        raise MigrationError(
            "Signed first installation needs a supported controller-signing "
            "workflow; do not downgrade Secure Boot"
        )
    disks = probe_disks(plan)
    verify_installer(disks)
    return disks


def verify_unmounted_targets(plan: dict) -> None:
    for disk in plan["spec"]["disks"]:
        tree = json.loads(
            run(
                "lsblk",
                "--json",
                "--paths",
                "--output",
                "NAME,TYPE,MOUNTPOINTS,FSTYPE",
                disk["path"],
            )
        )["blockdevices"]
        if plan["spec"].get("installation") == "fresh" and any(
            d.get("fstype") for d in walk(tree)
        ):
            raise MigrationError(
                "Fresh installation requires empty new disks; "
                "existing filesystems need a migration plan"
            )
        if any(
            d["type"] == "crypt" or any(d.get("mountpoints") or []) for d in walk(tree)
        ):
            raise MigrationError(
                "A selected disk is still unlocked or mounted",
                fix="if a previous attempt left it open, boot the temporary "
                "LuxNix migration system again and run `luxnix-migration run --apply`. "
                "Keep the recovery drive connected and select the migration "
                "entry instead of the old installed system.",
            )


def check(state: Path, stage: str) -> dict:
    with locked_state(state):
        plan = load_plan(state)
        progress = load_progress(state, plan)
        disks = check_gates(plan, progress, stage, state)
        verify_independent_state(state, progress, disks)
        if stage == "install":
            verify_target(plan, disks)
        else:
            verify_unmounted_targets(plan)
        return {
            "plan_id": plan["plan_id"],
            "host": plan["spec"]["host"],
            "stage": stage,
            "checks_passed": True,
            "effect": "No disk changes. This check does not authorize formatting.",
        }


def confirm(plan: dict) -> None:
    if not sys.stdin.isatty():
        raise MigrationError(
            "Installation needs the operator at an interactive terminal; "
            "unattended approval is not supported"
        )
    phrase = "INSTALL " + plan["spec"]["host"] + " " + plan["plan_id"][:12]
    print(
        "Install the reviewed system onto the prepared disks. Existing boot "
        "settings will change."
    )
    print(
        "This does not format disks or restore data. Keep the old disks and "
        "recovery copies."
    )
    print(
        "A previous NixOS generation cannot reverse disk formatting or "
        "recover lost keys."
    )
    print("Selected disks: " + ", ".join(d["serial"] for d in plan["spec"]["disks"]))
    if input("To proceed, type " + phrase + ": ").strip() != phrase:
        raise MigrationError("Installation cancelled; no install command ran")


def install(
    state: Path,
    *,
    retry_interrupted: bool = False,
    expected_mounts: dict | None = None,
) -> None:
    with installer_lock() as install_lock, locked_state(state) as state_fd:
        plan = load_plan(state)
        progress = load_progress(state, plan)
        status = progress["install"]["status"]
        if status == "complete":
            # Never repeat mutation when an existing successful result is present.
            print(
                "Installation already completed for this plan. Physical "
                "cold-boot acceptance is a separate step."
            )
            return
        if status == "interrupted" or status == "running":
            if status == "running":
                progress["install"]["status"] = "interrupted"
                atomic_json(state / "progress.json", progress)
            if not retry_interrupted:
                raise MigrationError(
                    "A previous installation may have changed boot state. "
                    "Review it and record install-recovery evidence before an "
                    "explicit retry"
                )
            check_attestation("install-recovery", plan, progress)
        elif retry_interrupted:
            raise MigrationError("There is no interrupted installation to retry")
        disks = check_gates(plan, progress, "install", state)
        verify_independent_state(state, progress, disks)
        identities = verify_target(plan, disks)
        if expected_mounts is not None and identities != expected_mounts:
            raise MigrationError("Provisioned filesystem identities changed")
        previous = progress["install"].get("mounts")
        if previous is not None and previous != identities:
            raise MigrationError(
                "Prepared filesystem identities changed after the first "
                "install attempt; do not reuse this plan"
            )
        require_closure(plan, Path("/mnt"))
        verify_root_guard(plan, Path("/mnt"))
        confirm(plan)
        # Recheck after the operator prompt, immediately before the one mutation.
        if (
            check_gates(plan, progress, "install", state) != disks
            or verify_target(plan, disks) != identities
        ):
            raise MigrationError("Target changed while awaiting confirmation")
        verify_independent_state(state, progress, disks)
        initial = lifecycle_position(state, plan, progress)
        verify_root_guard(plan, Path("/mnt"))
        lifecycle.advance(
            state,
            plan["plan_id"],
            lifecycle.Stage.ACTIVATING,
            detail="hardware preflight passed",
            initial=initial,
        )
        progress["attestations"].pop("install-recovery", None)
        progress["install"] = {
            "status": "running",
            "mounts": identities,
            "started_at": time.time(),
        }
        atomic_json(state / "progress.json", progress)
        try:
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
                pass_fds=(install_lock, state_fd),
            )
            link = Path("/mnt/nix/var/nix/profiles/system")
            # Absolute store symlinks resolve in the live installer as the same closure.
            if str(link.resolve()) != plan["config"]["closure"]:
                raise MigrationError(
                    "Installed system profile does not match the reviewed closure"
                )
            if verify_target(plan, disks) != identities:
                raise MigrationError("Target identity changed during installation")
            entry = hand_over_boot(plan, Path("/mnt"))
        except BaseException as error:
            progress["install"]["status"] = "interrupted"
            atomic_json(state / "progress.json", progress)
            lifecycle.fail(state, plan["plan_id"], type(error).__name__)
            raise
        progress["install"]["status"] = "complete"
        progress["install"]["finished_at"] = time.time()
        atomic_json(state / "progress.json", progress)
        print(
            f"Installation completed and the firmware now boots {entry}, the "
            "planned encrypted system. Do not remove recovery copies; perform "
            "the separate cold-boot acceptance checks."
        )


def prepared_review(state: Path, root: Path = Path("/mnt")) -> Path:
    """Measure the prepared target before install; any failure stops here.

    Replaces the four manual prepared-review assessments: disk identities and
    secondary keys, the planned closure and root-storage contract, the password
    receipt matching the current LUKS header, retained containers, consolidation
    evidence and inactive swap. Returns the private report it wrote.
    """
    with locked_state(state):
        plan = load_plan(state)
        progress = load_progress(state, plan)
        verify_source(plan, state)
        journal = json.loads((state / "provision.json").read_text())
        if journal.get("phase") != "complete":
            raise MigrationError("Root encryption is not complete; nothing to review")
        disks = probe_disks(plan)
        identities = verify_target(plan, disks)
        require_closure(plan, root)
        guard = verify_root_guard(plan, root)
        layout = plan["config"]["in_place"]
        for volume in layout["containers"]:
            if not (root / volume["container"].lstrip("/")).is_file():
                raise MigrationError(
                    f"Retained container is missing: {volume['name']}; keep "
                    "containers until acceptance"
                )
        markers = root / "var/lib/luxnix-in-place"
        for target in layout["binds"]:
            marker = markers / target.strip("/").replace("/", "__")
            if not (root / target.lstrip("/")).is_dir() or not marker.is_file():
                raise MigrationError(f"Consolidation evidence is missing: {target}")
        swaps = Path("/proc/swaps").read_text().splitlines()[1:]
        if any(line.split()[0].startswith("/dev/") and "zram" not in line for line in swaps):
            raise MigrationError("A disk swap device is active; turn it off first")
        del progress
    report = state / f"prepared-automated-{uuid.uuid4().hex}.json"
    atomic_json(
        report,
        {
            "schema_version": 1,
            "plan_id": plan["plan_id"],
            "closure": plan["config"]["closure"],
            "mounts": identities,
            "root_guard": guard,
            "containers_retained": len(layout["containers"]),
            "consolidated_targets": list(layout["binds"]),
            "recorded_at": time.time(),
        },
    )
    evidence = state / f"prepared-evidence-{uuid.uuid4().hex}.json"
    atomic_json(
        evidence,
        {
            "schema_version": 1,
            "plan_id": plan["plan_id"],
            "stage": "prepared",
            "checks": dict.fromkeys(sorted(required_checks("prepared", plan)), True),
            "artifacts": [str(report)],
        },
    )
    attest(state, "prepared", evidence, AUTOMATED_ASSESSOR, kind="automated-check")
    return report


def require_closure(plan: dict, root: Path) -> None:
    """The planned closure must be valid here or in the target's own store."""
    from lx_administration.storage import root_guard

    closure = plan["config"]["closure"]
    if Path(closure).is_dir():
        return
    if not root_guard.closure_path(closure, root).is_dir():
        raise MigrationError(
            "The reviewed built closure is in neither the installer store nor "
            f"the target store below {root}",
            fix=f"copy {closure} to the host before booting the migration "
            "environment (nix copy --to ssh://<host>)",
        )
    # Registration, not just a directory: nixos-install reuses this store path.
    run("nix-store", "--store", str(root), "--check-validity", closure)


def hand_over_boot(plan: dict, root: Path) -> str:
    """After install, the firmware default must boot the planned encrypted system."""
    from lx_administration.storage import migration_boot, root_guard

    contract = root_guard.contract_path(plan["config"]["closure"], root)
    esp = root_guard.under(root, json.loads(contract.read_text())["bootloader"]["esp"])
    try:
        return migration_boot.hand_over_boot(root, esp, plan["config"]["closure"])
    except (ValueError, OSError) as error:
        raise MigrationError(
            f"The encrypted system is installed, but its boot default is not "
            f"proven: {error}. Do not boot the installed system yet; review "
            "and retry the install from the migration environment",
        ) from error


def lifecycle_position(state: Path, plan: dict, progress: dict) -> dict:
    """Where an operation begun before lifecycle records existed already stands."""
    journal = state / "provision.json"
    phase = json.loads(journal.read_text())["phase"] if journal.exists() else None
    return lifecycle.derive(
        phase,
        progress["install"]["status"],
        "acceptance" in progress["attestations"],
    )


def verify_booted(plan: dict) -> None:
    """Acceptance is a real boot of the planned closure on the encrypted disk."""
    closure = plan["config"]["closure"]
    if {os.path.realpath(p) for p in ("/run/booted-system", "/run/current-system")} != {
        closure
    }:
        raise MigrationError(
            "Acceptance must run on the migrated host after it booted the planned system"
        )
    verify_root_guard(plan, Path("/"), action="dry-activate")


def verify_root_guard(plan: dict, root: Path, *, action: str = "boot") -> dict:
    """Probe the actual disk against the planned closure; a saved stage proves nothing."""
    from lx_administration.storage import root_guard

    stale = root_guard.legacy_storage_overrides(root)
    if stale:
        raise MigrationError(
            "Legacy container mount overrides would block services on encrypted root: "
            + ", ".join(str(path) for path in stale)
            + ". Back up and retire only these obsolete definitions before installation; "
            "see docs/boot-storage-migration.md#legacy-mount-overrides"
        )
    contract = root_guard.contract_path(plan["config"]["closure"], root)
    if not contract.is_file():
        raise MigrationError(
            "The planned closure has no root-storage contract; create a new plan "
            "from the current release"
        )
    spec = json.loads(contract.read_text())
    seen = root_guard.observe(spec, root=root, system=plan["config"]["closure"])
    findings = root_guard.assess(
        spec,
        seen,
        action=action,
        system=plan["config"]["closure"],
        first_install=True,
        # In-place conversion writes this receipt after testing the passphrase.
        require_receipt=True,
    )
    if findings:
        raise MigrationError(
            "The disk does not match the planned encrypted root: "
            + "; ".join(f"{item.code}: {item.message}" for item in findings)
        )
    return {"luks_uuid": seen["luks"]["uuid"], "partition": seen["partition"]}


def data_recovery(state: Path, plan: dict, progress: dict) -> dict:
    """Report reviewed human evidence separately from credential custody."""
    unknown = {
        "status": "unknown",
        "verification": "unavailable",
        "note": "No reviewed, plan-bound data-backup outcome is available.",
    }
    path = state / RECOVERY_CHECKS
    try:
        check_attestation(
            "recovery",
            plan,
            progress,
            fresh=progress["install"]["status"] != "complete",
        )
        artifacts = progress["attestations"]["recovery"]["artifacts"]
        if not any(item["path"] == str(path) for item in artifacts):
            return unknown
        saved = json.loads(path.read_text())
        if saved["plan_id"] != plan["plan_id"]:
            return unknown
        backup = saved["checks"]["in_place_backup_acknowledged"]["backup"]
        exact_keys(
            backup,
            {"status", "accepted_by", "location", "restore_test", "verification"},
            "Backup outcome",
        )
        if backup["status"] == "risk-accepted":
            valid = (
                isinstance(backup["accepted_by"], str)
                and bool(backup["accepted_by"].strip())
                and backup["location"] is None
                and backup["restore_test"] is None
                and backup["verification"] == "not-performed"
            )
        elif backup["status"] == "copy-verified":
            valid = (
                backup["accepted_by"] is None
                and isinstance(backup["location"], str)
                and Path(backup["location"]).is_absolute()
                and backup["restore_test"] is None
                and backup["verification"] == "checksum-compared"
            )
        elif backup["status"] == "operator-reviewed":
            valid = (
                backup["accepted_by"] is None
                and isinstance(backup["location"], str)
                and Path(backup["location"]).is_absolute()
                and backup["restore_test"] is None
                and backup["verification"] == "operator-reported"
            )
        elif backup["status"] == "restore-tested":
            valid = (
                backup["accepted_by"] is None
                and isinstance(backup["location"], str)
                and Path(backup["location"]).is_absolute()
                and isinstance(backup["restore_test"], str)
                and bool(backup["restore_test"].strip())
                and backup["verification"] == "operator-reported"
            )
        else:
            valid = False
        if valid:
            return backup | {"current_backup_availability": "not-inspected"}
    except (ValueError, KeyError, TypeError, OSError):
        pass
    return unknown


def status(state: Path) -> dict:
    with locked_state(state):
        plan = load_plan(state)
        progress = load_progress(state, plan)
        if not encrypts_in_place(plan["spec"]):
            return {
                "host": plan["spec"]["host"],
                "plan_id": plan["plan_id"],
                "installation": plan["spec"].get("installation", "migration"),
                "install": progress["install"]["status"],
                "read_only": True,
                "assessments": list(progress["attestations"]),
                "required_checks": {},
                "note": "Retired plan: historical evidence only. Preserve its journals "
                "and recovery copies; it cannot authorize a new operation.",
            }
        assessments = {}
        for stage in (*stage_order(plan), "acceptance"):
            try:
                check_attestation(
                    stage,
                    plan,
                    progress,
                    fresh=progress["install"]["status"] != "complete",
                )
                assessments[stage] = "human evidence recorded; not automated proof"
            except (ValueError, OSError) as error:
                assessments[stage] = str(error)
        return {
            "host": plan["spec"]["host"],
            "plan_id": plan["plan_id"],
            "install": progress["install"]["status"],
            "assessments": assessments,
            "data_recovery": data_recovery(state, plan, progress),
            "root_encryption": plan["spec"].get("root_encryption", "luks2"),
            "installation": plan["spec"].get("installation", "migration"),
            "stage": lifecycle.load(
                state, plan["plan_id"], lifecycle_position(state, plan, progress)
            )["stage"],
            "stage_note": "The stage is history only; run `luxnix verify` to check the disk.",
            "required_checks": {
                s: sorted(required_checks(s, plan))
                for s in (*stage_order(plan), "acceptance", "install-recovery")
            },
            "note": "No formatting, activation, reboot or cleanup is "
            "performed by this workflow.",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser(
        "plan",
        help="Build a reviewed release and create an immutable private plan; "
        "no target access",
    )
    p.add_argument("--spec", type=Path, required=True)
    p.add_argument("--state", type=Path, required=True)
    for name in ("status", "attest", "check", "install", "prepare-access"):
        p = sub.add_parser(name)
        p.add_argument("--state", type=Path, required=True)
        if name == "attest":
            p.add_argument("--stage", choices=STAGES, required=True)
            p.add_argument("--evidence", type=Path, required=True)
            p.add_argument("--assessor", required=True)
        if name == "check":
            p.add_argument("--stage", choices=["provision", "install"], required=True)
        if name == "install":
            p.add_argument("--retry-interrupted", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "plan":
            plan = create_plan(args.spec, args.state)
            print(
                json.dumps(
                    {
                        "host": plan["spec"]["host"],
                        "plan_id": plan["plan_id"],
                        "root_encryption": plan["spec"].get("root_encryption", "luks2"),
                        "installation": plan["spec"].get("installation", "migration"),
                        "next": "Review recovery evidence; no production "
                        "action was performed.",
                    }
                )
            )
        elif args.action == "attest":
            attest(args.state, args.stage, args.evidence, args.assessor)
            print(
                "Human assessment recorded. It is not automated proof of "
                "restore or recovery."
            )
        elif args.action == "check":
            print(json.dumps(check(args.state, args.stage), indent=2))
        elif args.action == "prepare-access":
            print(json.dumps(prepare_access(args.state), indent=2))
        elif args.action == "install":
            install(args.state, retry_interrupted=args.retry_interrupted)
        else:
            print(json.dumps(status(args.state), indent=2))
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        EOFError,
        KeyboardInterrupt,
        subprocess.SubprocessError,
        yaml.YAMLError,
    ) as error:
        parser.exit(1, explain_stop(error))


if __name__ == "__main__":
    main()
