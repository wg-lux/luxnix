"""Use isolated OpenVPN directories and a disposable EasyRSA authority."""

import ipaddress
import json
import shutil
import subprocess

import pytest

from lx_administration import wizard, wizard_vpn as vpn

HOST = "client-test"
SERVER = "server-test"
NET = ipaddress.IPv4Network("192.0.2.0/24")
ADDRESS = str(NET[8])


def answers(monkeypatch, *items):
    replies = iter(items)
    monkeypatch.setattr("builtins.input", lambda prompt: next(replies))


@pytest.fixture
def local(tmp_path, monkeypatch):
    folder = tmp_path / "client"
    folder.mkdir(mode=0o700)
    monkeypatch.setattr(vpn, "VPN", folder)
    return folder


def test_request_cancel_repeat_and_permissions(local, monkeypatch):
    answers(monkeypatch, ":q", f"request {HOST}", f"request {HOST}")
    with pytest.raises(EOFError):
        vpn.request_key(HOST)
    assert not list(local.iterdir())
    vpn.request_key(HOST)
    key = local / "key.key"
    assert key.stat().st_mode & 0o777 == 0o600
    before = key.stat().st_ino
    vpn.request_key(HOST)
    assert key.stat().st_ino == before
    key.chmod(0o644)
    with pytest.raises(ValueError, match="permissions"):
        vpn.private_key()


def test_menu_boundaries(monkeypatch):
    from lx_administration import yaml

    original = yaml.load_unique_yaml_file

    def settings(path):
        if path.name == "30-nix.yml":
            return {"group_luxnix": {"generic_settings.network.serviceHosts.openvpn": '"s-01"'}}
        return original(path)

    monkeypatch.setattr(yaml, "load_unique_yaml_file", settings)
    addresses = {"s-01": "172.16.255.1", "gc-02": "172.16.255.102"}
    groups = {"openvpn_host": {"s-01"}}
    monkeypatch.setattr(vpn.socket, "gethostname", lambda: "gc-02")
    answers(monkeypatch, "reserve", "request", "request")
    with pytest.raises(ValueError, match="locally on"):
        vpn.menu("vpn-register", addresses, groups)
    with pytest.raises(ValueError, match="Duplicate"):
        vpn.menu("vpn-join", dict(addresses, duplicate=addresses["gc-02"]), groups)
    calls = []
    monkeypatch.setenv("LUXNIX_VPN_HELPER", "/store/helper")
    monkeypatch.setattr(wizard, "parse_inventory", lambda path: (addresses, groups))

    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="vpn-join\n")

    monkeypatch.setattr(subprocess, "run", run)
    wizard.main(["network"])
    assert calls[-1] == ["sudo", "/store/helper", "request", "gc-02", "172.16.255.102", "s-01", "172.16.255.0/24"]
    addresses["second"] = addresses["s-01"]
    groups["openvpn_host"].add("second")
    answers(monkeypatch, "connect", "request")
    with pytest.raises(ValueError, match="Resolve duplicate"):
        vpn.menu("vpn-register", addresses, groups)
    with pytest.raises(ValueError, match="Unknown VPN action"):
        vpn.menu("vpn-join", addresses, groups)
    assert len(calls) == 2
    vpn.menu("vpn-join", addresses, groups)
    assert calls[-1] == calls[-2]


def test_check_requires_correct_tunnel_and_ping(monkeypatch):
    monkeypatch.setattr(vpn, "credentials", lambda host: None)
    calls = []
    link = {"ifname": "tun9", "linkinfo": {"info_kind": "tun"}, "addr_info": [{"local": ADDRESS}]}
    monkeypatch.setattr(subprocess, "check_output", lambda cmd: json.dumps([link]))

    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, int(cmd[0] == "ping"))

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="ping"):
        vpn.client_service("check", HOST, ADDRESS, str(NET[1]))
    assert calls[-1][1:3] == ["-I", "tun9"]
    link["linkinfo"]["info_kind"] = "ether"
    with pytest.raises(ValueError, match="tunnel"):
        vpn.client_service("check", HOST, ADDRESS, str(NET[1]))
    answers(monkeypatch, "no")
    with pytest.raises(EOFError):
        vpn.client_service("connect", HOST, ADDRESS, str(NET[1]))
    assert all("restart" not in cmd for cmd in calls)


