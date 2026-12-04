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


@pytest.fixture
def checks(monkeypatch, tmp_path):
    monkeypatch.setattr(guide, "measured_detail", lambda check, *a: f"measured {check}")
    monkeypatch.setattr(
        guide.migration,
        "atomic_json",
        lambda path, value: (path.write_text(json.dumps(value))),
    )
    return tmp_path


def test_only_explicit_backup_acceptance_confirms_a_check(monkeypatch, checks):
    for reply in ("", "yes", "verified", "y"):
        answers(monkeypatch, reply)
        with pytest.raises(guide.Stopped):
            guide.ask_checks({}, checks, step(["luxnix_recovery_usb_booted"]))
    assert not (checks / guide.ANSWERS).exists()


def test_recovery_checks_use_one_confirmation_and_resume(monkeypatch, checks):
    required = ["luxnix_recovery_usb_booted", "minimal_usb_booted"]
    answers(monkeypatch, "")
    with pytest.raises(guide.Stopped):
        guide.ask_checks({}, checks, step(required))
    assert not (checks / guide.ANSWERS).exists()
    answers(monkeypatch, "ACCEPT BACKUP")
    assert set(guide.ask_checks({}, checks, step(required))) == set(required)
    answers(monkeypatch)
    assert set(guide.ask_checks({}, checks, step(required))) == set(required)


def test_answers_do_not_carry_to_another_plan_or_past_a_day(monkeypatch, checks):
    answers(monkeypatch, "ACCEPT BACKUP")
    guide.ask_checks({}, checks, step(["luxnix_recovery_usb_booted"]))
    assert guide.load_answers(checks, "plan-a")
    assert not guide.load_answers(checks, "plan-b")
    now = guide.time.time()
    monkeypatch.setattr(guide.time, "time", lambda: now + guide.ANSWER_LIFETIME + 1)
    assert not guide.load_answers(checks, "plan-a")


def test_measured_checks_come_before_the_reboot(monkeypatch, checks):
    asked = []
    monkeypatch.setattr(
        guide, "measured_detail", lambda check, *a: asked.append(check) or ""
    )
    answers(monkeypatch, *["ACCEPT BACKUP"] * 2)
    guide.ask_checks(
        {}, checks, step(["minimal_usb_booted", "in_place_backup_acknowledged"])
    )
    assert asked == ["in_place_backup_acknowledged", "minimal_usb_booted"]


def test_backup_on_the_encrypted_disk_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(guide.secret_preflight, "exists", lambda path: True)
    monkeypatch.setattr(
        guide.recovery_custody, "storage_disks", lambda path: {"/dev/sys"}
    )
    answers(monkeypatch, str(tmp_path))
    with pytest.raises(migration.MigrationError, match="not a backup"):
        guide.ask_backup({"disks": [{"path": "/dev/sys"}]})


def test_going_without_a_backup_must_name_who_accepts_it(monkeypatch):
    answers(monkeypatch, "", "")
    with pytest.raises(guide.Stopped):
        guide.ask_backup({"disks": []})
    answers(monkeypatch, "", "A. Operator")
    backup = guide.ask_backup({"disks": []})
    assert backup == {
        "status": "risk-accepted",
        "accepted_by": "A. Operator",
        "location": None,
        "restore_test": None,
        "verification": "not-performed",
    }


def test_untested_backup_can_be_reviewed_visually(monkeypatch, tmp_path):
    monkeypatch.setattr(guide.secret_preflight, "exists", lambda path: True)
    monkeypatch.setattr(
        guide.recovery_custody, "storage_disks", lambda path: {"/dev/usb"}
    )
    monkeypatch.setattr(guide, "measure_size", lambda path: "1G")
    answers(monkeypatch, str(tmp_path), "")
    backup = guide.ask_backup({"disks": []})
    assert backup["status"] == "operator-reviewed"
    assert backup["restore_test"] is None
    assert backup["verification"] == "operator-reported"
    assert str(tmp_path) in guide.backup_detail(backup)


