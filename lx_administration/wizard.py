"""Preview machine setup, use --apply to edit the checkout or run STAGE for one step.

Use network for Ethernet and fleet settings, encrypt for in-place encryption or
continue [HOST] to resume a fresh installation.
"""

import argparse
import difflib
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
import stat
import subprocess
import sys

import yaml
from pydantic import ValidationError

from lx_administration import wizard_hardware as hw

from lx_administration.autoconf.config import AutoconfConfig
from lx_administration.encryption_choices import LX_ROOT_GUIDANCE
from lx_administration.utils.file_operations import atomic_create_file
from lx_administration.yaml import load_unique_yaml, load_unique_yaml_file
from scripts.vault.site_enrollment_preflight import HOST_PATTERN, parse_inventory, ssh_identity_status

PURPOSES = Path(__file__).with_name("machine-purposes.yml")
INVENTORY = Path("ansible/inventory")
HOSTS = INVENTORY / "hosts.ini"
HOME_HOSTS = INVENTORY / "home-hosts.yml"
SSH_REGISTRY = Path("conf/ssh-host-keys/known_hosts")
NETWORK = PURPOSES.with_name("wizard-network.yml")
NODES = "luxnix.lxAnnotateLocal.hub.nodeProvisioning.nodes"
SITE = {"lx_annotate_site", "endoreg_client"}
ADMIN = "hub_enrollment_admin_access"
ENGLISH = "language_english"
CENTER = r"[a-z][a-z0-9_-]*"


def optional(path):
    return load_unique_yaml_file(path) if path.exists() else {}


def routes(addresses):
    """Use only the configured site contract or explicitly reviewed routes."""
    network = load_unique_yaml_file(NETWORK)
    if (
        not isinstance(network, dict)
        or set(network) != {"servers", "inference"}
        or not all(isinstance(v, dict) for v in network.values())
    ):
        raise ValueError("Invalid network catalog")
    servers = network["servers"]
    common = optional(INVENTORY / "group_vars/all/30-nix.yml").get("group_luxnix", {})
    site = optional(INVENTORY / "group_vars/lx_annotate_site.yml")
    client = site.get("group_luxnix", {})
    nodes = site.get("group_services", {}).get(NODES, "")
    primary = common.get("generic_settings.network.serviceHosts.vault", '""').strip('"')
    hubs = re.findall(r'nodeKey\s*=\s*"([a-z0-9-]+)"[^{}]*role\s*=\s*"central_hub"', nodes)
    hub = hubs[0] if len(hubs) == 1 and hubs[0] in addresses else ""
    receiver_nodes = ""
    if hub:
        receiver_nodes = optional(INVENTORY / f"host_vars/{hub}.yml").get("host_services", {}).get(NODES, "")
    if primary in addresses and primary not in servers and "vault.client.address" in client:
        servers[primary] = dict(
            url=client["vault.client.address"].strip('"'), backend=common.get("vault.backend", '"vault"').strip('"')
        )
    choices = []
    remote = []
    for entries in (servers, network["inference"]):
        for name, spec in entries.items():
            if (
                not isinstance(name, str)
                or not HOST_PATTERN.fullmatch(name)
                or name not in addresses
                or not isinstance(spec, dict)
            ):
                raise ValueError("Expected a known server identity")
            url = spec.get("url", "")
            if not isinstance(url, str) or not re.fullmatch(
                r"https://[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[1-9][0-9]{0,4})?", url
            ):
                raise ValueError("Use an HTTPS server origin")
            if entries is servers:
                if set(spec) != {"url", "backend"} or spec["backend"] not in ("vault", "openbao"):
                    raise ValueError("Invalid vault route")
                study = bool(
                    receiver_nodes and primary == name and client.get("vault.client.address") == json.dumps(url)
                )
                choices.append(dict(Host=name, Label=url, Backend=spec["backend"], Study=study))
            else:
                files = {"caFile", "clientCertificateFile", "clientKeyFile"}
                if (
                    set(spec) != files | {"url", "provider", "model", "centers"}
                    or spec["provider"] not in ("ollama", "vllm")
                    or not re.fullmatch(r"[a-zA-Z0-9._:/+-]+", spec["model"])
                    or not isinstance(spec["centers"], list)
                    or not spec["centers"]
                    or not all(re.fullmatch(CENTER, c) for c in spec["centers"])
                    or len({spec[f] for f in files}) != 3
                    or not all(
                        re.fullmatch(r"/(?:etc/secrets|run/secrets)(?:/[a-zA-Z0-9_+-][a-zA-Z0-9_+.-]*)+", spec[f])
                        for f in files
                    )
                ):
                    raise ValueError("Inference needs approved centers, a model and distinct runtime mTLS paths")
                values = {k: spec[k] for k in sorted(files | {"provider", "model"})}
                remote.append(dict(Host=name, Label=url, Centers=spec["centers"], Values=dict(values, baseUrl=url)))
    return choices, remote, hub, receiver_nodes


