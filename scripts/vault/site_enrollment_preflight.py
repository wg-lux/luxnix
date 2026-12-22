#!/usr/bin/env python3
"""Validate the non-secret prerequisites for one Vault site enrollment."""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, cast

from lx_administration.yaml import load_unique_yaml_file


HOST_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
REQUIRED_GROUPS = frozenset({"active_clients", "gpu_client", "endoreg_client"})
RunCommand = Callable[[list[str], Path], str]


@dataclass(frozen=True)
class CheckResult:
    id: str
    status: str
    detail: str


def run_command(command: list[str], cwd: Path) -> str:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            check=True,
            timeout=15 if command[0] == "ssh" else None,
            capture_output=True,
            text=True,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("connection timed out") from error
    except FileNotFoundError as error:
        raise RuntimeError(f"required command is unavailable: {command[0]}") from error
    except subprocess.CalledProcessError as error:
        raise RuntimeError(
            f"{command[0]} exited with status {error.returncode}"
        ) from error
    return completed.stdout.strip()


def yaml_mapping(path: Path) -> dict[str, Any]:
    value = load_unique_yaml_file(path)
    if not isinstance(value, dict):
        raise ValueError(f"expected a YAML mapping: {path}")
    return cast(dict[str, Any], value)


def parse_inventory(path: Path) -> tuple[dict[str, str], dict[str, set[str]]]:
    host_addresses: dict[str, str] = {}
    groups: dict[str, set[str]] = {}
    current_group = "all"

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current_group = line[1:-1]
            groups.setdefault(current_group, set())
            continue
        if current_group.endswith(":vars") or current_group.endswith(":children"):
            continue

        fields = shlex.split(line, comments=True)
        if not fields or "=" in fields[0]:
            continue
        host = fields[0]
        groups.setdefault(current_group, set()).add(host)
        for field in fields[1:]:
            if field.startswith("ansible_host="):
                address = field.split("=", 1)[1]
                if host_addresses.setdefault(host, address) != address:
                    raise ValueError(f"conflicting inventory addresses for {host}")

    return host_addresses, groups