def test_vpn_tools_keep_ca_settings_without_python_libraries(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/foreign/lib")
    monkeypatch.setenv("EASYRSA_CERT_EXPIRE", "30")
    env = vpn.vpn_tool_env()
    assert "LD_LIBRARY_PATH" not in env
    assert env["EASYRSA_CERT_EXPIRE"] == "30"
    assert vpn.os.environ["LD_LIBRARY_PATH"] == "/foreign/lib"


@pytest.mark.skipif(not shutil.which("easyrsa") or not shutil.which("openvpn"), reason="EasyRSA and OpenVPN required")
@pytest.mark.parametrize("retire_first", [False, True])
def test_disposable_lifecycle(local, tmp_path, monkeypatch, retire_first):
    pki = tmp_path / "pki"
    server = tmp_path / "server"
    server.mkdir(mode=0o700)
    for folder in (server, local):
        (folder / "incoming").mkdir(mode=0o700)
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in list(vpn.os.environ):
        if name.startswith("EASYRSA"):
            monkeypatch.delenv(name)
    for args in (["init-pki"], ["--req-cn=Disposable", "build-ca", "nopass"]):
        subprocess.run(
            ["easyrsa", f"--pki-dir={pki}", "--batch", *args],
            cwd=tmp_path, env=vpn.vpn_tool_env(), check=True, capture_output=True,
        )
    actions = ["request", "sign", "install", "reserve", "renew", "install"]
    if retire_first:
        actions.append("retire")
    answers(monkeypatch, *(f"{action} {HOST}" for action in actions), f"revoke {HOST}", f"publish {SERVER}")
    vpn.request_key(HOST)
    shutil.copy(local / f"{HOST}.req", pki / "reqs")
    monkeypatch.setenv("EASYRSA_CERT_EXPIRE", "30")
    vpn.authority("sign", HOST, pki)
    issued = pki / "issued" / f"{HOST}.crt"
    incoming = local / "incoming"
    shutil.copy(issued, incoming / "crt.crt")
    shutil.copy(pki / "ca.crt", incoming / "ca.pem")
    tls = incoming / "tls.pem"
    subprocess.run(["openvpn", "--genkey", "secret", tls], env=vpn.vpn_tool_env(), check=True, capture_output=True)
    tls.chmod(0o600)
    with pytest.raises(ValueError, match="common name"):
        vpn.credentials("other", install=True)
    assert not (local / "ca.pem").exists()
    vpn.credentials(HOST, install=True)
    vpn.credentials(HOST)
    monkeypatch.setattr(vpn, "VPN", server)
    shutil.copy(pki / "ca.crt", server / "ca.pem")
    shutil.copy(issued, server / "incoming")
    vpn.server_change("reserve", HOST, ADDRESS, NET)
    ccd = server / "ccd" / HOST
    assert ccd.read_text() == f"ifconfig-push {ADDRESS} {NET.netmask}\n"
    vpn.server_change("reserve", HOST, ADDRESS, NET)
    with pytest.raises(ValueError, match="Conflicting"):
        vpn.server_change("reserve", HOST, str(NET[9]), NET)
    monkeypatch.setenv("EASYRSA_CERT_EXPIRE", "365")
    vpn.authority("renew", HOST, pki)
    monkeypatch.setattr(vpn, "VPN", local)
    shutil.copy(issued, incoming / "crt.crt")
    vpn.credentials(HOST, install=True)
    vpn.credentials(HOST)
    monkeypatch.setattr(vpn, "VPN", server)
    shutil.copy(issued, server / "incoming")
    if retire_first:
        vpn.authority("retire", HOST, pki)
        assert issued.exists()
    vpn.authority("revoke", HOST, pki)
    assert len(vpn.x509.load_pem_x509_crl((pki / "crl.pem").read_bytes())) == 2
    shutil.copy(pki / "crl.pem", server / "incoming")
    vpn.server_change("publish", SERVER, str(NET[1]), NET)
    with pytest.raises(ValueError, match="revoked"):
        vpn.server_change("reserve", HOST, ADDRESS, NET)
    with pytest.raises(ValueError, match="duplicate CRL"):
        vpn.server_change("publish", SERVER, str(NET[1]), NET)


@pytest.mark.parametrize("failure", ["tls.pem", "crt.crt", "renew"])
def test_install_rolls_back_only_new_files(local, monkeypatch, failure):
    files = {name: name.encode() for name in ("ca.pem", "tls.pem", "crt.crt")}
    target = local / "crt.crt"
    replace = failure == "renew"
    if replace:
        target.write_bytes(b"previous")
    operation = "replace" if replace else "link"
    publish = getattr(vpn.os, operation)

    def interrupted(source, dest):
        if dest.parent == local and (replace or dest.name == failure):
            raise OSError("publication interrupted")
        publish(source, dest)

    monkeypatch.setattr(vpn.os, operation, interrupted)
    with pytest.raises(OSError, match="publication interrupted"):
        vpn.install_credentials(files, replace)
    assert list(local.iterdir()) == ([target] if replace else [])
    if replace:
        assert target.read_bytes() == b"previous"
    monkeypatch.setattr(vpn.os, operation, publish)
    vpn.install_credentials(files, replace)
    assert {p.name: p.read_bytes() for p in local.iterdir()} == files