def catalog(hardware=None, local=False):
    config = AutoconfConfig.load("autoconf/config.yml")
    if config.source_layout.inventory.hosts_file != HOSTS.resolve() or config.nix_output != Path.cwd():
        raise ValueError("Run from the canonical checkout with local inventory and system paths")
    addresses, groups = parse_inventory(HOSTS)
    common = [config.inventory_system_group, "operator_unlocked_secrets"]
    purposes = []
    entries = load_unique_yaml_file(PURPOSES)
    if not isinstance(entries, dict) or not entries:
        raise ValueError("Expected a mapping of machine purposes")
    for key, spec in entries.items():
        if (
            not isinstance(key, str)
            or not HOST_PATTERN.fullmatch(key)
            or not key[0].isalpha()
            or not isinstance(spec, dict)
            or set(spec) - {"label", "groups", "roles"}
            or not isinstance(spec.get("label"), str)
            or not spec["label"].strip()
            or not spec["label"].isprintable()
            or not isinstance(spec.get("groups"), list)
            or not isinstance(spec.get("roles", []), list)
        ):
            raise ValueError("Invalid machine purpose definition")
        names = common + spec["groups"]
        roles = spec.get("roles", [])
        if (
            not all(isinstance(n, str) and n.isidentifier() for n in names)
            or len(set(names)) != len(names)
            or {"all", ADMIN, ENGLISH}.intersection(names)
            or (SITE.intersection(names) and not SITE.issubset(names))
            or not all(isinstance(r, str) and re.fullmatch(r"[a-z][a-z0-9-]*", r) for r in roles)
            or len(set(roles)) != len(roles)
            or "endoreg-client" in roles
        ):
            raise ValueError(f"Invalid groups or roles for {key}")
        study = SITE.issubset(names)
        vpn = not study and any(
            optional(INVENTORY / f"group_vars/{group}.yml").get("group_roles", {}).get("aglnet.client.enable") == "true"
            for group in spec["groups"]
        )
        purposes.append(dict(ID=key, Label=spec["label"], Groups=names, Study=study, Roles=roles, VPN=vpn))
    servers, inference, hub, nodes = ([], [], "", "") if local else routes(addresses)
    if local:
        purposes = [p for p in purposes if not p["Study"]]
        if not purposes:
            raise ValueError("No standalone purpose configured")
    taken = set(groups).union(*groups.values(), addresses.values())
    taken.update(re.findall(r'\bnodeKey\s*=\s*"([^"]+)"', nodes))
    taken.update(p.stem for p in (INVENTORY / "host_vars").glob("*"))
    taken.update(p.name for p in Path("systems/x86_64-linux").glob("*"))
    taken.update(optional(HOME_HOSTS).get("hosts", {}))
    taken.update(p.stem for p in (INVENTORY / "host_vars/home").glob("*.yml"))
    return dict(
        Checkout=str(Path.cwd())
        if not Path.cwd().is_relative_to("/tmp") and re.fullmatch(r"(/[a-zA-Z0-9_-]+)+", str(Path.cwd()))
        else "",
        Existing=sorted(h for h in addresses if HOST_PATTERN.fullmatch(h)),
        Purposes=purposes,
        Servers=servers,
        Inference=inference,
        Receiver=hub,
        RAID=hw.MINIMUM_MEMBERS,
        Disks=[d.label() for d in hardware.disks] if hardware and hardware.uefi else [],
        Advice=list(hardware.advice())
        if hardware
        else ["Use --probe on the target and --hardware on the controller for disk selection."],
        Prefix=config.inventory_subnet,
        Centers=sorted(set(re.findall(r'\bcenterKey\s*=\s*"(' + CENTER + ')"', nodes))),
        Taken=sorted(taken),
    )


def patch(path, before, after):
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in difflib.unified_diff(
            before.splitlines(True),
            after.splitlines(True),
            f"a/{path}" if before or path.exists() else "/dev/null",
            f"b/{path}",
            n=1,
        )
    )


def receiver(host, center, hub):
    path = INVENTORY / f"host_vars/{hub}.yml"
    before = path.read_text()
    anchor = f'    {{ nodeKey = "{hub}"; displayName = "{hub} central hub";'
    entry = (
        f'    {{ nodeKey = "{host}"; displayName = "{host} site node"; role = "site_node";\n'
        f'      centerKey = "{center}";\n'
        f'      sharedSecretFile = "/etc/secrets/vault/hub-pki/{host}-source-node-secret"; }}\n'
    )
    after = before.replace(anchor, entry + anchor)
    nodes = load_unique_yaml(after)["host_services"][NODES]
    if before.count(anchor) != 1 or nodes.count(f'nodeKey = "{host}"') != 1:
        raise ValueError("Cannot safely identify the receiver list")
    return patch(path, before, after)


def initial_state_version():
    """Pin new hosts once to the reviewed NixOS release, independent of future upgrades."""
    lock = json.loads(Path("flake.lock").read_text())
    nodes = lock["nodes"]
    ref = nodes[nodes[lock["root"]]["inputs"]["nixpkgs"]]["original"]["ref"]
    release = re.fullmatch(r"nixos-([0-9]{2}\.(?:05|11))", ref)
    if not release:
        raise ValueError("Expected a stable NixOS release in flake.lock for the initial system state version")
    return json.dumps(release[1])


def study_home(host, platform):
    """Provide the study admin home without inheriting personal settings."""
    before = HOME_HOSTS.read_text()
    after, count = re.subn(r"^hosts:\n", f"hosts:\n  {host}: {{use_default_groups: false}}\n", before, flags=re.M)
    if count != 1 or load_unique_yaml(after)["hosts"].get(host) != {"use_default_groups": False}:
        raise ValueError("Cannot safely insert a study admin home in home-hosts.yml")
    path = INVENTORY / f"host_vars/home/{host}.yml"
    home = {"host_home_luxnix": {"luxnix.generic-settings.hostPlatform": platform}}
    return patch(HOME_HOSTS, before, after) + patch(path, "", yaml.safe_dump(home))


