"""Local migration copies never need the host database or recovery drive."""

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from lx_administration.storage import migration_data as data


@pytest.fixture
def local(tmp_path, monkeypatch):
    base = tmp_path / "space"
    directory = tmp_path / "custody"
    source = tmp_path / "files"
    for path in (base, directory, source):
        path.mkdir(mode=0o700)
    (source / "marker").write_text("paired")
    monkeypatch.setattr(data.custody, "independent", lambda *a: None)
    monkeypatch.setattr(data.custody, "encrypted_storage", lambda *a: False)
    monkeypatch.setattr(data.migration, "private_path", lambda *a, **k: None)
    monkeypatch.setattr(data.socket, "gethostname", lambda: "test-host")
    monkeypatch.setattr(
        data,
        "load_unique_yaml_file",
        lambda _: {"reserve_gib": 0, "file_candidates": [str(source)]},
    )
    monkeypatch.setattr("builtins.input", lambda _: "BACKUP test-host")
    real = subprocess.run

    def isolated(command, **kwargs):
        if command[0] == "sudo":
            if command == ["sudo", "-v"]:
                return SimpleNamespace(returncode=0)
            command = command[command.index("--") + 1 :]
            assert Path(command[0]).name in {"test", "realpath"}
        return real(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", isolated)
    return {"spec": {"host": "test-host"}, "plan_id": "id"}, directory, base, source


def test_local_pair_restore_and_scoped_free(local, monkeypatch, tmp_path, capsys):
    if os.getuid() == 0 or not all(
        shutil.which(x)
        for x in ("initdb", "pg_ctl", "pg_dumpall", "psql", "age", "age-keygen")
    ):
        pytest.skip("needs unprivileged PostgreSQL and age tools")
    plan, directory, base, source = local
    identity = directory / "test-host-migration-data.agekey"
    order = []
    transfer = data.archive.transfer

    def isolated(remote, command, target, *args, **kwargs):
        order.append(target.name)
        assert command[0] == "sudo"
        command = command[command.index("--") + 1 :]
        if target.name == data.DATABASE:
            assert command[-1] == "--host=/run/postgresql"
            command = [
                "pg_dumpall",
                "--no-password",
                f"--host={tmp_path}",
                "-U",
                "original",
            ]
        else:
            assert Path(command[0]).name == "tar"
        return transfer(None, command, target, *args, **kwargs)

    monkeypatch.setattr(data.archive, "transfer", isolated)
    for role in ["original", "restored"]:
        pg = tmp_path / role
        subprocess.run(
            ["initdb", "-D", pg, "-U", role, "-A", "trust", "--no-locale"],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        ctl = ["pg_ctl", "-D", pg]
        subprocess.run(
            [*ctl, "-l", pg / "log", "-o", f"-k {tmp_path} -h ''", "start"], check=True
        )
        try:
            sql = [
                "psql",
                "-X",
                "-h",
                tmp_path,
                "-U",
                role,
                "-d",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
            ]
            if role == "original":
                subprocess.run(
                    [*sql, "-c", "CREATE TABLE marker AS SELECT 42 AS value"],
                    check=True,
                )
                previous = os.umask(0o077)
                try:
                    data.capture(plan, directory, base, [], False)
                finally:
                    os.umask(previous)
            else:
                (run,) = data.location(base, "test-host").iterdir()
                assert order == [data.DATABASE, data.FILES]
                args = [run.name, "--directory", str(base)]
                data.main(["verify", *args, "--identity", str(identity)])
                decrypt = ["age", "-d", "-i", identity]
                subprocess.run(
                    sql,
                    input=subprocess.check_output([*decrypt, run / data.DATABASE]),
                    check=True,
                )
                assert (
                    subprocess.check_output(
                        [*sql, "-Atc", "SELECT value FROM marker"]
                    ).strip()
                    == b"42"
                )
                raw = subprocess.check_output([*decrypt, run / data.FILES])
                with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
                    assert (
                        tar.extractfile(
                            str((source / "marker").relative_to("/"))
                        ).read()
                        == b"paired"
                    )
        finally:
            subprocess.run([*ctl, "stop"], check=True)
    data.main(["free", *args])
    data.main(["free", *args, "--apply"])
    assert run.is_dir()
    monkeypatch.setattr("builtins.input", lambda _: f"FREE {run.name}")
    unrelated = run / "keep"
    unrelated.touch()
    with pytest.raises(SystemExit):
        data.main(["free", *args, "--apply"])
    assert "Unexpected content" in capsys.readouterr().err
    unrelated.unlink()
    data.main(["free", *args, "--apply"])
    assert not run.exists() and identity.exists() and source.is_dir()


def test_refuse_low_space_before_capture(local, monkeypatch):
    plan, directory, base, _ = local
    monkeypatch.setattr(data, "load_unique_yaml_file", lambda _: {"reserve_gib": 10})
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    with pytest.raises(ValueError, match="Insufficient"):
        data.capture(plan, directory, base, [], False)
    assert not list(base.iterdir())


@pytest.mark.parametrize("action", ["verify", "free"])
@pytest.mark.parametrize(
    "selection",
    [
        "../custody",
        "../" + "a" * 32,
        "/outside/" + "a" * 32,
        "./" + "a" * 32,
        "nested/" + "a" * 32,
    ],
)
def test_no_manual_backup_path_traversal(local, capsys, action, selection):
    _, _, base, _ = local
    data.location(base, "test-host").mkdir(mode=0o700)
    options = ["--apply"] if action == "free" else []
    with pytest.raises(SystemExit):
        data.main([action, selection, "--directory", str(base), *options])
    assert "exact backup ID" in capsys.readouterr().err


def test_reserve_stops_a_running_stream(tmp_path, monkeypatch):
    if not shutil.which("age"):
        pytest.skip("age required")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    output = tmp_path / "copy.age"
    with pytest.raises(ValueError, match="reserve reached"):
        data.archive.transfer(
            None, ["printf", "data"], output, "unused", None, reserve=10
        )
    assert not output.exists()
