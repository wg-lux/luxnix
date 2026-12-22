from __future__ import annotations

import importlib.util
import socket
import ssl
import sys
import threading
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import ModuleType
from unittest.mock import Mock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts/lx-annotate-tunnel.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("lx_annotate_tunnel", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tunnel = _load()


@pytest.mark.parametrize("browser_status", [0, 1])
@pytest.mark.parametrize("library_path", [None, "/devenv/profile/lib"])
def test_browser_environment_exit_status_and_tunnel_cleanup(
    tmp_path: Path, monkeypatch, browser_status: int, library_path: str | None
) -> None:
    if library_path is None:
        monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    else:
        monkeypatch.setenv("LD_LIBRARY_PATH", library_path)
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(tunnel, "ssh_destination", lambda target: [target.host])
    ssh = Mock()
    ssh.poll.return_value = None
    browser = Mock(returncode=browser_status)
    browser.poll.return_value = browser_status
    popen = Mock(side_effect=[ssh, browser])
    monkeypatch.setattr(tunnel.subprocess, "Popen", popen)
    reload = Mock(return_value=Mock(returncode=0, stderr=""))
    monkeypatch.setattr(tunnel.subprocess, "run", reload)
    monkeypatch.setattr(tunnel, "wait_for_tunnel", Mock())
    monkeypatch.setattr(tunnel, "socks_connect_check", Mock())

    target = tunnel.Target("node-a", "lx-annotate.local", "login.example.org")
    if browser_status:
        with pytest.raises(tunnel.TunnelError, match="Firefox exited with status 1"):
            tunnel.run_session(target, "/", 4000, True, "")
    else:
        assert tunnel.run_session(target, "/", 4000, True, "") == 0

    ssh_call, browser_call = popen.call_args_list
    assert "env" not in ssh_call.kwargs
    assert browser_call.args[0][0] == "firefox"
    assert "LD_LIBRARY_PATH" not in browser_call.kwargs["env"]
    assert browser_call.kwargs["env"]["DISPLAY"] == ":99"
    assert browser_call.kwargs["env"]["MOZ_ENABLE_WAYLAND"] == "0"
    assert tunnel.os.environ.get("LD_LIBRARY_PATH") == library_path
    reload.assert_called_once()
    assert reload.call_args.args[0] == tunnel.browser_reload_command(browser.pid)
    assert reload.call_args.kwargs["env"] is browser_call.kwargs["env"]
    ssh.terminate.assert_called_once_with()
    ssh.wait.assert_called_once_with(timeout=10)


def test_reload_targets_only_the_tunnel_browser_pid() -> None:
    command = tunnel.browser_reload_command(4242)
    assert command[0] == "xdotool"
    assert command[command.index("--pid") + 1] == "4242"
    assert "--class" not in command
    assert command[-2:] == ["key", "ctrl+shift+r"]


def test_failed_reload_warns_without_closing_the_tunnel(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        tunnel.subprocess,
        "run",
        Mock(side_effect=tunnel.subprocess.TimeoutExpired("xdotool", 30)),
    )
    tunnel.reload_browser_window(4242, {})
    assert "press Ctrl+Shift+R" in capsys.readouterr().err


def _inventory(root: Path, host_services: str = "") -> Path:
    (root / "host_vars").mkdir(parents=True)
    (root / "group_vars/all").mkdir(parents=True)
    (root / "hosts.ini").write_text(
        "[all]\nnode-a ansible_host=10.0.0.1 # site\n\n[clients]\nnode-a\nghost\n",
        encoding="utf-8",
    )
    (root / "host_vars/node-a.yml").write_text(
        f"host_services:\n  other.option: '1'\n{host_services}", encoding="utf-8"
    )
    (root / "group_vars/all/30-nix.yml").write_text(
        "group_luxnix:\n"
        "  generic_settings.network.keycloak.domain: '\"login.example.org\"'\n",
        encoding="utf-8",
    )
    return root


def test_target_defaults_to_the_machine_local_name(tmp_path: Path) -> None:
    target = tunnel.resolve_target("node-a", _inventory(tmp_path))

    assert target.vhost == "lx-annotate.local"
    assert target.keycloak == "login.example.org"
    assert target.url("/hub-export") == "https://lx-annotate.local/hub-export"


def test_target_uses_the_host_specific_name(tmp_path: Path) -> None:
    root = _inventory(
        tmp_path,
        "  luxnix.lxAnnotateLocal.django.hostname: '\"node-a.intern\"'\n",
    )

    assert tunnel.resolve_target("node-a", root).vhost == "node-a.intern"


@pytest.mark.parametrize("host", ["ghost", "clients", "node-a;id"])
def test_only_addressed_inventory_hosts_are_accepted(tmp_path: Path, host: str) -> None:
    with pytest.raises(tunnel.TunnelError, match="not a host"):
        tunnel.resolve_target(host, _inventory(tmp_path))


def test_unsafe_configured_name_is_rejected(tmp_path: Path) -> None:
    root = _inventory(
        tmp_path,
        "  luxnix.lxAnnotateLocal.django.hostname: '\"a b; rm\"'\n",
    )

    with pytest.raises(tunnel.TunnelError, match="plain host name"):
        tunnel.resolve_target("node-a", root)


def test_tunnel_binds_loopback_and_fails_on_refused_forward() -> None:
    command = tunnel.ssh_tunnel_command(tunnel.resolve_target("gc-06"), 4000)

    assert command[:5] == ["ssh", "-N", "-T", "-D", "127.0.0.1:4000"]
    assert "ExitOnForwardFailure=yes" in command
    assert command[-1].startswith("admin@")
    assert "-oStrictHostKeyChecking=yes" in command
    assert "-oBatchMode=yes" in command
    assert not any(option in command for option in ("-A", "-R", "-g"))


def test_profile_has_no_direct_route_to_the_application(tmp_path: Path) -> None:
    profile = tmp_path / "state/node-a"
    tunnel.prepare_profile(profile, 4000, "login.example.org")
    preferences = (profile / "user.js").read_text(encoding="utf-8")

    assert profile.stat().st_mode & 0o777 == 0o700
    assert 'user_pref("network.proxy.type", 1);' in preferences
    assert 'user_pref("network.proxy.socks_port", 4000);' in preferences
    assert 'user_pref("network.proxy.socks_remote_dns", true);' in preferences
    assert 'user_pref("network.proxy.failover_direct", false);' in preferences
    assert (
        'user_pref("network.proxy.no_proxies_on", "login.example.org");' in preferences
    )
    assert "lx-annotate" not in preferences


def test_fingerprint_is_absent_without_a_certificate() -> None:
    assert tunnel.certificate_fingerprint("") is None


def _socks_server(reply: bytes, tls: ssl.SSLContext | None = None) -> tuple[int, list[bytes]]:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    requests: list[bytes] = []

    def serve() -> None:
        connection, _ = server.accept()
        with connection, server:
            connection.recv(3)
            connection.sendall(b"\x05\x00")
            requests.append(connection.recv(64))
            connection.sendall(reply)
            if tls is not None:
                # The client aborts the handshake for expired or mismatched certificates.
                with suppress(ssl.SSLError):
                    tls.wrap_socket(connection, server_side=True).close()

    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], requests


