from __future__ import annotations

from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_ROOT = REPO_ROOT / "modules/nixos/services/lx-annotate-local"


def test_monitoring_configuration_is_typed_and_host_owned() -> None:
    options = (MODULE_ROOT / "options/monitoring.nix").read_text(encoding="utf-8")
    config = (MODULE_ROOT / "config.nix").read_text(encoding="utf-8")
    environment = (MODULE_ROOT / "scripts/env.nix").read_text(encoding="utf-8")

    assert "schema_version = 1;" in config
    assert 'systemctl_path = "${pkgs.systemd}/bin/systemctl";' in config
    assert "systemctl_timeout_seconds" in config
    assert "disk_warning_free_percent" in config
    assert "disk_error_free_percent" in config
    assert "pending_warning_seconds" in config
    assert "recent_failure_window_seconds" in config
    assert "types.ints.between 1 99" in options
    assert "types.ints.between 1 5" in options
    assert options.count("types.ints.between 60 604800") == 2
    assert 'types.strMatching "[0-9a-f]{7,64}"' in options
    assert (
        '"lx-annotate/monitoring.json" = mkIf cfg.runtime.monitoring.enable'
    ) in config
    assert "LX_ANNOTATE_MONITORING_CONFIG_FILE = monitoringConfigFile;" in environment
    assert (
        'builtins.hasAttr "LX_ANNOTATE_MONITORING_CONFIG_FILE" cfg.runtime.extraEnvironment'
    ) in config


def test_monitoring_inventory_has_only_fixed_service_and_storage_keys() -> None:
    config = (MODULE_ROOT / "config.nix").read_text(encoding="utf-8")

    for service_key in (
        "web",
        "worker_default",
        "worker_pipeline",
        "worker_ffmpeg",
        "scheduler",
        "reverse_proxy",
    ):
        assert f'key = "{service_key}";' in config
    assert 'key = "worker_frame_extraction";' not in config
    for storage_key in (
        "protected_data",
        "application_storage",
        "import_intake",
        "hls_raw",
        "hls_processed",
    ):
        assert f'key = "{storage_key}";' in config

    forbidden_dynamic_fields = (
        "video_id",
        "upload_job_id",
        "task_id",
        "filename",
        "source_content_hash",
    )
    monitoring_start = config.index(
        'monitoringConfig = pkgs.writeText "lx-annotate-monitoring-config-v1.json"'
    )
    monitoring_end = config.index("envContract = import", monitoring_start)
    monitoring_source = config[monitoring_start:monitoring_end]
    assert not any(field in monitoring_source for field in forbidden_dynamic_fields)


def test_monitoring_is_enabled_for_every_gpu_role() -> None:
    group_vars = REPO_ROOT / "ansible/inventory/group_vars"

    for group_name in ("lx_annotate_site", "gpu_server"):
        group_config = (group_vars / f"{group_name}.yml").read_text(encoding="utf-8")
        assert (
            'luxnix.lxAnnotateLocal.runtime.monitoring.enable: "true"' in group_config
        )


def load_dashboard():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "site_dashboard", REPO_ROOT / "scripts/lx-annotate-monitor.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_browser_requires_authentication_and_single_use_site_confirmation():
    import json
    import secrets
    import threading
    from http.client import HTTPConnection
    from unittest.mock import Mock

    dashboard = load_dashboard()
    token = secrets.token_urlsafe()
    dashboard.invoke = Mock(return_value={"blocked": None})
    with dashboard.Dashboard({"site": "target"}, token) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        origin = f"http://{server.server_name_port}"

        def post(path, **headers):
            connection = HTTPConnection(server.server_name_port, timeout=3)
            try:
                connection.request(
                    "POST",
                    path,
                    headers={
                        "Origin": origin,
                        "Authorization": f"Bearer {token}",
                        **headers,
                    },
                )
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()

        try:
            assert post("/sites", Authorization="")[0] == 403
            assert post("/sites", Origin="https://elsewhere.invalid")[0] == 403
            assert post("/sites", Host="elsewhere.invalid")[0] == 403
            assert post("/sites") == (200, ["site"])
            assert post("/offload/other")[0] == 404
            assert post("/offload/site")[0] == 409
            dashboard.invoke.assert_not_called()
            _, status = post("/status/site")
            dashboard.invoke.assert_called_once_with("target", "status")
            headers = {"X-Confirmation": status["confirmation"]}
            assert post("/offload/site", **headers)[0] == 200
            assert post("/offload/site", **headers)[0] == 409
            assert dashboard.invoke.call_count == 2
            dashboard.invoke.assert_called_with("target", "offload")
            dashboard.invoke.side_effect = OSError("private diagnostic")
            assert post("/status/site") == (
                502,
                {"reachability": "Controller check failed · reachability unknown"},
            )
            assert post("/offload/site", **headers)[0] == 409
        finally:
            server.shutdown()
            thread.join()


