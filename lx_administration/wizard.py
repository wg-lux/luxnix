"""Preview machine setup, use --apply to edit the checkout or run STAGE for one step.

Use network for Ethernet and fleet settings or encrypt for in-place encryption.
"""

import argparse
import difflib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
import subprocess
import sys

import yaml
from pydantic import ValidationError

from lx_administration import wizard_hardware as hw

from lx_administration.autoconf.config import AutoconfConfig
from lx_administration.utils.file_operations import atomic_create_file
from lx_administration.yaml import load_unique_yaml, load_unique_yaml_file
from scripts.vault.site_enrollment_preflight import HOST_PATTERN, parse_inventory

PURPOSES = Path(__file__).with_name("machine-purposes.yml")
INVENTORY = Path("ansible/inventory")
HOSTS = INVENTORY / "hosts.ini"
NETWORK = PURPOSES.with_name("wizard-network.yml")
NODES = "luxnix.lxAnnotateLocal.hub.nodeProvisioning.nodes"
SITE = {"gpu_client", "endoreg_client"}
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
    site = optional(INVENTORY / "group_vars/gpu_client.yml")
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
        purposes.append(dict(ID=key, Label=spec["label"], Groups=names, Study=SITE.issubset(names), Roles=roles))
    servers, inference, hub, nodes = ([], [], "", "") if local else routes(addresses)
    if local:
        purposes = [p for p in purposes if not p["Study"]]
        if not purposes:
            raise ValueError("No standalone purpose configured")
    taken = set(groups).union(*groups.values(), addresses.values())
    taken.update(re.findall(r'\bnodeKey\s*=\s*"([^"]+)"', nodes))
    taken.update(p.stem for p in (INVENTORY / "host_vars").glob("*"))
    taken.update(p.name for p in Path("systems/x86_64-linux").glob("*"))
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
        Disks=[f"{d.path}  {d.size // 2**30} GiB" for d in hardware.disks] if hardware and hardware.uefi else [],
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
    storage = "storage.operatorUnlocked."
    settings = {
        "generic-settings.hostPlatform": '"x86_64-linux"',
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
    elif center or a["HubAdmin"]:
        raise ValueError("Study settings require a study client")

    disk_patch = ""
    layout = hw.layout(hardware, a.get("Selection"), a.get("Level", 0), settings)
    if layout:
        selected = {hardware.disks[i - 1].path for i in a["Selection"]}
        for directory, pattern in ((Path("systems/x86_64-linux"), "*/disks.nix"), (INVENTORY / "host_vars", "*.yml")):
            for file in directory.glob(pattern):
                if selected.intersection(re.findall(r"/dev/disk/by-id/[A-Za-z0-9._:+@-]+", file.read_text())):
                    raise ValueError("Selected disk already appears in host configuration")
        disk_patch = patch(Path(f"systems/x86_64-linux/{host}/disks.nix"), "", layout)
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


def guide(host, study, server, raid, applied=False):
    if not HOST_PATTERN.fullmatch(host):
        raise ValueError("Invalid host")
    print(
        f"""
1  Controller · {"inventory already applied" if applied else "review and apply the patch after git apply --check"}
   Check firmware, disks.nix, accounts, network, initrd drivers and independent backups.
   devenv tasks run autoconf:check
   devenv tasks run autoconf:generate
2  Local custody · follow docs/admin-passwords.md and docs/vault-setup.md.
   On encrypted storage, create or unlock the local vault. Review the inventory scope.
   devenv shell vault-bootstrap --local-hostname {host}
   Validate the unique admin pair and export the encrypted host credentials.
   Preserve an independent tested backup and separate master key before any erase.
3  Release · review tracked inputs and generated outputs. Use a clean pinned checkout.
   nix eval '.#nixosConfigurations.{host}.config.system.build.toplevel.drvPath'
   nix build '.#nixosConfigurations.{host}.config.system.build.toplevel' --no-link
4  Target console · boot trusted UEFI media, verify every serial. New disks only.
   devenv shell luxnix profile {host} --new-disks --output "$HOME/{host}.yml"
5  Reviewed checkout · transfer the profile privately if building elsewhere.
   devenv shell luxnix install --check-profile "$HOME/{host}.yml"
   devenv shell luxnix install --profile "$HOME/{host}.yml"
6  Installer · use the printed installer path with --list-credentials.
   Stage the exact files and journal on independent protected media. Run the preflight
   before typed erase approval following docs/boot-storage-quickstart.md.
7  Cold boot · unlock, log in, verify mounts, swap, sudo and backup restore.
   devenv shell luxnix inspect {host}
   For remote management only, pin SSH identity independently before running
   devenv shell check-connectivity {host}""",
        file=sys.stderr,
    )
    if raid:
        print(f"   RAID{raid} · check /archive, every MD member, synchronization, scrub and recovery.", file=sys.stderr)
    if server:
        print(
            f"8  Verify {server} TLS, policy, enrollment and per-host credentials. See docs/hub-secret-delivery.md.",
            file=sys.stderr,
        )
    else:
        print("8  Stay local. Later use luxnix transfer MANIFEST for a reviewed copy to a server.", file=sys.stderr)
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

    menu = [f"{key}  {label}" for key, (label, _) in STEPS.items()]
    parser = argparse.ArgumentParser(
        prog="luxnix wizard encrypt",
        description="Review this machine and choose one in-place encryption step.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n".join(menu),
    )
    parser.add_argument("--host", help="Inventory name of this machine (default: detect locally)")
    parser.add_argument("--device", metavar="/dev/DEVICE", help=DEVICE_HINT)
    parser.add_argument("--step", choices=STEPS, help="Run the chosen step without repeating the menu")
    parser.add_argument("--launch-ram", action="store_true", help="Offer RAM boot for either start option or resume")
    args = parser.parse_args(argv)
    if args.launch_ram and args.step not in RAM_STEPS:
        parser.error("--launch-ram needs --step start, start-no-backup or resume")
    config = setup.DEFAULT_CONFIG_PATH
    try:
        host = args.host if args.host is not None else setup.current_host(config)
        spec, _ = setup.target_spec(config, host)
        setup.show_target(spec, stream=sys.stderr)
    except setup.AlreadyEncrypted as done:
        print(done, done.fix, sep="\n", file=sys.stdout if args.step in {"status","verify"} else sys.stderr)
        return
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, setup.migration.explain_stop(error, retry="luxnix wizard encrypt"))

    action, ram = args.step, args.launch_ram
    if not action:
        print(DEVICE_HINT, file=sys.stderr)
        if args.device is None:
            print("To choose explicitly, run luxnix wizard encrypt --device /dev/DEVICE.", file=sys.stderr)
        else:
            print(f"Selected recovery device: {args.device!r}", file=sys.stderr)
        try:
            result = subprocess.run([binary, "encrypt", *menu], stdout=subprocess.PIPE, text=True, check=True)
        except OSError:
            parser.error("Use devenv shell luxnix wizard encrypt")
        except subprocess.CalledProcessError:
            parser.error("Encryption interview stopped")
        choice = result.stdout.strip()
        if choice == "cancel":
            print("Cancelled. No storage step started.", file=sys.stderr)
            return
        action, _, mode = choice.partition(" ")
        if action not in STEPS or (mode and (action not in RAM_STEPS or mode != "ram")):
            parser.error("Invalid encryption selection")
        ram = mode == "ram"
    try:
        device = device_args(action, args.device)
    except ValueError as error:
        parser.error(str(error))
    cli.main([*STEPS[action][1], *(["--launch-ram"] if ram else []), *device, "--host", host])


