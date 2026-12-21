"""Arrays must be fully declared, installed on selected disks only and never degraded."""

import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from lx_administration.storage import boot_migration as migration
from lx_administration.storage import fresh_install as fresh

ROOT = Path(__file__).resolve().parents[1]
DISKS = ["/dev/disk/by-id/one", "/dev/disk/by-id/two"]


def config(members=DISKS, level=1):
    return {
        "disks": {"root": "/dev/disk/by-id/root", "a": DISKS[0], "b": DISKS[1]},
        "in_place": {
            "root_fs_type": "btrfs",
            "arrays": ["data"],
            "array_members": {"data": {"level": level, "members": members}},
            "other_encrypted": ["luxnix-data"],
            "secondary": [{"name": "luxnix-data", "device": "/dev/md/data", "fs_type": "btrfs"}],
        },
        "secure_boot": False,
        "remote_unlock": {"enable": False},
        "resume_device": "",
        "swap_devices": [],
        "mounts": {},
        "secret_contract": {"vault_server": False, "openbao": False},
        "admin": {"normal": True, "wheel": True, "hash_file": "/hash", "keys": ["key"]},
    }


def test_only_fresh_installation_accepts_arrays():
    fresh.validate_config(config())
    with pytest.raises(migration.MigrationError, match="cannot convert"):
        migration.validate_in_place(config())


@pytest.mark.parametrize(
    "members,level",
    [(DISKS[:1], 1), ([DISKS[0]] * 2, 1), (DISKS, 10), (DISKS, 5), ([DISKS[0], "/dev/disk/by-id/foreign"], 1)],
)
def test_incomplete_array_is_rejected(members, level):
    with pytest.raises(fresh.Error, match="storage.arrays"):
        fresh.validate_config(config(members, level))


def test_array_sharing_an_unselected_disk_is_never_stopped(monkeypatch):
    tree = {"blockdevices": [{"name": "/dev/sda", "type": "disk", "children": [{"name": "/dev/md0", "type": "raid1"}]}]}
    monkeypatch.setattr(migration, "run", lambda *a, **k: json.dumps(tree))
    plan = {"spec": {"disks": [{"path": "/dev/sda"}]}}
    monkeypatch.setattr(migration, "device_disks", lambda d: {1, 2})
    with pytest.raises(fresh.Error, match="unselected disk"):
        fresh.verify_existing_arrays(plan, {1})
    fresh.verify_existing_arrays(plan, {1, 2})


@pytest.mark.parametrize("change", [None, {"degraded": "1"}, {"level": "raid0"}, {"raid_disks": "3"}, "member"])
def test_created_array_must_be_complete(tmp_path, monkeypatch, change):
    state = tmp_path / "md127/md"
    state.mkdir(parents=True)
    values = {"level": "raid1", "raid_disks": "2", "degraded": "0"} | (change if isinstance(change, dict) else {})
    for name, value in values.items():
        (state / name).write_text(value + "\n")
    monkeypatch.setattr(fresh.Path, "resolve", lambda self, strict=False: Path("/dev/md127"))
    monkeypatch.setattr(fresh.os, "stat", lambda path: SimpleNamespace(st_rdev=DISKS.index(path)))
    monkeypatch.setattr(migration, "device_disks", lambda d: {0} if change == "member" else {0, 1})
    if change is None:
        fresh.verify_created_arrays({"config": config()}, tmp_path)
    else:
        with pytest.raises(fresh.Error, match="degraded"):
            fresh.verify_created_arrays({"config": config()}, tmp_path)


def test_module_validation_and_shared_layout():
    """Evaluate the module with stub options; no host closure is evaluated."""
    expression = """
      let
        f = builtins.getFlake ("git+file://" + toString ./.);
        lib = f.inputs.nixpkgs.lib;
        pkgs = f.inputs.nixpkgs.legacyPackages.x86_64-linux;
        any = lib.mkOption { type = lib.types.attrsOf lib.types.anything; default = { }; };
        evaluate = layout: arrays: let
          c = (lib.evalModules {
            specialArgs = { inherit pkgs; };
            modules = [ ./modules/nixos/luxnix/storage-arrays {
              options = {
                assertions = lib.mkOption { type = lib.types.listOf lib.types.attrs; };
                luxnix.storage.operatorUnlocked = any;
                disko = any; boot = any; environment = any; services = any; systemd = any;
              };
              config.luxnix.storage = { inherit arrays; operatorUnlocked = { enable = true; inherit layout; }; };
              config.disko.devices.disk = disko.disk;
            } ];
          }).config;
          disko = (builtins.elemAt (import ./systems/x86_64-linux/encrypted-layout.nix {
            inherit lib; config.luxnix.storage = { inherit arrays;
              operatorUnlocked = { enable = true; layout = "boot-luks"; }; };
          } { disko.devices.disk = { }; }).config.contents 1).content.disko.devices;
        in {
          failures = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
          inherit disko;
        };
        one = "/dev/disk/by-id/one"; two = "/dev/disk/by-id/two";
        array = members: { archive = { inherit members; level = 1; subvolumes.storage = "/archive"; }; };
      in {
        valid = evaluate "boot-luks" (array [ one two ]);
        single = (evaluate "boot-luks" (array [ one ])).failures;
        duplicate = (evaluate "boot-luks" (array [ one one ])).failures;
        legacy = (evaluate "legacy-containers" (array [ one two ])).failures;
      }
    """
    result = subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", expression],
        cwd=ROOT, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    value = json.loads(result.stdout)
    assert value["valid"]["failures"] == []
    content = value["valid"]["disko"]["mdadm"]["archive"]["content"]
    assert (content["type"], content["name"]) == ("luks", "luxnix-data-archive")
    members = value["valid"]["disko"]["disk"]
    assert {d["content"]["partitions"]["member"]["content"]["type"] for d in members.values()} == {"mdraid"}
    assert any("at least two" in m for m in value["single"])
    assert any("only one" in m for m in value["duplicate"])
    assert any("boot-luks" in m for m in value["legacy"])
