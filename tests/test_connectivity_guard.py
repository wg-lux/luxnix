"""Connectivity guard decisions on synthetic generations; no host changes."""

import json
import os
import socket
import time
from pathlib import Path

import pytest

from lx_administration import connectivity_guard as g


def _generation(root: Path, units: dict[str, str], activate: str = "") -> Path:
    system = root / "etc/systemd/system"
    system.mkdir(parents=True)
    for name, text in units.items():
        path = system / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (root / "activate").write_text(activate)
    return root


@pytest.fixture
def systems(tmp_path, monkeypatch):
    # Decide as a remote operator unless a test builds a process chain.
    monkeypatch.setattr(g, "local_operator", lambda pid=None: None)
    base = {
        "sshd.service": "a",
        "lx-annotate.service": "a",
        "openvpn-aglnet.service": "a",
    }
    current = _generation(tmp_path / "current", base)
    return tmp_path, current, base


def test_unrelated_changes_need_no_guard(systems):
    tmp_path, current, base = systems
    incoming = _generation(tmp_path / "new", {**base, "lx-annotate.service": "b"})
    assert g.affected_units(g.connectivity_impact(current, incoming)) == []
    g.check(incoming, "switch", current)


def test_changed_added_and_dropin_units_are_detected(systems):
    tmp_path, current, base = systems
    incoming = _generation(
        tmp_path / "new",
        {
            **base,
            "openvpn-aglnet.service": "b",
            "NetworkManager.service.d/override.conf": "x",
        },
    )
    impact = g.connectivity_impact(current, incoming)
    assert impact["changed"] == ["openvpn-aglnet.service"]
    assert impact["added"] == ["NetworkManager.service"]


def test_unconditional_restart_list_entries_count(systems):
    tmp_path, current, base = systems
    restart = ">> /run/nixos/activation-restart-list"
    dry = ">> /run/nixos/dry-activation-restart-list"
    activate = (
        "case $NIXOS_ACTION in\n"
        f"  switch|test) echo NetworkManager.service {restart} ;;\n"
        f"  dry-activate) echo sshd.service {dry} ;;\n"
        "esac\n"
        f"echo nix-daemon.service {restart}\n"
    )
    incoming = _generation(tmp_path / "new", base, activate)
    assert g.connectivity_impact(current, incoming)["always_restarted"] == [
        "NetworkManager.service"
    ]


@pytest.mark.parametrize("action", ["boot", "dry-activate"])
def test_non_live_actions_always_pass(systems, action):
    tmp_path, current, base = systems
    incoming = _generation(tmp_path / "new", {**base, "sshd.service": "b"})
    g.check(incoming, action, current)


def test_plain_live_switch_is_refused_with_the_safe_route(systems, monkeypatch):
    tmp_path, current, base = systems
    monkeypatch.setattr(g, "OVERRIDE", tmp_path / "absent")
    monkeypatch.delenv(g.MARKER, raising=False)
    incoming = _generation(tmp_path / "new", {**base, "sshd.service": "b"})
    for action in ("switch", "test"):
        with pytest.raises(g.GuardError) as refused:
            g.check(incoming, action, current)
        assert "devenv shell safe-switch <host>" in str(refused.value)
        assert "sshd.service" in str(refused.value)


def _record(tmp_path, monkeypatch, status, **fields):
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    monkeypatch.setattr(g, "ACTIVATION_STATE", state)
    monkeypatch.setattr(g, "_root_private", lambda path: path.stat())
    identifier = "a" * 24
    (state / f"{identifier}.json").write_text(json.dumps({"status": status, **fields}))
    monkeypatch.setenv(g.MARKER, identifier)


def test_safe_activation_worker_and_its_rollback_are_admitted(systems, monkeypatch):
    tmp_path, current, base = systems
    monkeypatch.setattr(g, "OVERRIDE", tmp_path / "absent")
    incoming = _generation(tmp_path / "new", {**base, "sshd.service": "b"})
    _record(tmp_path, monkeypatch, "running", target=str(incoming))
    g.check(incoming, "switch", current)
    _record(tmp_path, monkeypatch, "recovering", previous=str(incoming))
    g.check(incoming, "switch", current)


@pytest.mark.parametrize(
    "status,field",
    [("running", "previous"), ("accepted", "target"), ("pending", "target")],
)
def test_marker_without_matching_live_record_is_refused(
    systems, monkeypatch, status, field
):
    tmp_path, current, base = systems
    monkeypatch.setattr(g, "OVERRIDE", tmp_path / "absent")
    incoming = _generation(tmp_path / "new", {**base, "sshd.service": "b"})
    _record(tmp_path, monkeypatch, status, **{field: str(incoming)})
    with pytest.raises(g.GuardError):
        g.check(incoming, "switch", current)