def test_only_inventory_targets_and_fixed_pinned_ssh_operations(monkeypatch):
    from unittest.mock import Mock

    import pytest

    dashboard = load_dashboard()
    monkeypatch.setattr(dashboard, "tool", lambda name: name)
    dashboard.run = Mock(return_value="{}")
    with pytest.raises(ValueError):
        dashboard.resolve("unknown", "operator")
    for host, user in (("-option", "operator"), ("gc-09", "root"), ("gc-09", "endoreg-service-user")):
        with pytest.raises(ValueError, match="personal SSH login"):
            dashboard.resolve(host, user)
    run = Mock()
    monkeypatch.setattr(dashboard.subprocess, "run", run)
    with pytest.raises(ValueError):
        dashboard.invoke("target", "other")
    run.assert_not_called()
    run.return_value.stdout = b'startup\n{"checks":[],"blocked":null,"jobs":{}}\n'
    dashboard.invoke("target", "status")
    args = run.call_args.args[0]
    assert "StrictHostKeyChecking=yes" in args
    assert args[1:3] == ["-F", "/dev/null"]
    assert f'UserKnownHostsFile="{dashboard.SSH_REGISTRY}"' in args
    assert "GlobalKnownHostsFile=/dev/null" in args
    assert "UpdateHostKeys=no" in args and "HostKeyAlgorithms=ssh-ed25519" in args
    assert "BatchMode=yes" in args and "ForwardAgent=no" in args
    assert args[-2:] == [
        "/run/current-system/sw/bin/lx-annotate-site-monitor",
        "status",
    ]
    assert run.call_args.kwargs["timeout"] == 30
    import json

    counts = dict.fromkeys(
        ("discovered_count", "eligible_count", "queued_count",
         "already_registered_count", "skipped_count"), 0,
    )
    run.return_value.stdout = json.dumps(counts).encode()
    assert dashboard.invoke("target", "offload") == counts
    for invalid in (-1, True, "private"):
        run.return_value.stdout = json.dumps({**counts, "queued_count": invalid}).encode()
        with pytest.raises(ValueError, match="Invalid transfer counts"):
            dashboard.invoke("target", "offload")
    run.return_value.stdout = b'{"sensitive":"private"}'
    with pytest.raises(ValueError):
        dashboard.invoke("target", "status")


def test_monitoring_uses_personal_sudo_identity_and_is_opt_in():
    scripts = (MODULE_ROOT / "scripts.nix").read_text()
    config = (MODULE_ROOT / "config.nix").read_text()
    options = (MODULE_ROOT / "options/monitoring.nix").read_text()
    assert "SUDO_USER:?" in scripts
    assert 'site_monitor "$1" --operator "$operator"' in scripts
    assert "cfg.runtime.monitoring.remoteOperators != [ ]" in config
    assert "runAs = endoreg-service-user-name;" in config
    assert '"NOSETENV"' in config
    assert "default = [ ];" in options.split("remoteOperators = mkOption")[1]


