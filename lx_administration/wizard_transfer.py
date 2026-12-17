"""One-way, create-only publication of named Ansible Vault records to KV v2."""

import hashlib
from pathlib import Path
import resource
import sys

from lx_administration.models.vault import Vault
from lx_administration.models.vault.secret import decrypt_secret
from lx_administration.secret_storage import _require_protected_swap
from lx_administration.storage import bao_migration as kv
from lx_administration.yaml import load_unique_yaml


class LocalRecords:
    """Expose just the selected local ciphertexts to the existing KV reconciler."""

    def __init__(self, vault, names):
        self.key = kv.private_file(vault.key)
        directory = Path(vault.dir).expanduser()
        root = directory.resolve(strict=True) / "secrets"
        self.files = {}
        digest = hashlib.sha256()
        for name in names:
            (item,) = (s for s in vault.secrets if s.name == name)
            path = Path(item.file).expanduser()
            if path.is_relative_to(directory):
                path = root.parent / path.relative_to(directory)
            if (
                item.secret_type not in {"password", "system_password"}
                or path.name != name
                or path.resolve() != path
                or not path.is_relative_to(root)
            ):
                raise ValueError("Invalid source record")
            ciphertext = kv.private_file(path)
            digest.update(ciphertext)
            self.files[f"local/data/{name}"] = (path, hashlib.sha256(ciphertext).digest())
        self.digest = digest.hexdigest()

    def active(self):
        return True

    def read(self, path):
        file, expected = self.files[path]
        value = decrypt_secret(file, self.key).decode()
        if hashlib.sha256(kv.private_file(file)).digest() != expected:
            raise kv.MigrationError("Source changed during handoff")
        return {"data": {"data": {"value": value}, "metadata": {"version": 1}}}


def prepare(manifest):
    if manifest.resolve().is_relative_to(Path.cwd()):
        raise ValueError("Use a private manifest outside the checkout")
    raw = kv.private_file(manifest)
    config = load_unique_yaml(raw.decode())
    if set(config) != {"version", "target", "mount", "records"} or not isinstance(config["records"], list):
        raise ValueError("Invalid handoff")
    records = []
    for i, name in enumerate(config["records"]):
        if "/" in kv.kv_path(name):
            raise ValueError("Expected a vault record name")
        records.append(
            dict(
                id=f"record-{i}",
                source_mount="local",
                source_path=name,
                target_mount=kv.identifier(config["mount"]),
                target_path=f"custody/{name}",
                mode="immutable",
                required_fields=["value"],
            )
        )
    kv.validate(dict(version=config["version"], target=config["target"], records=records))
    target = config["target"]
    ca = Path(target["ca_file"])
    if not ca.is_absolute() or ca.resolve() != ca or ca.stat().st_mode & 0o022:
        raise ValueError("Use a protected CA file")
    pin = ca.read_bytes()
    client = kv.Client(target)
    if ca.read_bytes() != pin:
        raise ValueError("CA changed")
    source = LocalRecords(Vault.load_dir(), config["records"])
    binding = hashlib.sha256(raw + pin + source.digest.encode()).hexdigest()
    return source, client, records, binding


def run(manifest, phase, reviewed):
    source, client, records, binding = prepare(manifest)
    if phase not in {"preview", "apply", "verify"} or ((phase == "apply" or reviewed) and reviewed != binding):
        raise kv.MigrationError("Review changed. Start again.")
    result = kv.reconcile(source, client, records, apply=phase == "apply")
    if phase == "preview":
        print(f"Destination {client.url.hostname}:{client.url.port or 443}", file=sys.stderr)
        for record, outcome in zip(records, result["records"], strict=True):
            print(f"  {outcome['action']}  {record['target_mount']}/{record['target_path']}", file=sys.stderr)
        print(binding)
    elif phase == "verify" and any(item["action"] != "unchanged" for item in result["records"]):
        raise kv.MigrationError("Destination incomplete. Local vault retained.")
    return binding


if __name__ == "__main__":
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        _require_protected_swap()
        run(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
    except kv.MigrationError as error:
        sys.exit(f"Transfer stopped. {error}")
    except Exception:
        sys.exit("Transfer stopped. Check the private manifest, local vault, protected storage and TLS credentials.")
