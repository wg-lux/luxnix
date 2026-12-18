"""The guided command: it may do the measurable work, never the operator's answers."""

import json
import sys

import pytest

from lx_administration.storage import boot_guide as guide
from lx_administration.storage import boot_migration as migration
from lx_administration.storage import boot_setup as setup


def answers(monkeypatch, *values):
    replies = iter(values)
    monkeypatch.setattr("builtins.input", lambda *_: next(replies))


def commands(monkeypatch):
    """Record privileged and terminal commands; report whatever the test configures."""
    seen, results = [], {}

    def privileged(*command):
        seen.append(command)

        class Result:
            returncode = results.get(command[0], 0)
            stdout = b""

        return Result()

    monkeypatch.setattr(guide.secret_preflight, "privileged", privileged)
    monkeypatch.setattr(guide, "interactive", lambda *c: seen.append(c))
    return seen, results


def test_an_existing_custody_file_is_never_formatted(monkeypatch, tmp_path):
    seen, _ = commands(monkeypatch)
    volume = guide.CustodyVolume(tmp_path, "gc-06")
    volume.image.touch(mode=0o600)
    with pytest.raises(migration.MigrationError, match="refusing to format"):
        volume.create()
    assert not [c for c in seen if "luksFormat" in c]


def test_shared_drive_selects_a_host_specific_custody(monkeypatch, tmp_path):
    seen, results = commands(monkeypatch)
    results["mountpoint"] = 1
    volume = guide.CustodyVolume(tmp_path, "gc-06")
    other = guide.CustodyVolume(tmp_path, "gc-09")
    other.image.touch(mode=0o600)
    volume.image.touch(mode=0o600)
    monkeypatch.setattr(guide.migration, "private_path", lambda path: None)
    monkeypatch.setattr(guide.CustodyVolume, "verify_mapping", lambda volume: None)
    volume.ensure()
    assert ("cryptsetup", "open", str(volume.image), volume.mapping) in seen
    assert str(other.image) not in [arg for command in seen for arg in command]
    assert not [c for c in seen if "luksFormat" in c or c[0] == "mkfs.ext4"]


def test_a_mounted_custody_must_match_its_host_volume(monkeypatch, tmp_path):
    seen, _ = commands(monkeypatch)
    volume = guide.CustodyVolume(tmp_path, "gc-06")
    volume.image.touch(mode=0o600)
    monkeypatch.setattr(guide.migration, "private_path", lambda path: None)
    with pytest.raises(migration.MigrationError, match="belongs to a different file"):
        volume.ensure()
    assert not [c for c in seen if c[0] == "mount" or "open" in c]


def test_a_new_custody_needs_typed_approval(monkeypatch, tmp_path):
    seen, _ = commands(monkeypatch)
    volume = guide.CustodyVolume(tmp_path, "gc-06")
    answers(monkeypatch, "yes")
    with pytest.raises(guide.Stopped):
        volume.create()
    assert not volume.image.exists()
    assert not [c for c in seen if "luksFormat" in c]


def test_copies_are_proven_by_closing_and_reopening(monkeypatch, tmp_path):
    pair = (tmp_path / "live", tmp_path / "copy")
    monkeypatch.setattr(guide.secret_preflight, "missing_copies", lambda *a: [pair])
    monkeypatch.setattr(guide.secret_preflight, "copy_to_custody", lambda *a: None)
    order = []
    volume = guide.CustodyVolume(tmp_path, "gc-06")
    monkeypatch.setattr(
        guide.CustodyVolume, "close", lambda volume: order.append("close")
    )
    monkeypatch.setattr(
        guide.CustodyVolume, "open", lambda volume: order.append("open")
    )
    guide.fill_custody(tmp_path, tmp_path, volume)
    assert order == ["close", "open"]


def step(checks):
    return setup.NextStep(
        action=setup.Action.ASSESS,
        host="gc-09",
        plan_id="plan-a",
        stage="recovery",
        reason="review",
        required_checks=checks,
    )


def test_only_explicit_verification_confirms_a_usb_boot(monkeypatch, tmp_path):
    pending = step(["luxnix_recovery_usb_booted"])
    for reply in ("", "yes", "verified", "y"):
        answers(monkeypatch, reply)
        with pytest.raises(guide.Stopped):
            guide.ask_checks(tmp_path, pending)
    assert not (tmp_path / guide.ANSWERS).exists()


