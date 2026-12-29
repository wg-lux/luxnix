from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "vault"
    / "site_enrollment_preflight.py"
)


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("site_enrollment_preflight", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def prepare_repository(tmp_path: Path) -> Path:
    files = {
        "ansible/inventory/hosts.ini": """
[all]
gs-02 ansible_host=172.16.255.22
gc-10 ansible_host=172.16.255.110

[active_clients]
gc-10

[lx_annotate_site]
gc-10

[endoreg_client]
gc-10
""",
        "ansible/inventory/group_vars/lx_annotate_site.yml": """
group_luxnix:
  vault.client.auth.method: '"approle"'
""",
        "conf/ssh-host-keys/known_hosts": (
            "gs-02,gs-02.intern,172.16.255.22 ssh-ed25519 hub-public-key\n"
            "gc-10,gc-10.intern,172.16.255.110 ssh-ed25519 synthetic-public-key\n"
        ),
        "systems/x86_64-linux/gc-10/default.nix": "{ ... }: {}\n",
    }
    for relative_path, content in files.items():
        path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content.strip() + "\n", encoding="utf-8")

    host_vars = tmp_path / "ansible/inventory/host_vars/gc-10.yml"
    host_vars.parent.mkdir(parents=True, exist_ok=True)
    host_vars.write_text(
        "\n".join(
            [
                f'luxnix_dev_repo: "{tmp_path}"',
                "host_luxnix:",
                '  vault.client.auth.deferUntilProvisioned: "true"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    return tmp_path


def successful_runner(
    repository: Path, *, dirty: bool = False, receiver_center: str = "center-a"
):
    target = {
        "hostname": "gc-10",
        "centerKey": "center-a",
        "vault": {
            "enable": True,
            "clientEnable": True,
            "address": "https://vault.endo-reg.net:8200",
            "caFile": "/etc/secrets/vault/hub-pki/vault-server-ca.pem",
            "authMethod": "approle",
            "roleIdFile": "/etc/secrets/vault/hub-pki/approle_role_id",
            "secretIdFile": "/etc/secrets/vault/hub-pki/approle_secret_id",
            "deferUntilProvisioned": True,
            "hubPkiEnable": True,
            "commonName": "gc-10.intern",
            "nodeSecretFile": "/etc/secrets/vault/hub-pki/source-node-secret",
            "recipientPublicKeyFile": (
                "/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem"
            ),
        },
        "ingress": {
            "enable": True,
            "requireMtls": True,
            "requireSecureTransport": True,
            "mtlsMetaKey": "HTTP_X_CLIENT_CERT_VERIFIED",
            "mtlsMetaValue": "SUCCESS",
            "provision": True,
            "vaultCA": True,
            "recipient": True,
        },
        "transfer": {
            "provision": True,
            "hubs": [{"nodeKey": "gs-02", "baseUrl": "https://gs-02.intern"}],
            "clientCertificateFile": "/var/lib/lx-annotate/hub-pki/client.crt",
            "clientKeyFile": "/var/lib/lx-annotate/hub-pki/client.key",
            "sourceNodeSecretFile": "/etc/secrets/vault/hub-pki/source-node-secret",
            "recipientPublicKeyFile": "/etc/secrets/vault/hub-pki/hub-recipient-current.pub.pem",
            "enable": True,
            "requireMtls": True,
            "caFile": "/etc/secrets/vault/hub-pki/vault-server-ca.pem",
        },
    }
    receiver = [
        {
            "nodeKey": "gc-10",
            "role": "site_node",
            "centerKey": receiver_center,
            "sharedSecretFile": "/etc/secrets/vault/hub-pki/gc-10-source-node-secret",
        }
    ]

    def runner(command: list[str], cwd: Path) -> str:
        assert cwd == repository
        if command[:3] == ["git", "rev-parse", "--show-toplevel"]:
            return str(repository)
        if command[:3] == ["git", "rev-parse", "HEAD"]:
            return "a" * 40
        if command[:3] == ["git", "branch", "--show-current"]:
            return "release"
        if command[:3] == ["git", "status", "--porcelain=v1"]:
            return " M unrelated.nix" if dirty else ""
        if command[0:3] == ["nix", "eval", "--json"]:
            assert command[3:5] == [".#nixosConfigurations", "--apply"]
            assert 'nodes."gc-10".config' in command[5]
            assert 'nodes.gs-02.config' in command[5]
            return json.dumps({**target, "receiver": receiver})
        raise AssertionError(f"unexpected command: {command}")

    return runner


def checks_by_id(report: dict[str, object]) -> dict[str, dict[str, str]]:
    return {
        check["id"]: check
        for check in report["checks"]  # type: ignore[union-attr]
    }


def test_ready_site_passes_every_non_secret_gate(tmp_path: Path) -> None:
    module = load_script()
    repository = prepare_repository(tmp_path)

    report = module.inspect_repository(
        repository,
        "gc-10",
        successful_runner(repository),
    )

    assert report["ready"] is True
    assert report["host"] == "gc-10"
    assert report["revision"] == "a" * 40
    assert all(check["status"] == "pass" for check in report["checks"])
    serialized = json.dumps(report)
    assert "synthetic-public-key" not in serialized
    assert "secret_id" not in serialized


def test_dirty_source_and_receiver_mismatch_fail_closed(tmp_path: Path) -> None:
    module = load_script()
    repository = prepare_repository(tmp_path)

    report = module.inspect_repository(
        repository,
        "gc-10",
        successful_runner(repository, dirty=True, receiver_center="wrong-center"),
    )
    checks = checks_by_id(report)

    assert report["ready"] is False
    assert checks["source.clean"]["status"] == "fail"
    assert checks["nix.receiver_contract"]["status"] == "fail"


def test_fleet_wide_defer_and_unpinned_identity_fail_closed(tmp_path: Path) -> None:
    module = load_script()
    repository = prepare_repository(tmp_path)
    (repository / "ansible/inventory/group_vars/lx_annotate_site.yml").write_text(
        'group_luxnix:\n  vault.client.auth.deferUntilProvisioned: "true"\n',
        encoding="utf-8",
    )
    (repository / "conf/ssh-host-keys/known_hosts").write_text(
        "gc-10 ssh-ed25519 synthetic-public-key\n",
        encoding="utf-8",
    )

    report = module.inspect_repository(
        repository,
        "gc-10",
        successful_runner(repository),
    )
    checks = checks_by_id(report)

    assert report["ready"] is False
    assert checks["enrollment.fleet_scope"]["status"] == "fail"
    assert checks["ssh.identity"]["status"] == "fail"


def test_inventory_group_name_is_not_accepted_as_a_host(tmp_path: Path) -> None:
    module = load_script()
    repository = prepare_repository(tmp_path)

    report = module.inspect_repository(
        repository,
        "gpu-client",
        successful_runner(repository),
    )
    checks = checks_by_id(report)

    assert report["ready"] is False
    assert checks["repository.paths"]["status"] == "fail"
    assert checks["inventory.host"]["status"] == "fail"


def test_controller_delivery_allows_distinct_durable_remote_source(
    tmp_path: Path,
) -> None:
    module = load_script()
    repository = prepare_repository(tmp_path)
    variables = repository / "ansible/inventory/host_vars/gc-10.yml"
    variables.write_text(
        variables.read_text().replace(str(tmp_path), "/home/admin/dev/luxnix")
    )
    assert not module.inspect_repository(
        repository, "gc-10", successful_runner(repository)
    )["ready"]
    report = module.inspect_repository(
        repository, "gc-10", successful_runner(repository), controller=True
    )
    assert report["ready"]
    # The controller exception never bypasses a dirty checkout or receiver mismatch.
    assert not module.inspect_repository(
        repository, "gc-10", successful_runner(repository, dirty=True), controller=True
    )["ready"]
    variables.write_text(
        variables.read_text().replace("/home/admin/dev/luxnix", "/tmp/luxnix")
    )
    report = module.inspect_repository(
        repository, "gc-10", successful_runner(repository), controller=True
    )
    assert not report["ready"]


def test_conflicting_site_addresses_block_registration(tmp_path: Path) -> None:
    module = load_script()
    repository = prepare_repository(tmp_path)
    inventory = repository / "ansible/inventory/hosts.ini"
    original = inventory.read_text()
    inventory.write_text(original + "\n[other]\nbackup ansible_host=backup.intern\n")
    report = module.inspect_repository(repository, "gc-10", successful_runner(repository))
    assert report["ready"]
    for conflict in (
        "gc-10 ansible_host=172.16.255.111",
        "gc-11 ansible_host=172.16.255.110",
    ):
        inventory.write_text(original.replace("[all]", "[all]\n" + conflict))
        report = module.inspect_repository(repository, "gc-10", successful_runner(repository))
        assert not report["ready"]


def test_conflicting_site_pin_blocks_registration(tmp_path: Path) -> None:
    module = load_script()
    repository = prepare_repository(tmp_path)
    registry = repository / "conf/ssh-host-keys/known_hosts"
    with registry.open("a") as pins:
        pins.write("gc-10.intern ssh-ed25519 conflicting-public-key\n")
    report = module.inspect_repository(repository, "gc-10", successful_runner(repository))
    assert checks_by_id(report)["ssh.identity"]["status"] == "fail"


def test_status_checks_both_pins_before_ssh(tmp_path: Path) -> None:
    module = load_script()
    repo = prepare_repository(tmp_path)
    registry = repo / "conf/ssh-host-keys/known_hosts"
    registry.write_text(registry.read_text().splitlines()[1] + "\n")
    report = module.inspect_repository(repo, "gc-10", successful_runner(repo))
    assert not report["ready"]
    checks = checks_by_id(report)
    assert checks["ssh.hub_identity"]["status"] == "fail"
    assert checks["inventory.address"]["status"] == checks["ssh.identity"]["status"] == "pass"
    assert "inventory.parse" not in checks
    with pytest.raises(ValueError, match="gs-02"):
        module.live_checks(repo, "gc-10", successful_runner(repo))


@pytest.mark.parametrize("report", ["", "0 0", "0 0 0\n0 0 0", "0 2 0", "0 0 1", "4 0 0", "0 0 0"])
def test_status_separates_migration_from_services(tmp_path: Path, report: str) -> None:
    module = load_script()
    repo = prepare_repository(tmp_path)

    def inspect(command: list[str], cwd: Path) -> str:
        assert cwd == repo
        assert command[0] == "ssh"
        assert "-oStrictHostKeyChecking=yes" in command
        assert "-oBatchMode=yes" in command
        assert "sudo" not in command[-1]
        assert "_SYSTEMD_INVOCATION_ID" in command[-1]
        if command[-2] == "admin@172.16.255.22":
            raise RuntimeError("untrusted remote diagnostic")
        assert command[-2] == "admin@172.16.255.110"
        assert "lx-annotate-celery-hub-transfer-worker.service" in command[-1]
        assert "luxnix-vault-issue-hub-client-certificate.timer" in command[-1]
        return "active\n" * 9 + "success\n" + report

    results = module.live_checks(repo, "gc-10", inspect)
    assert all(c.status == "pass" for c in results[:-2])
    assert results[-2].id == "gc-10.identity_migration"
    assert (results[-2].status == "pass") == (report == "0 0 0")
    assert results[-1].id == "gs-02" and results[-1].status == "fail"
    assert "untrusted remote diagnostic" not in str(results)


@pytest.mark.parametrize("section, key, value", [
    ("transfer", "hubs", [{"nodeKey": "gs-02", "baseUrl": "http://gs-02.intern"}]),
    ("transfer", "clientKeyFile", "/tmp/other"),
    ("transfer", "recipientPublicKeyFile", None),
    ("ingress", "requireMtls", False),
    ("ingress", "vaultCA", False),
    ("ingress", "recipient", False),
])
def test_preflight_rejects_mismatched_transfer_paths_and_trust(tmp_path, section, key, value):
    module = load_script()
    repo = prepare_repository(tmp_path)
    run = successful_runner(repo)

    def drift(command, cwd):
        output = run(command, cwd)
        if command[0] != "nix":
            return output
        config = json.loads(output)
        config[section][key] = value
        return json.dumps(config)

    report = module.inspect_repository(repo, "gc-10", drift)
    assert not report["ready"]
    failed = [check["id"] for check in report["checks"] if check["status"] == "fail"]
    assert failed == ["nix.hub_ingress" if section == "ingress" else "nix.transfer_contract"]


@pytest.mark.parametrize("failure", [None, "worker", "crl"])
def test_status_checks_renewal_worker_and_crl(tmp_path, monkeypatch, capsys, failure):
    module = load_script()
    repo = prepare_repository(tmp_path)

    def inspect(command, cwd):
        probe = command[-1]
        units = probe.split("for unit in ")[1].split("; do")[0].split()
        states = ["active"] * len(units)
        if command[-2] == "admin@172.16.255.22":
            assert "luxnix-hub-crl.timer" in units and "/run/luxnix-hub-crl/ready" in probe
            states.append("closed" if failure == "crl" else "ready")
        elif failure == "worker":
            states[units.index("lx-annotate-celery-hub-transfer-worker.service")] = "failed"
        return "\n".join([*states, "success", "0 0 0"])

    live = module.live_checks
    monkeypatch.setattr(module, "live_checks", lambda path, site: live(path, site, inspect))
    assert module.main(["gc-10", "--repository", str(repo), "--status", "--json"]) == int(bool(failure))
    data = json.loads(capsys.readouterr().out)
    assert data["passed"] == (failure is None)
    failed = [check["id"] for check in data["checks"] if check["status"] == "fail"]
    assert failed == {
        None: [], "crl": ["gs-02.crl_gate"], "worker": ["gc-10.lx-annotate-celery-hub-transfer-worker"],
    }[failure]


@pytest.mark.parametrize("required, healthy", [
    ("vault.service", True), ("openbao.service", True), ("", False), ("vault.service openbao.service", False),
])
def test_probe_uses_exactly_the_configured_backend(tmp_path, required, healthy):
    module = load_script()
    repo = prepare_repository(tmp_path)

    def inspect(command, cwd):
        if command[-2] != "admin@172.16.255.22":
            raise RuntimeError("site outside this probe")
        # Run the actual remote shell logic without reading systemd or journals.
        stubs = f"""
hostname() {{ echo gs-02; }}
systemctl() {{
  case "$*" in
    *Requires) echo 'sysinit.target {required}' ;;
    *InvocationID) echo '' ;;
    *Result) echo success ;;
    'show {required} --value -p ActiveState') echo active ;;
    'show vault.service '*|'show openbao.service '*) echo failed ;;
    *) echo active ;;
  esac
}}
"""
        result = subprocess.run(["sh", "-c", stubs + command[-1]], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError("ambiguous dependency")
        return result.stdout

    checks = module.live_checks(repo, "gc-10", inspect)
    assert any(c.id == "gs-02.vault" and c.status == "pass" for c in checks) == healthy
