"""Setup resumes from matching evidence and never reaches an erase by itself."""

import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from lx_administration import setup_guide as guide, wizard

SOURCE = {"revision": "a" * 40, "lock_sha256": "lock"}


@pytest.fixture
def context(tmp_path, monkeypatch):
    """Everything before the hardware profile is done."""
    checkout = tmp_path / "checkout"
    system = checkout / guide.SYSTEMS / "demo"
    system.mkdir(parents=True)
    (system / "default.nix").write_text("{ }")
    (system / "disks.nix").write_text('"/dev/disk/by-id/nvme-demo"')
    pair = tmp_path / "vault/secrets/password/local/admin@demo"
    pair.mkdir(parents=True)
    for kind in ("password", "password_hash"):
        (pair / f"admin@demo_{kind}").touch()
    monkeypatch.chdir(checkout)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(guide, "VAULT", tmp_path / "vault")
    monkeypatch.setattr(guide.migration, "source_identity", lambda path: dict(SOURCE))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"unexpected command {a}"))
    result = guide.Context("demo", checkout, tmp_path / "demo.yml")
    result.record(evaluated=SOURCE)
    return result


def write_profile(context, **changes):
    values = dict(host="demo", checkout=str(context.checkout)) | changes
    context.profile.write_text(f"""schema_version: 1
host: {values["host"]}
checkout: {values["checkout"]}
hardware_uuid: "12345678-1234-1234-1234-123456789012"
installation: fresh
source_retention: new-disks
disks:
  - path: /dev/disk/by-id/nvme-demo
    serial: "0042"
    size_bytes: 8589934592
""")


def answers(monkeypatch, *replies):
    pending = iter(replies)
    monkeypatch.setattr("builtins.input", lambda prompt: next(pending))


def current(context):
    step, _ = guide.survey(context)
    return step and step.key


def test_each_missing_result_is_the_next_step(context):
    assert current(context) == "profile"
    context.record(evaluated=SOURCE | {"revision": "b" * 40})
    assert current(context) == "evaluate"
    next(guide.VAULT.rglob("*_password_hash")).unlink()
    assert current(context) == "credentials"
    context.skipped.add("credentials")
    assert current(context) == "evaluate"
    (guide.SYSTEMS / "demo/disks.nix").write_text('"/dev/sda"')
    assert current(context) == "disks"
    (guide.SYSTEMS / "demo/default.nix").unlink()
    assert current(context) == "generate"


def test_first_controller_gets_vault_setup_instructions(context, monkeypatch, tmp_path):
    vault = tmp_path / "new-vault"
    monkeypatch.setattr(guide, "VAULT", vault)
    status = guide.check_credentials(context)
    assert not status.done and not vault.exists()
    for term in ("trusted controller", "vault-bootstrap", "~/.lxv.key", "docs/vault-setup.md"):
        assert term in status.note


def test_uncommitted_release_explains_the_fix(context, monkeypatch):
    def dirty(path):
        raise guide.migration.MigrationError("uncommitted changes", fix="git status")

    monkeypatch.setattr(guide.migration, "source_identity", dirty)
    step, status = guide.survey(context)
    assert step is not None
    assert step.key == "release" and step.run is None and "git status" in status.note


@pytest.mark.parametrize("changes", [{"host": "other"}, {"checkout": "/elsewhere"}])
def test_foreign_profile_is_not_accepted(context, changes):
    write_profile(context, **changes)
    assert current(context) == "profile"
    write_profile(context)
    assert current(context) == "build"
    context.profile.write_text("host: [")
    assert current(context) == "profile"


def test_bundle_is_reused_only_for_the_same_inputs(context, monkeypatch):
    write_profile(context)
    bundle = "/nix/store/demo-installer"
    monkeypatch.setattr(guide.fresh_install, "prepare", lambda profile: bundle)
    is_file = Path.is_file
    monkeypatch.setattr(
        Path, "is_file", lambda self: str(self) == bundle + "/bin/luxnix-install" or is_file(self)
    )
    guide.run_bundle(context)
    assert stat.S_IMODE(context.receipt.stat().st_mode) == 0o600
    assert current(context) == "export"
    context.record(export={"bundle": bundle, "cache": "/media"})
    assert current(context) is None
    context.profile.write_text(context.profile.read_text() + "# reviewed again\n")
    assert current(context) == "build"
    context.receipt.write_text("damaged")
    assert current(context) == "evaluate"


