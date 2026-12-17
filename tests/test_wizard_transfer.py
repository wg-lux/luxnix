"""Use real ephemeral Ansible ciphertext and the KV reconciliation test store."""

import json
from pathlib import Path
import secrets
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from ansible.parsing.vault import VaultLib, VaultSecret

from lx_administration import wizard_transfer as handoff
from tests.test_bao_migration import Store


@pytest.fixture
def wave(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "repo").mkdir()
    monkeypatch.chdir(tmp_path / "repo")
    vault = SimpleNamespace(dir=str(tmp_path), key=tmp_path / "key", secrets=[])
    vault.key.write_bytes(secrets.token_hex().encode())
    secret = VaultSecret(vault.key.read_bytes())
    folder = tmp_path / "secrets"
    folder.mkdir()
    for name in ("first", "second"):
        path = folder / name
        path.write_bytes(VaultLib().encrypt(secrets.token_hex(), secret, vault_id="luxnix-master"))
        vault.secrets.append(SimpleNamespace(name=name, file=path, secret_type="password"))
    store = Store()
    store.url = urlsplit("https://server.test")
    monkeypatch.setattr(handoff.Vault, "load_dir", lambda: vault)
    monkeypatch.setattr(handoff.kv, "Client", lambda cfg: store)
    monkeypatch.setattr(handoff.kv, "private_file", lambda path: Path(path).read_bytes())
    manifest = tmp_path / "transfer.yml"
    ca = tmp_path / "ca"
    ca.touch(mode=0o600)
    manifest.write_text(
        json.dumps(
            dict(
                version=1,
                mount="private",
                records=["first", "second"],
                target=dict(url=store.url.geturl(), ca_file=str(ca), token_file=str(tmp_path / "token")),
            )
        )
    )
    return manifest, vault, store


def test_transfer(wave, capsys):
    path, vault, store = wave
    before = [s.file.read_bytes() for s in vault.secrets]
    binding = handoff.run(path, "preview", "")
    assert not store.writes
    with pytest.raises(handoff.kv.MigrationError):
        handoff.run(path, "verify", "")
    for _ in range(2):
        handoff.run(path, "apply", binding)
        handoff.run(path, "verify", binding)
    assert len(store.writes) == 2
    assert [s.file.read_bytes() for s in vault.secrets] == before
    out, err = capsys.readouterr()
    for item in store.values.values():
        assert item["data"]["data"]["value"] not in out + err


def test_drift_and_conflict(wave):
    path, vault, store = wave
    binding = handoff.run(path, "preview", "")
    path.write_text(path.read_text() + "\n")
    with pytest.raises(handoff.kv.MigrationError):
        handoff.run(path, "apply", binding)
    assert not store.writes
    binding = handoff.run(path, "preview", "")
    handoff.run(path, "apply", binding)
    store.values.pop(store.writes[0])
    store.values[store.writes[1]]["data"]["data"]["value"] = secrets.token_hex()
    with pytest.raises(handoff.kv.MigrationError, match="conflicts"):
        handoff.run(path, "apply", binding)
    assert len(store.writes) == 2


def test_no_key_export(wave):
    path, vault, store = wave
    vault.secrets[0].secret_type = "id_ed25519"
    with pytest.raises(ValueError):
        handoff.run(path, "preview", "")
    assert not store.writes


def test_vault_alias_preserves_record_boundary(wave, tmp_path):
    _, vault, _ = wave
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    vault.dir = alias
    record = vault.secrets[0]
    handoff.LocalRecords(vault, [record.name])
    record.file = alias / "secrets" / record.name
    handoff.LocalRecords(vault, [record.name])
    record.file.unlink()
    record.file.symlink_to(vault.key)
    with pytest.raises(ValueError, match="Invalid source"):
        handoff.LocalRecords(vault, [record.name])
