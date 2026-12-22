"""Exercise the shipped RAM policy without writing to the host's cgroups."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "modules/nixos/services/memory-balancer/balancer.py"
spec = importlib.util.spec_from_file_location("balancer", SOURCE)
balancer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(balancer)
MIB = 1 << 20
HOST = balancer.Sample(4000 * MIB, 1200 * MIB, False, 0)


def test_detection_includes_reclaimable_ram_but_never_adds_swap(tmp_path):
    info = tmp_path / "meminfo"
    info.write_text("MemTotal: 4000 kB\nMemFree: 1 kB\nMemAvailable: 1200 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
    assert balancer.sample(tmp_path) == (4000 * 1024, 1200 * 1024, False, None)
    (tmp_path / "pressure").mkdir()
    psi = tmp_path / "pressure/memory"
    psi.write_text("some avg10=20.00\nfull avg10=2.50 avg60=0.25\n")
    info.write_text("MemTotal: 8000 kB\nMemAvailable: 2400 kB\nSwapTotal: 5000 kB\nSwapFree: 10 kB\n")
    assert balancer.sample(tmp_path) == (8000 * 1024, 2400 * 1024, True, 2.5)
    psi.write_text("full avg10=nan\n")
    with pytest.raises(ValueError):
        balancer.sample(tmp_path)


@pytest.mark.parametrize("reading", ["", "-1 kB", "5000 kB", "1 MB", "0 kB\nMemAvailable: 100 kB"])
def test_reject_broken_telemetry(tmp_path, reading):
    (tmp_path / "meminfo").write_text(f"MemTotal: 4000 kB\nMemAvailable: {reading}\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
    with pytest.raises(ValueError):
        balancer.sample(tmp_path)


def test_cache_accounting_and_racing_counters(tmp_path):
    (tmp_path / "memory.current").write_text("4096\n")
    stats = tmp_path / "memory.stat"
    stats.write_text("file 4096\ninactive_file 3072\nactive_file 1024\n")
    assert balancer.working_set(tmp_path) == 1024
    stats.write_text("inactive_file 8192\n")
    assert balancer.working_set(tmp_path) == 0
    stats.write_text("inactive_file -1\n")
    with pytest.raises(ValueError):
        balancer.working_set(tmp_path)


@pytest.mark.parametrize(
    "host,expected",
    [
        (HOST, 2600),
        (HOST._replace(full=2), 2400),
        (HOST._replace(swap_tight=True), 2400),
        (HOST._replace(available=0), 1400),
        (HOST._replace(available=3000 * MIB), 3400),
        (HOST._replace(available=3000 * MIB, full=2), 3200),
    ],
)
def test_immediate_shared_budget(host, expected):
    assert balancer.budget(host, 2000 * MIB, 600 * MIB, host.total, 2) == (expected * MIB, 0)


def test_pressure_floor_overshoot_and_gradual_recovery():
    low = HOST._replace(available=0)
    high, count = balancer.budget(low, 0, 600 * MIB, HOST.total, 0)
    assert high == 256 * MIB
    for expected in [256, 256, 456, 656]:
        high, count = balancer.budget(HOST, 2000 * MIB, 600 * MIB, high, count)
        assert high == expected * MIB
    assert balancer.budget(low, 2000 * MIB, 600 * MIB, high, count) == (high, 0)
    assert balancer.budget(HOST, 60 * MIB, 600 * MIB, high, count) == (high, 0)


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_enrollment_defaults_and_conflicts():
    expression = r"""
      let
        lib = (builtins.getFlake ("git+file://" + toString ./.)).inputs.nixpkgs.lib;
        eval = settings: (lib.nixosSystem {
          system = "x86_64-linux";
          modules = [
            ./modules/nixos/services/memory-balancer
            {
              services.luxnix.memoryBalancer = settings;
              systemd.services.other.serviceConfig.Slice = "another.slice";
              systemd.services.off.enable = false;
              system.stateVersion = "26.11";
            }
          ];
        }).config;
        disabled = (eval {}).systemd;
        enabled = (eval { enable = true; }).systemd;
        invalid = eval {
          enable = true;
          services = [ "nix-daemon" "nix-gc" "typo" "off" "other" "luxnix-memory-balancer" ];
        };
        media = eval { enable = true; target = "lx-annotate-background"; };
        conflicts = c: builtins.length (builtins.filter
          (a: !a.assertion && lib.hasPrefix "memoryBalancer" a.message) c.assertions);
      in {
        dormant = !(disabled.services ? luxnix-memory-balancer)
          && !(disabled.slices ? system-luxwork)
          && !(disabled.services.nix-daemon.serviceConfig ? Slice);
        slice = enabled.services.nix-daemon.serviceConfig.Slice;
        baseline = enabled.slices.system-luxwork.sliceConfig.MemoryHigh;
        assignments = map (name: invalid.systemd.services.${name}.serviceConfig.Slice)
          [ "nix-daemon" "nix-gc" "other" ];
        conflicts = conflicts invalid;
        missingMedia = conflicts media;
        unrelated = media.systemd.services.nix-daemon.serviceConfig ? Slice;
        phantom = invalid.systemd.services ? typo;
      }
    """
    result = subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", expression],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "dormant": True,
        "slice": "system-luxwork.slice",
        "baseline": "85%",
        "conflicts": 4,
        "missingMedia": 1,
        "unrelated": False,
        "phantom": False,
        "assignments": ["system-luxwork.slice", "system-luxwork.slice", "another.slice"],
    }