def test_tunnel_check_requests_the_name_not_a_local_address() -> None:
    port, requests = _socks_server(b"\x05\x00\x00\x01" + bytes(6))

    with pytest.raises(tunnel.ssl.SSLError):
        tunnel.socks_connect_check(port, "lx-annotate.local", "invalid PEM")

    assert requests == [b"\x05\x01\x00\x03\x11lx-annotate.local\x01\xbb"]


@pytest.mark.parametrize("reply", [b"\x05\x02\x00\x01" + bytes(6), b""])
def test_refused_forward_points_to_account_enrollment(reply: bytes) -> None:
    port, _ = _socks_server(reply)

    with pytest.raises(tunnel.TunnelError, match="docs/lx-annotate-remote-tunnel.md"):
        tunnel.socks_connect_check(port, "lx-annotate.local", "")


@pytest.mark.parametrize("case", ["private-ca", "self-signed", "wrong-host", "expired", "issuer-instead-of-leaf"])
def test_tunnel_requires_exact_valid_leaf(case: str) -> None:
    now = datetime.now(UTC)
    issuer = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test CA")])
    ca_key = ec.generate_private_key(ec.SECP256R1())
    leaf_key = ec.generate_private_key(ec.SECP256R1())

    def issue(key: ec.EllipticCurvePrivateKey, ca: bool) -> bytes:
        expiry = -1 if not ca and case == "expired" else 10
        self_signed = not ca and case == "self-signed"
        subject = issuer if ca else x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "ui.test")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject if self_signed else issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(minutes=expiry))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        )
        if not ca:
            cert = cert.add_extension(x509.SubjectAlternativeName([x509.DNSName("ui.test")]), critical=True)
        return cert.sign(key if self_signed else ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)

    ca, leaf = issue(ca_key, True), issue(leaf_key, False)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with NamedTemporaryFile() as chain:
        chain.write(leaf)
        chain.write(
            leaf_key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
        chain.flush()
        context.load_cert_chain(chain.name)
    port, _ = _socks_server(b"\x05\x00\x00\x01" + bytes(6), context)
    if case in {"private-ca", "self-signed"}:
        tunnel.socks_connect_check(port, "ui.test", leaf.decode())
    elif case == "issuer-instead-of-leaf":
        # A trusted issuer allows the TLS handshake, but is not the pinned leaf.
        with pytest.raises(tunnel.TunnelError, match="certificate differs"):
            tunnel.socks_connect_check(port, "ui.test", ca.decode())
    else:
        with pytest.raises(ssl.SSLCertVerificationError):
            tunnel.socks_connect_check(port, "other.test" if case == "wrong-host" else "ui.test", leaf.decode())


def test_stopped_application_aborts_and_hub_outage_warns(capsys) -> None:
    target = tunnel.Target("node-a", "lx-annotate.local", "login.example.org")
    states = dict.fromkeys(tunnel.REQUIRED_UNITS + tunnel.HUB_UNITS, "active")

    tunnel.report_preflight(target, {**states, tunnel.HUB_UNITS[0]: "inactive"}, None)
    assert "hub transfer services are not active" in capsys.readouterr().err

    with pytest.raises(tunnel.TunnelError, match="nothing to open"):
        tunnel.report_preflight(
            target, {**states, "lx-annotate.service": "failed"}, None
        )


def test_dry_run_resolves_a_real_client_without_connecting(capsys) -> None:
    assert tunnel.main(["gc-05", "--hub-export", "--dry-run"]) == 0
    output = capsys.readouterr().out

    assert "URL: https://lx-annotate.local/hub-export" in output
    assert "172.16.255." not in SCRIPT.read_text(encoding="utf-8")


def test_personal_dry_run_uses_separate_gpu_server_profile(capsys) -> None:
    assert tunnel.main(["gs-02", "--user", "casey-2", "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "URL: https://gs-02.intern/" in output
    assert "lxui-casey-2@" in output and "admin@" not in output
    assert "/lx-annotate-tunnel/lxui-casey-2@gs-02" in output
    assert tunnel.profile_directory(tunnel.resolve_target("gs-02")).name == "gs-02"


@pytest.mark.parametrize("user", ["", "A", "1a", "a@b", "a/../b", "a" * 25])
def test_invalid_personal_account_is_rejected(user: str) -> None:
    with pytest.raises(tunnel.TunnelError, match="--user"):
        tunnel.resolve_target("gs-02", user=user)


def test_personal_access_requires_gpu_server_and_pin(monkeypatch, capsys) -> None:
    with pytest.raises(tunnel.TunnelError, match="gpu_server"):
        tunnel.resolve_target("gc-06", user="casey")
    monkeypatch.setattr(
        "scripts.vault.site_enrollment_preflight.ssh_identity_is_pinned",
        lambda *_: False,
    )
    assert tunnel.main(["gs-01", "--user", "casey", "--dry-run"]) == 1
    assert "Verify the SSH pin for gs-01" in capsys.readouterr().err


@pytest.mark.parametrize("personal", [True, False])
def test_pinned_check_uses_same_account_and_restricts_service_probe(monkeypatch, capsys, personal) -> None:
    pem = tunnel.ssl.DER_cert_to_PEM_cert(b"test certificate").strip()
    units = tunnel.REQUIRED_UNITS + tunnel.HUB_UNITS
    states = "active\n" * len(units) + tunnel.CERTIFICATE_MARKER + "\n"
    run = Mock(return_value=Mock(returncode=0, stdout=pem if personal else states + pem))
    forward, verify = Mock(), Mock()
    monkeypatch.setattr(tunnel.subprocess, "run", run)
    monkeypatch.setattr(tunnel.subprocess, "Popen", forward)
    monkeypatch.setattr(tunnel, "wait_for_tunnel", Mock())
    monkeypatch.setattr(tunnel, "socks_connect_check", verify)
    user = ["--user", "casey"] if personal else []
    assert tunnel.main(["gs-02", *user, "--check", "--port", "4011"]) == 0
    run.assert_called_once()
    forward.assert_called_once()
    preflight = run.call_args.args[0]
    command = forward.call_args.args[0]
    if personal:
        assert preflight[-1] == "cat /run/lx-annotate-tunnel/public.crt"
    else:
        assert preflight[-1].startswith(f"systemctl is-active {' '.join(units)};")
        assert "cat /run/lx-annotate-ssl/lx-annotate-selfsigned.crt" in preflight[-1]
    assert preflight[-2] == command[-1]
    assert command[-1].startswith("lxui-casey@" if personal else "admin@")
    for args in (preflight, command):
        assert "-oStrictHostKeyChecking=yes" in args
        assert "-oBatchMode=yes" in args
    verify.assert_called_once_with(4011, "gs-02.intern", pem)
    output = capsys.readouterr().out
    assert tunnel.certificate_fingerprint(pem) in output
    assert ("lx-annotate.service: active" in output) is (not personal)


@pytest.mark.parametrize("returncode", [0, 255])
def test_personal_preflight_failure_never_retries_as_admin(monkeypatch, returncode) -> None:
    run = Mock(return_value=Mock(returncode=returncode, stdout="", stderr=""))
    forward = Mock()
    monkeypatch.setattr(tunnel.subprocess, "run", run)
    monkeypatch.setattr(tunnel.subprocess, "Popen", forward)
    assert tunnel.main(["gs-02", "--user", "casey", "--check"]) == 1
    run.assert_called_once()
    assert run.call_args.args[0][-2].startswith("lxui-casey@")
    forward.assert_not_called()
