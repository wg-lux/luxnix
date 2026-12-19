"""Local AGLNet operations. CA commands run as the PKI owner, never via the sudo helper."""

import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from lx_administration.utils.file_operations import atomic_create_file, atomic_write_file

VPN = Path("/etc/openvpn")
UNIT = "openvpn-aglnet.service"
ERRORS = (ValueError, OSError, TypeError, InvalidSignature, UnsupportedAlgorithm, x509.ExtensionNotFound)
CA_ACTIONS = {"sign", "renew", "revoke", "retire", "generate-crl"}
LABELS = {
    "request": "Create a local key and a public signing request",
    "install": "Install signed credentials from /etc/openvpn/incoming",
    "connect": "Start or restart the local OpenVPN client",
    "sign": "Sign a client request on the EasyRSA authority",
    "reserve": "Reserve the inventory address on the VPN server",
    "renew": "Renew the client certificate with its existing key",
    "revoke": "Revoke the current and any retained previous certificate",
    "retire": "Revoke only the previous certificate after renewal",
    "generate-crl": "Refresh the certificate revocation list on the authority",
    "publish": "Publish a signed revocation list on the VPN server",
}


@contextmanager
def directory_lock(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def csr_digest(csr):
    return hashlib.sha256(csr.public_bytes(ser.Encoding.DER)).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def ask(prompt):
    answer = input(prompt + " › ").strip()
    if answer in ("", "q", ":q"):
        raise EOFError
    return answer


def approve(action, host):
    phrase = f"{action} {host}"
    if ask(f"Type {phrase} to proceed") != phrase:
        raise EOFError


def menu(mode, addresses, groups):
    from lx_administration.yaml import load_unique_yaml_file
    from scripts.vault.site_enrollment_preflight import HOST_PATTERN

    servers = groups.get("openvpn_host", set())
    shared = Path("ansible/inventory/group_vars/all")
    settings = load_unique_yaml_file(shared / "30-nix.yml")["group_luxnix"]
    service = settings["generic_settings.network.serviceHosts.openvpn"]
    server = json.loads(service)
    require(server in servers and server in addresses, "VPN service host and openvpn_host inventory disagree")
    config = load_unique_yaml_file(shared / "20-network.yml")["aglnet_conf"]
    expected = {
        "caPath": "ca.pem",
        "tlsAuthPath": "tls.pem",
        "serverCertPath": "crt.crt",
        "serverKeyPath": "key.key",
        "clientConfigDir": "ccd",
    }
    require(all(Path(config[k]) == VPN / name for k, name in expected.items()), "Review custom OpenVPN paths")
    subnet = ipaddress.IPv4Network((config["subnet"], config["subnetIntern"]))
    require(addresses[server] == str(subnet[1]), "Review the AGLNet subnet and server address")
    ambiguous = len(servers) != 1 or list(addresses.values()).count(addresses[server]) != 1
    if ambiguous:
        require(mode == "vpn-join", "Resolve duplicate VPN servers or reservations in inventory first")
        print("Ambiguous VPN server inventory. Only local key and signing request creation is available.")
    local = socket.gethostname().split(".")[0]
    print(f"Local machine: {local}   VPN server: {server}   Network: {subnet}   :q cancels")
    if not ambiguous and mode in ("vpn-join", "vpn-register"):
        print("First enrollment: 5 request → 6 sign at CA → 6 reserve on server → 5 install and connect → 7 check")
    choices = {
        "vpn-join": ("request", "install", "connect"),
        "vpn-register": ("sign", "reserve"),
        "vpn-check": ("check",),
        "vpn-manage": ("renew", "revoke", "retire", "generate-crl", "publish"),
    }[mode]
    if ambiguous:
        require(local not in servers, "Use a client machine for key creation")
        choices = ("request",)
    if len(choices) == 1 and not ambiguous:
        action = choices[0]
    else:
        for i, choice in enumerate(choices, 1):
            print(f"  {i}  {choice} · {LABELS[choice]}")
        action = ask("Choose number or action")
        if action in map(str, range(1, len(choices) + 1)):
            action = choices[int(action) - 1]
        require(action in choices, "Unknown VPN action")
    if action in ("reserve", "publish"):
        require(local == server, f"Run {action} locally on {server}")
    if action in ("request", "install", "connect", "check"):
        host = local
    elif action in ("publish", "generate-crl"):
        host = server
    else:
        print("Inventory clients:", ", ".join(sorted(set(addresses) - servers)))
        host = ask("Client hostname")
    require(host in addresses and HOST_PATTERN.fullmatch(host), "Unknown inventory machine")
    require(host != server or action in ("publish", "generate-crl"), "Choose a VPN client, not the VPN server")
    address = ipaddress.IPv4Address(addresses[host])
    require(address in subnet and address not in (subnet[0], subnet[-1]), "Invalid VPN address")
    require(list(addresses.values()).count(str(address)) == 1, "Duplicate inventory reservation")
    print(f"{action} · {host} · {address}")
    if action in CA_ACTIONS:
        try:
            authority(action, host, Path(ask("Existing trusted EasyRSA PKI directory")).expanduser())
        except ERRORS as error:
            raise ValueError(f"CA operation stopped. Inspect the PKI before retrying. {error}") from None
        return
    helper = os.environ.get("LUXNIX_VPN_HELPER")
    require(helper, "Use devenv shell luxnix wizard network for local OpenVPN operations")
    if action == "check":
        print(f"Read local credentials and tunnel state, then send one ICMP ping to {addresses[server]}.")
    if action in ("install", "reserve", "publish"):
        files = {"install": "crt.crt and missing ca.pem or tls.pem", "reserve": f"{host}.crt", "publish": "crl.pem"}
        print(f"Stage {files[action]} in root-owned {VPN / 'incoming'} (0700, files 0600).")
    print(f"Using sudo on {local} for {action} under {VPN}. No remote administration.")
    subprocess.run(["sudo", helper, action, host, str(address), server, str(subnet)], check=True)


def safe(path, *, directory=False, secret=False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    require(
        valid and info.st_uid == os.geteuid() and not info.st_mode & (0o077 if secret else 0o022),
        f"Check type, ownership and permissions of {path}",
    )
    return path


def read(path, **kwargs):
    return safe(path, **kwargs).read_bytes()


def current(cert):
    return cert.not_valid_before_utc <= datetime.now(timezone.utc) < cert.not_valid_after_utc


def common_name(obj, host):
    names = obj.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    require(len(names) == 1 and names[0].value == host, f"Expected exactly one common name matching {host}")
    key = obj.public_key()
    require(
        (isinstance(key, rsa.RSAPublicKey) and key.key_size >= 2048)
        or (isinstance(key, ec.EllipticCurvePublicKey) and key.key_size >= 256),
        "Unsupported or weak VPN key",
    )
    return key


def ca_cert(path):
    ca = x509.load_pem_x509_certificate(read(path))
    require(
        ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca and current(ca),
        "Expected a current VPN CA certificate",
    )
    print("CA SHA256:", ca.fingerprint(hashes.SHA256()).hex())
    return ca


def client_cert(path, host, ca, *, allow_expired=False):
    cert = x509.load_pem_x509_certificate(read(path))
    common_name(cert, host)
    cert.verify_directly_issued_by(ca)
    usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    require(
        ExtendedKeyUsageOID.CLIENT_AUTH in usage
        and ExtendedKeyUsageOID.SERVER_AUTH not in usage
        and not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca,
        "Expected a client-only certificate",
    )
    algorithm = cert.signature_hash_algorithm
    require(algorithm is None or algorithm.digest_size >= 32, "Weak certificate signature")
    require(allow_expired or current(cert), "Client certificate is expired or not yet valid")
    print(f"{host} serial {cert.serial_number:X}, expires {cert.not_valid_after_utc}")
    return cert


def vpn_tool_env():
    # Devenv Python's libraries can shadow the system OpenSSL used by EasyRSA.
    return {key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"}


def authority(action, host, pki):
    require(
        pki.is_absolute() and pki.resolve() == pki and not pki.is_relative_to(Path.cwd()),
        "Use an absolute PKI path outside the checkout without symlinks",
    )
    safe(pki, directory=True, secret=True)
    safe(pki / "private", directory=True, secret=True)
    safe(pki / "private/ca.key", secret=True)
    ca = ca_cert(pki / "ca.crt")
    issued = pki / "issued" / f"{host}.crt"
    previous = pki / "renewed" / "issued" / issued.name
    request = pki / "reqs" / f"{host}.req"

    def run(*args):
        result = subprocess.run(["easyrsa", f"--pki-dir={pki}", "--batch", *args], cwd=pki, env=vpn_tool_env())
        require(not result.returncode, f"EasyRSA {args[0]} failed")

    with directory_lock(pki):
        require(action in CA_ACTIONS, "Unknown CA action")
        if action in ("renew", "revoke", "retire"):
            old = client_cert(issued, host, ca, allow_expired=action != "retire")
            print("Confirm a current PKI backup. EasyRSA archives certificates and may remove PKCS and inline exports.")
        if action in ("sign", "renew"):
            if action == "sign":
                require(not issued.exists(), "Client already issued. Use renew.")
                print(f"Stage the public CSR at {request}")
            csr = x509.load_pem_x509_csr(read(request))
            key = common_name(csr, host)
            require(csr.is_signature_valid and not csr.extensions, "Expected a signed CSR without extensions")
            if action == "renew":
                require(not previous.exists(), "Retire the previous certificate after checking the active client")
                require(old.public_key() == key, "Renewal CSR key differs from the issued key")
            print("Compare CSR SHA256 with the client:", csr_digest(csr))
            print(f"EasyRSA will {action} a client certificate in {pki}.")
            approve(action, host)
            if action == "sign":
                run("sign-req", "client", host)
            else:
                run("renew", host)
            new = client_cert(issued, host, ca)
            require(new.public_key() == key, "Issued key does not match the request")
            print(f"Deliver {issued} over authenticated transport. Keep the CA key here.")
            return
        revoke = {}
        if action in ("revoke", "retire"):
            if action == "retire" or previous.exists():
                revoke["revoke-renewed"] = client_cert(previous, host, ca, allow_expired=True)
            if action == "revoke":
                revoke["revoke-issued"] = old
            for command, cert in revoke.items():
                print(f"Irreversible: {command} serial {cert.serial_number:X} in {pki}. Publication is separate.")
            approve(action, host)
            for command in revoke:
                run(command, host)
        else:
            print(f"Regenerate the CRL for {host} in {pki}")
            approve(action, host)
        run("gen-crl")
        crl = validate_crl(pki / "crl.pem", ca)
        for cert in revoke.values():
            entry = crl.get_revoked_certificate_by_serial_number(cert.serial_number)
            require(entry is not None, "Serial missing from CRL")
        print(f"Publish {pki / 'crl.pem'} on the server with option 8. Enforcement is not verified.")


def validate_crl(path, ca, *, allow_expired=False):
    crl = x509.load_pem_x509_crl(read(path))
    require(crl.issuer == ca.subject and crl.is_signature_valid(ca.public_key()), "Invalid VPN CRL signature")
    now = datetime.now(timezone.utc)
    require(
        crl.last_update_utc <= now and (allow_expired or (crl.next_update_utc and now < crl.next_update_utc)),
        "CRL missing expiry, expired or not yet valid",
    )
    return crl


def save(path, data, *, replace=False):
    writer = atomic_write_file if replace else atomic_create_file
    writer(destination=path, content=[data], file_mode=0o600)


def private_key():
    return ser.load_pem_private_key(read(VPN / "key.key", secret=True), password=None)


def request_key(host):
    key_path = VPN / "key.key"
    path = VPN / f"{host}.req"
    require(not (VPN / "crt.crt").exists(), "Already enrolled. Use renewal.")
    print(f"Create {path} using {key_path}. Generate a private key only if absent.")
    approve("request", host)
    if not key_path.exists():
        require(not path.exists(), "Existing request without private key. Investigate before proceeding.")
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        save(key_path, key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()))
    key = private_key()
    if not path.exists():
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
        csr = x509.CertificateSigningRequestBuilder().subject_name(name).sign(key, hashes.SHA256())
        save(path, csr.public_bytes(ser.Encoding.PEM))
    csr = x509.load_pem_x509_csr(read(path))
    require(csr.is_signature_valid and common_name(csr, host) == key.public_key(), "Existing CSR mismatch")
    print(f"Send only {path} to the CA operator. CSR SHA256: {csr_digest(csr)}")


def install_credentials(files, replace):
    """Stage under the VPN directory lock and commit the certificate last."""
    with tempfile.TemporaryDirectory(dir=VPN) as directory:
        stage = Path(directory)
        for name, data in files.items():
            save(stage / name, data)
        created = []
        try:
            for name in files:
                if name != "crt.crt":
                    os.link(stage / name, VPN / name)
                    created.append(name)
            cert = stage / "crt.crt"
            if replace:
                cert.replace(VPN / cert.name)
            else:
                os.link(cert, VPN / cert.name)
        except BaseException:
            for name in reversed(created):
                if (VPN / name).samefile(stage / name):
                    (VPN / name).unlink()
            raise


def credentials(host, install=False):
    incoming = VPN / "incoming"
    if install:
        safe(incoming, directory=True, secret=True)
    pending = {}
    for name in ("ca.pem", "tls.pem"):
        if install and not (VPN / name).exists():
            pending[name] = incoming / name
    ca = ca_cert(pending.get("ca.pem", VPN / "ca.pem"))
    tls = read(pending.get("tls.pem", VPN / "tls.pem"), secret=True)
    lines = [line.strip() for line in tls.splitlines() if line.strip() and not line.startswith(b"#")]
    require(
        len(lines) >= 3
        and lines[0] == b"-----BEGIN OpenVPN Static key V1-----"
        and lines[-1] == b"-----END OpenVPN Static key V1-----"
        and re.fullmatch(b"[0-9a-fA-F]{512}", b"".join(lines[1:-1])),
        "Expected an OpenVPN V1 TLS-auth key",
    )
    target = VPN / "crt.crt"
    cert = client_cert(incoming / "crt.crt" if install else target, host, ca)
    require(private_key().public_key() == cert.public_key(), "Private key and client certificate differ")
    if not install:
        return
    replace = target.exists()
    if replace:
        old = client_cert(target, host, ca, allow_expired=True)
        require(
            old.public_key() == cert.public_key() and cert.not_valid_after_utc > old.not_valid_after_utc,
            "Expected a later expiry with the same client key",
        )
    print(f"Verify the CA fingerprint independently. Install {', '.join([*pending, 'crt.crt'])} in {VPN}.")
    if replace:
        print("Replace the previous certificate only. Keep the existing private key.")
    approve("install", host)
    files = {"crt.crt": cert.public_bytes(ser.Encoding.PEM)}
    if "ca.pem" in pending:
        files["ca.pem"] = ca.public_bytes(ser.Encoding.PEM)
    if "tls.pem" in pending:
        files["tls.pem"] = tls
    install_credentials(files, replace)
    print("Installed. Choose 5 → connect from a local console to start or restart the client.")


def server_change(action, host, address, subnet):
    incoming = safe(VPN / "incoming", directory=True, secret=True)
    ca = ca_cert(VPN / "ca.pem")
    crl_path = VPN / "crl.pem"
    if action == "publish":
        new = validate_crl(incoming / "crl.pem", ca)
        if crl_path.exists():
            old = validate_crl(crl_path, ca, allow_expired=True)
            require(new.last_update_utc > old.last_update_utc, "Refusing an older or duplicate CRL")
            require(
                all(new.get_revoked_certificate_by_serial_number(entry.serial_number) is not None for entry in old),
                "A previously revoked serial is missing. Review CA history.",
            )
        print(f"Publish {len(new)} revocations to {crl_path}, valid until {new.next_update_utc}.")
        approve(action, host)
        save(crl_path, new.public_bytes(ser.Encoding.PEM), replace=True)
        print("Published only. Verify active crl-verify enforcement and existing sessions separately.")
        return
    cert = client_cert(incoming / f"{host}.crt", host, ca)
    if crl_path.exists():
        crl = validate_crl(crl_path, ca)
        require(crl.get_revoked_certificate_by_serial_number(cert.serial_number) is None, "Certificate revoked")
    ccd = VPN / "ccd"
    target = ccd / host
    data = f"ifconfig-push {address} {subnet.netmask}\n".encode()
    if ccd.exists():
        for path in safe(ccd, directory=True).iterdir():
            contents = read(path)
            if path == target:
                require(contents == data, f"Conflicting existing configuration at {target}")
            else:
                for line in contents.splitlines():
                    fields = line.split()
                    require(fields[:2] != [b"ifconfig-push", address.encode()], f"Address already assigned in {path}")
    if target.exists():
        print(f"Already reserved at {target}")
        return
    print(f"Create {target} with {data.decode().strip()}. Confirm the address is free of live and pool conflicts.")
    approve(action, host)
    ccd.mkdir(mode=0o700, exist_ok=True)
    save(target, data)


def client_service(action, host, address, server):
    credentials(host)
    if action == "connect":
        print(f"Restart {UNIT} locally. This may drop SSH and interrupt routing. Use the local console.")
        approve(action, host)
        subprocess.run(["systemctl", "--no-block", "restart", UNIT], check=True)
        print("Restart requested. Use option 7 after the tunnel comes up.")
        return
    require(not subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode, f"{UNIT} inactive")
    links = json.loads(subprocess.check_output(["ip", "-j", "-d", "address", "show"]))
    devices = [
        link["ifname"]
        for link in links
        if link.get("linkinfo", {}).get("info_kind") == "tun"
        and any(item.get("local") == address for item in link["addr_info"])
    ]
    require(len(devices) == 1, f"No unique tunnel with reserved address {address}")
    print(f"Credentials valid. {UNIT} active. {address} on {devices[0]}. Checking {server}.")
    result = subprocess.run(["ping", "-I", devices[0], "-c", "1", "-W", "3", server], stdout=subprocess.DEVNULL)
    require(not result.returncode, "VPN server did not answer the tunnel ping. Check routing and ICMP policy.")
    print("VPN server answered over the tunnel.")


def privileged(action, host, address, server, network):
    try:
        require(os.geteuid() == 0, "Local OpenVPN access requires root")
        subnet = ipaddress.IPv4Network(network)
        local = socket.gethostname().split(".")[0]
        require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", host), "Invalid host")
        require(ipaddress.IPv4Address(address) in subnet, "Invalid VPN address")
        require(local == (server if action in ("reserve", "publish") else host), "Wrong local machine")
        require((host == server) == (action == "publish"), "Use a client identity for client operations")
        if action == "request" and not VPN.exists():
            print(f"Create the private local VPN directory {VPN}")
            approve("prepare", host)
            VPN.mkdir(mode=0o700)
        with directory_lock(safe(VPN, directory=True)):
            if action == "request":
                request_key(host)
            elif action == "install":
                credentials(host, install=True)
            elif action in ("reserve", "publish"):
                server_change(action, host, address, subnet)
            elif action in ("connect", "check"):
                client_service(action, host, address, str(subnet[1]))
            else:
                raise ValueError("Unknown VPN action")
    except EOFError:
        return
    except (*ERRORS, subprocess.CalledProcessError) as error:
        sys.exit(f"VPN step stopped: {error or type(error).__name__}")
