"""Controller-side safe-switch flow with all SSH, Nix and Git calls mocked."""

import json
import os
import re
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
    current = {"system": "/nix/store/old", "hostname": "node-a"}
    trust = {"value": True}
    report = "Avail\n2147483648\n2147483648\n2147483658"
    capacity = {"missing": TOPLEVEL, "df": report, "controller": report}

    def run(*args, **kwargs):
        calls.append(tuple(str(a) for a in args))
        command = " ".join(str(a) for a in args)
        if args[0] == "git":
            return "abc1234\n" if "rev-parse" in command else ""
        if args[0] == "nix" and args[1] == "build":
            return TOPLEVEL + "\n"
        if args[:3] == ("nix", "store", "info"):
            return json.dumps({"trusted": trust["value"]})
        if args[:2] == ("nix", "path-info"):
            return f"{TOPLEVEL} 10\n/nix/store/existing 100\n"
        if "--print-invalid" in args:
            assert kwargs["input"] == f"{TOPLEVEL}\n/nix/store/existing\n"
            return capacity["missing"]
        if "--output=avail" in args:
            return capacity["controller" if args[0] == "df" else "df"]
        if args[0] == "nix":
            return ""
        if args[-2:] == ("hostname", "-s"):
            return current["hostname"]
        if args[-1] == "/nix/var/nix/profiles/system":
            return current.get("profile", current["system"])
        if "impact" in command:
            return json.dumps(impact)
        if "status --id" in command:
            return json.dumps({"id": IDENTIFIER, "status": next(statuses)})
        if "readlink -e" in command:
            return current["system"]
        return ""

    interactive: list[list[str]] = []

    def subprocess_run(command, **kwargs):
        interactive.append(command)
        if "input" in kwargs:
            output = IDENTIFIER.encode() if "start" in command[-1] else b""
            return SimpleNamespace(returncode=0, stdout=output)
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
        calls=calls,
        interactive=interactive,
        impact=impact,
        trust=trust,
        capacity=capacity,
        current=current,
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


@pytest.mark.parametrize("action", ["boot", "switch"])
def test_wrong_hostname_stops_before_build(host, action):
    host.current["hostname"] = "node-b"
    with pytest.raises(s.SafeSwitchError, match="hostname mismatch"):
        s.safe_switch("node-a", Path("/srv/luxnix"), action=action)
    assert not any(call[0] == "nix" for call in host.calls)
    assert not host.interactive