def test_recovery_checks_use_one_confirmation_and_resume(monkeypatch, tmp_path, capsys):
    required = ["minimal_usb_booted", "luxnix_recovery_usb_booted"]
    answers(monkeypatch, "VERIFIED")
    assert set(guide.ask_checks(tmp_path, step(required))) == set(required)
    output = capsys.readouterr().out
    assert output.index("Boot the LuxNix recovery USB") < output.index(
        "Boot the NixOS Minimal USB"
    )
    answers(monkeypatch)
    assert set(guide.ask_checks(tmp_path, step(required))) == set(required)


def test_saved_answers_only_supply_current_checks_for_the_same_plan(
    monkeypatch, tmp_path
):
    pending = step(["luxnix_recovery_usb_booted"])
    answers(monkeypatch, "VERIFIED")
    saved = guide.ask_checks(tmp_path, pending)
    legacy_check = "in_place_backup_acknowledged"
    guide.migration.atomic_json(
        tmp_path / guide.ANSWERS,
        {"plan_id": pending.plan_id, "checks": saved | {legacy_check: {}}},
    )
    assert guide.load_answers(tmp_path, pending) == saved
    assert not guide.load_answers(
        tmp_path, pending.model_copy(update={"plan_id": "plan-b"})
    )
    now = guide.time.time()
    monkeypatch.setattr(guide.time, "time", lambda: now + guide.ANSWER_LIFETIME + 1)
    assert not guide.load_answers(tmp_path, pending)


def test_interactive_failure_does_not_claim_a_partially_changed_target_is_unchanged(
    monkeypatch,
):
    monkeypatch.setattr(
        guide.subprocess,
        "run",
        lambda *a, **kw: type("Result", (), {"returncode": 1})(),
    )
    with pytest.raises(
        migration.MigrationError, match="may have partially completed"
    ) as caught:
        guide.interactive(
            "cryptsetup", "luksFormat", "/recovery/luxnix-custody-gc-06.luks"
        )
    assert "cryptsetup failed" in str(caught.value)
    assert "nothing was deleted" not in str(caught.value)


def test_explicit_guide_uses_this_machine(monkeypatch):
    called = {}
    monkeypatch.setattr(setup, "current_host", lambda config: "gc-09")
    monkeypatch.setattr(
        guide, "run", lambda host, config, **k: called.update(host=host)
    )
    monkeypatch.setattr(sys, "argv", ["boot-storage-setup", "guide"])
    setup.main()
    assert called["host"] == "gc-09"


