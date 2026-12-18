"""Fresh preparation is the default; preservation needs an explicit command."""

from pathlib import Path

import pytest

from lx_administration import cli
from lx_administration.storage import boot_migration as migration
from lx_administration.storage import boot_setup as setup
from lx_administration.storage import fresh_install as fresh

CONFIG = Path("/reviewed/autoconf/config.yml")


@pytest.mark.parametrize(
    "argv,expected",
    [
        (["status", "--host", "gc-09"], ["status", "--host", "gc-09"]),
        (["migrate", "--device", "/dev/sdb1"], ["guide", "--device", "/dev/sdb1"]),
        (["retire-containers", "--apply"], ["retire-containers", "--apply"]),
        (["storage", "next"], ["next"]),
    ],
)
def test_each_command_is_one_boot_setup_action(monkeypatch, argv, expected):
    seen = []
    monkeypatch.setattr(setup, "main", seen.append)
    cli.main(argv)
    assert seen == [expected]


def test_unknown_commands_show_the_usage(monkeypatch, capsys):
    monkeypatch.setattr(setup, "main", lambda argv: pytest.fail("must not run"))
    with pytest.raises(SystemExit) as error:
        cli.main(["encrypt"])
    assert "Unknown command: encrypt" in str(error.value.code)
    assert "migrate" in str(error.value.code)
    cli.main(["--help"])
    assert "status" in capsys.readouterr().out


def test_a_stop_names_what_is_kept_and_the_next_command():
    text = migration.explain_stop(migration.MigrationError("Disk busy", fix="unmount"))
    assert "STOPPED: Disk busy" in text
    assert "retain its saved progress and backups" in text
    assert text.rstrip().endswith("Next: unmount")
    plain = migration.explain_stop(ValueError("Unexpected"))
    assert migration.STATUS_COMMAND in plain
    assert "devenv shell luxnix migrate" in plain


def test_the_command_prints_the_explained_stop(monkeypatch, capsys):
    def unknown(config):
        raise migration.MigrationError("Not recognised", fix="rerun with --host gc-09")

    monkeypatch.setattr(setup, "current_host", unknown)
    with pytest.raises(SystemExit) as error:
        setup.main(["next"])
    assert error.value.code == 1
    err = capsys.readouterr().err
    assert "STOPPED: Not recognised" in err
    assert "Next: rerun with --host gc-09" in err


@pytest.mark.parametrize("argv", [[], ["install"]])
def test_default_is_non_mutating_fresh_guidance(monkeypatch, capsys, argv):
    monkeypatch.setattr(setup, "main", lambda *a: pytest.fail("no migration"))
    monkeypatch.setattr(fresh, "prepare", lambda *a: pytest.fail("no profile"))
    monkeypatch.setattr(fresh, "install", lambda *a, **k: pytest.fail("no erase"))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    cli.main(argv)
    output = capsys.readouterr().out
    assert "Fresh encrypted installation (default)" in output
    assert "devenv shell luxnix install" in output and "No disks changed" in output
    assert "--profile" not in output and "--check-profile" not in output


def test_interactive_install_uses_guide_unless_profile_supplied(monkeypatch):
    from lx_administration import setup_guide

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    calls = []
    monkeypatch.setattr(setup_guide, "main", lambda args: calls.append(("guide", args)))
    monkeypatch.setattr(fresh, "main", lambda args: calls.append(("profile", args)))
    cli.main(["install"])
    cli.main(["install", "--profile", "/host.yml"])
    assert calls == [("guide", []), ("profile", ["--profile", "/host.yml"])]


