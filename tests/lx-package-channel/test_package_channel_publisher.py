from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_ROOT = REPO_ROOT / "modules/nixos/services/lx-package-channel"


def _load_publisher():
    # The Nix package ships file_operations.py beside publish.py under this name.
    operations_spec = importlib.util.spec_from_file_location(
        "channel_file_operations",
        REPO_ROOT / "lx_administration/utils/file_operations.py",
    )
    assert operations_spec and operations_spec.loader
    operations = importlib.util.module_from_spec(operations_spec)
    operations_spec.loader.exec_module(operations)
    sys.modules["channel_file_operations"] = operations
    spec = importlib.util.spec_from_file_location(
        "lx_package_channel_publish", MODULE_ROOT / "publish.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


publisher = _load_publisher()


def package_zip(
    *,
    name: str = "dgvs_reporting",
    version: str = "0.2.0",
    kind: str = "report_templates",
    manifest: dict | None = None,
    config: str | None = None,
    prefix: str = "",
    extra: dict[str, bytes] | None = None,
) -> bytes:
    manifest = (
        manifest
        if manifest is not None
        else {
            "schema": "lx-package/1",
            "name": name,
            "version": version,
            "package_kind": kind,
        }
    )
    config = (
        config
        if config is not None
        else (
            f"name: {name}\nversion: '{version}'\npackage_kind: {kind}\nmodules: []\n"
        )
    )
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(f"{prefix}config.yaml", config)
        archive.writestr(f"{prefix}lx-package.json", json.dumps(manifest))
        archive.writestr(f"{prefix}data/templates.yaml", "- name: example\n")
        for member, content in (extra or {}).items():
            archive.writestr(member, content)
    return output.getvalue()


def write(tmp_path: Path, content: bytes, name: str = "package.zip") -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    channel_root = tmp_path / "channel"
    (channel_root / "packages").mkdir(parents=True)
    return channel_root


def test_publish_writes_content_addressed_package_and_index(
    root: Path, tmp_path: Path
) -> None:
    content = package_zip()
    entry = publisher.publish(root, "gs-02", write(tmp_path, content))

    digest = hashlib.sha256(content).hexdigest()
    assert entry["sha256"] == digest
    assert (root / f"packages/{digest}.zip").read_bytes() == content
    index = json.loads((root / "channel.json").read_text())
    assert index["schema"] == "lx-package-channel/1"
    assert index["channel"] == "gs-02"
    assert index["packages"] == [
        {
            "name": "dgvs_reporting",
            "version": "0.2.0",
            "package_kind": "report_templates",
            "sha256": digest,
            "size": len(content),
            "path": f"packages/{digest}.zip",
            "published_at": entry["published_at"],
        }
    ]
    assert publisher.verify(root, "gs-02") == index["packages"]


def test_republishing_identical_bytes_is_a_no_op(root: Path, tmp_path: Path) -> None:
    archive = write(tmp_path, package_zip())
    first = publisher.publish(root, "gs-02", archive)
    before = (root / "channel.json").read_bytes()
    assert publisher.publish(root, "gs-02", archive) == first
    assert (root / "channel.json").read_bytes() == before


def test_published_identities_are_immutable(root: Path, tmp_path: Path) -> None:
    publisher.publish(root, "gs-02", write(tmp_path, package_zip()))
    changed = package_zip(extra={"data/more.yaml": b"- changed\n"})
    with pytest.raises(publisher.ChannelError, match="increase the version"):
        publisher.publish(root, "gs-02", write(tmp_path, changed, "changed.zip"))
    assert len(json.loads((root / "channel.json").read_text())["packages"]) == 1


def test_package_in_single_enclosing_folder_is_accepted(
    root: Path, tmp_path: Path
) -> None:
    entry = publisher.publish(
        root, "gs-02", write(tmp_path, package_zip(prefix="dgvs_reporting/"))
    )
    assert entry["name"] == "dgvs_reporting"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"kind": "labels"}, "Invalid package_kind"),
        (
            {
                "manifest": {
                    "schema": "lx-package/2",
                    "name": "a",
                    "version": "1",
                    "package_kind": "study",
                }
            },
            "Unsupported",
        ),
        (
            {"manifest": {"schema": "lx-package/1", "name": "a", "version": "1"}},
            "exactly",
        ),
        (
            {
                "config": (
                    "name: other\nversion: '0.2.0'\npackage_kind: report_templates\n"
                )
            },
            "does not match",
        ),
        ({"config": "name: dgvs_reporting\nversion: '0.2.0'\n"}, "package_kind"),
        ({"name": "../escape"}, "Invalid package name"),
    ],
)
def test_invalid_packages_are_rejected(
    root: Path, tmp_path: Path, kwargs: dict, message: str
) -> None:
    with pytest.raises(publisher.ChannelError, match=message):
        publisher.publish(root, "gs-02", write(tmp_path, package_zip(**kwargs)))
    assert not (root / "channel.json").exists()
    assert list((root / "packages").iterdir()) == []


