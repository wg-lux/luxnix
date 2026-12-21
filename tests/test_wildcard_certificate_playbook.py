from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Any, cast

from lx_administration.yaml import load_unique_yaml_file

REPO_ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = REPO_ROOT / "ansible/playbooks/deploy-wildcard-certificate.yml"


def _plays() -> list[dict[str, Any]]:
    return cast(list[dict[str, Any]], load_unique_yaml_file(PLAYBOOK))


def _swap_block(play: dict[str, Any]) -> dict[str, Any]:
    blocks = [task for task in play["tasks"] if "block" in task]
    assert len(blocks) == 1
    return blocks[0]


def test_validation_requires_limit_fingerprint_and_defaults_to_check_mode() -> None:
    validate = _plays()[0]
    assertion = validate["tasks"][0]["ansible.builtin.assert"]["that"]

    assert "ansible_limit | default('') | length > 0" in assertion
    assert "wildcard_certificate_mode | default('check') in ['check', 'deploy']" in assertion
    assert "wildcard_expected_sha256 is defined" in assertion
    assert validate["any_errors_fatal"] is True
    assert validate["strategy"] == "linear"
    assert all("run_once" not in task for task in validate["tasks"])
    checker = validate["tasks"][1]
    assert checker["delegate_to"] == "localhost"
    assert "scripts/check-wildcard-certificate.py" in checker["ansible.builtin.command"]["argv"]


def test_rollout_changes_one_host_at_a_time_only_in_deploy_mode() -> None:
    rollout = _plays()[1]
    block = _swap_block(rollout)

    assert rollout["serial"] == 1
    # group_vars/all sets ansible_become_user: admin, which overrides a
    # become_user keyword; only a play variable escalates to root.
    assert rollout["become"] is True
    assert "become_user" not in rollout
    assert rollout["vars"]["ansible_become_user"] == "root"
    assert rollout["any_errors_fatal"] is True
    assert "wildcard_certificate_mode | default('check') == 'deploy'" in block["when"]
    assert "wildcard_current.stdout != wildcard_expected" in block["when"]


def test_rollout_backs_up_before_install_and_restores_only_a_fresh_backup() -> None:
    block = _swap_block(_plays()[1])
    names = [task["name"] for task in block["block"]]

    assert names.index("Pause the path watchers so certificate and key change together") < names.index(
        "Keep the previous certificate and key"
    )
    assert names.index("Mark that this run holds a fresh backup") < names.index(
        "Install the new certificate and key with the current owner and mode"
    )
    first_rescue = block["rescue"][0]
    assert first_rescue["when"] == "not (wildcard_backup_done | default(false))"
    restore = block["rescue"][1]["ansible.builtin.copy"]
    assert restore["src"].endswith(".prev")
    assert restore["remote_src"] is True
    assert block["always"][0]["name"] == "Resume the path watchers"


def test_secret_tasks_hide_output_and_openvpn_stays_untouched() -> None:
    rollout = _plays()[1]
    block = _swap_block(rollout)
    for task in block["block"] + block["rescue"]:
        if "ansible.builtin.copy" in task:
            assert task.get("no_log") is True, task["name"]

    openvpn_lines = [line for line in PLAYBOOK.read_text(encoding="utf-8").splitlines() if "/etc/openvpn" in line]
    assert openvpn_lines and all(line.lstrip().startswith("#") for line in openvpn_lines)
    final = rollout["tasks"][-1]
    assert final["name"] == "Require OpenVPN to be untouched"
    assert final["ansible.builtin.assert"]["that"] == (
        "wildcard_openvpn_after.stdout == wildcard_openvpn_before.stdout"
    )


def test_openvpn_snapshots_propagate_query_failures() -> None:
    tasks = _plays()[1]["tasks"]
    before, after = [
        task["ansible.builtin.shell"] for task in tasks
        if task.get("register", "").startswith("wildcard_openvpn_")
    ]
    assert before == after
    # Exercise the actual shell block without querying the host's service manager.
    for query in ("list-units", "show"):
        result = subprocess.run(
            ["bash", "-c", 'systemctl() { [ "$1" != "$0" ] || return 7; echo openvpn-test.service; }\n'
             + before["cmd"], query],
            capture_output=True,
        )
        assert result.returncode == 7


def test_nginx_host_fails_a_daily_check_before_the_certificate_expires() -> None:
    module = (REPO_ROOT / "modules/nixos/roles/nginx-host/default.nix").read_text(encoding="utf-8")

    assert "certificateExpiryWarningDays = mkOption" in module
    assert "timers.nginx-certificate-expiry-check = mkIf fileBackedTlsEnabled" in module
    assert '-checkend "$((days * 86400))"' in module
    assert "nginx_host.certificate_expiring" in module
