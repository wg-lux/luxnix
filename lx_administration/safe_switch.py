"""Activate a remote host's configuration without risking a lost SSH connection.

``devenv shell safe-switch <host>`` is the safe route for every remote host:

1. builds the host's system from this checkout on the controller,
2. copies the closure to the host over pinned SSH,
3. shows which SSH, network, VPN and firewall units a live switch would
   restart, and refuses a live kernel change,
4. starts ``luxnix-safe-activate`` on the host. It activates in a detached
   systemd unit (survives SSH loss) and arms a watchdog that returns to the
   previous generation unless the new one is acknowledged. By operator policy
   the rollback is armed even when the release migrates data
   (``--accept-data-rollback``); the data is then reconciled over SSH,
5. acknowledges only through a fresh SSH login after the switch. If the host
   cannot be reached again, nothing acknowledges and the host rolls back on
   its own.

The host's connectivity guard refuses a plain ``nixos-rebuild switch`` that
restarts remote-access units, so this command is the path for those changes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ACTIVATION_ID = re.compile(r"[a-f0-9]{24}")
# luxnix-safe-activate rolls back 35 minutes after start without acknowledgement.
POLL_SECONDS = 5
POLL_ATTEMPTS = 384  # 32 minutes
ADMIN_MARGIN = 2 * 1024**3
FRESH = ["-o", "ControlMaster=no", "-o", "ControlPath=none"]


class SafeSwitchError(RuntimeError):
    """Operator-facing failure; the message names the next step."""


def run(*args: str | Path, **kwargs) -> str:
    result = subprocess.run(
        [str(a) for a in args], text=True, capture_output=True, check=False, **kwargs
    )
    if result.returncode:
        detail = result.stderr.strip().splitlines()[-1:] or ["no error output"]
        raise SafeSwitchError(f"{Path(str(args[0])).name} failed: {detail[0]}")
    return result.stdout


def tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise SafeSwitchError(
            f"{name} is required on PATH; run inside the Devenv shell"
        )
    return path


def ssh_target(host: str, inventory: Path) -> list[str]:
    variables = json.loads(
        run(tool("ansible-inventory"), "-i", inventory, "--host", host)
    )
    return inventory_target(host, variables)


def inventory_target(host: str, variables: dict) -> list[str]:
    address = variables.get("ansible_host", host)
    user = variables.get("ansible_user")
    # Host keys must already be pinned in known_hosts; never trust on first use.
    return ["-o", "StrictHostKeyChecking=yes", f"{user}@{address}" if user else address]


def remote(ssh: list[str], *command: str, stdin: str = "") -> str:
    """Run a read-only command over a fresh, non-interactive connection."""
    return run(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        *FRESH,
        *ssh,
        *command,
        input=stdin,
    ).strip()


def verify_hostname(host: str, ssh: list[str]) -> None:
    if remote(ssh, "hostname", "-s") != host:
        raise SafeSwitchError(f"{host}: hostname mismatch")


def reviewed_checkout(flake: Path, allow_dirty: bool | None) -> str:
    flake = flake.resolve()
    if flake == Path("/tmp") or Path("/tmp") in flake.parents:
        raise SafeSwitchError("Use a durable reviewed checkout, not /tmp")
    revision = run("git", "-C", flake, "rev-parse", "--short", "HEAD").strip()
    if run("git", "-C", flake, "status", "--porcelain").strip():
        if allow_dirty is None:
            raise SafeSwitchError("Fleet releases require a clean, committed checkout")
        if not allow_dirty:
            raise SafeSwitchError(
                "The checkout has uncommitted changes. Commit the reviewed state, "
                "or pass --allow-dirty to deploy the working tree knowingly."
            )
        revision += "+dirty"
    return revision


def build(flake: Path, host: str) -> str:
    require_margin()
    attribute = f"{flake}#nixosConfigurations.{host}.config.system.build.toplevel"
    print(f"Building {host} on the controller ...", file=sys.stderr)
    return run(
        "nix",
        "build",
        "--no-link",
        "--no-update-lock-file",
        "--print-out-paths",
        "--accept-flake-config",
        attribute,
    ).strip()


def check_capacity(ssh: list[str], toplevel: str) -> None:
    """Estimate incremental store bytes before copying, leaving room for recovery."""
    paths = run("nix", "path-info", "--recursive", "--size", toplevel)
    try:
        sizes = {
            path: int(size)
            for path, size in (row.split() for row in paths.splitlines())
        }
        if toplevel not in sizes or min(sizes.values()) <= 0:
            raise ValueError
        missing = remote(
            ssh,
            "nix-store",
            "--check-validity",
            "--print-invalid",
            "--stdin",
            stdin="\n".join(sizes) + "\n",
        )
        incoming = sum(sizes[path] for path in missing.splitlines())
    except (KeyError, ValueError) as exc:
        raise SafeSwitchError(
            "Cannot verify target capacity before closure copy"
        ) from exc
    require_margin(ssh, incoming)


def require_margin(ssh: list[str] | None = None, incoming: int = 0) -> None:
    """Check current headroom. Build scratch and concurrent writes remain unbounded."""
    location = "controller" if ssh is None else "target"
    mounts = ("/", "/var", "/nix/store")
    command = ("df", "-B1", "--output=avail", *mounts)
    report = run(*command) if ssh is None else remote(ssh, *command)
    try:
        available = [int(value) for value in report.splitlines()[1:]]
        if len(available) != len(mounts):
            raise ValueError
    except ValueError as exc:
        raise SafeSwitchError(f"Cannot verify {location} capacity") from exc
    for mount, free in zip(mounts, available, strict=True):
        needed = ADMIN_MARGIN + (incoming if mount == "/nix/store" else 0)
        if free < needed:
            raise SafeSwitchError(
                f"{location} {mount}: {free} bytes available, need {needed} including recovery margin. "
                "Stop writes and review storage before retrying."
            )


def copy_closure(ssh: list[str], toplevel: str) -> None:
    """Copy the unsigned controller build to a host that trusts this SSH user.

    Hosts keep require-sigs = true for substituters. Controller builds carry no
    signature, so the copy skips signature checks; that is only accepted by a
    daemon that already trusts the connecting user (nix.settings.trusted-users).
    Authenticity rests on the pinned SSH host key and the operator's SSH key.
    """
    store = f"ssh-ng://{ssh[-1]}"
    environment = {**os.environ, "NIX_SSHOPTS": shlex.join(ssh[:-1])}
    info = json.loads(
        run("nix", "store", "info", "--json", "--store", store, env=environment)
    )
    if info.get("trusted") is not True:
        raise SafeSwitchError(
            f"The Nix daemon on {ssh[-1]} does not trust this SSH user, so it "
            "refuses unsigned controller builds. Add the user to "
            "nix.settings.trusted-users on that host first."
        )
    check_capacity(ssh, toplevel)
    print("Copying the closure to the host (unsigned build, trusted user) ...")
    run("nix", "copy", "--no-check-sigs", "--to", store, toplevel, env=environment)


def describe(impact: dict) -> list[str]:
    labels = {
        "changed": "changed",
        "added": "added",
        "removed": "removed",
        "always_restarted": "restarted on every switch",
    }
    return [
        f"    {unit:<40} {label}"
        for key, label in labels.items()
        for unit in impact["units"].get(key, [])
    ]


def confirm(host: str, prompt: str) -> None:
    if not sys.stdin.isatty():
        raise SafeSwitchError("safe-switch requires an interactive terminal")
    if input(f"{prompt} Type '{host}' to continue: ").strip() != host:
        raise SafeSwitchError("Not confirmed; nothing was changed on the host")


def start_command(
    toplevel: str,
    action: str,
    receipt: str | None,
    accept_data_rollback: bool = True,
    *,
    annotate: bool = False,
) -> list[str]:
    command = [
        f"{toplevel}/sw/bin/luxnix-safe-activate",
        "start",
        "--system",
        toplevel,
        "--action",
        action,
    ]
    if annotate:
        command.append("--annotate")
    if receipt:
        command += ["--receipt", receipt]
    elif accept_data_rollback:
        command.append("--accept-data-rollback")
    return command


def start(
    ssh,
    toplevel,
    action,
    receipt,
    accept_data_rollback=True,
    *,
    sudo=None,
    annotate=False,
):
    # Fleet preparation and operator confirmation may precede activation by minutes.
    require_margin(ssh)
    command = start_command(
        toplevel, action, receipt, accept_data_rollback, annotate=annotate
    )
    if sudo:
        identifier = sudo(command)
        if not ACTIVATION_ID.fullmatch(identifier):
            raise SafeSwitchError("Invalid activation identifier")
        return identifier
    result = subprocess.run(
        ["ssh", "-t", *FRESH, *ssh, shlex.join(["sudo", "--", *command])],
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    identifier = result.stdout.strip().splitlines()[-1:] or [""]
    if result.returncode or not ACTIVATION_ID.fullmatch(identifier[0]):
        raise SafeSwitchError(
            "Could not confirm activation start. The detached worker may be running. "
            "Check the host activation records before retrying."
        )
    return identifier[0]


def await_acknowledgement(
    ssh: list[str], toplevel: str, identifier: str, *, sudo=None
) -> None:
    helper = f"{toplevel}/sw/bin/luxnix-safe-activate"
    print(
        f"Activation {identifier} runs detached on the host; the SSH connection "
        "may drop while the network restarts. Waiting for a fresh login ..."
    )
    for _ in range(POLL_ATTEMPTS):
        try:
            state = json.loads(remote(ssh, helper, "status", "--id", identifier))
        except (SafeSwitchError, json.JSONDecodeError):
            time.sleep(POLL_SECONDS)
            continue
        if not isinstance(state, dict) or state.get("id") != identifier:
            raise SafeSwitchError(
                f"Activation {identifier}: status identifier mismatch"
            )
        status = state.get("status")
        if status == "accepted":
            return
        if status == "awaiting-ack":
            # Acknowledge only through a new authenticated connection.
            if sudo:
                sudo([helper, "ack", "--id", identifier])
                return
            subprocess.run(
                ["ssh", "-t", *FRESH, *ssh, "sudo", helper, "ack", "--id", identifier],
                check=True,
            )
            return
        if status == "rejected":
            raise SafeSwitchError(
                f"Activation {identifier} was rejected before switching"
            )
        if status == "recovering":
            raise SafeSwitchError(
                f"Activation {identifier} is recovering. Restoration is unconfirmed. "
                "Check the activation record before retrying."
            )
        if status == "rolled-back":
            raise SafeSwitchError(
                f"Activation {identifier} ended as '{status}': the host returned to "
                "its previous generation. The "
                "application may be stopped if the new release migrated its "
                "database: reconcile over SSH (systemctl --failed, journalctl -u "
                "lx-annotate.service), then roll forward a fixed generation with "
                "safe-switch. A failure report is on the operator desktop "
                "(LuxNix-Activation-Failures)."
            )
        time.sleep(POLL_SECONDS)
    raise SafeSwitchError(
        "No fresh SSH login after the switch. Do not intervene: the host watchdog "
        "restores the previous generation 35 minutes after start. Then check "
        f"`devenv shell check-connectivity <host>` and the report for {identifier}."
    )


def running_system(ssh: list[str]) -> str:
    return remote(ssh, "readlink", "-e", "/run/current-system")


def verify_profile(ssh: list[str], toplevel: str) -> None:
    if remote(ssh, "readlink", "-e", "/nix/var/nix/profiles/system") != toplevel:
        raise SafeSwitchError(
            "The system profile differs from the reviewed closure. Inspect the staged generation before rebooting."
        )


def verify(ssh: list[str], toplevel: str, action: str) -> None:
    verify_profile(ssh, toplevel)
    if action == "switch" and running_system(ssh) != toplevel:
        raise SafeSwitchError(
            "The host does not run the reviewed closure; inspect it before continuing"
        )


def prepare(ssh, toplevel, action):
    copy_closure(ssh, toplevel)
    impact = json.loads(
        remote(
            ssh,
            f"{toplevel}/sw/bin/luxnix-connectivity-guard",
            "impact",
            "--incoming",
            toplevel,
        )
    )
    if impact["kernel_changed"] and action == "switch":
        raise SafeSwitchError(
            "The kernel changes; it cannot be activated live. Rerun with "
            "--action boot and reboot in an authorized maintenance window."
        )
    return impact


def safe_switch(
    host: str,
    flake: Path = REPO_ROOT,
    action: str = "switch",
    receipt: str | None = None,
    allow_dirty: bool = False,
    accept_data_rollback: bool = True,
) -> int:
    flake = flake.resolve()
    revision = reviewed_checkout(flake, allow_dirty)
    ssh = ssh_target(host, flake / "ansible/inventory/hosts.ini")
    try:
        verify_hostname(host, ssh)
    except SafeSwitchError as error:
        raise SafeSwitchError(
            f"{host} preflight failed ({error}). Run: devenv shell check-connectivity {host}"
        ) from None
    toplevel = build(flake, host)
    if action == "switch" and running_system(ssh) == toplevel:
        verify_profile(ssh, toplevel)
        print(f"{host} already runs {toplevel}; nothing to do.")
        return 0
    impact = prepare(ssh, toplevel, action)
    restarts = describe(impact)
    print(f"\nHost:     {host} ({ssh[-1]})")
    print(f"Source:   {flake} @ {revision}")
    print(f"System:   {toplevel}")
    print(f"Action:   {action} via luxnix-safe-activate (rollback watchdog: 35 min)")
    if receipt:
        print(f"Rollback: covered by compatibility receipt {receipt}")
    elif accept_data_rollback:
        print(
            "Rollback: armed even if the release migrates data; after a rollback, reconcile the database over SSH"
        )
    else:
        print("Rollback: only if the stateful footprint is unchanged")
    if action == "switch" and restarts:
        print("Remote-access units the switch restarts:")
        print("\n".join(restarts))
    else:
        print("Remote-access units the switch restarts: none")
    confirm(host, "Activate?")
    identifier = start(ssh, toplevel, action, receipt, accept_data_rollback)
    await_acknowledgement(ssh, toplevel, identifier)
    verify(ssh, toplevel, action)
    print(f"{host} accepted {toplevel} (activation {identifier}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="safe-switch",
        description="Activate a remote host with automatic rollback on lost access.",
    )
    parser.add_argument("host", help="inventory host, for example gc-05")
    parser.add_argument("--action", choices=["switch", "boot"], default="switch")
    parser.add_argument("--flake", type=Path, default=REPO_ROOT)
    parser.add_argument(
        "--receipt", help="host path of a reviewed compatibility receipt"
    )
    parser.add_argument(
        "--require-compatibility",
        action="store_true",
        help="refuse unless the stateful footprint is unchanged or a receipt is given",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="deploy uncommitted working-tree changes",
    )
    arguments = parser.parse_args(argv)
    try:
        return safe_switch(
            arguments.host,
            arguments.flake,
            arguments.action,
            arguments.receipt,
            arguments.allow_dirty,
            not arguments.require_compatibility,
        )
    except (SafeSwitchError, subprocess.CalledProcessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