def plan_disks(host, hardware, selection, level, settings):
    disk_patch = ""
    layout, arrays = hw.layout(hardware, selection, level)
    if layout:
        selected = {hardware.disks[i - 1].path for i in selection}
        for directory, pattern in ((Path("systems/x86_64-linux"), "*/disks.nix"), (INVENTORY / "host_vars", "*.yml")):
            for file in directory.glob(pattern):
                if selected.intersection(re.findall(r"/dev/disk/by-id/[A-Za-z0-9._:+@-]+", file.read_text())):
                    raise ValueError("Selected disk already appears in host configuration")
        target = Path(f"systems/x86_64-linux/{host}/disks.nix")
        if target.exists() or target.is_symlink():
            raise ValueError(f"Refusing to overwrite {target}")
        disk_patch = patch(target, "", layout)
        settings.update(arrays)
    return disk_patch


def plan(a, reviewed=None, hardware=None, local=False):
    data = catalog(hardware, local)
    if reviewed is not None and reviewed != data:
        raise ValueError("Inventory or purposes changed during review. Restart the wizard.")
    purpose = next((p for p in data["Purposes"] if p["ID"] == a["Purpose"]), None)
    if not purpose or any(type(a[k]) is not bool for k in ("English", "HubAdmin")):
        raise ValueError("Invalid wizard selection")
    host, address, center = a["Host"], a["Address"], a["Center"]
    if (
        not HOST_PATTERN.fullmatch(host)
        or not host[0].isalpha()
        or host in data["Taken"]
        or address in data["Taken"]
        or not address.startswith(data["Prefix"])
        or ipaddress.IPv4Address(address).packed[-1] in (0, 255)
        or Path(a["Repo"]).is_relative_to("/tmp")
        or not re.fullmatch(r"(/[a-zA-Z0-9_-]+)+", a["Repo"])
    ):
        raise ValueError("Invalid or reserved machine identity or checkout")
    groups = purpose["Groups"].copy()
    existing = parse_inventory(HOSTS)[1]
    if any(n not in existing and not (INVENTORY / f"group_vars/{n}.yml").is_file() for n in groups[2:]):
        raise ValueError("Selected purpose references an unknown inventory group")
    if a["English"]:
        groups.append(ENGLISH)
    roles = {f"{role}.enable": "true" for role in purpose["Roles"]}
    if a.get("DeferVPN"):
        if not purpose["VPN"] or a["DeferVPN"] is not True:
            raise ValueError("VPN deferral is only available for optional client roles")
        roles["aglnet.client.enable"] = "lib.mkForce false"
    storage = "storage.operatorUnlocked."
    settings = {
        "generic-settings.hostPlatform": '"x86_64-linux"',
        "generic_settings.systemStateVersion": initial_state_version(),
        storage + "layout": '"boot-luks"',
        storage + "volumes": "lib.mkForce { }",
        storage + "bindMounts": "lib.mkForce { }",
        storage + "rootIdentity.requirePersistentDisk": "true",
    }
    server = next((r for r in data["Servers"] if r["Host"] == a.get("Server")), None)
    if a.get("Server") and not server:
        raise ValueError("Unknown central server")
    if server:
        settings["generic_settings.network.serviceHosts.vault"] = json.dumps(server["Host"])
        settings["vault.backend"] = json.dumps(server["Backend"])
        settings["vault.client.address"] = json.dumps(server["Label"])
        if not purpose["Study"]:
            settings["vault.client.hubSite.enable"] = "true"
            # Shared authentication defaults must not enroll a transfer node.
            settings["vault.client.hubPki.enable"] = "false"
    services = {}
    if a.get("Offload"):
        route = next((r for r in data["Inference"] if r["Host"] == a["Offload"] and center in r["Centers"]), None)
        if not route or not purpose["Study"]:
            raise ValueError("Unapproved inference server or center")
        services = {"luxnix.lxAnnotateLocal.runtime.llm." + k: json.dumps(v) for k, v in route["Values"].items()}
    hub_patch = ""
    if purpose["Study"]:
        if not re.fullmatch(CENTER, center):
            raise ValueError("Invalid center key")
        roles["endoreg-client.defaultCenterKey"] = json.dumps(center)
        settings["vault.client.auth.deferUntilProvisioned"] = "false"
        if a["HubAdmin"]:
            groups.append(ADMIN)
        if not server or not server["Study"]:
            raise ValueError("Study purpose requires the configured site contract")
        hub_patch = receiver(host, center, data["Receiver"])
        hub_patch += study_home(host, settings["generic-settings.hostPlatform"])
    elif center or a["HubAdmin"]:
        raise ValueError("Study settings require a study client")

    disk_patch = plan_disks(host, hardware, a.get("Selection"), a.get("Level", 0), settings)
    before = after = HOSTS.read_text()
    for group in ["all", *groups]:
        header = f"[{group}]\n"
        line = f"{host} ansible_host={address}" if group == "all" else host
        if f"[{group}]" not in after.splitlines() and (
            group in ("all", *purpose["Groups"]) or (INVENTORY / f"group_vars/{group}.yml").exists()
        ):
            after += "\n" + header
        after, count = re.subn("^" + re.escape(header), header + line + "\n", after, flags=re.M)
        if count != 1:
            raise ValueError(f"Expected one inventory section for {group}")
    variables = dict(luxnix_dev_repo=a["Repo"], template_name="main", host_roles=roles, host_luxnix=settings)
    if services:
        variables["host_services"] = services
    new = INVENTORY / "host_vars" / f"{host}.yml"
    return (
        patch(HOSTS, before, after)
        + patch(new, "", yaml.safe_dump(variables, sort_keys=False))
        + hub_patch
        + disk_patch
    )


