"""Refuse live activations that restart remote-access units outside the watchdog.

A remote host is reached only through SSH over its network stack (Wi-Fi or
Ethernet, NetworkManager, OpenVPN, firewall). A live ``switch`` or ``test`` that
restarts one of those units can leave the host unreachable, and nobody on site
can repair it quickly. This pre-switch check therefore lets such an activation
proceed only when one of the following holds:

* it runs inside ``luxnix-safe-activate`` (detached worker with a rollback
  watchdog that needs a fresh authenticated SSH acknowledgement), which the
  controller command ``devenv shell safe-switch <host>`` drives; or
* a person at this machine started it: every process from the guard up to
  PID 1 lacks SSH (no sshd ancestor, no SSH_CONNECTION/SSH_CLIENT/SSH_TTY),
  none is a detachable multiplexer (tmux, screen, ...) that may be attached
  over SSH, and one has a controlling terminal. ``nh os switch`` and ``sudo``
  keep that chain; ``nixos-rebuild`` (systemd-run), services and timers do
  not, so they stay guarded; or
* an operator with console or other out-of-band access ran
  ``sudo luxnix-allow-connectivity-switch`` on this boot within the last
  minutes. The approval is single use.

``boot`` and ``dry-activate`` never restart running units and always pass.
Stdlib only: the check runs from the incoming generation before activation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import stat
import sys
import time
from pathlib import Path

CURRENT = Path("/run/current-system")
ACTIVATION_STATE = Path("/var/lib/luxnix-activation")
OVERRIDE = Path("/run/luxnix-connectivity-override.json")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
PROC = Path("/proc")
OVERRIDE_MINUTES = 15
MARKER = "LUXNIX_SAFE_ACTIVATION"
LIVE_ACTIONS = {"switch", "test"}
SAFE_SWITCH = "devenv shell safe-switch <host>"

# Units whose restart can interrupt remote access to the host.
CONNECTIVITY_UNITS = re.compile(
    r"(sshd(@)?\.(service|socket)"
    r"|NetworkManager\.service"
    r"|wpa_supplicant(@[^/]*)?\.service"
    r"|iwd\.service"
    r"|systemd-networkd\.(service|socket)"
    r"|systemd-resolved\.service"
    r"|firewall\.service"
    r"|nftables\.service"
    r"|dhcpcd\.service"
    r"|network-setup\.service"
    r"|network-(addresses|link)-[^/]+\.service"
    r"|openvpn-[^/]+\.service"
    r"|wireguard-[^/]+\.service"
    r"|tailscaled\.service)"
)
UNIT_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]*\.(service|socket)")
# Processes that mean the operator may be remote, directly or via re-attach.
REMOTE_PROCESSES = re.compile(
    r"sshd.*|mosh-server|tmux.*|screen|SCREEN|zellij|dtach|abduco"
)
SSH_VARIABLES = (b"SSH_CONNECTION=", b"SSH_CLIENT=", b"SSH_TTY=")


class GuardError(RuntimeError):
    """Operator-facing refusal."""


def _fingerprint(directory: Path, unit: str) -> str | None:
    """Hash a unit file and its drop-ins as systemd would load them."""
    path = directory / unit
    dropins = directory / (unit + ".d")
    if not path.exists() and not path.is_symlink() and not dropins.is_dir():
        return None
    digest = hashlib.sha256()
    if path.is_symlink() and os.readlink(path) == "/dev/null":
        digest.update(b"masked")
    elif path.exists():
        digest.update(path.read_bytes())
    if dropins.is_dir():
        for item in sorted(dropins.iterdir()):
            digest.update(item.name.encode() + b"\0")
            if item.is_file():
                digest.update(item.read_bytes())
    return digest.hexdigest()


def _unit_names(directory: Path) -> set[str]:
    if not directory.is_dir():
        return set()
    names = set()
    for item in directory.iterdir():
        name = item.name.removesuffix(".d")
        if CONNECTIVITY_UNITS.fullmatch(name):
            names.add(name)
    return names


def queued_restarts(system: Path) -> set[str]:
    """Connectivity units the activation script always queues for restart."""
    script = system / "activate"
    if not script.is_file():
        return set()
    queued = set()
    for line in script.read_text(errors="replace").splitlines():
        if "activation-restart-list" not in line or "dry-activation" in line:
            continue
        for match in UNIT_TOKEN.finditer(line.split(">>")[0]):
            if CONNECTIVITY_UNITS.fullmatch(match.group(0)):
                queued.add(match.group(0))
    return queued


def connectivity_impact(current: Path, incoming: Path) -> dict[str, list[str]]:
    """Return connectivity units a live activation would restart, by reason."""
    old = current / "etc/systemd/system"
    new = incoming / "etc/systemd/system"
    changed, added, removed = [], [], []
    for unit in sorted(_unit_names(old) | _unit_names(new)):
        before, after = _fingerprint(old, unit), _fingerprint(new, unit)
        if before == after:
            continue
        if before is None:
            added.append(unit)
        elif after is None:
            removed.append(unit)
        else:
            changed.append(unit)
    return {
        "changed": changed,
        "added": added,
        "removed": removed,
        "always_restarted": sorted(queued_restarts(incoming)),
    }


def kernel_changed(current: Path, incoming: Path) -> bool:
    """A different kernel cannot be activated live; it needs boot and a reboot."""
    for name in ("kernel", "kernel-modules"):
        left, right = current / name, incoming / name
        if left.exists() and right.exists() and left.resolve() != right.resolve():
            return True
    return False


def affected_units(impact: dict[str, list[str]]) -> list[str]:
    return sorted({unit for units in impact.values() for unit in units})


def _boot_id() -> str:
    return BOOT_ID.read_text().strip()


def _root_private(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise GuardError(f"{path} must be a root-owned 0600 regular file")


def safe_activation_record(identifier: str, incoming: Path) -> bool:
    """True when luxnix-safe-activate is activating or rolling back to incoming."""
    if not re.fullmatch("[a-f0-9]{24}", identifier):
        return False
    path = ACTIVATION_STATE / (identifier + ".json")
    try:
        _root_private(path)
        record = json.loads(path.read_text())
    except (OSError, ValueError, GuardError):
        return False
    target = str(incoming.resolve())
    return (record.get("status") == "running" and record.get("target") == target) or (
        record.get("status") == "recovering" and record.get("previous") == target
    )


def consume_override() -> bool:
    """Accept and delete a fresh, single-use console approval from this boot."""
    if not OVERRIDE.exists():
        return False
    try:
        _root_private(OVERRIDE)
        approval = json.loads(OVERRIDE.read_text())
    except (OSError, ValueError, GuardError) as error:
        print(f"Ignoring unreadable connectivity approval: {error}", file=sys.stderr)
        return False
    finally:
        OVERRIDE.unlink(missing_ok=True)
    return (
        approval.get("boot_id") == _boot_id()
        and approval.get("host") == socket.gethostname()
        and isinstance(approval.get("expires"), (int, float))
        and time.time() < approval["expires"]
    )


def refusal(action: str, impact: dict[str, list[str]]) -> str:
    lines = [
        "",
        "=" * 72,
        f"LuxNix refused this live '{action}': it would restart remote-access units.",
        "=" * 72,
    ]
    labels = {
        "changed": "changed",
        "added": "added",
        "removed": "removed",
        "always_restarted": "restarted on every switch",
    }
    for key, label in labels.items():
        for unit in impact[key]:
            lines.append(f"  {unit:<40} {label}")
    lines += [
        "",
        "If this host's network does not come back, SSH is lost until someone",
        "is on site. Nothing was changed; the running generation is unchanged.",
        "",
        "Remote host -> from the controller checkout run:",
        f"    {SAFE_SWITCH}",
        "  It activates detached and rolls back automatically unless a fresh",
        "  SSH login acknowledges the new generation.",
        "",
        "Apply at the next reboot instead (no live restart):",
        "    sudo nixos-rebuild boot --flake '<checkout>#<host>'",
        "",
        "At THIS machine's own terminal (no SSH, outside tmux/screen),",
        "`nh os switch` passes. Otherwise, only with console access:",
        "    sudo luxnix-allow-connectivity-switch   # then repeat the rebuild",
        "",
        "Guide: docs/deployment-guide.md#safe-remote-activation",
        "=" * 72,
    ]
    return "\n".join(lines)


def invoking_chain(pid: int | None = None) -> list[tuple[str, int, list[bytes]]]:
    """Return (command, tty, environment) for each ancestor up to PID 1."""
    pid = os.getppid() if pid is None else pid
    chain, seen = [], set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        base = PROC / str(pid)
        fields = (base / "stat").read_text().rsplit(")", 1)[1].split()
        command = (base / "comm").read_text().strip()
        environment = (base / "environ").read_bytes().split(b"\0")
        chain.append((command, int(fields[4]), environment))
        pid = int(fields[1])
    return chain


def local_operator(pid: int | None = None) -> str | None:
    """Describe the local terminal that started this run, or None if unsure.

    Unreadable process data, a missing terminal, any SSH trace or a detachable
    multiplexer all count as possibly remote, so the guard stays in force.
    """
    try:
        chain = invoking_chain(pid)
    except (OSError, ValueError, IndexError):
        return None
    if not chain or not any(tty for _, tty, _ in chain):
        return None
    for command, _, environment in chain:
        if REMOTE_PROCESSES.fullmatch(command):
            return None
        if any(entry.startswith(SSH_VARIABLES) for entry in environment):
            return None
    return " <- ".join(command for command, _, _ in chain)


def check(incoming: Path, action: str, current: Path = CURRENT) -> None:
    if action not in LIVE_ACTIONS:
        return
    impact = connectivity_impact(current, incoming)
    units = affected_units(impact)
    if not units:
        return
    identifier = os.environ.get(MARKER, "")
    if identifier and safe_activation_record(identifier, incoming):
        print(
            "Connectivity guard: restarts of "
            + ", ".join(units)
            + f" run under luxnix-safe-activate {identifier} (rollback watchdog armed)."
        )
        return
    operator = local_operator()
    if operator:
        print(
            "Connectivity guard: started from a local terminal without SSH "
            f"({operator}); allowing restarts of " + ", ".join(units),
            file=sys.stderr,
        )
        return
    if consume_override():
        print(
            "Connectivity guard: console approval used for restarting "
            + ", ".join(units),
            file=sys.stderr,
        )
        return
    raise GuardError(refusal(action, impact))


def allow(minutes: int = OVERRIDE_MINUTES) -> None:
    if os.geteuid() != 0:
        raise GuardError("Run as root: sudo luxnix-allow-connectivity-switch")
    host = socket.gethostname()
    print(
        "This lets the NEXT live switch on this machine restart network, VPN,\n"
        "firewall or SSH units without the rollback watchdog. Use it only when\n"
        "you are at the console or have other out-of-band access to it.\n"
        "Remote hosts: use `devenv shell safe-switch <host>` from the controller."
    )
    answer = input(f"Type the host name ({host}) to approve: ").strip()
    if answer != host:
        raise GuardError("Approval not given; nothing changed")
    approval = {
        "host": host,
        "boot_id": _boot_id(),
        "expires": time.time() + minutes * 60,
    }
    OVERRIDE.unlink(missing_ok=True)
    fd = os.open(OVERRIDE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(approval, stream)
    print(f"Approved for one live switch within {minutes} minutes on this boot.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    checking = commands.add_parser("check", help="pre-switch check")
    checking.add_argument("--incoming", type=Path, required=True)
    checking.add_argument("--action", required=True)
    reporting = commands.add_parser("impact", help="print the impact as JSON")
    reporting.add_argument("--incoming", type=Path, required=True)
    commands.add_parser("allow", help="approve one live switch from the console")
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "check":
            check(arguments.incoming, arguments.action)
        elif arguments.command == "impact":
            impact = connectivity_impact(CURRENT, arguments.incoming)
            print(
                json.dumps(
                    {
                        "units": impact,
                        "kernel_changed": kernel_changed(CURRENT, arguments.incoming),
                    }
                )
            )
        else:
            allow()
    except GuardError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
