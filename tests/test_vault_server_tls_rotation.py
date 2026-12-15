from __future__ import annotations

import grp
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts/vault/maintain-server-tls.sh"
AUTH_CLASSIFIER = REPO_ROOT / "scripts/vault/classify-auth-error.sh"


def _run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        check=check,
        capture_output=True,
        text=True,
    )


def _fingerprint(certificate: Path) -> str:
    result = subprocess.run(
        ["openssl", "x509", "-in", certificate, "-noout", "-fingerprint", "-sha256"],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _classify_auth_error(tmp_path: Path, error: str) -> str:
    error_file = tmp_path / "vault.stderr"
    error_file.write_text(error)
    result = subprocess.run(
        ["bash", str(AUTH_CLASSIFIER), str(error_file)],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def test_vault_auth_errors_have_distinct_safe_states(tmp_path: Path) -> None:
    cases = [
        (
            "tls: failed to verify certificate: "
            "x509: certificate signed by unknown authority",
            "tls-trust-failed",
        ),
        (
            "Error making API request.\nCode: 503. Errors:\n* Vault is sealed",
            "vault-sealed",
        ),
        (
            "dial tcp 172.16.255.22:8200: connect: connection refused",
            "vault-unreachable",
        ),
        ("Code: 403. Errors:\n* permission denied", "auth-rejected"),
        ("an unexpected Vault response without credentials", "vault-error"),
    ]

    for error, expected in cases:
        assert _classify_auth_error(tmp_path, error) == expected


def test_vault_leaf_rotation_preserves_ca_and_rejects_ca_replacement(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    state = tmp_path / "vault-pki"
    ca_cert = state / "ca.crt"
    ca_key = state / "ca.key"
    server_cert = state / "server.crt"
    server_key = state / "server.key"
    marker = tmp_path / "leaf-rotated"
    private = state / "private-recovery"
    private.mkdir(parents=True, mode=0o700)
    private_file = private / "credential"
    private_file.write_bytes(b"test credential")
    private_file.chmod(0o600)
    common_args = (
        "--state-dir",
        str(state),
        "--ca-cert",
        str(ca_cert),
        "--ca-key",
        str(ca_key),
        "--server-cert",
        str(server_cert),
        "--server-key",
        str(server_key),
        "--read-group",
        grp.getgrgid(os.getgid()).gr_name,
        "--ca-common-name",
        "Test Vault CA",
        "--server-common-name",
        "vault.endo-reg.net",
        "--ca-validity-days",
        "365",
        "--leaf-validity-days",
        "30",
        "--renew-before-days",
        "7",
        "--dns-name",
        "vault.endo-reg.net",
        "--dns-name",
        "gs-02.intern",
        "--ip-address",
        "172.16.255.22",
        "--rotation-marker",
        str(marker),
    )

    _run(*common_args)
    assert set(tmp_path.iterdir()) == {state, marker}
    first_ca = _fingerprint(ca_cert)
    first_leaf = _fingerprint(server_cert)
    assert marker.exists()
    subprocess.run(
        ["openssl", "verify", "-CAfile", ca_cert, "-purpose", "sslserver", server_cert],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["openssl", "x509", "-in", server_cert, "-noout", "-checkhost", "gs-02.intern"],
        check=True,
        capture_output=True,
        text=True,
    )

    _run(*common_args, "--force-renew")
    assert _fingerprint(ca_cert) == first_ca
    assert _fingerprint(server_cert) != first_leaf

    foreign_cert = tmp_path / "foreign-ca.crt"
    foreign_key = tmp_path / "foreign-ca.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-days",
            "30",
            "-subj",
            "/CN=Foreign CA",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-keyout",
            foreign_key,
            "-out",
            foreign_cert,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    untrusted = subprocess.run(
        ["openssl", "verify", "-CAfile", foreign_cert, server_cert],
        capture_output=True,
        text=True,
    )
    assert untrusted.returncode != 0

    current_leaf = _fingerprint(server_cert)
    shutil.copy2(foreign_cert, ca_cert)
    refused = _run(*common_args, "--force-renew", check=False)
    assert refused.returncode != 0
    assert "CA certificate and private key do not match" in refused.stderr
    assert _fingerprint(server_cert) == current_leaf

    assert stat.S_IMODE(ca_key.stat().st_mode) == 0o600
    assert stat.S_IMODE(server_key.stat().st_mode) == 0o640
    assert stat.S_IMODE(server_cert.stat().st_mode) == 0o644
    assert stat.S_IMODE(state.stat().st_mode) == 0o750
    assert stat.S_IMODE(private.stat().st_mode) == 0o700
    assert stat.S_IMODE(private_file.stat().st_mode) == 0o600


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_private_volume_root_group_is_explicit_and_tls_guarded() -> None:
    expression = r'''
      let f = builtins.getFlake ("git+file://" + builtins.toString ./.);
          lib = f.inputs.nixpkgs.lib;
          hub = f.nixosConfigurations.gs-02;
          group = hub.config.luxnix.generic-settings.sensitiveServiceGroupName;
          variant = rootGroup: (hub.extendModules { modules = [{
            luxnix.storage.operatorUnlocked.volumes.luxnix-secrets.rootGroup = lib.mkForce rootGroup;
          }]; }).config;
          permitted = variant group;
          client = (f.nixosConfigurations.gc-10.extendModules { modules = [{
            luxnix.storage.operatorUnlocked.layout = lib.mkForce "legacy-containers";
          }]; }).config;
          failures = c: map (a: a.message) (builtins.filter
            (a: !a.assertion
              && lib.hasPrefix "An operator-unlocked volume mounted at managedTls.stateDirectory" a.message)
            c.assertions);
      in {
        inherit group;
        clientGroup = client.luxnix.storage.operatorUnlocked.volumes.luxnix-secrets.rootGroup;
        clientScript = client.systemd.services.luxnix-storage-permissions-luxnix-secrets.script;
        hubScript = permitted.systemd.services.luxnix-storage-permissions-luxnix-secrets.script;
        activation = permitted.system.activationScripts.luxnixPrivateStorageRoots.text;
        accepted = failures permitted;
        rejectedRoot = failures (variant "root");
        rejectedOther = failures (variant "wheel");
      }
    '''
    result = subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", expression],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["clientGroup"] == "root"
    assert "chmod 0700 /var/lib/luxnix-secrets" in data["clientScript"]
    assert data["accepted"] == []
    assert len(data["rejectedRoot"]) == len(data["rejectedOther"]) == 1
    root = "/var/lib/luxnix-vault-pki"
    for key in ("hubScript", "activation"):
        changes = [shlex.split(line) for line in data[key].splitlines()
                   if line.strip() and Path(shlex.split(line)[0]).name in {"chmod", "chown"}]
        assert any(args[1:] == ["0750", root] for args in changes)
        assert any(args[1:] == [f"root:{data['group']}", root] for args in changes)
        assert all(len(args) == 3 for args in changes)
        assert all(args[-1] in {root, "/var/lib/luxnix-vault-tls.luks"} for args in changes)
    assert "chmod 0600 /var/lib/luxnix-vault-tls.luks" in data["hubScript"]


def test_vault_tls_uses_central_yaml_and_a_testable_maintenance_script() -> None:
    host_vars = (REPO_ROOT / "ansible/inventory/host_vars/gs-02.yml").read_text()
    module = (REPO_ROOT / "modules/nixos/luxnix/vault/tools/server.nix").read_text()

    assert "vault.server.managedTls.enable" in host_vars
    assert "/var/lib/luxnix-vault-pki/ca.crt" in host_vars
    assert "lx-annotate-selfsigned.crt" not in host_vars
    assert "scripts/vault/maintain-server-tls.sh" in module


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_vault_encrypted_mount_gates_services_and_preserves_raft() -> None:
    expression = r"""
      let
        f0 = builtins.getFlake ("git+file://" + builtins.toString ./.);
        f = f0 // { nixosConfigurations = builtins.mapAttrs (_: h: h.extendModules {
          modules = [{ luxnix.storage.operatorUnlocked.layout = "legacy-containers"; }];
        }) f0.nixosConfigurations; };
        lib = f.inputs.nixpkgs.lib;
        inspect = host: let
          c = host.config;
          directory = c.luxnix.vault.server.managedTls.stateDirectory;
          unit = name: {
            inherit (c.systemd.services.${name}) bindsTo unitConfig;
            preflight = c.systemd.services.${name}.serviceConfig.ExecStartPre or [];
          };
        in {
          filesystem = c.fileSystems.${directory} or null;
          managedFilesystem = c.fileSystems."/etc/secrets/vault" or null;
          enrollmentFilesystems = map (path: c.fileSystems.${path} or null)
            [ "/var/lib/luxnix-vault-site-lifecycle" "/root/vault-enrollment" ];
          managed = unit "managed-secrets-setup";
          salts = unit "lx-annotate-identity-salts";
          saltFilesystems = map (path: c.fileSystems.${path} or null)
            [ "/var/lib/lx-annotate-identity-salts" "/var/lib/lx-annotate/data/.identity-salt-recovery" ];
          vault = unit "vault";
          tls = unit "luxnix-vault-managed-server-tls";
          inherit (c) swapDevices;
          zram = c.zramSwap.enable;
          resume = c.boot.resumeDevice;
          gptGenerator = c.systemd.generators.systemd-gpt-auto-generator;
          sleep = c.systemd.sleep.settings.Sleep;
          raft = toString c.services.vault.storagePath;
        };
      in {
        enabled = inspect f.nixosConfigurations.gs-02;
        disabled = inspect (f.nixosConfigurations.gs-02.extendModules {
          modules = [{
            luxnix.vault.server.managedTls.encryptedStorage = lib.mkForce false;
          }];
        });
        invalid = builtins.any (a: !a.assertion &&
          a.message == "Encrypted Vault TLS storage requires the Vault server and managed TLS.")
          (f.nixosConfigurations.gs-02.extendModules {
            modules = [{ luxnix.vault.server.managedTls.enable = lib.mkForce false; }];
          }).config.assertions;
      }
    """
    result = subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", expression],
        cwd=REPO_ROOT, check=True, capture_output=True, text=True, timeout=180,
    )
    cases = json.loads(result.stdout)
    enabled = cases["enabled"]
    assert enabled["filesystem"]["device"] == "/dev/mapper/luxnix-vault-pki"
    assert enabled["filesystem"]["fsType"] == "ext4"
    assert {"noauto", "nodev", "nosuid", "noexec"} <= set(enabled["filesystem"]["options"])
    assert enabled["swapDevices"] == []
    assert enabled["zram"] is True
    assert enabled["resume"] == ""
    assert enabled["gptGenerator"] == "/dev/null"
    for key in ("AllowHibernation", "AllowHybridSleep", "AllowSuspendThenHibernate"):
        assert enabled["sleep"][key] is False
    assert enabled["raft"] == "/var/lib/vault"
    managed_fs = enabled["managedFilesystem"]
    assert managed_fs["device"] == "/var/lib/luxnix-vault-pki/managed-secrets"
    assert managed_fs["fsType"] == "none"
    assert {"bind", "noauto", "nodev", "nosuid", "noexec",
            "x-systemd.requires-mounts-for=/var/lib/luxnix-vault-pki"} <= set(managed_fs["options"])
    assert "etc-secrets-vault.mount" in enabled["managed"]["bindsTo"]
    assert "/etc/secrets/vault" in enabled["managed"]["unitConfig"]["RequiresMountsFor"]
    assert "/etc/secrets/vault" in enabled["managed"]["unitConfig"]["AssertPathIsMountPoint"]
    assert cases["disabled"]["managedFilesystem"]["device"] == managed_fs["device"]
    for filesystem, directory in zip(
        enabled["enrollmentFilesystems"], ("site-lifecycle", "site-enrollment")
    ):
        assert filesystem["device"] == f"/var/lib/luxnix-vault-pki/{directory}"
        assert filesystem["fsType"] == "none"
        assert {"bind", "noauto", "nodev", "nosuid", "noexec",
                "x-systemd.requires-mounts-for=/var/lib/luxnix-vault-pki"} <= set(filesystem["options"])
    assert all(fs is not None for fs in cases["disabled"]["enrollmentFilesystems"])
    salt_paths = ["/var/lib/lx-annotate-identity-salts",
                  "/var/lib/lx-annotate/data/.identity-salt-recovery"]
    for filesystem, directory in zip(
        enabled["saltFilesystems"], ("identity-salt-recovery", "identity-salt-replica")
    ):
        assert filesystem["device"] == f"/var/lib/luxnix-vault-pki/{directory}"
        assert {"bind", "noauto", "nodev", "nosuid", "noexec",
                "x-systemd.requires-mounts-for=/var/lib/luxnix-vault-pki"} <= set(filesystem["options"])
    for key in ("RequiresMountsFor", "AssertPathIsMountPoint"):
        assert set(salt_paths) <= set(enabled["salts"]["unitConfig"][key])
    assert all(fs is not None for fs in cases["disabled"]["saltFilesystems"])
    for service in ("tls", "vault"):
        assert "var-lib-luxnix\\x2dvault\\x2dpki.mount" in enabled[service]["bindsTo"]
        expected_mounts = {"/var/lib/luxnix-vault-pki"}
        if service == "vault":
            expected_mounts.add("/var/lib/vault")
        assert expected_mounts <= set(enabled[service]["unitConfig"]["RequiresMountsFor"])
        mount_assertion = enabled[service]["unitConfig"]["AssertPathIsMountPoint"]
        assert "/var/lib/luxnix-vault-pki" in (mount_assertion if isinstance(mount_assertion, list) else [mount_assertion])
        assert "var-lib-luxnix\\x2dvault\\x2dpki.mount" not in cases["disabled"][service]["bindsTo"]
    assert "verify-vault-secret-storage" in str(enabled["tls"]["preflight"])
    assert cases["disabled"]["filesystem"]["device"] == enabled["filesystem"]["device"]
    assert cases["invalid"] is True
