"""Controller-side safe-switch flow with all SSH, Nix and Git calls mocked."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from lx_administration import safe_switch as s

TOPLEVEL = "/nix/store/" + "a" * 32 + "-nixos-system-node-a"
IDENTIFIER = "b" * 24


@pytest.fixture
def host(monkeypatch, tmp_path):
    """A reachable host running an older generation; records every call."""
    calls: list[tuple] = []
    statuses = iter(["running", "awaiting-ack"])
    impact = {
        "units": {
            "changed": ["openvpn-aglnet.service"],
            "added": [],
            "removed": [],
            "always_restarted": ["NetworkManager.service"],
        },
        "kernel_changed": False,
    }
    current = {"system": "/nix/store/old"}
    trust = {"value": True}

    def run(*args, **kwargs):
        calls.append(tuple(str(a) for a in args))
        command = " ".join(str(a) for a in args)
        if args[0] == "git":
            return "abc1234\n" if "rev-parse" in command else ""
        if args[0] == "nix" and args[1] == "build":
            return TOPLEVEL + "\n"
        if args[:3] == ("nix", "store", "info"):
            return json.dumps({"trusted": trust["value"]})
        if args[0] == "nix":
            return ""
        if "impact" in command:
            return json.dumps(impact)
        if "status --id" in command:
            return json.dumps({"id": IDENTIFIER, "status": next(statuses)})
        if "readlink -f" in command:
            return current["system"]
        return ""

    interactive: list[list[str]] = []

    def subprocess_run(command, **kwargs):
        interactive.append(command)
        if "start" in command[-1]:
            current["system"] = TOPLEVEL
            return SimpleNamespace(returncode=0, stdout=IDENTIFIER + "\n")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(s, "run", run)
    monkeypatch.setattr(s, "ssh_target", lambda host, inventory: ["admin@10.0.0.1"])
    monkeypatch.setattr(s.subprocess, "run", subprocess_run)
    monkeypatch.setattr(s.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(s, "confirm", lambda host, prompt: None)
    return SimpleNamespace(
        calls=calls, interactive=interactive, impact=impact, trust=trust
    )


def test_switch_runs_detached_and_acknowledges_through_a_fresh_login(host, capsys):
    assert s.safe_switch("node-a", Path("/srv/luxnix")) == 0
    start, ack = host.interactive
    assert "luxnix-safe-activate start --system " + TOPLEVEL in start[-1]
    assert start[-1].endswith("--accept-data-rollback")
    assert start[-1].startswith("sudo -- ")
    assert ack[-3:] == ["ack", "--id", IDENTIFIER]
    assert "ControlMaster=no" in ack and "ControlPath=none" in ack
    output = capsys.readouterr().out
    assert "openvpn-aglnet.service" in output
    assert "restarted on every switch" in output
    copy = next(call for call in host.calls if call[:2] == ("nix", "copy"))
    assert copy[2] == "--no-check-sigs"
    assert copy[-2:] == ("ssh-ng://admin@10.0.0.1", TOPLEVEL)


def test_live_kernel_change_is_refused_before_activation(host):
    host.impact["kernel_changed"] = True
    with pytest.raises(s.SafeSwitchError, match="--action boot"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert host.interactive == []


def test_rollback_is_reported_and_never_acknowledged(host, monkeypatch):
    statuses = iter(["running", "rolled-back"])
    original = s.run

    def run(*args, **kwargs):
        if "status --id" in " ".join(str(a) for a in args):
            return json.dumps({"status": next(statuses)})
        return original(*args, **kwargs)

    monkeypatch.setattr(s, "run", run)
    with pytest.raises(s.SafeSwitchError, match="previous generation"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert not any("ack" in command for command in host.interactive)


def test_unreachable_after_switch_leaves_rollback_to_the_watchdog(host, monkeypatch):
    original = s.run

    def run(*args, **kwargs):
        if "status --id" in " ".join(str(a) for a in args):
            raise s.SafeSwitchError("ssh failed: Connection timed out")
        return original(*args, **kwargs)

    monkeypatch.setattr(s, "run", run)
    monkeypatch.setattr(s, "POLL_ATTEMPTS", 3)
    with pytest.raises(s.SafeSwitchError, match="Do not intervene"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert not any("ack" in command for command in host.interactive)


def test_refused_start_changes_nothing(host, monkeypatch):
    monkeypatch.setattr(
        s.subprocess,
        "run",
        lambda command, **kwargs: SimpleNamespace(returncode=1, stdout=""),
    )
    with pytest.raises(s.SafeSwitchError, match="Nothing was activated"):
        s.safe_switch("node-a", Path("/srv/luxnix"))


def test_dirty_checkout_needs_explicit_consent(monkeypatch):
    def run(*args, **kwargs):
        return " M file\n" if "status" in args else "abc1234\n"

    monkeypatch.setattr(s, "run", run)
    with pytest.raises(s.SafeSwitchError, match="--allow-dirty"):
        s.reviewed_checkout(Path("/srv/luxnix"), allow_dirty=False)
    assert s.reviewed_checkout(Path("/srv/luxnix"), allow_dirty=True).endswith("+dirty")


def test_tmp_checkout_is_refused():
    with pytest.raises(s.SafeSwitchError, match="/tmp"):
        s.reviewed_checkout(Path("/tmp/luxnix"), allow_dirty=True)


def test_unreachable_host_points_to_connectivity_check(host, monkeypatch):
    def run(*args, **kwargs):
        if args[0] == "ssh":
            raise s.SafeSwitchError("ssh failed: timeout")
        return "abc1234\n" if "rev-parse" in args else ""

    monkeypatch.setattr(s, "run", run)
    with pytest.raises(s.SafeSwitchError, match="check-connectivity node-a"):
        s.safe_switch("node-a", Path("/srv/luxnix"))


def test_marker_reaches_the_switch_call(monkeypatch, tmp_path):
    from lx_administration import activation as a

    captured = {}

    def fake(args, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(a.subprocess, "run", fake)
    a.run("/nix/store/x/bin/switch-to-configuration", "switch", env=a.guarded("c" * 24))
    assert captured["env"]["LUXNIX_SAFE_ACTIVATION"] == "c" * 24


def test_receipt_or_strict_mode_drop_the_data_rollback_policy(host):
    s.safe_switch("node-a", Path("/srv/luxnix"), receipt="/var/lib/r.json")
    assert host.interactive[0][-1].endswith("--receipt /var/lib/r.json")
    assert "--accept-data-rollback" not in host.interactive[0][-1]


def test_strict_mode_omits_the_policy_flag(host):
    s.safe_switch("node-a", Path("/srv/luxnix"), accept_data_rollback=False)
    assert "--accept-data-rollback" not in host.interactive[0][-1]


def test_untrusted_host_daemon_is_refused_before_copying(host):
    host.trust["value"] = False
    with pytest.raises(s.SafeSwitchError, match="trusted-users"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert not any(call[:2] == ("nix", "copy") for call in host.calls)
    assert host.interactive == []