def test_default_profile_prepares_without_entering_migration(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(setup, "main", lambda *a: pytest.fail("no migration"))
    monkeypatch.setattr(fresh, "prepare", lambda p: seen.append(p) or "/bundle")
    cli.main(["--profile", "/host.yml"])
    assert seen == [Path("/host.yml")]
    assert capsys.readouterr().out.strip() == "/bundle/bin/luxnix-install"


@pytest.mark.parametrize("argv", [["--apply"], ["--profile", "/host.yml", "--apply"]])
def test_default_cannot_turn_apply_into_erasure(monkeypatch, argv):
    monkeypatch.setattr(fresh, "prepare", lambda *a: pytest.fail("no preparation"))
    monkeypatch.setattr(fresh, "install", lambda *a, **k: pytest.fail("no erasure"))
    with pytest.raises(SystemExit) as error:
        cli.main(argv)
    assert error.value.code == 2


def test_migration_status_does_not_refresh_or_create_a_plan(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(setup, "current_host", lambda c: "gc-09")
    monkeypatch.setattr(setup, "target_spec", lambda *a: ({}, tmp_path))
    monkeypatch.setattr(setup, "configured_target", lambda *a: pytest.fail("read-only"))
    monkeypatch.setattr(migration, "status", lambda s: {"install": "pending"})
    cli.main(["status"])
    assert '"install": "pending"' in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "answer,expected",
    [
        ("1", [("fresh", [])]),
        ("2", [("storage", ["--inspect", "demo"])]),
        ("3", [("wizard", ["encrypt"])]),
        ("?", [("storage", [])]),
        ("", []),
        ("q", []),
        (EOFError, []),
        (KeyboardInterrupt, []),
    ],
)
def test_root_setup_routes_only_explicit_choices(monkeypatch, capsys, answer, expected):
    from lx_administration import setup_guide, wizard

    calls = []
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(cli.socket, "gethostname", lambda: "demo.example")
    monkeypatch.setattr(setup_guide, "main", lambda args: calls.append(("fresh", args)))
    monkeypatch.setattr(fresh, "main", lambda args: calls.append(("storage", args)))
    monkeypatch.setattr(wizard, "main", lambda args: calls.append(("wizard", args)))
    replies = iter(["--apply", answer])

    def reply(prompt):
        response = next(replies)
        if isinstance(response, type):
            raise response
        return response

    monkeypatch.setattr("builtins.input", reply)
    cli.main(["setup"])
    output = capsys.readouterr().out
    assert "running on demo" in output and "Unknown choice" in output
    assert "LX-Annotate" in output and "verify its LUKS2 root with option 2" in output
    assert "independent restore" in output and "live console approval" in output
    assert calls == expected


def test_study_guide_and_cli_help_show_root_requirement(capsys, monkeypatch, tmp_path):
    from lx_administration import wizard

    monkeypatch.chdir(tmp_path)
    cli.main(["--help"])
    wizard.guide("demo", "192.0.2.1", True, None, None)
    streams = capsys.readouterr()
    for text in (streams.out, streams.err):
        assert "LX-Annotate requires verified LUKS2 root encryption" in text
        assert "devenv shell luxnix setup" in text


def test_setup_rejects_invalid_inspection_host(monkeypatch):
    monkeypatch.setattr(cli.socket, "gethostname", lambda: "--apply")
    monkeypatch.setattr("builtins.input", lambda prompt: "2")
    with pytest.raises(SystemExit, match="inventory hostname"):
        cli.choose_root_setup()


def test_setup_lists_packaged_helpers_without_running_them(
    capsys, monkeypatch, tmp_path
):
    import re

    module = (
        Path(__file__).resolve().parents[1]
        / "modules/nixos/luxnix/operator-unlocked-storage/boot.nix"
    )
    packaged = re.findall(r'storageCommand "(luxnix-[^"]+)"', module.read_text())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    cli.main(["setup"])
    output = capsys.readouterr().out
    assert "LX-Annotate requires verified LUKS2 root encryption" in output
    assert "devenv shell luxnix setup" in output
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    cli.main(["setup", "--help"])
    assert capsys.readouterr().out == output
    cli.main([])
    assert capsys.readouterr().out == output
    assert "No disks changed" in output
    assert packaged and set(
        re.findall(r"^  sudo (luxnix-[\w-]+)", output, re.M)
    ) == set(packaged)
    with pytest.raises(SystemExit, match="Usage: luxnix setup"):
        cli.main(["setup", "--apply"])