def test_offload_requires_one_explicit_site_and_terminal(monkeypatch, capsys):
    from unittest.mock import Mock

    import pytest

    monitor = load_dashboard()
    monitor.resolve = Mock()
    for hosts, flag, stdin, stdout in (
        (["gc-02", "gc-06"], "--offload", True, True),
        (["gc-02"], "--off", True, True),
        (["gc-02"], "--offload", False, True),
        (["gc-02"], "--offload", True, False),
    ):
        monkeypatch.setattr(monitor.sys.stdin, "isatty", lambda: stdin)
        monkeypatch.setattr(monitor.sys.stdout, "isatty", lambda: stdout)
        with pytest.raises(SystemExit) as exc:
            monitor.main(["--user", "operator", flag, *hosts])
        assert exc.value.code == 2
    monitor.resolve.assert_not_called()
    monitor.resolve.side_effect = monitor.SafeSwitchError("private inventory detail")
    monkeypatch.setattr(monitor.sys.stdout, "isatty", lambda: True)
    with pytest.raises(SystemExit):
        monitor.main(["--user", "operator", "--offload", "gc-02"])
    assert "private" not in capsys.readouterr().err


def test_offload_confirms_scope_and_reports_scheduling_only(monkeypatch, capsys):
    from unittest.mock import Mock, call

    monitor = load_dashboard()
    monkeypatch.setattr(monitor.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(monitor.sys.stdout, "isatty", lambda: True)
    target = "operator@192.0.2.1"
    monitor.resolve = Mock(return_value=target)
    monitor.invoke = Mock(side_effect=[{"blocked": None}, {"queued_count": 1}])

    def confirm(prompt):
        monitor.invoke.assert_called_once_with(target, "status")
        preview = capsys.readouterr().out
        assert target in preview and "configured hub" in preview
        assert "eligible retries" in preview and "verified receipt" in preview
        assert "Originals stay local" in preview and "offload gc-02" in prompt
        return "offload gc-02"

    monkeypatch.setattr("builtins.input", confirm)
    monitor.main(["--user", "operator", "--offload", "gc-02"])
    monitor.resolve.assert_called_once_with("gc-02", "operator")
    assert monitor.invoke.call_args_list == [call(target, "status"), call(target, "offload")]
    output = capsys.readouterr().out
    assert '"queued_count": 1' in output and "Check Hub Export" in output


def test_offload_blocks_cancellation_and_does_not_retry_unknown_outcome(monkeypatch, capsys):
    from subprocess import TimeoutExpired
    from unittest.mock import Mock

    import pytest

    monitor = load_dashboard()
    for status, answer, expected, calls in (
        (ValueError("private"), None, "invalid site response", 1),
        ({"blocked": "private"}, None, "blocked", 1),
        ({"blocked": None}, "offload gc-06", "Cancelled", 1),
        ({"blocked": None}, EOFError(), "Cancelled", 1),
        ({"blocked": None}, "offload gc-02", "outcome unknown", 2),
    ):
        monitor.invoke = Mock(side_effect=[status, TimeoutExpired("private", 900)])
        confirm = Mock(side_effect=[answer])
        monkeypatch.setattr("builtins.input", confirm)
        with pytest.raises(SystemExit, match=expected) as exc:
            monitor.offload("gc-02", "operator@192.0.2.1")
        assert "private" not in str(exc.value) + capsys.readouterr().out
        assert confirm.call_count == int(answer is not None)
        assert monitor.invoke.call_count == calls


def test_reachability_distinguishes_transport_access_and_site_errors():
    import subprocess

    describe = load_dashboard().reachability_error
    for diagnostic, expected in (
        (b"No route to host", "Host unreachable · no route"),
        (b"Connection refused", "SSH connection refused"),
        (b"Permission denied", "SSH authentication failed"),
        (b"Host key verification failed", "SSH host key verification failed"),
        (b"unknown", "SSH failed · reachability unknown"),
    ):
        error = subprocess.CalledProcessError(
            255, "ssh", stderr=b"private " + diagnostic
        )
        assert describe(error) == expected
    assert (
        describe(subprocess.CalledProcessError(1, "ssh"))
        == "SSH reachable · site command failed"
    )
    assert (
        describe(subprocess.TimeoutExpired("ssh", 30))
        == "Status timed out · reachability unknown"
    )