def _approval(tmp_path, monkeypatch, **changes):
    override = tmp_path / "override.json"
    boot_id = tmp_path / "boot_id"
    boot_id.write_text("boot-1\n")
    monkeypatch.setattr(g, "OVERRIDE", override)
    monkeypatch.setattr(g, "BOOT_ID", boot_id)
    monkeypatch.setattr(g, "_root_private", lambda path: path.stat())
    approval = {
        "host": socket.gethostname(),
        "boot_id": "boot-1",
        "expires": time.time() + 60,
        **changes,
    }
    override.write_text(json.dumps(approval))
    return override


def test_console_approval_is_single_use(systems, monkeypatch):
    tmp_path, current, base = systems
    monkeypatch.delenv(g.MARKER, raising=False)
    incoming = _generation(tmp_path / "new", {**base, "sshd.service": "b"})
    override = _approval(tmp_path, monkeypatch)
    g.check(incoming, "switch", current)
    assert not override.exists()
    with pytest.raises(g.GuardError):
        g.check(incoming, "switch", current)


@pytest.mark.parametrize(
    "changes",
    [{"expires": 0}, {"boot_id": "boot-0"}, {"host": "another-host"}],
)
def test_stale_or_foreign_approval_is_refused_and_removed(
    systems, monkeypatch, changes
):
    tmp_path, current, base = systems
    monkeypatch.delenv(g.MARKER, raising=False)
    incoming = _generation(tmp_path / "new", {**base, "sshd.service": "b"})
    override = _approval(tmp_path, monkeypatch, **changes)
    with pytest.raises(g.GuardError):
        g.check(incoming, "switch", current)
    assert not override.exists()


def test_kernel_change_is_reported(tmp_path):
    current, incoming = tmp_path / "current", tmp_path / "new"
    for root, kernel in ((current, "k1"), (incoming, "k2")):
        root.mkdir()
        (tmp_path / kernel).write_text(kernel)
        (root / "kernel").symlink_to(tmp_path / kernel)
    assert g.kernel_changed(current, incoming)
    os.unlink(incoming / "kernel")
    (incoming / "kernel").symlink_to(tmp_path / "k1")
    assert not g.kernel_changed(current, incoming)


def _process(proc, pid, ppid, command, tty=0, environment=()):
    base = proc / str(pid)
    base.mkdir(parents=True)
    (base / "stat").write_text(f"{pid} ({command}) S {ppid} {pid} {pid} {tty} 0 0\n")
    (base / "comm").write_text(command + "\n")
    (base / "environ").write_bytes(b"\0".join(environment) + b"\0")


def _chain(tmp_path, monkeypatch, *processes):
    proc = tmp_path / "proc"
    monkeypatch.setattr(g, "PROC", proc)
    pid = 100
    for index, (command, tty, environment) in enumerate(processes):
        parent = pid + 1 if index + 1 < len(processes) else 1
        _process(proc, pid, parent, command, tty, environment)
        pid += 1
    return 100


LOCAL = [
    ("bash", 0, [b"PATH=/bin"]),
    ("switch-to-confi", 0, [b"PATH=/bin"]),
    ("sudo", 34816, [b"USER=admin"]),
    ("nh", 34816, [b"USER=admin"]),
    ("zsh", 34816, [b"USER=admin"]),
    ("konsole", 0, [b"DISPLAY=:0"]),
]


def test_local_terminal_without_ssh_is_recognised(tmp_path, monkeypatch):
    pid = _chain(tmp_path, monkeypatch, *LOCAL)
    assert g.local_operator(pid) == (
        "bash <- switch-to-confi <- sudo <- nh <- zsh <- konsole"
    )


@pytest.mark.parametrize(
    "position,replacement",
    [
        (5, ("sshd-session", 0, [])),
        (4, ("zsh", 34816, [b"SSH_CONNECTION=10.0.0.2 51000 10.0.0.1 22"])),
        (2, ("sudo", 34816, [b"SSH_TTY=/dev/pts/3"])),
        (5, ("tmux: server", 0, [b"USER=admin"])),
    ],
)
def test_ssh_traces_or_multiplexers_keep_the_guard(
    tmp_path, monkeypatch, position, replacement
):
    processes = list(LOCAL)
    processes[position] = replacement
    pid = _chain(tmp_path, monkeypatch, *processes)
    assert g.local_operator(pid) is None


def test_service_without_terminal_keeps_the_guard(tmp_path, monkeypatch):
    pid = _chain(
        tmp_path,
        monkeypatch,
        ("bash", 0, []),
        ("switch-to-confi", 0, []),
        ("python3", 0, []),
    )
    assert g.local_operator(pid) is None


def test_unreadable_process_data_keeps_the_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "PROC", tmp_path / "missing")
    assert g.local_operator(4242) is None


def test_local_operator_passes_a_live_switch(tmp_path, monkeypatch):
    base = {"sshd.service": "a"}
    current = _generation(tmp_path / "current", base)
    incoming = _generation(tmp_path / "new", {"sshd.service": "b"})
    monkeypatch.setattr(g, "OVERRIDE", tmp_path / "absent")
    monkeypatch.delenv(g.MARKER, raising=False)
    monkeypatch.setattr(g, "local_operator", lambda pid=None: "zsh <- konsole")
    g.check(incoming, "test", current)