def test_current_system_requires_matching_profile_for_noop(host):
    host.current.update(system=TOPLEVEL, profile=TOPLEVEL + "-staged")
    with pytest.raises(s.SafeSwitchError, match="profile"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    host.current["profile"] = TOPLEVEL
    assert s.safe_switch("node-a", Path("/srv/luxnix")) == 0
    assert not any(call[:2] == ("nix", "copy") for call in host.calls)
    assert not host.interactive


def test_live_kernel_change_is_refused_before_activation(host):
    host.impact["kernel_changed"] = True
    with pytest.raises(s.SafeSwitchError, match="--action boot"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert host.interactive == []


@pytest.mark.parametrize(
    "status, message",
    [
        ("rolled-back", "previous generation"),
        ("recovering", "unconfirmed"),
        ("rejected", "rejected"),
        ("awaiting-ack", "identifier mismatch"),
    ],
)
def test_failed_activation_is_never_acknowledged(host, monkeypatch, status, message):
    identifier = "c" * 24 if status == "awaiting-ack" else IDENTIFIER
    original = s.run

    def run(*args, **kwargs):
        if "status --id" in " ".join(str(a) for a in args):
            return json.dumps({"id": identifier, "status": status})
        return original(*args, **kwargs)

    monkeypatch.setattr(s, "run", run)
    with pytest.raises(s.SafeSwitchError, match=message) as error:
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert ("previous generation" in str(error.value)) == (status == "rolled-back")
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


@pytest.mark.parametrize("code, output", [(1, ""), (255, IDENTIFIER), (0, "")])
def test_unconfirmed_start_warns_before_retry(host, monkeypatch, code, output):
    monkeypatch.setattr(
        s.subprocess,
        "run",
        lambda command, **kwargs: SimpleNamespace(returncode=code, stdout=output),
    )
    with pytest.raises(s.SafeSwitchError, match="detached worker may be running"):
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


@pytest.mark.parametrize(
    "report",
    [
        "Avail\n0\n2147483648\n2147483658",
        "Avail\n2147483648\n0\n2147483658",
        "Avail\n2147483648\n2147483648\n2147483657",
        "Avail\n2147483648",
        "Avail\n-\n2147483648\n2147483658",
    ],
)
def test_capacity_failure_prevents_copy_and_activation(host, report):
    host.capacity["df"] = report
    with pytest.raises(s.SafeSwitchError, match="capacity|recovery margin"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert not any(call[:2] == ("nix", "copy") for call in host.calls)
    assert not host.interactive


@pytest.mark.parametrize("report", ["Avail\n2147483648\n2147483648\n2147483647", ""])
def test_controller_capacity_failure_prevents_build(host, report):
    host.capacity["controller"] = report
    with pytest.raises(s.SafeSwitchError, match="controller"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert not any(call[0] == "nix" for call in host.calls)
    assert not host.interactive


def test_lost_margin_after_copy_prevents_activation(host, monkeypatch):
    def consume_space(*args):
        host.capacity["df"] = "Avail\n2147483648\n0\n2147483658"

    monkeypatch.setattr(s, "confirm", consume_space)
    with pytest.raises(s.SafeSwitchError, match="target /var"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert any(call[:2] == ("nix", "copy") for call in host.calls)
    assert not host.interactive


def test_capacity_uses_only_missing_paths_and_rejects_unknown_paths(host):
    host.capacity.update(missing="", df="Avail\n" + "2147483648\n" * 3)
    s.check_capacity(["node-a"], TOPLEVEL)
    host.capacity["missing"] = "/nix/store/unexpected"
    with pytest.raises(s.SafeSwitchError, match="capacity"):
        s.check_capacity(["node-a"], TOPLEVEL)


def test_untrusted_host_daemon_is_refused_before_copying(host):
    host.trust["value"] = False
    with pytest.raises(s.SafeSwitchError, match="trusted-users"):
        s.safe_switch("node-a", Path("/srv/luxnix"))
    assert not any(call[:2] == ("nix", "copy") for call in host.calls)
    assert host.interactive == []


def test_fleet_plan_distinguishes_offline_excluded_and_profile_drift(monkeypatch):
    from lx_administration import fleet_release as f

    active = ["a", "b", "c"]
    inventory = {
        "_meta": {"hostvars": {h: {} for h in [*active, "inactive"]}},
        "active_clients": {"hosts": active},
    }
    monkeypatch.setattr(f, "source", lambda: {"Revision": "r", "Lock": "l"})
    monkeypatch.setattr(
        s, "run", lambda tool, *args: json.dumps(active if tool == "nix" else inventory)
    )
    monkeypatch.setattr(s, "build", lambda root, host: TOPLEVEL)
    failure = "Connection refused"

    def probe(ssh, *args):
        if ssh[-1] == "c":
            raise s.SafeSwitchError(failure)
        if args[0] == "hostname":
            return ssh[-1]
        if ssh[-1] == "b" and args[-1] == f.PROFILE:
            return TOPLEVEL + "-old"
        return TOPLEVEL

    monkeypatch.setattr(s, "remote", probe)
    assert [row["Action"] for row in f.plan()["Hosts"]] == [
        "current",
        "switch",
        "offline",
        "excluded",
    ]
    original_run = s.run

    def configured(tool, *args):
        if tool == "nix" and args[-1] != "builtins.attrNames":
            return json.dumps({"a": None, "b": "1.2.3", "c": "1.2.3"})
        return original_run(tool, *args)

    monkeypatch.setattr(s, "run", configured)
    rows = f.plan("annotate")["Hosts"]
    assert isinstance(rows, list)
    assert [row["Action"] for row in rows] == [
        "excluded",
        "switch",
        "offline",
        "excluded",
    ]
    assert rows[1]["Annotate"] == "1.2.3"
    failure = "Host key verification failed"
    with pytest.raises(s.SafeSwitchError, match="Host key"):
        f.plan()


@pytest.mark.parametrize("annotate", ["", "1.2.3"])
def test_fleet_preparation_and_fresh_sudo_ack(host, monkeypatch, annotate):
    from lx_administration import fleet_release as f

    row = dict(
        Host="node-a",
        Address="node-a",
        Current=TOPLEVEL + "-old",
        Profile=TOPLEVEL + "-old",
        Desired=TOPLEVEL,
        Source={},
        Annotate=annotate,
    )
    monkeypatch.setattr(f, "source", lambda: {})
    monkeypatch.setattr(f, "observe", lambda *args: [row["Current"], row["Profile"]])
    original = s.run

    def run(*args, **kwargs):
        if args[0] == "ansible-inventory":
            return "{}"
        if "readlink" in args:
            return TOPLEVEL
        return original(*args, **kwargs)

    monkeypatch.setattr(s, "run", run)
    f.worker("prepare", row, b"")
    assert ("check-connectivity", "node-a") in host.calls
    assert "sudo -n -l -u root -- " in host.interactive[0][-1]
    f.worker("switch", row, b"")
    _, start, ack = host.interactive
    assert (
        "sudo -n -u root -- " + TOPLEVEL + "/sw/bin/luxnix-safe-activate start"
        in start[-1]
    )
    for command in (host.interactive[0], start):
        assert ("--annotate" in command[-1]) == bool(annotate)
        assert ("--accept-data-rollback" in command[-1]) == bool(annotate)
    assert "ControlPath=none" in ack and ack[-1].endswith("ack --id " + IDENTIFIER)
    row["Address"] = "other"
    with pytest.raises(s.SafeSwitchError, match="drift"):
        f.worker("switch", row, b"")
    assert len(host.interactive) == 3


def test_fleet_password_is_only_on_stdin_and_sudo_failure_is_fatal(monkeypatch):
    from lx_administration import fleet_release as f

    def refuse(argv, **kwargs):
        assert kwargs["input"] == b"private\n"
        assert "private" not in str(argv)
        assert "sudo -k -S" in argv[-1]
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(s.subprocess, "run", refuse)
    with pytest.raises(s.SafeSwitchError, match="sudo"):
        f.privileged(["node-a"], b"private\n", ["helper"])


def test_annotate_ci_only_applies_a_clean_reviewed_pin(tmp_path):
    """Run the actual CI shell against local Git. Never invoke the fleet controller."""
    import yaml

    workflow = yaml.safe_load(Path(".github/workflows/lx-annotate-release.yml").read_text())
    push = workflow[True]["push"]
    assert push["branches"] == ["main"]
    (pin,) = push["paths"]
    jobs = workflow["jobs"]
    assert jobs["apply"]["needs"] == "release"
    assert jobs["apply"]["steps"][0]["env"]["DIGEST"] == "${{ needs.release.outputs.digest }}"
    assert all(job["environment"] == "lx-annotate-production" for job in jobs.values())

    origin, checkout = tmp_path / "origin", tmp_path / "controller"

    def git(*args):
        return subprocess.check_output(["git", "-C", origin, *args], text=True).strip()

    origin.mkdir()
    git("init", "-b", "main")
    source = origin / pin
    source.parent.mkdir(parents=True)
    source.write_text(Path(pin).read_text())

    def commit():
        git("add", ".")
        git("-c", "user.name=CI", "-c", "user.email=ci@localhost", "commit", "-m", "pin")
        return git("rev-parse", "HEAD")

    before = commit()
    git("clone", str(origin), str(checkout))

    updated = re.sub(r"lx_annotate-[0-9.]+-py3", "lx_annotate-99.0.0-py3", source.read_text())
    source.write_text(re.sub(r"sha256-[A-Za-z0-9+/]{43}=", "sha256-" + "A" * 43 + "=", updated))
    revision = commit()
    output = tmp_path / "outputs"
    digest = "d" * 64

    def execute(job, plan=digest, success=True):
        script = jobs[job]["steps"][0]["run"]
        # Replace even exec calls before handing the step to Bash.
        script = script.replace("devenv shell luxnix-release annotate plan", 'echo "Plan SHA256 $PLAN"')
        script = script.replace("exec devenv shell luxnix-release annotate", "echo")
        assert "devenv" not in script
        result = subprocess.run(
            ["bash", "-c", script],
            env=dict(
                PATH=os.environ["PATH"],
                HOME=str(tmp_path),
                CHECKOUT=str(checkout),
                BEFORE=before,
                GITHUB_SHA=revision,
                GITHUB_EVENT_NAME="push",
                GITHUB_OUTPUT=str(output),
                GIT_ALLOW_PROTOCOL="file",
                PLAN=plan,
                DIGEST=digest if job == "apply" else "",
            ),
            capture_output=True,
            text=True,
        )
        assert (result.returncode == 0) == success, result.stderr
        return result.stdout.strip()

    execute("release", plan="bad", success=False)
    assert not output.exists()
    execute("release")
    assert output.read_text() == f"digest={digest}\n"
    assert execute("apply") == f"apply {digest}"
    (origin / "other").touch()
    newer = commit()
    execute("apply", success=False)
    revision = newer
    execute("release", success=False)