def test_tested_backup_records_human_evidence_not_automated_proof(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(guide.secret_preflight, "exists", lambda path: True)
    monkeypatch.setattr(
        guide.recovery_custody, "storage_disks", lambda path: {"/dev/usb"}
    )
    monkeypatch.setattr(guide, "measure_size", lambda path: "1G")
    answers(
        monkeypatch, str(tmp_path), "Stopped writers; restored data and keys offline"
    )
    backup = guide.ask_backup({"disks": []})
    assert backup["status"] == "restore-tested"
    assert backup["verification"] == "operator-reported"
    assert backup["location"] == str(tmp_path)
    assert "not automated verification" in guide.backup_detail(backup)


@pytest.mark.parametrize(
    "status,confirmation,label",
    [
        ("risk-accepted", "ACKNOWLEDGED", "risk accepted; backup not verified"),
        ("restore-tested", "ACCEPT BACKUP", "restore test reported by operator"),
    ],
)
def test_saved_backup_outcomes_remain_distinct(
    monkeypatch, checks, status, confirmation, label
):
    backup = {
        "status": status,
        "accepted_by": "Operator" if status == "risk-accepted" else None,
        "location": "/backup" if status == "restore-tested" else None,
        "restore_test": (
            "Offline data and key restore" if status == "restore-tested" else None
        ),
        "verification": (
            "operator-reported" if status == "restore-tested" else "not-performed"
        ),
    }
    monkeypatch.setattr(guide, "measured_detail", lambda *a: backup)
    answers(monkeypatch, confirmation)
    saved = guide.ask_checks({}, checks, step([guide.BACKUP_CHECK]))
    record = json.loads((checks / guide.ANSWERS).read_text())
    assert record["checks"][guide.BACKUP_CHECK]["backup"] == backup
    assert guide.load_answers(checks, "plan-a") == saved
    assert label in guide.write_notes(checks, saved).read_text()


def test_waiver_cannot_be_recorded_as_a_verified_backup(monkeypatch, checks):
    monkeypatch.setattr(
        guide,
        "measured_detail",
        lambda *a: {
            "status": "risk-accepted",
            "accepted_by": "Operator",
            "location": None,
            "restore_test": None,
            "verification": "not-performed",
        },
    )
    answers(monkeypatch, "ACCEPT BACKUP")
    with pytest.raises(guide.Stopped):
        guide.ask_checks({}, checks, step([guide.BACKUP_CHECK]))
    assert not (checks / guide.ANSWERS).exists()


def test_old_free_text_backup_answer_has_unknown_verification(tmp_path):
    notes = guide.write_notes(
        tmp_path,
        {
            guide.BACKUP_CHECK: {
                "confirmed_at": guide.time.time(),
                "detail": "Old backup acknowledgement",
            }
        },
    )
    assert "backup verification unknown" in notes.read_text()
    assert "confirmed" not in notes.read_text()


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


def test_patient_data_search_reports_counts_never_file_names(monkeypatch):
    class Result:
        returncode = 0
        stdout = b"/home/admin/Downloads\n/home/admin/Downloads\n/tmp\n"

    calls = []

    def privileged(*command):
        calls.append(command)
        return Result()

    monkeypatch.setattr(guide.secret_preflight, "privileged", privileged)
    total, folders = guide.scan_for_patient_data()
    assert total == 3
    assert folders[0].split() == ["2", "/home/admin/Downloads"]
    assert "%h\n" in calls[0]  # the directory only, never %p
    assert "-xdev" in calls[0]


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


AUTOMATIC = {
    "status": "copy-verified",
    "accepted_by": None,
    "location": "/recovery/luxnix-backup-gc-09.luks",
    "restore_test": None,
    "verification": "checksum-compared",
}


def test_the_verified_backup_is_offered_first(monkeypatch, capsys):
    answers(monkeypatch, "")
    assert guide.ask_backup({"disks": []}, AUTOMATIC) == AUTOMATIC
    out = capsys.readouterr().out
    assert "verified file by file" in out and "No restore was tested" in out


def test_another_backup_can_still_be_named(monkeypatch, tmp_path):
    monkeypatch.setattr(guide.secret_preflight, "exists", lambda p: True)
    monkeypatch.setattr(guide.recovery_custody, "storage_disks", lambda p: set())
    monkeypatch.setattr(guide, "measure_size", lambda p: "1G")
    monkeypatch.setattr(guide, "root_used", lambda: "1G")
    answers(monkeypatch, str(tmp_path), "Restored into a spare machine")
    backup = guide.ask_backup({"disks": []}, AUTOMATIC)
    assert backup["status"] == "restore-tested" and backup["location"] == str(tmp_path)


RESTORE_TESTED_HOST = {"disks": [], "admission": {"backup": "restore-tested"}}


@pytest.mark.parametrize("automatic", [None, AUTOMATIC])
def test_restore_tested_host_offers_no_waiver_and_no_copy_alone(
    monkeypatch, capsys, automatic
):
    # Enter neither waives nor accepts the automatic copy; nothing more is asked.
    answers(monkeypatch, "")
    with pytest.raises(guide.Stopped, match="restore-tested"):
        guide.ask_backup(RESTORE_TESTED_HOST, automatic)
    assert "Who accepts this risk" not in capsys.readouterr().out


def test_restore_tested_host_still_needs_the_restore_described(monkeypatch, tmp_path):
    monkeypatch.setattr(guide.secret_preflight, "exists", lambda p: True)
    monkeypatch.setattr(guide.recovery_custody, "storage_disks", lambda p: set())
    monkeypatch.setattr(guide, "measure_size", lambda p: "1G")
    monkeypatch.setattr(guide, "root_used", lambda: "1G")
    answers(monkeypatch, str(tmp_path), "")
    with pytest.raises(guide.Stopped):
        guide.ask_backup(RESTORE_TESTED_HOST, AUTOMATIC)
    answers(monkeypatch, str(tmp_path), "Restored data and keys to a spare disk")
    backup = guide.ask_backup(RESTORE_TESTED_HOST, AUTOMATIC)
    assert backup["status"] == "restore-tested"


def test_usb_boots_are_physical_tests_asked_last(monkeypatch, checks):
    asked = []
    monkeypatch.setattr(
        guide, "measured_detail", lambda check, *a: asked.append(check) or ""
    )
    answers(monkeypatch, "ACCEPT BACKUP")
    guide.ask_checks({}, checks, step([
        "minimal_usb_booted", "luxnix_recovery_usb_booted", guide.BACKUP_CHECK,
    ]))  # fmt: skip
    assert asked == [
        guide.BACKUP_CHECK, "luxnix_recovery_usb_booted", "minimal_usb_booted",
    ]  # fmt: skip
    assert set(guide.PHYSICAL_INSTRUCTIONS) >= set(asked[1:])


def test_a_failed_automatic_backup_falls_back_to_the_questions(monkeypatch, capsys):
    def fail(*a):
        raise migration.MigrationError("The recovery drive needs 40 GiB more")

    monkeypatch.setattr(guide.host_backup, "run", fail)
    assert guide.automatic_backup({"host": "gc-09"}, None, None) is None
    assert "needs 40 GiB more" in capsys.readouterr().out


def test_copy_verified_outcome_is_saved_with_its_own_label(monkeypatch, checks):
    monkeypatch.setattr(guide, "measured_detail", lambda *a: AUTOMATIC)
    answers(monkeypatch, "ACCEPT BACKUP")
    saved = guide.ask_checks({}, checks, step([guide.BACKUP_CHECK]))
    assert saved[guide.BACKUP_CHECK]["backup"] == AUTOMATIC
    assert (
        "verified by checksum; restore not tested"
        in guide.write_notes(checks, saved).read_text()
    )


@pytest.mark.parametrize("answered", [False, True])
def test_backup_runs_before_the_questions_only_while_they_are_open(
    monkeypatch, tmp_path, answered
):
    events = []
    monkeypatch.setattr(guide.setup, "preflight_passed", lambda state: True)
    monkeypatch.setattr(
        guide.setup, "next_step", lambda state: step([guide.BACKUP_CHECK])
    )
    monkeypatch.setattr(
        guide,
        "load_answers",
        lambda state, plan: {guide.BACKUP_CHECK: {}} if answered else {},
    )
    monkeypatch.setattr(
        guide,
        "automatic_backup",
        lambda spec, state, custody: events.append(("backup", custody)) or AUTOMATIC,
    )
    monkeypatch.setattr(
        guide,
        "ask_checks",
        lambda spec, state, s, automatic: events.append(("ask", automatic)) or {},
    )
    monkeypatch.setattr(guide, "write_notes", lambda state, a: tmp_path / "notes")
    monkeypatch.setattr(guide.setup, "record_review", lambda *a, **k: None)
    monkeypatch.setenv("USER", "operator")
    guide.recovery_stage({"host": "gc-09"}, tmp_path, tmp_path / "custody")
    if answered:
        assert events == [("ask", None)]
    else:
        assert events == [("backup", tmp_path / "custody"), ("ask", AUTOMATIC)]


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
    monkeypatch.setattr(setup, "next_step", lambda state: step([guide.BACKUP_CHECK]))
    monkeypatch.setattr(setup, "drive", lambda *a: pytest.fail("must not advance"))
    monkeypatch.setattr(
        setup, "record_review", lambda *a: pytest.fail("must not attest")
    )
    monkeypatch.setattr(
        setup, "refresh_plan", lambda *a: pytest.fail("must not replan")
    )
    guide.run("gc-06", tmp_path / "config.yml", preflight_only=True)
    assert events == ["source", "disks", "custody"]


def test_rerun_publishes_saved_source_before_handoff(monkeypatch, tmp_path):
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
    monkeypatch.setattr(setup, "next_step", lambda _: step([]).model_copy(
        update={"action": setup.Action.PROVISION}
    ))
    monkeypatch.setattr(setup, "drive", lambda *a: events.append("continue"))
    guide.run("gc-06", tmp_path / "config.yml")
    assert events == [plan, "continue"]
