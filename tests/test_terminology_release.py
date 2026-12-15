"""Exercise release planning and host recovery without contacting live systems."""

import json
import os

import pytest

from lx_administration import fleet_release as f

STORE = "/nix/store/" + "a" * 32 + "-lux-terminology"
RELEASE = "b" * 64
SYSTEM = "/nix/store/" + "a" * 32 + "-nixos-system-node"
LIVE = dict(
    release="initial", verified=False, revision="r", active="old@1", bundles=["old@1"]
)
PINS = dict(
    release=RELEASE, vocabulary="c" * 64, packages=[dict(name="new", version="2")]
)


@pytest.mark.parametrize("phase", ["prepare", "publish", "failure", "drift"])
def test_guarded_job(tmp_path, monkeypatch, phase):
    publish = f.TERM["publish"]
    state = publish.__globals__
    current = tmp_path / "current.env"
    request = tmp_path / "request.json"
    previous = "LUX_TERMINOLOGY_RELEASE=" + "a" * 64 + "\n"
    current.write_text(previous)
    for name, value in dict(
        STATE=tmp_path, CURRENT=current, REQUEST=request, describe=lambda *a: PINS
    ).items():
        monkeypatch.setitem(state, name, value)
    actions = []

    def status(*args):
        if "restart" not in actions:
            return LIVE
        return dict(
            LIVE,
            release=RELEASE,
            bundles=["new@2"],
            active="new@2" if phase == "failure" else LIVE["active"],
        )

    def invoke(command, **kwargs):
        assert kwargs["check"]
        actions.append(
            json.loads(request.read_text())["phase"]
            if command[1] == "start"
            else "restart"
        )

    monkeypatch.setitem(state, "status", status)
    monkeypatch.setattr(f.subprocess, "run", invoke)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "umask", lambda mode: None)
    monkeypatch.setattr(f.time, "sleep", lambda delay: None)
    args = (
        "helper",
        "node",
        "ca",
        "/imports",
        "prepare" if phase == "prepare" else "publish",
        STORE,
        "initial",
        "changed" if phase == "drift" else "r",
        RELEASE,
    )
    if phase in ("failure", "drift"):
        with pytest.raises(ValueError, match="verification failed|drift"):
            publish(*args)
        assert current.read_text() == previous
        assert actions == (
            [] if phase == "drift" else ["publish", "verify", "restart", "restart"]
        )
    elif phase == "prepare":
        assert publish(*args) == LIVE
        assert actions == ["prepare"] and current.read_text() == previous
    else:
        assert publish(*args)["verified"]
        assert (tmp_path / "confirmed").read_text() == RELEASE
        assert PINS["vocabulary"] in current.read_text()
    assert not request.exists()


def test_plan_excludes_unenrolled_and_skips_system_build(monkeypatch):
    inventory = {
        "_meta": {"hostvars": {"a": {}, "b": {}}},
        "active_clients": {"hosts": ["a", "b"]},
    }
    monkeypatch.setattr(f, "source", lambda: {})
    monkeypatch.setattr(f, "public_release", lambda selector: PINS)
    monkeypatch.setattr(
        f.s,
        "run",
        lambda tool, *args: json.dumps(
            inventory if tool == "ansible-inventory" else ["a", "b"]
        ),
    )
    monkeypatch.setattr(f, "observe", lambda *args: [SYSTEM, SYSTEM])
    live = LIVE.copy()

    def remote(ssh, *args):
        if args[-1] == "status":
            return json.dumps(live)
        return "enabled" if ssh[-1] == "a" else "disabled"

    monkeypatch.setattr(f.s, "remote", remote)

    def actions():
        return [r["Action"] for r in f.plan("terminology")["Hosts"]]

    assert actions() == ["publish", "excluded"]
    live.update(release=RELEASE, verified=True, bundles=["new@2"])
    assert actions() == ["current", "excluded"]
    live.update(verified=False)
    assert actions()[0] == "publish"


def test_rollback_rejects_non_release_and_unexpected_files(tmp_path):
    with pytest.raises(ValueError):
        f.TERM["describe"](tmp_path / "absent", "")
    (tmp_path / "unexpected").touch()
    with pytest.raises(ValueError, match="site.yml"):
        f.TERM["describe"](tmp_path, "")
    with pytest.raises(f.s.SafeSwitchError):
        f.public_release("../escape")


def test_only_verified_hosts_get_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(f, "HISTORY", tmp_path)
    row = dict(
        Host="node", Current=SYSTEM, Terminology=dict(PINS, store=STORE, live=LIVE)
    )

    def run(result):
        f.terminology_worker("publish", row, [], lambda command: json.dumps(result))

    with pytest.raises(f.s.SafeSwitchError):
        run(LIVE)
    assert not list(tmp_path.rglob("*.json"))
    run(dict(LIVE, release=RELEASE, verified=True))
    (receipt,) = (tmp_path / RELEASE).glob("node-*.json")
    assert json.loads(receipt.read_text())["verified"]["release"] == RELEASE


def test_sudo_must_authorize_publication_before_staging(tmp_path, monkeypatch):
    monkeypatch.setattr(f, "HISTORY", tmp_path)
    row = dict(
        Host="node", Current=SYSTEM, Terminology=dict(PINS, store=STORE, live=LIVE)
    )
    calls = []
    monkeypatch.setattr(f.s, "run", lambda *args: calls.append(args))

    def deny(command, *, check):
        assert check and command[:2] == [SYSTEM + "/sw/bin/lux-terminology", "publish"]
        raise f.s.SafeSwitchError("denied")

    with pytest.raises(f.s.SafeSwitchError, match="denied"):
        f.terminology_worker("prepare", row, [], deny)
    assert calls == [("check-connectivity", "node")]


def test_status_checks_the_site_https_endpoint(tmp_path, monkeypatch):
    status = f.TERM["status"]
    monkeypatch.setitem(status.__globals__, "STATE", tmp_path)
    monkeypatch.setitem(status.__globals__, "CURRENT", tmp_path / "current.env")

    def output(*args):
        if args[0] == "systemctl":
            assert args[1:] == ("is-active", "lx-annotate.service")
            return "active"
        assert args[args.index("--cacert") + 1] == "trusted.crt"
        assert args[args.index("--resolve") + 1] == "site:443:127.0.0.1"
        assert args[-1] == "https://site/dtypes-api/terminology/bundles"
        entry = dict(module_name="old", version="1")
        return json.dumps(dict(revision="r", active=entry, bundles=[entry]))

    monkeypatch.setitem(status.__globals__, "output", output)
    assert status("site", "trusted.crt") == LIVE
