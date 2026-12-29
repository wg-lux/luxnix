"""Exercise repeat/recovery paths with an isolated recording Vault, never production."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/vault"))
spec = importlib.util.spec_from_file_location(
    "ensure_site_enrollment", ROOT / "scripts/vault/ensure_site_enrollment.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
SITE = "gc-09.intern"
CREDENTIALS = {
    "approle_role_id": "synthetic-role",
    "approle_secret_id": "synthetic-secret",
    "source-node-secret": "synthetic-node",
}


@pytest.fixture(scope="module")
def ansible():
    """Use the active development shell, including from separate worktrees."""
    executable = shutil.which("ansible-playbook")
    if not executable:
        pytest.skip("Ansible development environment unavailable")
    return executable


@pytest.fixture(scope="module")
def trust(tmp_path_factory):
    directory = tmp_path_factory.mktemp("fleet-crypto")
    key = subprocess.run(
        ["openssl", "genpkey", "-algorithm", "X25519"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    public = subprocess.run(
        ["openssl", "pkey", "-pubout"],
        input=key,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=fleet-test",
            "-keyout",
            str(directory / "key"),
            "-out",
            str(directory / "ca"),
        ],
        capture_output=True,
        check=True,
    )
    return (directory / "ca").read_text(), public


class RecordingVault:
    def __init__(self, public):
        self.public = public
        self.calls = []
        self.failure = None
        self.node = CREDENTIALS["source-node-secret"]

    def call(self, verb, path, payload=None, **kwargs):
        self.calls.append((verb, path, payload))
        if self.failure and self.failure in path:
            raise module.LifecycleError("controlled failure")
        if path.endswith("/role-id"):
            return {"data": {"role_id": CREDENTIALS["approle_role_id"]}}
        if "/nodes/" in path:
            return {"data": {"data": {"shared_secret": self.node}}}
        if path.endswith("/secret-id/lookup"):
            assert payload == {"secret_id": CREDENTIALS["approle_secret_id"]}
            return {"data": {"secret_id_accessor": "synthetic-accessor"}}
        if path.endswith("/current"):
            return {"data": {"data": {"public_key": self.public}}}
        raise AssertionError(path)


def enroll(tmp_path, trust, monkeypatch):
    ca, public = trust
    vault = RecordingVault(public)
    monkeypatch.setattr(module, "Vault", lambda: vault)
    commands = []

    def checked(command):
        commands.append(command)
        if command[0] == "luxnix-vault-enroll-hub-site":
            path = Path(command[2])
            path.mkdir(mode=0o700)
            for name, value in CREDENTIALS.items():
                module.durable_write(path / name, value)

    monkeypatch.setattr(module, "checked", checked)
    payload = {
        "site": SITE,
        "installed": {},
        "kv_mount": "kv",
        "recipient_path": "hub/current",
    }
    state, bundles, receiver = [
        tmp_path / name for name in ("state", "bundles", "receiver")
    ]
    receiver.mkdir()

    def run():
        return module.reconcile(payload, state, bundles, receiver, ca)

    return run, payload, vault, commands, state, bundles, receiver


def test_first_enrollment_retry_and_lost_site_reuse_one_identity(
    tmp_path, trust, monkeypatch
):
    run, payload, vault, commands, _, bundles, _ = enroll(tmp_path, trust, monkeypatch)
    assert run()["changed"]
    before = {
        p.name: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in (bundles / "gc-09").iterdir()
    }
    assert not run()["changed"]  # interrupted delivery: nothing on site yet
    payload["installed"] = CREDENTIALS.copy()
    assert not run()["changed"]  # complete previous deployment
    assert [c[0] for c in commands].count("luxnix-vault-enroll-hub-site") == 1
    after = {
        p.name: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in (bundles / "gc-09").iterdir()
    }
    assert before == after
    assert not any(path.endswith("/secret-id") for _, path, _ in vault.calls)
    assert all(p.stat().st_mode & 0o777 == 0o400 for p in (bundles / "gc-09").iterdir())


def test_adopts_existing_site_without_issuing_credentials(tmp_path, trust, monkeypatch):
    run, payload, _, commands, _, bundles, _ = enroll(tmp_path, trust, monkeypatch)
    payload["installed"] = CREDENTIALS.copy()
    assert run()["changed"]
    assert all(c[0] != "luxnix-vault-enroll-hub-site" for c in commands)
    assert (bundles / "gc-09/approle_secret_id").read_text().strip() == CREDENTIALS[
        "approle_secret_id"
    ]


@pytest.mark.parametrize(
    "kind",
    [
        "contained",
        "conflict",
        "revoked",
        "missing-node",
        "bad-public-key",
        "receiver-conflict",
        "partial",
        "symlink",
        "permissions",
    ],
)
def test_failures_never_issue_replacements(tmp_path, trust, monkeypatch, kind):
    run, payload, vault, commands, state, bundles, receiver = enroll(
        tmp_path, trust, monkeypatch
    )
    run()
    commands.clear()
    if kind == "contained":
        (state / module.identity(SITE)).write_text("{}")
    elif kind == "conflict":
        payload["installed"] = {"approle_secret_id": "different"}
    elif kind == "revoked":
        vault.failure = "/secret-id/lookup"
    elif kind == "missing-node":
        vault.node = None
    elif kind == "bad-public-key":
        vault.public = "not a key"
    elif kind == "receiver-conflict":
        module.durable_write(receiver / "gc-09-source-node-secret", "different")
    elif kind == "partial":
        (bundles / "gc-09/approle_secret_id").unlink()
    elif kind == "symlink":
        file = bundles / "gc-09/approle_secret_id"
        file.rename(file.with_suffix(".saved"))
        file.symlink_to(file.with_suffix(".saved"))
    else:
        (bundles / "gc-09").chmod(0o755)
    with pytest.raises(module.LifecycleError):
        run()
    assert all(c[0] != "luxnix-vault-enroll-hub-site" for c in commands)
    if kind == "contained":
        assert commands == []


def test_recovers_missing_role_id_from_valid_saved_secret(tmp_path, trust, monkeypatch):
    run, _, _, commands, _, bundles, _ = enroll(tmp_path, trust, monkeypatch)
    run()
    (bundles / "gc-09/approle_role_id").unlink()
    commands.clear()
    assert run()["changed"]
    assert all(c[0] != "luxnix-vault-enroll-hub-site" for c in commands)


def test_rejects_piped_token_and_arbitrary_arguments():
    result = subprocess.run(
        ["bash", str(ROOT / "scripts/enroll-reachable-hub-sites.sh")],
        input="synthetic-secret",
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "synthetic-secret" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "arguments,expected",
    [
        ([], 0),
        (["--ask-sudo-password"], 0),
        (["--site", "gc-09", "--ask-sudo-password"], 0),
        (["--ask-sudo-password", "--site", "gc-09"], 0),
        (["--ask-sudo-password", "--ask-become-pass"], 2),
        (["--ask-sudo-password", "--ask-sudo-password"], 2),
        (["--ask-become-pass"], 0),
        (["--site", "gc-09"], 0),
        (["--site", "gc-09", "--ask-become-pass"], 0),
        (["--ask-become-pass", "--site", "gc-09"], 0),
        (["--site"], 2),
        (["--site", "gc-09:gc-02"], 2),
        (["--site", "gs-02"], 2),
        (["--site", "gc-09", "--site", "gc-02"], 2),
        (["--ask-become-pass", "--ask-become-pass"], 2),
        (["--limit", "gc-09"], 2),
        (["--extra-vars=secret"], 2),
    ],
)
def test_wrapper_restricts_scope_and_hidden_sudo_prompt(arguments, expected):
    import os
    import pty
    import tempfile

    # A durable-path fixture exercises the real wrapper without contacting hosts.
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as directory:
        scripts = Path(directory) / "scripts"
        scripts.mkdir()
        wrapper = scripts / "enroll-reachable-hub-sites.sh"
        wrapper.write_text((ROOT / "scripts/enroll-reachable-hub-sites.sh").read_text())
        (scripts / "run-secret-playbook.sh").write_text('printf "%s\\n" "$@"\n')
        master, slave = pty.openpty()
        try:
            result = subprocess.run(
                ["bash", str(wrapper), *arguments],
                stdin=slave,
                capture_output=True,
                text=True,
                timeout=10,
            )
        finally:
            os.close(master)
            os.close(slave)
        assert result.returncode == expected
        if expected == 0:
            forwarded = result.stdout.splitlines()
            assert ("--ask-become-pass" in forwarded) == (
                "--ask-become-pass" in arguments
            )
            assert ("fleet_prompt_sudo_password=true" in forwarded) == (
                "--ask-sudo-password" in arguments
            )
            scoped = "--site" in arguments
            assert forwarded[forwarded.index("--limit") + 1] == (
                "gs-02:gc-09" if scoped else "gs-02:active_clients"
            )
            assert ("fleet_enrollment_site=gc-09" in forwarded) == scoped
        else:
            assert "--extra-vars=secret" not in result.stdout + result.stderr


def test_cli_errors_never_echo_secret_input():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/vault/ensure_site_enrollment.py")],
        input=json.dumps({"token": "synthetic secret"}),
        text=True,
        capture_output=True,
    )
    assert result.returncode == 1
    assert "synthetic secret" not in result.stdout + result.stderr


def test_fleet_scope_transport_and_secret_blocks():
    plays = yaml.safe_load(
        (ROOT / "ansible/playbooks/enroll_reachable_hub_sites.yml").read_text()
    )
    assert (
        plays[0]["hosts"]
        == plays[2]["hosts"]
        == "active_clients:&lx_annotate_site:&endoreg_client"
    )
    assert plays[0]["serial"] == plays[2]["serial"] == 1
    secret_tasks = yaml.safe_load(
        (ROOT / "ansible/playbooks/tasks/hub_enrollment_reconcile.yml").read_text()
    )
    assert secret_tasks[0]["no_log"] and secret_tasks[0]["diff"] is False
    assert "always" in secret_tasks[0]
    storage_probe = next(
        task["ansible.builtin.script"]["cmd"]
        for task in secret_tasks[0]["block"] if "ansible.builtin.script" in task
    )
    lifecycle_path = "/var/lib/luxnix-vault-site-lifecycle"
    assert lifecycle_path in storage_probe.split()
    assert f'Path("{lifecycle_path}")' in (
        ROOT / "scripts/vault/ensure_site_enrollment.py"
    ).read_text()
    assert "/var/lib/vault/site-lifecycle" not in storage_probe
    prompt = next(t for t in plays[1]["tasks"] if "ansible.builtin.pause" in t)
    tasks = plays[1]["tasks"]
    probe = next(t for t in tasks if t.get("register") == "fleet_health")
    uri = probe["ansible.builtin.uri"]
    assert uri["url"].endswith("/v1/sys/health") and uri["ca_path"]
    assert uri["validate_certs"] and uri["follow_redirects"] == "none"
    assert not uri["use_proxy"] and not uri["use_netrc"] and probe["no_log"]
    gate = tasks[tasks.index(probe) + 1]
    assert tasks.index(gate) < tasks.index(prompt)
    assert len(gate["ansible.builtin.assert"]["that"]) == 4
    assert prompt["no_log"] and prompt["ansible.builtin.pause"]["echo"] is False
    bootstrap = next(t for t in plays[1]["tasks"] if "ansible.builtin.shell" in t)
    assert bootstrap["no_log"] and "stdin" in bootstrap["args"]
    assert "fleet_enrollment_token" not in bootstrap["ansible.builtin.shell"]
    wrapper = (ROOT / "scripts/enroll-reachable-hub-sites.sh").read_text()
    assert "StrictHostKeyChecking=yes" in wrapper
    assert "ANSIBLE_REMOTE_TEMP=/dev/shm" in wrapper
    # The storage task reads the Ansible variable, not the connection's env default.
    assert "-e ansible_remote_tmp=/dev/shm" in wrapper
    assert "run-secret-playbook.sh" in wrapper


@pytest.mark.parametrize(
    "status,expected",
    [
        ("unreachable", 2),
        ("enrolled", 0),
        ("mixed", 0),
        ("failed-enrollment", 2),
        ("failed-preflight", 2),
    ],
)
@pytest.mark.parametrize("scoped", [False, True])
def test_real_ansible_summary_reports_failures_and_skips_offline(
    tmp_path, ansible, status, expected, scoped
):
    """Execute the real reporting play locally; no SSH or production inventory."""
    plays = yaml.safe_load(
        (ROOT / "ansible/playbooks/enroll_reachable_hub_sites.yml").read_text()
    )
    summary = tmp_path / "summary.yml"
    if scoped:
        plays[-1]["vars"]["fleet_enrollment_site"] = "gc-09"
    summary.write_text(yaml.safe_dump([plays[-1]]))
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(
        yaml.safe_dump(
            {
                "all": {
                    "hosts": {
                        "gs-02": {
                            "ansible_connection": "local",
                            "fleet_enrollment_token": {
                                "user_input": "synthetic-sensitive-token"
                            },
                        },
                        "gc-09": {
                            "fleet_enrollment_status": "enrolled"
                            if status == "mixed"
                            else status
                        },
                        "gc-08": {"fleet_enrollment_status": "unreachable"},
                        "gc-04": {"fleet_enrollment_status": "failed-preflight"},
                    },
                    "children": {
                        group: {
                            "hosts": {
                                "gc-09": {},
                                **({"gc-04": {}} if scoped else {}),
                                **(
                                    {"gc-08": {}}
                                    if status == "mixed" and not scoped
                                    else {}
                                ),
                            }
                        }
                        for group in ["active_clients", "lx_annotate_site", "endoreg_client"]
                    },
                }
            }
        )
    )
    env = dict(
        __import__("os").environ,
        ANSIBLE_CONFIG=str(ROOT / "conf/connectivity-ansible.cfg"),
        ANSIBLE_LOCAL_TEMP=str(tmp_path / "ansible-tmp"),
    )
    env.pop("ANSIBLE_LOG_PATH", None)
    result = subprocess.run(
        [ansible, "-i", str(inventory), str(summary)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    assert "synthetic-sensitive-token" not in result.stdout + result.stderr
    reported_status = "enrolled" if status == "mixed" else status
    assert f"gc-09: {reported_status}" in result.stdout
    if status == "mixed" and not scoped:
        assert "gc-08: unreachable" in result.stdout
    assert "gc-04:" not in result.stdout


@pytest.mark.parametrize("credential", ["token", "sudo"])
def test_real_hidden_credential_prompt_does_not_log_input(tmp_path, ansible, credential):
    import fcntl
    import termios
    import os
    import pty
    import select
    import time

    plays = yaml.safe_load(
        (ROOT / "ansible/playbooks/enroll_reachable_hub_sites.yml").read_text()
    )
    tasks = [
        task
        for task in plays[1]["tasks"]
        if "ansible.builtin.pause" in task
        or task["name"] == "Validate token input without logging it"
    ]
    if credential == "sudo":
        tasks = yaml.safe_load(
            (
                ROOT / "ansible/playbooks/tasks/hub_enrollment_sudo_password.yml"
            ).read_text()
        )
        tasks.append(
            {
                "name": "Verify each host received its own password",
                "ansible.builtin.assert": {
                    "that": (
                        "ansible_become_password == 'synthetic-' "
                        "+ inventory_hostname"
                    )
                },
                "no_log": True,
            }
        )
    hosts = "first,second" if credential == "sudo" else "localhost"
    playbook = tmp_path / "prompt.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": hosts,
                    "serial": 1,
                    "gather_facts": False,
                    "become": False,
                    "tasks": tasks,
                }
            ]
        )
    )
    log = tmp_path / "ansible.log"
    config = tmp_path / "ansible.cfg"
    config.write_text(f"[defaults]\nlog_path = {log}\n")
    credentials = (
        [
            (b"on first (hidden", b"synthetic-first"),
            (b"on second (hidden", b"synthetic-second"),
        ]
        if credential == "sudo"
        else [(b"Vault enrollment token (hidden", b"hvs.synthetic-fleet-test-token")]
    )
    master, slave = pty.openpty()

    def controlling_terminal():
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

    process = subprocess.Popen(
        [ansible, "-i", hosts + ",", "-c", "local", str(playbook)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=dict(os.environ, ANSIBLE_CONFIG=str(config)),
        preexec_fn=controlling_terminal,
    )
    transcript = b""
    try:
        for prompt_text, token in credentials:
            deadline = time.monotonic() + 15
            while prompt_text not in transcript and time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    transcript += os.read(master, 65536)
            assert prompt_text in transcript, transcript.decode()
            # Ansible flushes pending input before switching off terminal echo.
            while termios.tcgetattr(slave)[3] & termios.ECHO:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            os.write(master, token + b"\r")
        process.wait(timeout=15)
        while select.select([master], [], [], 0.1)[0]:
            transcript += os.read(master, 65536)
        assert process.returncode == 0, transcript.decode()
        for _, token in credentials:
            assert token not in transcript
            assert token.decode() not in log.read_text()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(master)
        os.close(slave)


@pytest.mark.parametrize(
    "change", [None, "checksum", "mode", "group", "symlink", "missing"]
)
def test_real_ansible_installer_runs_only_for_content_or_permission_changes(
    tmp_path, ansible, change
):
    import copy
    import os

    block = yaml.safe_load(
        (ROOT / "ansible/playbooks/tasks/hub_enrollment_delivery.yml").read_text()
    )[0]["block"]
    tasks = [
        task
        for task in block
        if task["name"]
        in [
            "Determine whether installation is needed",
            "Check content, ownership and permissions",
        ]
    ]
    files = [
        "approle_role_id",
        "approle_secret_id",
        "vault-server-ca.pem",
        "source-node-secret",
    ]
    stats = [
        {
            "stat": {
                "isreg": True,
                "islnk": False,
                "uid": 0,
                "checksum": "same-content",
                "mode": "0644"
                if name == "vault-server-ca.pem"
                else "0640"
                if name == "source-node-secret"
                else "0400",
                "gr_name": "sensitiveServices"
                if name == "source-node-secret"
                else "root",
            }
        }
        for name in files
    ]
    destination = copy.deepcopy(stats)
    field = {
        "checksum": ("checksum", "changed-content"),
        "mode": ("mode", "0644"),
        "group": ("gr_name", "unexpected"),
        "symlink": ("islnk", True),
    }
    if change == "missing":
        destination[0]["stat"] = {}
    elif change:
        key, value = field[change]
        destination[0]["stat"][key] = value
    tasks.append(
        {
            "ansible.builtin.assert": {
                "that": "enrollment_install_needed == "
                + ("true" if change else "false")
            }
        }
    )
    play = {
        "hosts": "localhost",
        "gather_facts": False,
        "become": False,
        "vars": {
            "enrollment_files": files,
            "enrollment_inputs": {"results": stats},
            "enrollment_destinations": {"results": destination},
        },
        "tasks": tasks,
    }
    path = tmp_path / "comparison.yml"
    path.write_text(yaml.safe_dump([play]))
    result = subprocess.run(
        [ansible, "-i", "localhost,", "-c", "local", str(path)],
        capture_output=True,
        text=True,
        env=dict(
            os.environ, ANSIBLE_CONFIG=str(ROOT / "conf/connectivity-ansible.cfg")
        ),
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "status,fail,expected",
    [
        ("reachable", None, "enrolled"),
        ("reachable", "delivery", "failed-enrollment"),
        ("reachable", "probe", "failed-enrollment"),
        ("reachable", "refresh", "failed-enrollment"),
        ("reachable", "worker", "failed-enrollment"),
        ("unreachable", None, "unreachable"),
        ("failed-preflight", None, "failed-preflight"),
    ],
)
def test_real_ansible_enrollment_block_survives_status_transition(
    tmp_path, ansible, status, fail, expected
):
    """Execute production selection/state control with harmless delivery substitutes."""
    import os

    play = yaml.safe_load(
        (ROOT / "ansible/playbooks/enroll_reachable_hub_sites.yml").read_text()
    )[2]
    block = next(task for task in play["tasks"] if "block" in task)
    # Exercise the production block and per-unit loop with local commands only.
    tasks = block["block"]
    refresh = next(task for task in tasks if task["name"].startswith("Refresh managed"))
    refresh["ansible.builtin.command"] = {"argv": ["false" if fail == "refresh" else "true"]}
    verify = tasks[-2]
    inactive = "lx-annotate-celery-hub-transfer-worker.service" if fail == "worker" else ""
    verify["ansible.builtin.command"] = {"argv": ["test", "{{ item }}", "!=", inactive]}
    block["block"] = [
        tasks[0],
        {
            "name": "Observe delivery execution",
            "ansible.builtin.set_fact": {"delivery_attempted": True},
        },
        {
            "name": "Simulate delivery outcome",
            "ansible.builtin.assert": {"that": [fail != "delivery"]},
        },
        {"ansible.builtin.assert": {"that": [fail != "probe"]}},
        refresh,
        {"ansible.builtin.set_fact": {"consumers_attempted": True}},
        verify,
        tasks[-1],
    ]
    play.update(hosts="localhost", become=False)
    play["vars"]["fleet_enrollment_status"] = status
    expect_consumers = status == "reachable" and fail not in ("delivery", "probe", "refresh")
    play["tasks"].append(
        {
            "name": "Verify result and whether delivery actually ran",
            "ansible.builtin.assert": {
                "that": [
                    f"fleet_enrollment_status == '{expected}'",
                    "(delivery_attempted | default(false) | bool) == "
                    + ("true" if status == "reachable" else "false"),
                    "(consumers_attempted | default(false) | bool) == "
                    + ("true" if expect_consumers else "false"),
                ]
            },
        }
    )
    path = tmp_path / "selection.yml"
    path.write_text(yaml.safe_dump([play]))
    env = dict(
        os.environ,
        ANSIBLE_REMOTE_TMP=str(tmp_path / "ansible-remote"),
        ANSIBLE_CONFIG=str(ROOT / "conf/connectivity-ansible.cfg"),
        ANSIBLE_LOCAL_TEMP=str(tmp_path / "ansible-tmp"),
    )
    env.pop("ANSIBLE_LOG_PATH", None)
    result = subprocess.run(
        [ansible, "-i", "localhost,", "-c", "local", str(path)],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    if fail:
        assert "Enrollment failed for localhost" in result.stdout


@pytest.mark.parametrize("site,expected", [("gc-09", 0), ("gc-99", 2)])
def test_real_ansible_rejects_unknown_site_before_hub_preparation(
    tmp_path, ansible, site, expected
):
    import os

    play = yaml.safe_load(
        (ROOT / "ansible/playbooks/enroll_reachable_hub_sites.yml").read_text()
    )[1]
    play.update(become=False, vars={"fleet_enrollment_site": site})
    play["tasks"] = play["tasks"][:1]
    path = tmp_path / "validate.yml"
    path.write_text(yaml.safe_dump([play]))
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(
        yaml.safe_dump(
            {
                "all": {
                    "hosts": {"gs-02": {"ansible_connection": "local"}},
                    "children": {
                        group: {"hosts": {"gc-09": {}}}
                        for group in ["active_clients", "lx_annotate_site", "endoreg_client"]
                    },
                }
            }
        )
    )
    result = subprocess.run(
        [ansible, "-i", str(inventory), str(path)],
        capture_output=True,
        text=True,
        env=dict(
            os.environ, ANSIBLE_CONFIG=str(ROOT / "conf/connectivity-ansible.cfg")
        ),
    )
    assert result.returncode == expected, result.stdout + result.stderr


def test_enrollment_provisions_both_databases_before_starting_consumers():
    play = yaml.safe_load(
        (ROOT / "ansible/playbooks/enroll_reachable_hub_sites.yml").read_text()
    )[2]
    block = next(task for task in play["tasks"] if "block" in task)
    tasks = block["block"]
    services = [task for task in tasks if "ansible.builtin.systemd_service" in task]
    issuer, timer, receiver, consumers = services[-4:]
    assert receiver["ansible.builtin.systemd_service"] == {
        "name": "lx-annotate-hub-node-provisioning.service",
        "state": "restarted",
    }
    assert receiver["delegate_to"] == "{{ enrollment_hub }}"
    ready = next(task for task in tasks if task.get("register") == "fleet_auth")
    refresh = next(task for task in tasks if task["name"].startswith("Refresh managed"))
    assert refresh["ansible.builtin.command"]["argv"] == [
        "systemctl", "restart", "managed-secrets-setup.service", "lx-annotate-runtime-env.service",
        "lx-annotate-hub-envelope-key-preflight.service", "lx-annotate-hub-node-provisioning.service",
    ]
    assert "delegate_to" not in refresh
    probe = next(task for task in tasks if "ansible.builtin.uri" in task)
    ordered = [ready, issuer, timer, probe, receiver, refresh, consumers]
    assert sorted(ordered, key=tasks.index) == ordered
    uri = probe["ansible.builtin.uri"]
    assert uri["url"] == "https://gs-02.intern/endoreg-api/media/hub/transfers/mtls-check/"
    assert uri["method"] == "HEAD" and uri["follow_redirects"] == "none"
    assert uri["validate_certs"] and not uri["use_proxy"] and not uri["use_netrc"]
    assert uri["ca_path"] == "/etc/secrets/vault/hub-pki/vault-server-ca.pem"
    assert probe["no_log"] and probe["loop"] == [
        {"expected": 403},
        {"expected": 204, "cert": "/var/lib/lx-annotate/hub-pki/client.crt",
         "key": "/var/lib/lx-annotate/hub-pki/client.key"},
    ]
    assert consumers["loop"] == "{{ fleet_consumers }}"
    assert play["vars"]["fleet_consumers"] == [
        "lx-annotate.service",
        "lx-annotate-celery-hub-transfer-worker.service",
    ]
    verify = tasks[-2]
    assert tasks.index(consumers) < tasks.index(verify)
    assert verify["ansible.builtin.command"]["argv"] == [
        "systemctl", "is-active", "--quiet", "{{ item }}",
    ]
    assert verify["loop"] == "{{ fleet_required_units + fleet_consumers }}"
    required = play["vars"]["fleet_required_units"]
    assert "luxnix-vault-issue-hub-client-certificate.timer" in required
    assert "luxnix-vault-issue-hub-client-certificate.service" not in required
    assert (
        tasks[-1]["ansible.builtin.set_fact"]["fleet_enrollment_status"] == "enrolled"
    )
    assert all(not task.get("ignore_errors") for task in tasks)


def test_enrollment_help_without_terminal_or_connections():
    result = subprocess.run(
        ["bash", str(ROOT / "scripts/enroll-reachable-hub-sites.sh"), "--help"],
        input="",
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "--ask-sudo-password" in result.stdout
    assert "unseal share is not" in result.stdout
