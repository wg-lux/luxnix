#!/usr/bin/env python3
"""Validate a renewed public TLS certificate and key before they are rolled out.

The check runs on the operator workstation against the gitignored files in
``secrets/ssl/`` and prints a JSON report that contains only public certificate
metadata. It never prints key material. The exit status is 0 only when every
required check passes, so wrappers and playbooks can fail closed on any finding.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import stat
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

DEFAULT_NAMES = ("*.endo-reg.net",)
DEFAULT_MIN_DAYS = 30
MIN_RSA_BITS = 2048
MIN_EC_BITS = 256


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    certificate: dict[str, object] = field(default_factory=dict)

    def as_json(self) -> str:
        return json.dumps(
            {
                "event": "wildcard_certificate.check",
                "ok": not self.errors,
                "errors": self.errors,
                "warnings": self.warnings,
                "certificate": self.certificate,
            },
            indent=2,
            sort_keys=True,
        )


def _fingerprint(certificate: x509.Certificate) -> str:
    return certificate.fingerprint(hashes.SHA256()).hex(":").upper()


def _dns_names(certificate: x509.Certificate) -> list[str]:
    try:
        extension = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    except x509.ExtensionNotFound:
        return []
    return [name.lower() for name in extension.value.get_values_for_type(x509.DNSName)]


def _is_ca(certificate: x509.Certificate) -> bool:
    try:
        return certificate.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    except x509.ExtensionNotFound:
        return False


def _probe_host(name: str) -> str:
    """Return a concrete hostname that a certificate for ``name`` must cover."""
    return f"renewal-check.{name[2:]}" if name.startswith("*.") else name


def default_trust_bundle() -> Path | None:
    for variable in ("SSL_CERT_FILE", "NIX_SSL_CERT_FILE"):
        value = os.environ.get(variable)
        if value:
            return Path(value)
    cafile = ssl.get_default_verify_paths().cafile
    return Path(cafile) if cafile else None


def load_chain(path: Path) -> list[x509.Certificate]:
    return x509.load_pem_x509_certificates(path.read_bytes())


def check_key_file_mode(path: Path, report: Report) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        report.errors.append(f"key file is accessible by group or others (mode {mode:04o}); use 0600")


def check_key(path: Path, leaf: x509.Certificate, report: Report) -> None:
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    except TypeError:
        report.errors.append("private key is passphrase protected; nginx and Keycloak need an unencrypted key")
        return
    except ValueError:
        report.errors.append("private key is not a readable PEM key")
        return

    if isinstance(key, rsa.RSAPrivateKey):
        if key.key_size < MIN_RSA_BITS:
            report.errors.append(f"RSA key has {key.key_size} bits; at least {MIN_RSA_BITS} are required")
    elif isinstance(key, ec.EllipticCurvePrivateKey):
        if key.curve.key_size < MIN_EC_BITS:
            report.errors.append(f"EC key has {key.curve.key_size} bits; at least {MIN_EC_BITS} are required")
    else:
        report.errors.append(f"unsupported key type {type(key).__name__}")

    key_public = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    cert_public = leaf.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    if key_public != cert_public:
        report.errors.append("private key does not belong to the first certificate in the file")


def check_leaf(leaf: x509.Certificate, names: list[str], min_days: int, now: datetime, report: Report) -> None:
    sans = _dns_names(leaf)
    report.certificate.update(
        {
            "subject": leaf.subject.rfc4514_string(),
            "issuer": leaf.issuer.rfc4514_string(),
            "serial": format(leaf.serial_number, "X"),
            "sha256_fingerprint": _fingerprint(leaf),
            "not_before": leaf.not_valid_before_utc.isoformat(),
            "not_after": leaf.not_valid_after_utc.isoformat(),
            "days_remaining": (leaf.not_valid_after_utc - now).days,
            "dns_names": sans,
        }
    )

    if _is_ca(leaf):
        report.errors.append("first certificate is a CA certificate; put the server certificate first")
    if leaf.not_valid_before_utc > now:
        report.errors.append("certificate is not valid yet (notBefore is in the future)")
    if leaf.not_valid_after_utc - now < timedelta(days=min_days):
        report.errors.append(f"certificate expires in less than {min_days} days")
    for name in names:
        if name.lower() not in sans:
            report.errors.append(f"subjectAltName does not contain DNS:{name}")
    try:
        usages = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except x509.ExtensionNotFound:
        usages = None
    if usages is not None and ExtendedKeyUsageOID.SERVER_AUTH not in usages:
        report.errors.append("extendedKeyUsage does not allow serverAuth")


def check_chain_order(chain: list[x509.Certificate], report: Report) -> None:
    report.certificate["chain_length"] = len(chain)
    if len(chain) == 1:
        report.warnings.append("file contains only the server certificate; append the CA's intermediate certificates")
    for child, parent in zip(chain, chain[1:]):
        try:
            child.verify_directly_issued_by(parent)
        except (ValueError, TypeError, InvalidSignature):
            report.errors.append("certificates are not in issuing order (server certificate, then each intermediate)")
            return
    last = chain[-1]
    if len(chain) > 1 and last.issuer == last.subject:
        report.warnings.append("file ends with a self-signed root; clients already have it, it can be dropped")


def check_trust(chain: list[x509.Certificate], names: list[str], bundle: Path, now: datetime, report: Report) -> None:
    try:
        roots = x509.load_pem_x509_certificates(bundle.read_bytes())
    except (OSError, ValueError) as error:
        report.errors.append(f"cannot read trust bundle {bundle}: {error}")
        return
    builder = PolicyBuilder().store(Store(roots)).time(now)
    for name in names:
        host = _probe_host(name)
        verifier = builder.build_server_verifier(x509.DNSName(host))
        try:
            verifier.verify(chain[0], chain[1:])
        except VerificationError as error:
            report.errors.append(f"chain does not verify for {host} against {bundle}: {error}")


def check_previous(leaf: x509.Certificate, previous_path: Path, report: Report) -> None:
    try:
        previous = load_chain(previous_path)[0]
    except (OSError, ValueError, IndexError) as error:
        report.errors.append(f"cannot read previous certificate {previous_path}: {error}")
        return
    report.certificate["previous_sha256_fingerprint"] = _fingerprint(previous)
    report.certificate["previous_not_after"] = previous.not_valid_after_utc.isoformat()
    if _fingerprint(previous) == _fingerprint(leaf):
        report.errors.append("new certificate is identical to the previous certificate")
    elif leaf.not_valid_after_utc <= previous.not_valid_after_utc:
        report.errors.append("new certificate does not expire later than the previous certificate")
    if leaf.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    ) == previous.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    ):
        report.warnings.append("new certificate reuses the previous key; generate a new key for each renewal")


def check(
    certificate: Path,
    key: Path,
    names: list[str],
    min_days: int,
    trust_bundle: Path | None,
    previous: Path | None,
    now: datetime | None = None,
) -> Report:
    report = Report()
    now = now or datetime.now(UTC)
    try:
        chain = load_chain(certificate)
    except (OSError, ValueError) as error:
        report.errors.append(f"cannot read certificate chain {certificate}: {error}")
        return report
    if not chain:
        report.errors.append(f"{certificate} contains no PEM certificate")
        return report

    leaf = chain[0]
    check_leaf(leaf, names, min_days, now, report)
    check_chain_order(chain, report)
    try:
        check_key_file_mode(key, report)
        check_key(key, leaf, report)
    except OSError as error:
        report.errors.append(f"cannot read private key {key}: {error}")
    if trust_bundle is None:
        report.errors.append("no trust bundle found; pass --trust-bundle or set SSL_CERT_FILE")
    else:
        check_trust(chain, names, trust_bundle, now, report)
    if previous is not None:
        check_previous(leaf, previous, report)
    return report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--certificate", type=Path, required=True, help="PEM chain: server certificate first")
    parser.add_argument("--key", type=Path, required=True, help="Unencrypted PEM private key")
    parser.add_argument(
        "--name",
        dest="names",
        action="append",
        help=f"DNS name the certificate must contain (repeatable, default {', '.join(DEFAULT_NAMES)})",
    )
    parser.add_argument(
        "--min-days",
        type=int,
        default=DEFAULT_MIN_DAYS,
        help=f"Minimum remaining validity in days (default {DEFAULT_MIN_DAYS})",
    )
    parser.add_argument("--trust-bundle", type=Path, help="CA bundle used to verify the chain")
    parser.add_argument("--previous", type=Path, help="Certificate currently in service, for comparison")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = check(
        certificate=args.certificate,
        key=args.key,
        names=args.names or list(DEFAULT_NAMES),
        min_days=args.min_days,
        trust_bundle=args.trust_bundle or default_trust_bundle(),
        previous=args.previous,
    )
    print(report.as_json())
    return 0 if not report.errors else 1


if __name__ == "__main__":
    sys.exit(main())