def test_iso_choice_resumes_only_while_image_exists(context, monkeypatch, capsys):
    write_profile(context)
    bundle = "/nix/store/demo-installer"
    image = Path("/nix/store/demo-image/iso/luxnix-demo.iso")
    context.record(bundle=bundle, build_input=context.build_input())
    files = {Path(bundle) / "bin/luxnix-install", image}
    is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: path in files or is_file(path))
    monkeypatch.setattr(guide.fresh_install, "prepare_iso", lambda profile: image)
    shown = []
    monkeypatch.setattr(guide.fresh_install, "describe_iso", shown.append)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    answers(monkeypatch, "i", "", "")
    guide.drive(context)
    guide.drive(context)
    assert shown == [image, image] and "copy --from" not in capsys.readouterr().out
    files.remove(image)
    assert current(context) == "export"


def test_inputs_changed_during_build_are_not_recorded(context, monkeypatch):
    write_profile(context)
    monkeypatch.setattr(guide.fresh_install, "prepare", lambda path: path.write_text("changed") or "/nix/store/x")
    with pytest.raises(ValueError, match="changed during"):
        guide.run_bundle(context)
    assert "bundle" not in context.load()


@pytest.mark.parametrize("choice, mode", [("1", "--new-disks"), ("2", "--discard-approved")])
def test_profile_is_measured_after_an_explicit_choice(context, monkeypatch, choice, mode):
    calls = []
    monkeypatch.setattr(guide, "hardware_uuid", lambda: "uuid")
    monkeypatch.setattr(guide.fresh_install, "profile_main", calls.append)
    answers(monkeypatch, "", choice)
    guide.run_profile(context)
    assert calls == [["demo", mode, "--hardware-uuid", "uuid", "--output", str(context.profile)]]
    calls.clear()
    write_profile(context)
    answers(monkeypatch, choice)
    with pytest.raises(ValueError, match="never overwritten"):
        guide.run_profile(context)
    assert calls == []


def test_transferred_profile_is_validated_and_remembered(context, monkeypatch, tmp_path):
    write_profile(context)
    moved = context.profile.rename(tmp_path / "moved.yml")
    answers(monkeypatch, "3", str(moved))
    guide.run_profile(context)
    assert context.profile == moved and context.load()["profile"] == str(moved)


def test_export_refuses_the_system_disk(context, monkeypatch, tmp_path):
    monkeypatch.setattr(guide, "require_bundle", lambda context: Path("/nix/store/x"))
    for path in ("/", "relative", str(tmp_path)):
        answers(monkeypatch, path)
        with pytest.raises(ValueError, match="media"):
            guide.run_export(context)


@pytest.mark.parametrize("complete", [True, False])
def test_export_is_recorded_only_after_comparison(context, monkeypatch, complete):
    media = "/media/usb"
    monkeypatch.setattr(guide, "require_bundle", lambda context: Path("/nix/store/x"))
    monkeypatch.setattr(Path, "is_mount", lambda self: str(self) == media)
    real = Path.stat
    monkeypatch.setattr(
        Path, "stat", lambda self, **k: SimpleNamespace(st_dev=-1) if str(self) == media else real(self, **k)
    )
    commands = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: commands.append(cmd))
    monkeypatch.setattr(guide, "closure", lambda *store, bundle: {"x"} if store or complete else {"x", "y"})
    answers(monkeypatch, media)
    if complete:
        guide.run_export(context)
        assert context.load()["export"]["cache"] == media + "/luxnix-cache"
    else:
        with pytest.raises(ValueError, match="Do not use"):
            guide.run_export(context)
        assert "export" not in context.load()
    assert commands[0] == ["nix", "copy", "--to", f"file://{media}/luxnix-cache", "/nix/store/x"]
    assert not any("--no-check-sigs" in command for command in commands)


def test_export_rejects_redirected_cache(context, monkeypatch, tmp_path):
    media = tmp_path / "usb"
    media.mkdir()
    (media / guide.CACHE).symlink_to(tmp_path)
    monkeypatch.setattr(guide, "require_bundle", lambda context: Path("/nix/store/x"))
    monkeypatch.setattr(Path, "is_mount", lambda self: self == media)
    real = Path.stat
    monkeypatch.setattr(
        Path, "stat", lambda self, **k: SimpleNamespace(st_dev=-1) if self == media else real(self, **k)
    )
    answers(monkeypatch, str(media))
    with pytest.raises(ValueError, match="cache"):
        guide.run_export(context)


