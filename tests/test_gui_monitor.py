"""Monitoring launches only reviewed inventory actions without contacting sites."""

import sys

import pytest

from lx_administration.gui_monitor import command


@pytest.mark.parametrize(
    "platform, expected",
    [
        ("linux", ["devenv", "shell", "lx-annotate-monitor"]),
        ("darwin", ["uv", "run", "--frozen", "--extra", "controller", "python", "scripts/lx-annotate-monitor.py"]),
    ],
)
def test_dashboard(monkeypatch, platform, expected):
    monkeypatch.setattr(sys, "platform", platform)
    assert command("dashboard", "operator_1", "demo-01, demo-02  demo-03") == [
        *expected,
        "--user",
        "operator_1",
        "demo-01",
        "demo-02",
        "demo-03",
    ]


@pytest.mark.parametrize("login", ["", "root", "endoreg-service-user", "user@host", "--admin", "user\n", "a;id"])
def test_dashboard_requires_personal_login(monkeypatch, login):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(ValueError, match="personal"):
        command("dashboard", login, "demo")


@pytest.mark.parametrize("hosts", ["", "all", "a,,b", "demo demo", "-o", "a\nb", "host:*", "a,b!", "a.example"])
def test_dashboard_rejects_bad_sites(monkeypatch, hosts):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(ValueError, match="inventory host"):
        command("dashboard", "operator", hosts)


def test_connectivity_and_scope(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert command("connectivity", "", "gpu_client") == ["devenv", "shell", "check-connectivity", "gpu_client"]
    for hosts in ("a b", "a,b", "--help", "*", "group:other", ""):
        with pytest.raises(ValueError):
            command("connectivity", "", hosts)
    with pytest.raises(ValueError):
        command("connectivity", "operator", "demo")
    with pytest.raises(ValueError, match="one inventory host"):
        command("offload", "operator", "demo,demo2")
    with pytest.raises(ValueError, match="local"):
        command("dashboard", "operator", "demo")