def matching_keys(contents, aliases):
    """Let OpenSSH match hashed names, wildcards and alias lists."""
    for alias in aliases:
        result = subprocess.run(
            ["ssh-keygen", "-F", alias, "-f", "/dev/stdin"], input=contents, capture_output=True
        )
        if result.returncode not in (0, 1) or result.stderr:
            raise ValueError(f"Cannot check SSH host keys for {alias}")
        for line in result.stdout.splitlines():
            fields = line.split()
            if not fields or fields[0].startswith(b"#"):
                continue
            if fields[0].startswith(b"@"):
                raise ValueError(f"Review SSH trust markers for {alias} before adding keys")
            if fields[1:2] == [b"ssh-ed25519"]:
                yield alias, b" ".join(fields[1:3])


def trust_machine(addresses):
    host = input("Trust which inventory hostname on this computer? ").strip()
    if host in ("", "q", ":q"):
        return
    if host not in addresses or not HOST_PATTERN.fullmatch(host):
        raise ValueError("Unknown inventory hostname")
    address = str(ipaddress.ip_address(addresses[host]))
    owners = sorted(name for name, ip in addresses.items() if ip == address)
    if len(owners) > 1:
        raise ValueError(f"VPN address {address} is shared by {', '.join(owners)}. "
                         "Resolve the inventory conflict before trusting this address.")
    aliases = (host, f"{host}.intern", address)
    registry = SSH_REGISTRY.read_bytes() if SSH_REGISTRY.exists() else b""
    pins = list(matching_keys(registry, aliases))
    print("On the installed machine's trusted console, run:\n"
          "  sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub", file=sys.stderr)
    if pins:
        key = pins[0][1]
        if set(pins) != {(alias, key) for alias in aliases}:
            raise ValueError(f"Incomplete or conflicting entries in {SSH_REGISTRY}")
        print(f"Using the public key from {SSH_REGISTRY}", file=sys.stderr)
    else:
        print("No registry pin. On that console also run:\n"
              "  sudo cat /etc/ssh/ssh_host_ed25519_key.pub", file=sys.stderr)
        public = input("Paste the ssh-ed25519 public key only (:q cancels) ").strip()
        if public in ("", "q", ":q"):
            return
        key = b" ".join(public.encode().split()[:2])
    if not re.fullmatch(rb"ssh-ed25519 [A-Za-z0-9+/]{68}", key):
        raise ValueError("Expected an Ed25519 host public key")
    fingerprint = subprocess.run(
        ["ssh-keygen", "-E", "sha256", "-lf", "-"], input=key + b"\n", capture_output=True
    )
    if fingerprint.returncode or not fingerprint.stdout.strip().endswith(b"(ED25519)"):
        raise ValueError("Invalid Ed25519 host public key")
    target = Path.home() / ".ssh/known_hosts"
    print(f"Trust {', '.join(aliases)} in {target} only. No remote changes.\n"
          f"Compare with the console: {fingerprint.stdout.split()[1].decode()}", file=sys.stderr)
    if input(f"If identical, type trust {host} to append the key: ").strip() != f"trust {host}":
        return
    append_host_key(target, aliases, key)


def append_host_key(target, aliases, key):
    target.parent.mkdir(mode=0o700, exist_ok=True)
    directory = target.parent.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o022:
        raise ValueError(f"Check ownership and permissions of {target.parent}")
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(target, flags, 0o600), "a+b") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Expected a regular, unshared file at {target}")
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError(f"Check ownership and permissions of {target}")
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        contents = stream.read()
        missing = dict.fromkeys(aliases)
        for alias, existing in matching_keys(contents, aliases):
            if existing != key:
                raise ValueError(f"Conflicting SSH host key for {alias} in {target}. Investigate before connecting.")
            missing.pop(alias, None)
        if not missing:
            print(f"{aliases[0]} is already trusted in {target}")
            return
        separator = b"\n" if contents and not contents.endswith(b"\n") else b""
        stream.write(separator + ",".join(missing).encode() + b" " + key + b"\n")
    print(f"Added {', '.join(missing)} to {target}")


def ssh_guidance(host, address):
    aliases = f"{host},{host}.intern,{address}"
    status = ssh_identity_status(SSH_REGISTRY, host, address) if SSH_REGISTRY.is_file() else "missing"
    if status == "pinned":
        return f"Ed25519 entry found for {aliases}. Verify it at the installed system's console before SSH."
    if status != "missing":
        return f"""{status.capitalize()} Ed25519 registration for {aliases} in {SSH_REGISTRY}.
   Stop remote setup and investigate. Compare every alias with the trusted console fingerprint.
   Do not replace existing keys to connect. See docs/ssh-host-identity.md."""
    return f"""No Ed25519 host key registered for {aliases} in {SSH_REGISTRY}.
   On a new machine, local setup can continue. The sshd identity guard is inactive until registration and rebuild.
   After first boot, use the installed system's trusted console, never the installer key.
   sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
   sudo cat /etc/ssh/ssh_host_ed25519_key.pub
   If the file is missing, check systemctl status sshd. Never overwrite an existing identity.
   Verify the fingerprint independently. Record the aliases above followed by ssh-ed25519 and the public key.
   Review, commit and activate the rebuilt configuration to enable the guard.
   See docs/ssh-host-identity.md for first registration and recovery."""