def confirm(question):
    print(question + " [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() == "y"


def autoconf_offer():
    if confirm("Check and regenerate all managed systems and homes with Autoconf? No activation."):
        run_stage(["generate"])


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
        print("Review VPN routing and verify SSH pins independently before remote use.", file=sys.stderr)
    else:
        target = INVENTORY / f"host_vars/{host}.yml"
        if target.resolve() != target.absolute():
            raise ValueError("Refusing a linked inventory file")
        before = target.read_text() if target.exists() else ""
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


def main(argv):
    binary = os.environ.get("LUXNIX_WIZARD", "lux-wizard")
    parser = argparse.ArgumentParser(prog="luxnix wizard", description=__doc__)
    if argv and argv[0] == "encrypt":
        return encryption(binary, argv[1:])
    if argv and argv[0] == "run":
        try:
            return run_stage(argv[1:])
        except (OSError, subprocess.CalledProcessError, EOFError):
            parser.error("Setup step stopped. Review the preceding diagnostics before continuing.")
    network = argv[:1] == ["network"]
    if network:
        parser.prog += " network"
        parser.description = "Choose an Ethernet plan, fleet inventory preview or temporary local activation."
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
            if result.stdout.strip() != "fleet":
                print(result.stdout, end="")
                return
            addresses, _ = parse_inventory(HOSTS)
            print("VPN reservations (inventory only)", file=sys.stderr)
            for host, address in sorted(addresses.items()):
                print(f"  {host:<24} {address}", file=sys.stderr)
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
            if args.guide not in parse_inventory(HOSTS)[0]:
                raise ValueError("Unknown host")
            values = load_unique_yaml_file(INVENTORY / f"host_vars/{args.guide}.yml")
            settings = values["host_luxnix"]
            return guide(
                args.guide,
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
            if network:
                for kind in ("Servers", "Inference"):
                    print(f"{kind} · {len(reviewed[kind])} approved", file=sys.stderr)
                    for route in reviewed[kind]:
                        scope = ", ".join(route.get("Centers", [])) or route.get("Backend")
                        print(f"  {route['Host']}  {route['Label']}  {scope}", file=sys.stderr)
                print("Edit a reservation or choose services for a new machine.", file=sys.stderr)
            result = subprocess.run([binary, json.dumps(interview)], stdout=subprocess.PIPE, text=True, check=True)
            answers = json.loads(result.stdout)
        action = answers.get("Action", "")
        if action in ("network", "encrypt"):
            if output or network:
                parser.error("Start the selected wizard separately from inventory preview")
            return main([action])
        if action == "generate":
            if output:
                parser.error("Choose an edit to write a patch. Regeneration writes directly to the checkout.")
            return autoconf_offer()
        if action in ("edit", "address"):
            target, before, draft = existing_edit(answers)
            if not draft:
                print("No changes.", file=sys.stderr)
                return
        elif not answers["Purpose"]:
            print("Cancelled. No patch created.", file=sys.stderr)
            return
        else:
            draft = plan(answers, reviewed, hardware, args.local)
        apply = args.apply or (bool(action) and not output and sys.stdin.isatty())
        if apply:
            print(draft, file=sys.stderr)
            subprocess.run(["git", "apply", "--check", "-"], input=draft, text=True, check=True)
            if not confirm("Apply this diff locally? No commit, deployment or formatting."):
                print("Cancelled. No inventory changes.", file=sys.stderr)
                return
            if action:
                changed = (target.read_text() if target.exists() else "") != before
            else:
                changed = draft != plan(answers, reviewed, hardware, args.local)
            if changed:
                raise ValueError("Inputs changed during review")
            subprocess.run(["git", "apply", "-"], input=draft, text=True, check=True)
            print("Applied locally. Review changes with git diff.", file=sys.stderr)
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
        guide(answers["Host"], answers["Center"], answers.get("Server"), answers.get("Level"), applied=apply)
    except ValidationError:
        parser.error("Invalid or ambiguous hardware report")
    except yaml.YAMLError:
        parser.error("Invalid YAML in configuration or inventory")
    except subprocess.CalledProcessError:
        parser.error("The selected step failed. Inspect the checkout before retrying.")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
