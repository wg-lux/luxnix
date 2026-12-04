"""Evaluate the generated hosts: inventory overrides must not drop mount guards."""

import json
import re
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
SECRETS = "/var/lib/luxnix-secrets"
APPLICATION = "/var/lib/lx-annotate"
DATABASE = "/var/lib/postgresql"
RECOVERY = APPLICATION + "/data/.identity-salt-recovery"
PRIVATE = [
    "/etc/secrets/vault",
    "/var/lib/lx-annotate-identity-salts",
    RECOVERY,
    "/var/endoreg-service-user/lx-annotate-wheel/conf",
]


def test_fleet_inventory_defaults_and_all_host_assertions():
    inventory = (ROOT / "ansible/inventory/hosts.ini").read_text()
    def members(group):
        block = inventory.split("[" + group + "]", 1)[1].split("[", 1)[0]
        return sorted(line.split()[0] for line in block.splitlines() if line.strip() and not line.lstrip().startswith("#"))
    fleet = members("active_clients")
    assert members("operator_unlocked_secrets") == fleet
    expression = r'''
      let f = builtins.getFlake ("git+file://" + builtins.toString ./.);
      inspect = name: let c = f.nixosConfigurations.${name}.config; in {
        enabled = c.luxnix.storage.operatorUnlocked.enable;
        layout = c.luxnix.storage.operatorUnlocked.layout;
        migration = c.luxnix.storage.operatorUnlocked.migration.enable;
        unlockMethod = c.luxnix.storage.operatorUnlocked.unlockMethod;
        clientRole = c.roles.endoreg-client.enable;
        failures = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
        baselineFailures = map (a: a.message) (builtins.filter (a: !a.assertion)
          (f.nixosConfigurations.${name}.extendModules { modules = [{ luxnix.storage.operatorUnlocked.enable = f.inputs.nixpkgs.lib.mkForce false; }]; }).config.assertions);
        prepare = c.systemd.services.luxnix-storage-migrate.serviceConfig.ExecStart or null;
        dependencies = c.systemd.services.luxnix-storage-migrate.unitConfig or {};
        mountOptions = map (v: c.fileSystems.${v.mountPoint}.options)
          (builtins.filter (v: v.container != null
            && c.luxnix.storage.operatorUnlocked.enable
            && c.luxnix.storage.operatorUnlocked.layout == "legacy-containers")
            (builtins.attrValues c.luxnix.storage.operatorUnlocked.volumes));
      }; in builtins.listToAttrs (map (name: { inherit name; value = inspect name; }) FLEET)
    '''.replace("FLEET", "[ " + " ".join(json.dumps(name) for name in fleet) + " ]")
    result = subprocess.run(["nix", "eval", "--impure", "--json", "--expr", expression], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr
    for host, settings in json.loads(result.stdout).items():
        assert settings["enabled"], host
        assert settings["unlockMethod"] == "passphrase", host
        expected = settings["failures"] + ([
            "EndoReg clients require encrypted operator storage for secrets and application data."
        ] if settings["clientRole"] else [])
        assert sorted(settings["baselineFailures"]) == sorted(expected), (host, settings)
        # gc-10 retains its installed containers by owner decision 2026-11-04; gc-09
        # retains them, with container migration, until its plaintext root is converted.
        legacy = host in {"gc-09", "gc-10"}
        assert settings["layout"] == ("legacy-containers" if legacy else "boot-luks"), host
        assert (settings["prepare"] is not None) == (host == "gc-09"), host
        if legacy:
            assert settings["migration"] == (host == "gc-09"), host
            assert len(settings["mountOptions"]) == 2, host
            assert all({"noauto", "nofail"} <= set(options) for options in settings["mountOptions"]), host
        else:
            assert settings["mountOptions"] == [], host


def test_client_hash_source_is_accepted_by_account_provisioning():
    """managed-secrets must create the client hash with a mode prepare_accounts accepts."""
    module = (ROOT / "modules/nixos/roles/managed-secrets/default.nix").read_text()
    block = re.search(r"\n    client_user_password_hash = \{\n(.*?)\n    \};\n", module, re.S)
    assert block, "client_user_password_hash definition not found"
    permissions = re.search(r'^\s*permissions = "([0-7]+)";', block.group(1), re.M)
    assert permissions, "client_user_password_hash permissions not found"
    migration = (ROOT / "lx_administration/storage/operator_migration.py").read_text()
    assert "stat.S_IMODE(info.st_mode) in (0o400, 0o600)" in migration
    assert int(permissions.group(1), 8) in (0o400, 0o600)