def guide(host, address, study, server, raid, applied=False):
    if not HOST_PATTERN.fullmatch(host):
        raise ValueError("Invalid host")
    if study:
        print(LX_ROOT_GUIDANCE, file=sys.stderr)
    print(
        f"""
1  Controller · {"inventory already applied" if applied else "review and apply the patch after git apply --check"}
   Check firmware, disks.nix, accounts, network, initrd drivers and independent backups.
2  Start or resume preparation for {host} from a reviewed checkout:
   devenv shell luxnix install
   Select {host}. Review generated changes and commit the release before building.
   Use the target's measured profile. Keep backups and credentials on independent protected media.
3  Live installer · run the printed preview on the target. Verify every disk serial.
   Set or verify the admin password before typed erasure approval. See docs/admin-passwords.md.
4  Cold boot · unlock, log in, verify mounts, swap, sudo and backup restore.
   devenv shell luxnix inspect {host}
   {ssh_guidance(host, address)}
   For remote management, pin the verified key on the controller before running
   devenv shell check-connectivity {host}""",
        file=sys.stderr,
    )
    if raid:
        print(f"   RAID{raid} · check /archive, every MD member, synchronization, scrub and recovery.", file=sys.stderr)
    if server:
        print(
            f"5  Verify {server} TLS, policy, enrollment and per-host credentials. See docs/hub-secret-delivery.md.",
            file=sys.stderr,
        )
    else:
        print("5  Stay local. Later use luxnix transfer MANIFEST for a reviewed copy to a server.", file=sys.stderr)
    if study:
        print(
            "   Verify centers and deploy the receiver first. See docs/getting-started.md for registration.",
            file=sys.stderr,
        )


def transfer(argv):
    binary = os.environ.get("LUXNIX_WIZARD", "lux-wizard")
    parser = argparse.ArgumentParser(
        prog="luxnix transfer", description="Preview selected local vault records against a KV v2 server."
    )
    parser.add_argument("manifest", type=Path)
    modes = parser.add_mutually_exclusive_group()
    for mode in ("apply", "verify"):
        modes.add_argument("--" + mode, action="store_const", dest="phase", const=mode)
    args = parser.parse_args(argv)
    try:
        code = subprocess.run(
            [binary, "transfer", sys.executable, str(args.manifest.absolute()), args.phase or "preview"]
        ).returncode
    except OSError:
        parser.error("Use devenv shell luxnix transfer")
    if code:
        raise SystemExit(code)
    return


def run_stage(argv):
    from lx_administration import cli

    effects = {
        "check": "Validate the Autoconf configuration locally.",
        "generate": "Regenerate systems and homes from the current inventory.",
        "bootstrap": "Create or update local vault records and host keys using the selected inventory.",
        "profile": "Observe target disks and write a new hardware profile.",
        "install": "Check a profile or build a pinned installer. Disk erasure remains a separate installer step.",
        "inspect": "Check the current host and encrypted mounts.",
        "migrate": "Start or resume in-place encryption here. Review backups and recovery first.",
        "transfer": "Contact the selected KV server. Publication requires a separate typed confirmation.",
    }
    parser = argparse.ArgumentParser(prog="luxnix wizard run")
    parser.add_argument("stage", choices=effects)
    parser.add_argument("options", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    stage = args.stage
    print(effects[stage], file=sys.stderr, flush=True)
    if stage in ("check", "generate"):
        if args.options:
            parser.error("Autoconf stages take no extra arguments")
        if stage == "generate":
            subprocess.run(["devenv", "tasks", "run", "autoconf:check"], check=True)
        subprocess.run(["devenv", "tasks", "run", f"autoconf:{stage}"], check=True)
    elif stage == "bootstrap":
        if "--help" not in args.options and input("Update the local vault? [y/N] ").strip().lower() != "y":
            return
        subprocess.run(["devenv", "shell", "vault-bootstrap", *args.options], check=True)
    else:
        cli.main([stage, *args.options])


def encryption(binary, argv):
    from lx_administration import cli
    from lx_administration.encryption_choices import DEVICE_HINT, RAM_STEPS, STEPS, device_args
    from lx_administration.storage import boot_setup as setup

    def menu(keys):
        return [f"{key}  {STEPS[key][0]}" for key in keys]

    parser = argparse.ArgumentParser(
        prog="luxnix wizard encrypt",
        description="Detect how far in-place encryption is and continue, or run one named step.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n".join(menu(STEPS)),
    )
    parser.add_argument("--host", help="Inventory name of this machine (default: detect locally)")
    parser.add_argument("--device", metavar="/dev/DEVICE", help=DEVICE_HINT)
    parser.add_argument("--step", choices=STEPS, help="Run one named step (default: continue)")
    parser.add_argument("--launch-ram", action="store_true", help="Offer RAM boot for either start option or resume")
    args = parser.parse_args(argv)
    if args.launch_ram and args.step not in RAM_STEPS:
        parser.error("--launch-ram needs --step start, start-no-backup or resume")
    config = setup.DEFAULT_CONFIG_PATH
    try:
        host = args.host if args.host is not None else setup.current_host(config)
        spec, state = setup.target_spec(config, host)
        setup.show_target(spec, stream=sys.stderr)
    except setup.AlreadyEncrypted as done:
        print(done, done.fix, sep="\n", file=sys.stdout if args.step in {"status","verify"} else sys.stderr)
        if args.step in (None, "continue") and sys.stdin.isatty() and confirm("Inspect the encrypted storage now?"):
            cli.main(["inspect", args.host or setup.socket.gethostname().split(".", 1)[0]])
        return
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, setup.migration.explain_stop(error, retry="luxnix wizard encrypt"))

    if args.device is not None and not args.device.strip() and args.step != "format-usb":
        args.device = None
    action, ram, selected = args.step, args.launch_ram, args.device
    if action in (None, "continue"):
        from lx_administration.storage import encryption_guide

        try:
            device_args("continue", args.device)
        except ValueError as error:
            parser.error(str(error))
        try:
            chosen = encryption_guide.choose(spec, state, args.device)
        except (setup.migration.Stopped, EOFError, KeyboardInterrupt):
            chosen = None
        except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
            parser.exit(1, setup.migration.explain_stop(error, retry="devenv shell luxnix wizard encrypt"))
        if chosen is None:
            print("Stopped. Run luxnix wizard encrypt to continue.", file=sys.stderr)
            return
        if chosen.command:
            cli.main(list(chosen.command))
            return
        try:
            result = subprocess.run(
                [binary, "encrypt", *menu(chosen.steps)], stdout=subprocess.PIPE, text=True, check=True
            )
        except OSError:
            parser.error("Use devenv shell luxnix wizard encrypt")
        except subprocess.CalledProcessError:
            parser.error("Encryption interview stopped")
        choice = result.stdout.strip()
        if choice == "cancel":
            print("Cancelled. No storage step started.", file=sys.stderr)
            return
        action, _, mode = choice.partition(" ")
        if action not in chosen.steps or (mode and (action not in RAM_STEPS or mode != "ram")):
            parser.error("Invalid encryption selection")
        ram = mode == "ram"
        # Only migration steps take the drive that was selected for reading progress.
        selected = chosen.device if STEPS[action][1][0] == "migrate" else None
    try:
        device = device_args(action, selected)
    except ValueError as error:
        parser.error(str(error))
    cli.main([*STEPS[action][1], *(["--launch-ram"] if ram else []), *device, "--host", host])