def test_legacy_zip_without_manifest_is_refused(root: Path, tmp_path: Path) -> None:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("config.yaml", "name: legacy\nversion: '1.0.0'\n")
    with pytest.raises(publisher.ChannelError, match="share legacy ZIPs directly"):
        publisher.publish(root, "gs-02", write(tmp_path, output.getvalue()))


def test_unsafe_zip_paths_are_refused(root: Path, tmp_path: Path) -> None:
    with pytest.raises(publisher.ChannelError, match="Unsafe ZIP member path"):
        publisher.publish(
            root, "gs-02", write(tmp_path, package_zip(extra={"../evil.yaml": b"x"}))
        )


def test_channel_name_mismatch_fails_closed(root: Path, tmp_path: Path) -> None:
    publisher.publish(root, "gs-02", write(tmp_path, package_zip()))
    with pytest.raises(publisher.ChannelError, match="belongs to channel"):
        publisher.load_channel(root, "gs-01")


def test_verify_reports_tampered_missing_and_unlisted_files(
    root: Path, tmp_path: Path
) -> None:
    entry = publisher.publish(root, "gs-02", write(tmp_path, package_zip()))
    (root / str(entry["path"])).write_bytes(b"tampered")
    (root / "packages" / f"{'0' * 64}.zip").write_bytes(b"orphan")
    with pytest.raises(publisher.ChannelError) as error:
        publisher.verify(root, "gs-02")
    assert "size mismatch" in str(error.value)
    assert "unlisted package file" in str(error.value)

    (root / str(entry["path"])).unlink()
    with pytest.raises(publisher.ChannelError, match="missing package file"):
        publisher.verify(root, "gs-02")


def test_cli_logs_structured_failures_and_returns_nonzero(
    root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive = write(tmp_path, package_zip(kind="labels"))
    assert (
        publisher.main(
            ["--root", str(root), "--channel", "gs-02", "publish", str(archive)]
        )
        == 1
    )
    record = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert record["event"] == "lx_package_channel"
    assert record["status"] == "failed"
    assert record["command"] == "publish"


def test_cli_rejects_relative_root_and_bad_channel(tmp_path: Path) -> None:
    assert publisher.main(["--root", "relative", "--channel", "gs-02", "verify"]) == 2
    assert (
        publisher.main(["--root", str(tmp_path), "--channel", "GS 02", "verify"]) == 2
    )


def test_publisher_uses_only_the_standard_library_and_shared_file_operations() -> None:
    source = (MODULE_ROOT / "publish.py").read_text()
    imported = {
        line.split()[1].split(".")[0]
        for line in source.splitlines()
        if line.startswith(("import ", "from "))
    }
    assert imported - set(sys.stdlib_module_names) == {"channel_file_operations"}