def literal_ip(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(address)
    except ValueError:
        return None  # Unrelated inventory entries may use DNS names.


def normalize_boolean(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    return None


def ssh_identity_status(registry: Path, host: str, address: str) -> str:
    expected_aliases = {host, f"{host}.intern", address}
    pinned = False
    keys = set()
    for raw_line in registry.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) < 3 or fields[1] != "ssh-ed25519":
            continue
        aliases = set(fields[0].split(","))
        if expected_aliases & aliases:
            keys.add(fields[2])
            pinned |= expected_aliases <= aliases
    if not keys:
        return "missing"
    if len(keys) > 1:
        return "conflicting"
    return "pinned" if pinned else "incomplete"


def ssh_identity_is_pinned(registry: Path, host: str, address: str) -> bool:
    return ssh_identity_status(registry, host, address) == "pinned"


def _target_eval_expression(host: str) -> str:
    if not HOST_PATTERN.fullmatch(host):
        raise ValueError("invalid inventory host")
    return f'nodes: let c = nodes."{host}".config; ' + """
      site = c.services.luxnix.lxAnnotateLocal.hub;
      server = nodes.gs-02.config;
      hub = server.services.luxnix.lxAnnotateLocal.hub;
      pki = server.luxnix.vault.server.hubPki;
      central = builtins.filter (node: node.role == "central_hub") site.nodeProvisioning.nodes;
    in {
      receiver = hub.nodeProvisioning.nodes;
      ingress = {
        inherit (hub.transferApi) enable requireMtls requireSecureTransport mtlsMetaKey mtlsMetaValue;
        provision = hub.nodeProvisioning.enable;
        vaultCA = pki.enable && hub.transferApi.clientCaFile == pki.caCertificateFile;
        recipient = builtins.elem
          "/etc/secrets/vault/hub-pki/hub-recipient-current.pem" hub.transferApi.recipientPrivateKeyFiles;
      };
      hostname = c.networking.hostName;
      centerKey = c.roles.endoreg-client.defaultCenterKey;
      vault = {
        enable = c.luxnix.vault.enable;
        clientEnable = c.luxnix.vault.client.enable;
        address = c.luxnix.vault.client.address;
        caFile = c.luxnix.vault.client.caCertFile;
        authMethod = c.luxnix.vault.client.auth.method;
        roleIdFile = c.luxnix.vault.client.auth.roleIdFile;
        secretIdFile = c.luxnix.vault.client.auth.secretIdFile;
        deferUntilProvisioned = c.luxnix.vault.client.auth.deferUntilProvisioned;
        hubPkiEnable = c.luxnix.vault.client.hubPki.enable;
        commonName = c.luxnix.vault.client.hubPki.commonName;
        nodeSecretFile = c.luxnix.vault.client.hubPki.nodeSecretFile;
        recipientPublicKeyFile = c.luxnix.vault.client.hubPki.recipientPublicKeyFile;
      };
      transfer = {
        inherit (site.outboundTransfer) enable requireMtls caFile clientCertificateFile
          clientKeyFile sourceNodeSecretFile recipientPublicKeyFile;
        provision = site.nodeProvisioning.enable;
        hubs = map (node: { inherit (node) nodeKey baseUrl; }) central;
      };
    }"""


def inspect_repository(
    repository: Path,
    host: str,
    runner: RunCommand = run_command,
    *,
    controller: bool = False,
) -> dict[str, object]:
    checks: list[CheckResult] = []

    def record(check_id: str, passed: bool, detail: str) -> None:
        checks.append(CheckResult(check_id, "pass" if passed else "fail", detail))

    repository = repository.resolve()
    inventory_path = repository / "ansible/inventory/hosts.ini"
    host_vars_path = repository / f"ansible/inventory/host_vars/{host}.yml"
    group_vars_path = repository / "ansible/inventory/group_vars/gpu_client.yml"
    generated_path = repository / f"systems/x86_64-linux/{host}/default.nix"
    ssh_registry = repository / "conf/ssh-host-keys/known_hosts"

    required_paths = [
        inventory_path,
        host_vars_path,
        group_vars_path,
        generated_path,
        ssh_registry,
    ]
    missing_paths = [
        path.relative_to(repository).as_posix()
        for path in required_paths
        if not path.is_file()
    ]
    record(
        "repository.paths",
        not missing_paths,
        "all canonical inputs exist"
        if not missing_paths
        else f"missing: {', '.join(missing_paths)}",
    )

    revision: str | None = None
    branch: str | None = None
    try:
        root = Path(
            runner(["git", "rev-parse", "--show-toplevel"], repository)
        ).resolve()
        revision = runner(["git", "rev-parse", "HEAD"], repository)
        branch = runner(["git", "branch", "--show-current"], repository) or "detached"
        record("source.root", root == repository, f"deployment source: {root}")
        dirty_lines = runner(
            ["git", "status", "--porcelain=v1", "--untracked-files=all"],
            repository,
        ).splitlines()
        record(
            "source.clean",
            not dirty_lines,
            "worktree is clean"
            if not dirty_lines
            else f"worktree has {len(dirty_lines)} changed path(s)",
        )
    except RuntimeError as error:
        record("source.git", False, str(error))

    address = ""
    if inventory_path.is_file():
        try:
            host_addresses, groups = parse_inventory(inventory_path)
            address = host_addresses.get(host, "")
            record(
                "inventory.host",
                bool(address),
                "exact host has an ansible_host address",
            )
            missing_groups = sorted(
                group
                for group in REQUIRED_GROUPS
                if host not in groups.get(group, set())
            )
            record(
                "inventory.groups",
                not missing_groups,
                "required site groups are present"
                if not missing_groups
                else f"missing groups: {', '.join(missing_groups)}",
            )
            # Enrollment handles credentials on both ends of this connection.
            if ssh_registry.is_file():
                try:
                    pinned_ssh_destination(repository, HUB, host_addresses)
                except (OSError, ValueError) as error:
                    record("ssh.hub_identity", False, str(error))
                else:
                    record("ssh.hub_identity", True, "gs-02 address and Ed25519 pin verified")
            site_ip = literal_ip(address)
            address_valid = site_ip is not None and all(
                other == host or literal_ip(value) != site_ip
                for other, value in host_addresses.items()
            )
            record(
                "inventory.address",
                address_valid,
                "site requires a unique literal inventory IP",
            )
        except (OSError, ValueError) as error:
            record("inventory.parse", False, f"inventory could not be parsed: {error}")

    host_defer: bool | None = None
    if host_vars_path.is_file():
        try:
            host_vars = yaml_mapping(host_vars_path)
            configured_source = host_vars.get("luxnix_dev_repo")
            record(
                "source.host_contract",
                (
                    isinstance(configured_source, str)
                    and Path(configured_source).is_absolute()
                    and not Path(configured_source).is_relative_to("/tmp")
                )
                if controller
                else configured_source == str(repository),
                "remote source is durable; controller only delivers credentials"
                if controller
                else "host deployment source matches this checkout"
                if configured_source == str(repository)
                else "host deployment source does not match this checkout",
            )
            host_luxnix = host_vars.get("host_luxnix")
            raw_defer = (
                host_luxnix.get("vault.client.auth.deferUntilProvisioned")
                if isinstance(host_luxnix, dict)
                else None
            )
            host_defer = normalize_boolean(raw_defer)
            record(
                "enrollment.host_state",
                host_defer is not None,
                f"host-scoped defer state is {str(host_defer).lower()}"
                if host_defer is not None
                else "host-scoped defer state is missing or invalid",
            )
        except (OSError, ValueError) as error:
            record(
                "host_vars.parse", False, f"host variables could not be parsed: {error}"
            )

    if group_vars_path.is_file():
        try:
            group_vars = yaml_mapping(group_vars_path)
            group_luxnix = group_vars.get("group_luxnix")
            shared_defer = (
                isinstance(group_luxnix, dict)
                and "vault.client.auth.deferUntilProvisioned" in group_luxnix
            )
            record(
                "enrollment.fleet_scope",
                not shared_defer,
                "temporary defer state is not fleet-wide"
                if not shared_defer
                else "gpu_client group contains the temporary defer state",
            )
        except (OSError, ValueError) as error:
            record(
                "group_vars.parse",
                False,
                f"GPU client variables could not be parsed: {error}",
            )

    if ssh_registry.is_file() and address:
        record(
            "ssh.identity",
            ssh_identity_is_pinned(ssh_registry, host, address),
            "one Ed25519 identity must pin hostname, FQDN, and inventory IP",
        )

    target_config: dict[str, Any] | None = None
    if generated_path.is_file():
        try:
            output = runner(
                [
                    "nix",
                    "eval",
                    "--json",
                    ".#nixosConfigurations",
                    "--apply",
                    _target_eval_expression(host),
                ],
                repository,
            )
            parsed = json.loads(output)
            target_config = parsed if isinstance(parsed, dict) else None
            record(
                "nix.target_eval",
                target_config is not None,
                "target configuration evaluates",
            )
        except (RuntimeError, json.JSONDecodeError) as error:
            record("nix.target_eval", False, f"target evaluation failed: {error}")

    center_key: str | None = None
    if target_config is not None:
        vault = target_config.get("vault")
        transfer = target_config.get("transfer")
        center_key_value = target_config.get("centerKey")
        center_key = (
            center_key_value
            if isinstance(center_key_value, str) and center_key_value
            else None
        )
        vault_expected = {
            "enable": True,
            "clientEnable": True,
            "address": "https://vault.endo-reg.net:8200",
            "caFile": "/etc/secrets/vault/hub-pki/vault-server-ca.pem",
            "authMethod": "approle",
            "roleIdFile": "/etc/secrets/vault/hub-pki/approle_role_id",
            "secretIdFile": "/etc/secrets/vault/hub-pki/approle_secret_id",
            "deferUntilProvisioned": host_defer,
            "hubPkiEnable": True,
            "commonName": f"{host}.intern",
            "nodeSecretFile": "/etc/secrets/vault/hub-pki/source-node-secret",
            "recipientPublicKeyFile": (
                "/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem"
            ),
        }
        transfer_expected = {
            "enable": True,
            "requireMtls": True,
            "caFile": vault_expected["caFile"],
            "clientCertificateFile": "/var/lib/lx-annotate/hub-pki/client.crt",
            "clientKeyFile": "/var/lib/lx-annotate/hub-pki/client.key",
            "sourceNodeSecretFile": vault_expected["nodeSecretFile"],
            "recipientPublicKeyFile": vault_expected["recipientPublicKeyFile"],
            "provision": True,
            "hubs": [{"nodeKey": HUB, "baseUrl": "https://gs-02.intern"}],
        }
        record(
            "nix.target_identity",
            target_config.get("hostname") == host and center_key is not None,
            "evaluated hostname and immutable center key are present",
        )
        record(
            "nix.vault_contract",
            vault == vault_expected,
            "Vault AppRole and PKI contract matches",
        )
        record(
            "nix.transfer_contract",
            transfer == transfer_expected,
            "require one gs-02 HTTPS destination and the Vault-backed mTLS, node and envelope files",
        )
        record(
            "nix.hub_ingress",
            target_config.get("ingress") == {
                "enable": True,
                "requireMtls": True,
                "requireSecureTransport": True,
                "mtlsMetaKey": "HTTP_X_CLIENT_CERT_VERIFIED",
                "mtlsMetaValue": "SUCCESS",
                "vaultCA": True,
                "recipient": True,
                "provision": True,
            },
            "require gs-02 HTTPS, verified client certificates, Vault client CA and recipient key",
        )

        receiver_nodes = target_config.get("receiver")
        matches = [
            node
            for node in receiver_nodes
            if isinstance(node, dict) and node.get("nodeKey") == host
        ] if isinstance(receiver_nodes, list) else []
        receiver_ok = (
            center_key is not None
            and len(matches) == 1
            and matches[0].get("role") == "site_node"
            and matches[0].get("centerKey") == center_key
            and matches[0].get("sharedSecretFile")
            == f"/etc/secrets/vault/hub-pki/{host}-source-node-secret"
        )
        record(
            "nix.receiver_contract",
            receiver_ok,
            "gs-02 has one matching site receiver identity",
        )
    ready = all(check.status == "pass" for check in checks)
    return {
        "schema_version": "1.0",
        "host": host,
        "repository": str(repository),
        "revision": revision,
        "branch": branch,
        "ready": ready,
        "checks": [asdict(check) for check in checks],
    }


HUB = "gs-02"
MIGRATION = "lx-annotate-identity-salt-migration.service"
COUNTS = ("blocked_groups", "pending_examiners", "examiner_failures")


def pinned_ssh_destination(
    repository: Path, host: str, addresses: dict[str, str] | None = None, *, user: str = "admin"
) -> list[str]:
    """Bind the requested inventory alias and unique address to one reviewed key."""
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", user):
        raise ValueError("Invalid SSH user")
    if addresses is None:
        addresses, _ = parse_inventory(repository / "ansible/inventory/hosts.ini")
    if not HOST_PATTERN.fullmatch(host) or host not in addresses:
        raise ValueError("Select one inventory host")
    address = addresses[host]
    ip = literal_ip(address)
    if ip is None or sum(literal_ip(v) == ip for v in addresses.values()) != 1:
        raise ValueError(f"{host} requires a unique inventory IP")
    registry = repository / "conf/ssh-host-keys/known_hosts"
    if not ssh_identity_is_pinned(registry, host, address):
        raise ValueError(f"Verify the SSH pin for {host} in {registry} before connecting")
    return [
        "-F", "/dev/null", "-oBatchMode=yes", "-oConnectTimeout=5",
        "-oStrictHostKeyChecking=yes", "-oUpdateHostKeys=no", "-oHostKeyAlgorithms=ssh-ed25519",
        f'-oUserKnownHostsFile="{registry}"', "-oGlobalKnownHostsFile=/dev/null", f"{user}@{address}",
    ]


def live_checks(repository: Path, site: str, runner: RunCommand = run_command) -> list[CheckResult]:
    """Inspect one site and its hub without sudo, a Vault login or any writes."""
    addresses, groups = parse_inventory(repository / "ansible/inventory/hosts.ini")
    if (
        not HOST_PATTERN.fullmatch(site)
        or site == HUB
        or any(site not in groups.get(group, set()) for group in REQUIRED_GROUPS)
    ):
        raise ValueError("select one active GPU client from inventory")
    hosts = (site, HUB)
    destinations = {host: pinned_ssh_destination(repository, host, addresses) for host in hosts}

    def inspect(host: str) -> list[CheckResult]:
        # Certificate issuance and CRL refresh are transient. Check their timers
        # and the same runtime gate nginx uses instead of requiring active oneshots.
        units = (
            ("vault", "luxnix-vault-publish-hub-client-ca", "luxnix-hub-crl-bootstrap", "luxnix-hub-crl.timer")
            if host == HUB else
            ("vault-auth-setup", "luxnix-vault-issue-hub-client-certificate.timer",
             "lx-annotate-celery-hub-transfer-worker")
        )
        units += ("managed-secrets-setup", "lx-annotate-runtime-env", "lx-annotate-hub-envelope-key-preflight",
                  "lx-annotate-hub-node-provisioning", "lx-annotate", "nginx")
        names = [unit if unit.endswith(".timer") else unit + ".service" for unit in units]
        # Select the backend required by the CA publisher, never whichever
        # happens to be running. Bind migration counters to this run, even
        # when the latest invocation failed before emitting its JSON summary.
        probe = f"""
set -eu
test "$(hostname)" = {host}
for unit in {" ".join(names)}; do
  if test "$unit" = vault.service; then
    unit=$(systemctl show luxnix-vault-publish-hub-client-ca.service --value -p Requires |
      tr ' ' '\\n' | grep -Ex '(vault|openbao)[.]service')
    case "$unit" in vault.service|openbao.service) ;; *) exit 1 ;; esac
  fi
  systemctl show "$unit" --value -p ActiveState
done
if test "{host}" = "{HUB}"; then
  if test -f /run/luxnix-hub-crl/ready; then echo ready; else echo closed; fi
fi
id=$(systemctl show {MIGRATION} --value -p InvocationID)
systemctl show {MIGRATION} --value -p Result
if test -n "$id"; then
  journalctl --namespace=lx-annotate -b "_SYSTEMD_INVOCATION_ID=$id" -o cat --no-pager |
    python3 -I -c 'import json, sys
for line in sys.stdin:
    if not line.startswith("{{"):
        continue
    try:
        report = json.loads(line)
    except ValueError:
        continue
    if isinstance(report, dict) and report.get("applied") is True and report.get("rolled_back") is False:
        counts = [report.get(k) for k in {json.dumps(COUNTS)}]
        if all(type(n) is int and n >= 0 for n in counts):
            print(*counts)'
  test "$id" = "$(systemctl show {MIGRATION} --value -p InvocationID)"
fi
"""
        command = ["ssh", "-n", *destinations[host], probe]
        try:
            lines = runner(command, repository).splitlines()
        except RuntimeError:
            return [CheckResult(host, "fail", "check pinned SSH access and systemd permissions")]
        checks: list[CheckResult] = []
        for index, unit in enumerate(units):
            active = lines[index : index + 1] == ["active"]
            checks.append(
                CheckResult(
                    f"{host}.{unit}",
                    "pass" if active else "fail",
                    "active" if active else "inspect unit dependencies and journal",
                )
            )
        result = lines[len(units) :]
        if host == HUB:
            ready = result[:1] == ["ready"]
            checks.append(CheckResult(f"{host}.crl_gate", "pass" if ready else "fail",
                                      "open" if ready else "check luxnix-hub-crl.service"))
            result = result[1:]
        values = result[1].split() if len(result) == 2 else []
        counts = {}
        if len(values) == len(COUNTS) and all(re.fullmatch(r"[0-9]{1,12}", n) for n in values):
            counts = dict(zip(COUNTS, map(int, values), strict=True))
        passed = bool(counts) and not any(counts.values()) and result[0] == "success"
        detail = json.dumps(counts, sort_keys=True) if counts else "latest applied migration report unavailable"
        checks.append(CheckResult(f"{host}.identity_migration", "pass" if passed else "fail", detail))
        return checks

    with ThreadPoolExecutor(max_workers=2) as pool:
        return [check for results in pool.map(inspect, hosts) for check in results]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate non-secret prerequisites for one Vault site enrollment.")
    parser.add_argument("host", help="Exact inventory hostname; groups are not accepted")
    parser.add_argument(
        "--repository",
        type=Path,
        default=Path.cwd(),
        help="Reviewed LuxNix deployment checkout (default: current directory)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="Read site and hub service status over pinned SSH")
    mode.add_argument(
        "--controller",
        action="store_true",
        help="Validate delivery from a separate controller checkout; no Nix activation",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON")
    args = parser.parse_args(argv)
    if not HOST_PATTERN.fullmatch(args.host):
        parser.error("host must be one lowercase inventory hostname")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.status:
        try:
            checks = live_checks(args.repository.resolve(), args.host)
        except (OSError, ValueError):
            checks = [CheckResult("inventory", "fail", "verify site groups, unique IPs and both SSH pins")]
        passed = all(c.status == "pass" for c in checks)
        if args.json:
            print(json.dumps({"mode": "status", "host": args.host, "passed": passed,
                              "checks": [asdict(c) for c in checks]}))
        else:
            for check in checks:
                print(f"{check.status.upper():4} {check.id}  {check.detail}")
            if any(c.id.endswith(".identity_migration") and c.status == "fail" for c in checks):
                print("Review the latest run in docs/center-identity-salt-activation.md before applying mappings.")
            print("Service and migration checks passed. Verify transfer receipts in Hub Export."
                  if passed else "Check failed. Resolve the first failure above before retrying.")
        return int(not passed)
    report = inspect_repository(args.repository, args.host, controller=args.controller)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"Vault site enrollment preflight: {report['host']}")
        print(f"Source: {report['repository']} @ {report['revision'] or 'unknown'}")
        for check in cast(list[dict[str, str]], report["checks"]):
            print(f"{check['status'].upper():4} {check['id']}: {check['detail']}")
        print("READY" if report["ready"] else "NOT READY")
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