@pytest.mark.parametrize("exported", [True, False])
def test_handoff_never_runs_the_installer(context, monkeypatch, capsys, exported):
    monkeypatch.setattr(guide, "current_bundle", lambda context: Path("/nix/store/x"))
    if exported:
        context.record(export={"bundle": "/nix/store/x", "cache": "/controller/luxnix-cache"})
    commands = []
    monkeypatch.setattr(guide, "survey", lambda context: (None, guide.Status(True, "")))
    monkeypatch.setattr(guide, "require_bundle", lambda context: Path("/nix/store/x"))
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: commands.append(cmd))
    answers(monkeypatch, "")
    guide.drive(context)
    assert commands == [["/nix/store/x/bin/luxnix-install", "--list-credentials"]]
    output = capsys.readouterr().out
    assert ('copy --from "file://${media:?Set media}/luxnix-cache" /nix/store/x' in output) == exported
    assert "/controller/" not in output and "--no-check-sigs" not in output
    assert "sudo /nix/store/x/bin/luxnix-install --guide" in output
    assert "--resume alone" in output and "SSH registration steps" in output
    assert "ERASES" in output and "leave all identified admin hash paths absent" in output
    assert "controller vault before syncing secrets" in output


def test_failed_step_returns_to_the_overview(context, monkeypatch, capsys):
    write_profile(context)

    def fail(profile):
        raise guide.migration.MigrationError("disk missing", fix="check the profile")

    monkeypatch.setattr(guide.fresh_install, "prepare", fail)
    answers(monkeypatch, "s", "", "o", "", "q")
    guide.drive(context)
    output = capsys.readouterr().out
    assert "STOPPED: disk missing" in output and "Next: check the profile" in output
    assert not context.skipped


def test_command_guards_encrypted_target_and_unknown_host(context, monkeypatch, capsys):
    from lx_administration.storage import boot_setup

    monkeypatch.setattr(guide.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(wizard, "parse_inventory", lambda path: ({"demo": "192.0.2.1"}, {}))
    with pytest.raises(SystemExit):
        wizard.main(["continue", "unknown"])
    monkeypatch.setattr(guide, "is_target", lambda host: True)
    monkeypatch.setattr(boot_setup, "live_root_is_luks2", lambda: True)
    monkeypatch.setattr(wizard, "confirm", lambda question: False)
    monkeypatch.setattr(guide, "drive", lambda context: pytest.fail("must not prepare an erase"))
    wizard.main(["continue", "demo"])
    assert "already encrypted" in capsys.readouterr().out
    monkeypatch.setattr(guide, "is_target", lambda host: False)
    seen = []
    monkeypatch.setattr(guide, "drive", seen.append)
    answers(monkeypatch, "1")
    wizard.main(["continue"])
    assert [c.host for c in seen] == ["demo"]


@pytest.mark.parametrize("hosts", [{}, {"demo": "192.0.2.1"}])
def test_register_from_install_or_cancel(context, monkeypatch, hosts):
    monkeypatch.setattr(guide.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(wizard, "parse_inventory", lambda path: (hosts, {}))
    calls = []
    monkeypatch.setattr(wizard, "main", lambda args, **kw: calls.append((args, kw)))
    answers(monkeypatch, "q", "+")
    guide.main([])
    assert not calls
    guide.main([])
    assert calls == [(["--apply"], {"registering": True})]


def test_status_is_noninteractive_and_does_not_run_steps(context, monkeypatch, capsys):
    monkeypatch.setattr(guide.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(wizard, "parse_inventory", lambda path: ({"demo": "192.0.2.1"}, {}))
    before = context.receipt.read_bytes()
    guide.main(["--status", "demo", "--profile", str(context.profile)])
    result = capsys.readouterr().out
    assert "LX-Annotate requires verified LUKS2 root encryption" in result
    assert "devenv shell luxnix setup" in result
    assert "Next: No hardware profile" in result and "wizard continue demo" in result
    assert context.receipt.read_bytes() == before
    with pytest.raises(SystemExit):
        guide.main(["--status"])


def test_finished_guide_can_export_again(context, monkeypatch):
    monkeypatch.setattr(guide, "survey", lambda context: (None, guide.Status(True, "")))
    seen = []
    monkeypatch.setattr(guide, "handoff", lambda context: None)
    monkeypatch.setattr(guide, "perform", lambda context, step: seen.append(step.key))
    answers(monkeypatch, "i", "e", "")
    guide.drive(context)
    assert seen == ["iso", "export"]