def confirm(question):
    print(question + " [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() == "y"


def autoconf_offer():
    if confirm("Check and regenerate all managed systems and homes with Autoconf? No activation."):
        run_stage(["generate"])


def container_edit(host, before):
    """Add flat service settings while preserving unrelated inventory text and comments."""
    values = load_unique_yaml(before)
    if not isinstance(values, dict) or not isinstance(values.get("host_services", {}), dict):
        raise ValueError("Expected host YAML with a host_services mapping")
    services = values.get("host_services", {})
    if not all(isinstance(k, str) for k in services):
        raise ValueError("Expected text keys in host_services")

    def ask(label, pattern, default=None):
        while True:
            answer = input(f"{label} › ").strip()
            if answer in {"q", ":q"}:
                raise EOFError
            answer = answer or default
            if answer and re.fullmatch(pattern, answer):
                return answer
            print("Invalid value. Try again or type :q to cancel.")

    def number(label, maximum):
        while True:
            value = int(ask(label, r"[1-9][0-9]{0,9}"))
            if value <= maximum:
                return value
            print(f"Choose a number between 1 and {maximum}.")

    def unused(prefix):
        if any(key == prefix or key.startswith(prefix + ".") for key in services):
            raise ValueError(f"{prefix} already exists. Review it in Edit host YAML.")

    print(f"Add a Podman application on {host}. Inventory only. Type :q to cancel.")
    print("For LX-Annotate use the study-client role with built-in Nginx. See docs/getting-started.md#study-client.")
    print("Use a foreground image that writes to /data with a read-only root. Never enter credentials.")
    print("Need a dedicated mount? See docs/deploying-services-lx-annotate-style.md#prepare-application-storage")
    name = ask("Application name (lowercase letters, digits and hyphens)", r"[a-z0-9][a-z0-9-]*")
    prefix = f"luxnix.protectedApps.{name}"
    unused(prefix)
    path = r"(?:/[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)+"
    image = ask(
        "Registry/repository@sha256: followed by the 64 lowercase digest characters",
        r"[a-z0-9][a-z0-9.-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)+@sha256:[a-f0-9]{64}",
    )
    mount = ask("Dedicated encrypted mount on the host (absolute path)", path)
    if any(k.endswith(".dataMount") and v == json.dumps(mount) for k, v in services.items()):
        raise ValueError("Use a separate data mount for this application")
    additions = {
        f"{prefix}.image": json.dumps(image),
        f"{prefix}.dataMount": json.dumps(mount),
        f"{prefix}.uid": number("Numeric service UID with write access", 4294967294),
        f"{prefix}.gid": number("Numeric service GID", 4294967294),
    }
    mode = ask("1 No published port [default]   2 Local HTTP   3 Nginx HTTPS", "[123]", "1")
    if mode != "1":
        additions[f"{prefix}.http.containerPort"] = number("HTTP port inside the container", 65535)
        port = number("Free host port on 127.0.0.1", 65535)
        if any(k.endswith(".http.hostPort") and str(v) == str(port) for k, v in services.items()):
            raise ValueError("A container already uses that host port. Choose another loopback port.")
        additions[f"{prefix}.http.hostPort"] = port
    if mode == "3":
        print("Nginx serves HTTPS and redirects HTTP. Review firewall and authentication before activation.")
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        hostname = ask("DNS hostname covered by the certificate", rf"{label}(?:[.]{label})*")
        proxy = f'luxnix.nginxProxies."{hostname}"'
        unused(proxy)
        cert = ask("Certificate chain file on the host", path)
        key = ask("Private key file path on the host (never paste the key)", path)
        if key == cert or key.startswith("/nix/store/") or port in (80, 443):
            raise ValueError("Use separate TLS files, a runtime key outside the Nix store and a free backend port")
        additions[f"{proxy}.port"] = port
        additions[f"{proxy}.sslCertificate"] = json.dumps(cert)
        additions[f"{proxy}.sslCertificateKey"] = json.dumps(key)

    block = yaml.safe_dump({"host_services": additions}, sort_keys=False, width=4096).rstrip()
    if "host_services" in values:
        after = re.sub(r"^host_services:[ \t]*(?:\{\})?[ \t]*$", lambda _: block, before, count=1, flags=re.M)
    else:
        after = before.rstrip("\n") + "\n" + block + "\n"
    if load_unique_yaml(after) != values | {"host_services": services | additions}:
        raise ValueError("Cannot safely extend host_services. Use Edit host YAML and the service deployment guide.")
    return after


def existing_edit(answers):
    """Keep edits on a private copy and compare the exact input again before application."""
    host = answers["Host"]
    addresses, _ = parse_inventory(HOSTS)
    if not HOST_PATTERN.fullmatch(host) or host not in addresses:
        raise ValueError("Choose an existing inventory host")
    if answers["Action"] == "address":
        target = HOSTS
        before = target.read_text()
        new = answers["Address"]
        network = AutoconfConfig.load("autoconf/config.yml").inventory_subnet
        if (
            not new.startswith(network)
            or ipaddress.IPv4Address(new).packed[-1] in (0, 255)
            or new in addresses.values()
        ):
            raise ValueError("Invalid or reserved inventory address")
        after, n = re.subn(
            r"^([ \t]*" + re.escape(host) + r"[ \t]+ansible_host=)" + re.escape(addresses[host]) + r"(?=\s|$)",
            lambda m: m[1] + new,
            before,
            flags=re.M,
        )
        if n != 1:
            raise ValueError("Expected one literal ansible_host assignment")
        print("Review VPN routing.", ssh_guidance(host, new), file=sys.stderr)
    else:
        target = INVENTORY / f"host_vars/{host}.yml"
        if target.resolve() != target.absolute():
            raise ValueError("Refusing a linked inventory file")
        before = target.read_text() if target.exists() else ""
        if answers["Action"] == "app":
            try:
                after = container_edit(host, before)
            except (EOFError, KeyboardInterrupt):
                after = before
            return target, before, patch(target, before, after)
        editor = shlex.split(
            os.environ.get("VISUAL") or os.environ.get("EDITOR") or os.environ.get("LUXNIX_EDITOR", "nano")
        )
        if not editor:
            raise ValueError("Set EDITOR to an editor that waits until the file closes")
        print(
            f"Editing a private copy of {target}. Save and close to review. Keep credentials outside YAML.",
            file=sys.stderr,
        )
        with tempfile.TemporaryDirectory(prefix="luxnix-edit-") as directory:
            copy = Path(directory) / target.name
            copy.write_text(before)
            copy.chmod(0o600)
            subprocess.run([*editor, str(copy)], check=True, stdout=sys.stderr)
            if copy.is_symlink() or not copy.is_file():
                raise ValueError("Editor did not return a regular YAML file")
            after = copy.read_text()
        if after != before:
            values = load_unique_yaml(after)
            if not isinstance(values, dict) or not values:
                raise ValueError("Host variables must be a nonempty YAML mapping")
            for key in ("host_services", "host_roles", "host_luxnix", "host_nixos"):
                if key in values and not isinstance(values[key], dict):
                    raise ValueError(f"{key} must be a YAML mapping")
            if not after.endswith("\n"):
                after += "\n"
    return target, before, patch(target, before, after)


def apply_reviewed(draft, current):
    print(draft, file=sys.stderr)
    subprocess.run(["git", "apply", "--check", "-"], input=draft, text=True, check=True)
    if not confirm("Apply this diff locally? No commit, deployment or formatting."):
        print("Cancelled. No inventory changes.", file=sys.stderr)
        return False
    if not current():
        raise ValueError("Inputs changed during review")
    subprocess.run(["git", "apply", "-"], input=draft, text=True, check=True)
    print("Applied locally. Review new and changed files with git status --short.", file=sys.stderr)
    return True


def main(argv, *, registering=False):
    binary = os.environ.get("LUXNIX_WIZARD", "lux-wizard")
    parser = argparse.ArgumentParser(prog="luxnix wizard", description=__doc__)
    if argv and argv[0] == "encrypt":
        return encryption(binary, argv[1:])
    if argv and argv[0] == "continue":
        from lx_administration import setup_guide

        return setup_guide.main(argv[1:])
    if argv and argv[0] == "run":
        try:
            return run_stage(argv[1:])
        except (OSError, subprocess.CalledProcessError, EOFError):
            parser.error("Setup step stopped. Review the preceding diagnostics before continuing.")
    network = argv[:1] == ["network"]
    if network:
        parser.prog += " network"
        parser.description = "Choose Ethernet, inventory, SSH host trust or VPN enrollment and checks."
        parser.parse_args(argv[1:])
        argv = []
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--output", type=Path, help="Create a new private patch outside the checkout")
    modes.add_argument("--apply", action="store_true", help="Review and apply inventory files in this checkout")
    parser.add_argument("--local", action="store_true", help="Set up without a server or remote catalog")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--probe", type=Path, help="Capture a private target report to a new file")
    inputs.add_argument(
        "--hardware", type=Path, help="Read a target report for recommendations and fresh disk selection"
    )
    inputs.add_argument("--edit", metavar="HOST", help="Edit an existing host in a private copy using VISUAL or EDITOR")
    inputs.add_argument("--guide", help="Repeat the setup checklist for an inventory host")
    args = parser.parse_args(argv)
    output = args.output or args.probe
    try:
        if network:
            result = subprocess.run([binary, "network"], stdout=subprocess.PIPE, text=True, check=True)
            mode = result.stdout.strip()
            if mode.startswith("vpn-"):
                from lx_administration import wizard_vpn

                try:
                    return wizard_vpn.menu(mode, *parse_inventory(HOSTS))
                except EOFError:
                    return
            if mode not in ("fleet", "ssh-host"):
                print(result.stdout, end="")
                return
            addresses, _ = parse_inventory(HOSTS)
            print("VPN reservations (inventory only)", file=sys.stderr)
            for host, address in sorted(addresses.items()):
                print(f"  {host:<24} {address}", file=sys.stderr)
            if mode == "ssh-host":
                try:
                    return trust_machine(addresses)
                except EOFError:
                    return
        if output and output.resolve().is_relative_to(Path.cwd()):
            raise ValueError("Choose an output path outside the checkout")
        if (args.output or args.apply) and (args.guide or args.probe):
            parser.error("--output and --apply are for machine configuration only")
        if args.probe:
            report = hw.probe()
            atomic_create_file(destination=output, content=[report.model_dump_json(indent=2).encode()], file_mode=0o600)
            print(*report.advice(), sep="\n")
            return
        if args.guide:
            addresses, _ = parse_inventory(HOSTS)
            if args.guide not in addresses:
                raise ValueError("Unknown host")
            values = load_unique_yaml_file(INVENTORY / f"host_vars/{args.guide}.yml")
            settings = values["host_luxnix"]
            return guide(
                args.guide,
                addresses[args.guide],
                any(k.endswith(".defaultCenterKey") for k in values.get("host_roles", {})),
                settings.get("generic_settings.network.serviceHosts.vault"),
                settings.get("storage.arrays.archive.level"),
                applied=True,
            )
        hardware = hw.Hardware.model_validate_json(args.hardware.read_bytes()) if args.hardware else None
        if args.edit:
            answers = {"Action": "edit", "Host": args.edit}
        else:
            reviewed = catalog(hardware, args.local)
            interview = dict(reviewed, InventoryOnly=network or bool(output))
            if registering:
                interview["Existing"] = []  # Start at purpose selection. Taken still includes every existing host.
                interview["Advice"] = ["Choose a purpose. The installation guide will ask about the target disk later."]
            if network:
                for kind in ("Servers", "Inference"):
                    print(f"{kind} · {len(reviewed[kind])} approved", file=sys.stderr)
                    for route in reviewed[kind]:
                        scope = ", ".join(route.get("Centers", [])) or route.get("Backend")
                        print(f"  {route['Host']}  {route['Label']}  {scope}", file=sys.stderr)
                print("Edit a reservation or choose services for a new machine.", file=sys.stderr)
            result = subprocess.run([binary, json.dumps(interview)], stdout=subprocess.PIPE, text=True)
            if result.returncode == 3:
                raise SystemExit(3)
            result.check_returncode()
            answers = json.loads(result.stdout)
        action = answers.get("Action", "")
        if action in ("network", "encrypt"):
            if output or network:
                parser.error("Start the selected wizard separately from inventory preview")
            return main([action])
        if action == "continue":
            if output or network:
                parser.error("Run luxnix wizard continue separately")
            return main(["continue", answers["Host"]])
        if action == "generate":
            if output:
                parser.error("Choose an edit to write a patch. Regeneration writes directly to the checkout.")
            return autoconf_offer()
        if action in ("edit", "address", "app"):
            target, before, draft = existing_edit(answers)
            if not draft:
                print("No changes.", file=sys.stderr)
                return
        elif not answers["Purpose"]:
            parser.error("No inventory purpose returned by the interview")
        else:
            draft = plan(answers, reviewed, hardware, args.local)
        apply = args.apply or (bool(action) and not output and sys.stdin.isatty())
        if apply:
            def current():
                if action:
                    return (target.read_text() if target.exists() else "") == before
                return draft == plan(answers, reviewed, hardware, args.local)

            if not apply_reviewed(draft, current):
                return
            if action:
                return autoconf_offer()
        elif output:
            atomic_create_file(destination=output, content=[draft.encode()], file_mode=0o600)
            print(f"Created {output}. Review with git apply --stat and git apply --check.", file=sys.stderr)
        else:
            print(draft, end="")
        if action:
            print("After applying the patch, run devenv shell luxnix wizard run generate.", file=sys.stderr)
            return
        if registering:
            if confirm("Continue preparing this machine now?"):
                return main(["continue", answers["Host"]])
            print("Resume with devenv shell luxnix install and select " + answers["Host"])
            return
        guide(
            answers["Host"], answers["Address"], answers["Center"], answers.get("Server"), answers.get("Level"),
            applied=apply,
        )
        if apply and sys.stdin.isatty() and confirm("Continue with these steps now?"):
            main(["continue", answers["Host"]])
    except ValidationError:
        parser.error("Invalid or ambiguous hardware report")
    except yaml.YAMLError:
        parser.error("Invalid YAML in configuration or inventory")
    except subprocess.CalledProcessError:
        parser.error("The selected step failed. Inspect the checkout before retrying.")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
