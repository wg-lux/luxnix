"""Private controller workers for the Go release command."""

import hashlib
import json
import os
import re
import runpy
import shlex
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import safe_switch as s

ROOT = s.REPO_ROOT
INVENTORY = ROOT / "ansible/inventory/hosts.ini"
CLOSURE = re.compile(r"/nix/store/[a-z0-9]{32}-nixos-system-[a-zA-Z0-9.+_-]+")
PROFILE = "/nix/var/nix/profiles/system"
CURRENT = "/run/current-system"


def source():
    if Path.cwd().resolve() != ROOT:
        raise s.SafeSwitchError("Run from the LuxNix checkout root")
    s.reviewed_checkout(ROOT, None)
    return {
        "Revision": s.run("git", "rev-parse", "HEAD").strip(),
        "Lock": hashlib.sha256((ROOT / "flake.lock").read_bytes()).hexdigest(),
    }


def connection(host, variables):
    ssh = s.inventory_target(host, variables)
    if not re.fullmatch(r"(?:[\w][\w.-]*@)?[\w][\w.-]*", ssh[-1], re.ASCII):
        raise s.SafeSwitchError(f"{host}: unsupported SSH destination")
    if str(variables.get("ansible_port", 22)) != "22":
        raise s.SafeSwitchError(f"{host}: unsupported inventory port")
    return ["-T", *s.FRESH, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", *ssh]


def observe(host, ssh):
    s.verify_hostname(host, ssh)
    state = [s.remote(ssh, "readlink", "-e", path) for path in (CURRENT, PROFILE)]
    if not all(CLOSURE.fullmatch(path) for path in state):
        raise s.SafeSwitchError(f"{host}: invalid active system or profile")
    return state


TERM = runpy.run_path(str(ROOT / "packages/lux-assets/terminology.py"))
HISTORY = Path.home() / ".local/state/luxnix/terminology"


def public_release(selector):
    if selector == "status":
        return {}
    if selector and not re.fullmatch("[0-9a-f]{64}", selector):
        raise s.SafeSwitchError("Invalid release ID")
    helper = os.environ["LUX_ASSETS_BIN"]
    if selector:
        directory = (HISTORY / selector / "bundle").resolve(strict=True)
        if not TERM["STORE"].fullmatch(str(directory)):
            raise s.SafeSwitchError("Invalid retained bundle")
    else:
        directory = Path(os.environ.get("LUX_TERMINOLOGY_PUBLIC_DIR", ""))
        if (
            not directory.is_absolute()
            or directory.resolve() != directory
            or Path("/tmp") in directory.parents
        ):
            raise s.SafeSwitchError(
                "Set LUX_TERMINOLOGY_PUBLIC_DIR to an absolute public release path"
            )
        reviewed = TERM["describe"](directory, helper)
        directory = Path(
            s.run(
                "nix", "store", "add-path", "--name", "lux-terminology", directory
            ).strip()
        )
    pins = TERM["describe"](directory, helper)
    if (selector and pins["release"] != selector) or (
        not selector and pins != reviewed
    ):
        raise s.SafeSwitchError("Public release bytes changed")
    return dict(pins, store=str(directory), rollback=bool(selector))


def plan(mode=None, selector=None):
    before = source()
    bundle = public_release(selector) if mode == "terminology" else None
    inventory = json.loads(s.run("ansible-inventory", "-i", INVENTORY, "--list"))
    hosts = inventory["_meta"]["hostvars"]
    active = set(inventory["active_clients"]["hosts"])
    configs = json.loads(
        s.run(
            "nix",
            "eval",
            "--no-update-lock-file",
            "--json",
            ".#nixosConfigurations",
            "--apply",
            "builtins.attrNames",
        )
    )
    if not active or not active <= hosts.keys() or not active <= set(configs):
        raise s.SafeSwitchError("Active inventory and flake configurations disagree")

    versions = {}
    if mode == "annotate":
        # Restrict evaluation to active inventory members, including hubs.
        if not all(re.fullmatch(r"[a-z0-9][a-z0-9-]*", h) for h in active):
            raise s.SafeSwitchError("Invalid active inventory host")
        versions = json.loads(
            s.run(
                "nix",
                "eval",
                "--no-update-lock-file",
                "--json",
                ".#nixosConfigurations",
                "--apply",
                "systems: builtins.listToAttrs (map (name: let "
                "app = systems.${name}.config.services.luxnix.lxAnnotateLocal; "
                "in { inherit name; value = if !app.enable then null "
                'else if app.runtime.mode == "wheel" then app.runtime.packageVersion '
                'else throw (name + ": expected wheel mode"); }) '
                + "["
                + " ".join(map(json.dumps, sorted(active)))
                + "]"
                + ")",
            )
        )
        active = {host for host in active if versions[host] is not None}
        if any(not versions[h] for h in active):
            raise s.SafeSwitchError("Missing LX-Annotate wheel version")

    def inspect(host):
        if host not in active:
            return dict(Host=host, Action="excluded")
        ssh = connection(host, hosts[host])
        row = dict(Host=host, Address=ssh[-1])
        if mode == "annotate":
            row["Annotate"] = versions[host]
        try:
            s.remote(ssh, "true")
        except s.SafeSwitchError as error:
            if not re.search(
                r"(Connection timed out|No route to host|"
                r"Network is unreachable|Connection refused)$",
                str(error),
            ):
                raise
            return dict(row, Action="offline")
        current, profile = observe(host, ssh)
        if bundle is not None:
            helper = current + "/sw/bin/lux-terminology"
            if (
                s.remote(
                    ssh,
                    f"if test -x {helper}; then echo enabled; else echo disabled; fi",
                )
                != "enabled"
            ):
                return dict(row, Action="excluded")
            live = json.loads(s.remote(ssh, helper, "status"))
            data = dict(bundle, live=live)
            action = "status"
            if bundle:
                wanted = {p["name"] + "@" + p["version"] for p in bundle["packages"]}
                matches = (
                    live["verified"]
                    and live["release"] == bundle["release"]
                    and wanted <= set(live["bundles"])
                )
                action = "current" if matches else "publish"
            return dict(
                row,
                Current=current,
                Profile=profile,
                Desired=bundle.get("release", ""),
                Action=action,
                Terminology=data,
            )
        desired = s.build(ROOT, host)
        if not CLOSURE.fullmatch(desired):
            raise s.SafeSwitchError(f"{host}: invalid build result")
        action = "current" if current == profile == desired else "switch"
        return dict(
            row, Current=current, Profile=profile, Desired=desired, Action=action
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(inspect, sorted(hosts)))
    if source() != before:
        raise s.SafeSwitchError("Source changed during planning")
    if all(row["Action"] in ("excluded", "offline") for row in rows):
        raise s.SafeSwitchError("No reachable active clients")
    return dict(before, Hosts=rows)


def privileged(ssh, password, command, *, check=False):
    flags = ["-k", "-S", "-p", ""] if password else ["-n"]
    if check:
        flags.append("-l")
    result = subprocess.run(
        ["ssh", *ssh, shlex.join(["sudo", *flags, "-u", "root", "--", *command])],
        input=password,
        capture_output=True,
    )
    if result.returncode:
        raise s.SafeSwitchError("Remote sudo authorization or execution failed")
    return result.stdout.decode().strip()


def terminology_worker(phase, row, ssh, sudo):
    data = row["Terminology"]
    store = data["store"]
    release = data["release"]
    live = data["live"]
    if not TERM["STORE"].fullmatch(store) or not re.fullmatch("[a-f0-9]{64}", release):
        raise s.SafeSwitchError("Invalid terminology release")
    directory = HISTORY / release
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    helper = row["Current"] + "/sw/bin/lux-terminology"
    args = [store, live["release"], live["revision"], release]
    if phase == "prepare":
        s.run("check-connectivity", row["Host"])
        sudo([helper, "publish", *args], check=True)
        s.copy_closure(ssh, store)
    result = json.loads(sudo([helper, phase, *args]))
    if phase == "publish":
        if result["release"] != release or not result["verified"]:
            raise s.SafeSwitchError("Unconfirmed terminology release")
        receipt = directory / f"{row['Host']}-{time.time_ns()}.json"
        with receipt.open("x") as stream:
            json.dump(dict(row, verified=result), stream, sort_keys=True)
        print(f"{row['Host']} verified {release}, receipt {receipt}")


def worker(phase, row, password):
    host, desired = row["Host"], row["Desired"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", host) or not CLOSURE.fullmatch(
        row["Current"]
    ):
        raise s.SafeSwitchError("Invalid host or current closure")
    if not row.get("Terminology") and not CLOSURE.fullmatch(desired):
        raise s.SafeSwitchError("Invalid release host or closure")
    if source() != row["Source"]:
        raise s.SafeSwitchError("Release checkout changed")
    variables = json.loads(s.run("ansible-inventory", "-i", INVENTORY, "--host", host))
    ssh = connection(host, variables)
    if ssh[-1] != row["Address"] or observe(host, ssh) != [
        row["Current"],
        row["Profile"],
    ]:
        raise s.SafeSwitchError(f"{host}: target drift, replan")

    def sudo(command, *, check=False):
        return privileged(ssh, password, command, check=check)

    if row.get("Terminology"):
        return terminology_worker(phase, row, ssh, sudo)
    annotate = bool(row.get("Annotate"))
    if phase == "prepare":
        s.run("check-connectivity", host)
        impact = s.prepare(ssh, desired, "switch")
        print(host, *s.describe(impact))
        privileged(
            ssh,
            password,
            s.start_command(desired, "switch", None, annotate, annotate=annotate),
            check=True,
        )
    elif phase == "switch":
        identifier = s.start(
            ssh, desired, "switch", None, annotate, sudo=sudo, annotate=annotate
        )
        s.await_acknowledgement(ssh, desired, identifier, sudo=sudo)
        s.verify(ssh, desired, "switch")
        print(f"{host} accepted and persisted {desired} ({identifier})")
    else:
        raise s.SafeSwitchError("Unknown release phase")


if __name__ == "__main__":
    os.environ["ANSIBLE_CONFIG"] = str(ROOT / "conf/connectivity-ansible.cfg")
    try:
        if sys.argv[1] == "plan":
            print(json.dumps(plan(*sys.argv[2:]), sort_keys=True))
        elif sys.argv[1] == "retain":
            bundle = json.loads(sys.argv[2])["Terminology"]
            release, store = bundle["release"], bundle["store"]
            if not re.fullmatch("[a-f0-9]{64}", release) or not TERM["STORE"].fullmatch(
                store
            ):
                raise s.SafeSwitchError("Invalid retention request")
            directory = HISTORY / release
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            link = directory / "bundle"
            if not link.is_symlink():
                s.run("nix-store", "--add-root", link, "--indirect", "--realise", store)
            if link.resolve(strict=True) != Path(store):
                raise s.SafeSwitchError("Retained release mismatch")
        else:
            worker(sys.argv[1], json.loads(sys.argv[2]), sys.stdin.buffer.read())
    except (
        s.SafeSwitchError,
        OSError,
        ValueError,
        subprocess.SubprocessError,
    ) as error:
        sys.exit(str(error))
