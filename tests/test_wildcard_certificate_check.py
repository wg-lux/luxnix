from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

REPO_ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2027, 1, 10, tzinfo=UTC)


def _load_module() -> ModuleType:
    path = REPO_ROOT / "scripts/check-wildcard-certificate.py"
    spec = importlib.util.spec_from_file_location("check_wildcard_certificate", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


checker = _load_module()


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _ca(
    subject: str, issuer_key: ec.EllipticCurvePrivateKey | None, issuer: x509.Certificate | None
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    signing_key = issuer_key or key
    builder = (
        x509.CertificateBuilder()
        .subject_name(_name(subject))
        .issuer_name(issuer.subject if issuer else _name(subject))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW - timedelta(days=365))
        .not_valid_after(NOW + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    )
    if issuer is not None:
        builder = builder.add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(signing_key.public_key()),
            critical=False,
        )
    return builder.sign(signing_key, hashes.SHA256()), key


def _leaf(
    issuer: x509.Certificate,
    issuer_key: ec.EllipticCurvePrivateKey,
    names: list[str],
    not_before: datetime,
    not_after: datetime,
    key: ec.EllipticCurvePrivateKey | None = None,
) -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = key or ec.generate_private_key(ec.SECP256R1())
    certificate = (
        x509.CertificateBuilder()
        .subject_name(_name(names[0]))
        .issuer_name(issuer.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_after)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()),
            critical=False,
        )
        .sign(issuer_key, hashes.SHA256())
    )
    return certificate, key


def _pem(*certificates: x509.Certificate) -> bytes:
    return b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certificates)


def _write_key(path: Path, key: ec.EllipticCurvePrivateKey, mode: int = 0o600) -> Path:
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    path.chmod(mode)
    return path


@pytest.fixture
def pki(tmp_path: Path) -> dict[str, object]:
    root, root_key = _ca("Test Root", None, None)
    intermediate, intermediate_key = _ca("Test Intermediate", root_key, root)
    leaf, leaf_key = _leaf(
        intermediate,
        intermediate_key,
        ["*.endo-reg.net", "endo-reg.net"],
        NOW - timedelta(days=1),
        NOW + timedelta(days=397),
    )
    bundle = tmp_path / "bundle.pem"
    bundle.write_bytes(_pem(root))
    chain = tmp_path / "ssl_cert"
    chain.write_bytes(_pem(leaf, intermediate))
    key = _write_key(tmp_path / "ssl_key", leaf_key)
    return {
        "root": root,
        "intermediate": intermediate,
        "intermediate_key": intermediate_key,
        "leaf": leaf,
        "leaf_key": leaf_key,
        "bundle": bundle,
        "chain": chain,
        "key": key,
        "tmp": tmp_path,
    }


def _run(pki: dict[str, object], **overrides: object) -> object:
    arguments: dict[str, object] = {
        "certificate": pki["chain"],
        "key": pki["key"],
        "names": ["*.endo-reg.net"],
        "min_days": 30,
        "trust_bundle": pki["bundle"],
        "previous": None,
        "now": NOW,
    }
    arguments.update(overrides)
    return checker.check(**arguments)


def test_valid_renewal_passes_and_reports_only_public_metadata(pki: dict[str, object]) -> None:
    report = _run(pki, names=["*.endo-reg.net", "endo-reg.net"])

    assert report.errors == []
    assert report.warnings == []
    payload = json.loads(report.as_json())
    assert payload["ok"] is True
    assert payload["certificate"]["chain_length"] == 2
    assert payload["certificate"]["days_remaining"] == 397
    assert "PRIVATE KEY" not in report.as_json()


def test_mismatched_key_is_rejected(pki: dict[str, object]) -> None:
    other = _write_key(pki["tmp"] / "other_key", ec.generate_private_key(ec.SECP256R1()))

    report = _run(pki, key=other)

    assert "private key does not belong to the first certificate in the file" in report.errors


def test_group_readable_key_is_rejected(pki: dict[str, object]) -> None:
    pki["key"].chmod(0o640)

    report = _run(pki)

    assert any("accessible by group or others" in error for error in report.errors)


def test_missing_name_and_short_validity_are_rejected(pki: dict[str, object]) -> None:
    report = _run(pki, names=["*.example.org"], min_days=400)

    assert "subjectAltName does not contain DNS:*.example.org" in report.errors
    assert "certificate expires in less than 400 days" in report.errors


def test_future_certificate_is_rejected(pki: dict[str, object]) -> None:
    report = _run(pki, now=NOW - timedelta(days=2))

    assert "certificate is not valid yet (notBefore is in the future)" in report.errors


def test_reversed_chain_is_rejected(pki: dict[str, object]) -> None:
    pki["chain"].write_bytes(_pem(pki["intermediate"], pki["leaf"]))

    report = _run(pki)

    assert any("first certificate is a CA certificate" in error for error in report.errors)


def test_missing_intermediate_fails_trust_verification(pki: dict[str, object]) -> None:
    pki["chain"].write_bytes(_pem(pki["leaf"]))

    report = _run(pki)

    assert any("chain does not verify" in error for error in report.errors)
    assert any("append the CA's intermediate" in warning for warning in report.warnings)


def test_untrusted_root_is_rejected(pki: dict[str, object]) -> None:
    other_root, _ = _ca("Other Root", None, None)
    pki["bundle"].write_bytes(_pem(other_root))

    report = _run(pki)

    assert any("chain does not verify" in error for error in report.errors)


def test_missing_trust_bundle_fails_closed(pki: dict[str, object]) -> None:
    report = _run(pki, trust_bundle=None)

    assert any("no trust bundle found" in error for error in report.errors)


def test_redeploying_the_previous_certificate_is_rejected(pki: dict[str, object]) -> None:
    report = _run(pki, previous=pki["chain"])

    assert "new certificate is identical to the previous certificate" in report.errors


def test_reused_key_is_reported(pki: dict[str, object]) -> None:
    old_leaf, _ = _leaf(
        pki["intermediate"],
        pki["intermediate_key"],
        ["*.endo-reg.net"],
        NOW - timedelta(days=360),
        NOW + timedelta(days=5),
        key=pki["leaf_key"],
    )
    previous = pki["tmp"] / "ssl_cert.prev"
    previous.write_bytes(_pem(old_leaf, pki["intermediate"]))

    report = _run(pki, previous=previous)

    assert report.errors == []
    assert any("reuses the previous key" in warning for warning in report.warnings)


def test_cli_exit_status_follows_errors(pki: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    status = checker.main(
        [
            "--certificate",
            str(pki["chain"]),
            "--key",
            str(pki["key"]),
            "--trust-bundle",
            str(pki["bundle"]),
            "--name",
            "*.example.org",
        ]
    )

    assert status == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