def test_commands_no_longer_need_a_host(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(setup, "current_host", lambda config: "gc-09")

    def target(config, host):
        seen["host"] = host
        raise ValueError("stop here")

    monkeypatch.setattr(setup, "target_spec", target)
    monkeypatch.setattr(sys, "argv", ["boot-storage-setup", "next"])
    with pytest.raises(SystemExit):
        setup.main()
    assert seen["host"] == "gc-09"


def test_retiring_containers_asks_for_root_itself(monkeypatch):
    executed = {}

    def execvp(program, arguments):
        executed.update(program=program, arguments=arguments)
        raise SystemExit(0)

    monkeypatch.setattr(setup.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(setup.os, "execvp", execvp)
    monkeypatch.setattr(sys, "argv", ["x", "retire-containers", "--apply"])
    with pytest.raises(SystemExit):
        setup.main()
    assert executed["program"] == "sudo"
    assert executed["arguments"][-2:] == ["retire-containers", "--apply"]


def test_custody_mounts_without_suid_devices_or_execution(monkeypatch, tmp_path):
    seen, _ = commands(monkeypatch)
    guide.CustodyVolume(tmp_path, "gc-06").mount_filesystem()
    assert ("mount", "-o", "nosuid,nodev,noexec") == seen[-1][:3]


def test_bare_preservation_helper_does_not_begin_migration(monkeypatch, capsys):
    monkeypatch.setattr(
        guide, "run", lambda *a, **k: pytest.fail("explicit guide required")
    )
    setup.main([])
    assert "usage:" in capsys.readouterr().out


def test_recovery_records_itself_after_the_preflight(monkeypatch, tmp_path):
    """Without strict admission nothing is asked: no backup, no questions."""
    recorded = []
    monkeypatch.setattr(guide, "credential_preflight", lambda *a: tmp_path / "custody")
    monkeypatch.setattr(guide.setup, "next_step", lambda state: step([]))
    monkeypatch.setattr(guide, "ask_checks", lambda *a: pytest.fail("asked a question"))
    monkeypatch.setattr(
        guide.migration, "atomic_json",
        lambda path, value: path.write_text(json.dumps(value)),
    )  # fmt: skip
    monkeypatch.setattr(
        guide.setup, "record_review",
        lambda state, s, assessor, notes, **k: recorded.append((assessor, k["kind"])),
    )  # fmt: skip
    guide.recovery_stage({"host": "gc-09"}, tmp_path, tmp_path / "custody")
    assert recorded == [(migration.AUTOMATED_ASSESSOR, "automated-check")]


def test_strict_admission_still_asks_its_checks(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(guide, "credential_preflight", lambda *a: tmp_path / "custody")
    monkeypatch.setattr(
        guide.setup, "next_step", lambda state: step(["luxnix_recovery_usb_booted"])
    )
    monkeypatch.setattr(
        guide, "ask_checks", lambda state, s: asked.append(s.required_checks) or {}
    )
    monkeypatch.setattr(guide, "write_notes", lambda state, a: tmp_path / "notes")
    monkeypatch.setattr(guide.setup, "record_review", lambda *a, **k: None)
    monkeypatch.setenv("USER", "operator")
    guide.recovery_stage({"host": "gc-06"}, tmp_path, tmp_path / "custody")
    assert asked == [["luxnix_recovery_usb_booted"]]


def test_preflight_only_does_not_record_a_review_or_advance(monkeypatch, tmp_path):
    events = []
    spec = {"host": "gc-06"}
    monkeypatch.setattr(guide.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(setup, "target_spec", lambda *a: (spec, tmp_path))
    monkeypatch.setattr(setup, "show_target", lambda *a: None)
    monkeypatch.setattr(guide.recovery_media, "setup", lambda *a, **k: None)
    monkeypatch.setattr(setup, "saved_plan", lambda state: {"spec": spec})
    monkeypatch.setattr(migration, "verify_source", lambda *a: events.append("source"))
    monkeypatch.setattr(setup, "snapshot_disks", lambda plan: events.append("disks"))
    monkeypatch.setattr(
        guide, "credential_preflight", lambda *a: events.append("custody")
    )
    monkeypatch.setattr(setup, "next_step", lambda state: step([]))
    monkeypatch.setattr(setup, "drive", lambda *a: pytest.fail("must not advance"))
    monkeypatch.setattr(
        setup, "record_review", lambda *a: pytest.fail("must not attest")
    )
    monkeypatch.setattr(
        setup, "refresh_plan", lambda *a: pytest.fail("must not replan")
    )
    guide.run("gc-06", tmp_path / "config.yml", preflight_only=True)
    assert events == ["source", "disks", "custody"]


@pytest.mark.parametrize("mode", ["plan", "backup", "failed"])
def test_rerun_publishes_saved_source_before_handoff(monkeypatch, tmp_path, mode):
    from contextlib import nullcontext

    spec = {"host": "gc-06"}
    plan = {"spec": spec}
    events = []
    monkeypatch.setattr(guide.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(setup, "target_spec", lambda *a: (spec, tmp_path))
    monkeypatch.setattr(setup, "show_target", lambda *a: None)
    monkeypatch.setattr(guide.recovery_media, "setup", lambda *a, **k: None)
    monkeypatch.setattr(setup, "refresh_plan", lambda *a: None)
    monkeypatch.setattr(setup, "saved_plan", lambda _: plan)
    monkeypatch.setattr(migration, "state_lock", lambda _: nullcontext())
    monkeypatch.setattr(migration, "load_plan", lambda _: plan)
    monkeypatch.setattr(migration, "publish_source", lambda s, p: events.append(p))
    monkeypatch.setattr(
        setup,
        "next_step",
        lambda _: step([]).model_copy(update={"action": setup.Action.PROVISION}),
    )
    monkeypatch.setattr(setup, "drive", lambda *a: events.append("continue"))
    if mode == "plan":
        guide.run("gc-06", tmp_path / "config.yml")
        assert events == [plan, "continue"]
        return

    def capture(*args):
        events.append("copy")
        if mode == "failed":
            raise ValueError("dump failed")

    monkeypatch.setattr(guide.migration_data, "capture", capture)
    monkeypatch.setattr(setup, "plan_has_started", lambda _: False)
    monkeypatch.setattr(
        guide.secret_preflight,
        "require_custody_directory",
        lambda *a: events.append("custody"),
    )
    monkeypatch.setattr(guide, "launch", lambda *a: events.append("launch"))
    with (
        pytest.raises(ValueError, match="dump failed")
        if mode == "failed"
        else nullcontext()
    ):
        guide.run(
            "gc-06",
            tmp_path / "config.yml",
            backup=tmp_path,
            custody=tmp_path,
            launch_ram=True,
        )
    assert events == [plan, "custody", "copy"] + (
        ["launch"] if mode == "backup" else []
    )


@pytest.mark.parametrize(
    "case", ["success", "secure", "changed", "decline", "later", "replaced", "denied", "stage", "restart"]
)
def test_launch_requires_matching_plan_and_separate_approvals(
    case, monkeypatch, tmp_path, capsys
):
    from contextlib import nullcontext
    from lx_administration.storage import migration_boot as boot

    ready = step([]).model_copy(update={"action": setup.Action.PROVISION, "host": "gc-06"})
    plan = {
        "plan_id": ready.plan_id,
        "spec": {
            "host": ready.host,
            "disks": [{"serial": "abc"}],
            "hardware_uuid": "uuid",
        },
        "source": {"revision": "a" * 40},
    }
    expected = boot.entry_name(ready.host, "c" * 64)
    events = []
    replies = iter(
        [
            "" if case == "decline" else "ARM UNVERIFIED gc-06",
            "" if case == "later" else "REBOOT gc-06",
        ]
    )
    entries = iter([expected, "another" if case == "replaced" else expected])

    def denied(path):
        raise PermissionError(path)

    def sudo_read(argv, *, check, stdout):
        assert check and stdout == boot.subprocess.PIPE
        path = boot.sb.EFIVARS / f"LoaderEntryOneShot-{boot.LOADER_GUID}"
        assert argv == ["sudo", "--", "/nix/store/x/bin/cat", str(path)]
        if case == "denied":
            raise boot.subprocess.CalledProcessError(1, argv)
        value = (next(entries) + "\0").encode("utf-16-le")
        return boot.subprocess.CompletedProcess(argv, 0, stdout=bytes(4) + value)

    monkeypatch.setattr(boot.sb, "firmware_enabled", lambda: case == "secure")
    monkeypatch.setattr(boot.Path, "read_bytes", denied)
    monkeypatch.setattr(boot.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(boot, "store_tool", lambda name: f"/nix/store/x/bin/{name}")
    monkeypatch.setattr(boot.subprocess, "run", sudo_read)
    monkeypatch.setattr(migration, "state_lock", lambda _: nullcontext())
    monkeypatch.setattr(migration, "publish_source", lambda *a: None)
    monkeypatch.setattr(setup, "saved_plan", lambda _: plan)
    monkeypatch.setattr(setup, "snapshot_disks", lambda _: None)
    monkeypatch.setattr(setup, "next_step", lambda _: ready)
    monkeypatch.setattr("builtins.input", lambda _: next(replies))

    def reboot(*args):
        events.append(args)
        if case == "restart":
            raise boot.subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(guide.recovery_media, "privileged", reboot)

    def build(args, before_stage):
        assert args == [
            "prepare",
            "gc-06",
            "--allow-unverified-boot",
            "--apply",
            "--controller-cidr",
            "127.0.0.1/32",
        ]
        before_stage(
            {
                "host": ready.host,
                "hardware_uuid": "uuid",
                "target_serials": ["abc"],
                "revision": "b" * 40 if case == "changed" else "a" * 40,
            },
            "c" * 64,
        )
        if case == "stage":
            raise boot.subprocess.CalledProcessError(1, args)
        events.append("armed")

    monkeypatch.setattr(boot, "main", build)
    error = {
        "secure": migration.MigrationError,
        "changed": migration.MigrationError,
        "decline": migration.Stopped,
        "replaced": migration.MigrationError,
        "denied": migration.MigrationError,
        "stage": migration.MigrationError,
        "restart": migration.MigrationError,
    }.get(case)
    with pytest.raises(error) if error else nullcontext() as caught:
        guide.launch(tmp_path, ready, "127.0.0.1/32")
    if case in {"denied", "replaced", "stage", "restart"}:
        fix = caught.value.fix
        assert expected in fix and ready.plan_id in fix
        assert "sudo bootctl status" in fix and "devenv shell luxnix status" in fix
        assert "--apply" not in fix and "--launch-ram" not in fix
    if case in {"success", "later"}:
        output = capsys.readouterr().out
        assert setup.RAM_RUN in output and "--host" not in output
        if case == "later":
            assert expected in output
    assert events == (
        ["armed", ("systemctl", "reboot")]
        if case in {"success", "restart"}
        else ["armed"]
        if case in {"later", "replaced", "denied"}
        else []
    )
