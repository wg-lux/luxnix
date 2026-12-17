"""The guide offers one action per state and never touches a disk by itself."""

from types import SimpleNamespace

import pytest

from lx_administration.storage import encryption_guide as guide
from lx_administration.storage import recovery_media as media

SPEC = {"host": "demo", "disks": []}
STICK = media.Medium(device="/dev/sdb1", uuid="u", filesystem="ext4", serial="stick", size_bytes=2**33)
DRIVE = media.Drive(name="/dev/sdb", model="Demo", serial="stick", size_bytes=2**33, media=[STICK], reason="")
ACTION = guide.setup.Action


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """A mounted recovery drive with a current plan; tests change one fact each."""
    fact = SimpleNamespace(
        mounted=True, started=False, secure=False, encrypted=False, ram=False, accepted=False,
        containers=[], source_error=None, action=ACTION.PROVISION, stage=None, spec=SPEC,
    )
    (tmp_path / "plan.json").touch()

    def verify(plan, state):
        if fact.source_error:
            raise guide.migration.MigrationError(fact.source_error)

    monkeypatch.setattr(guide.migration, "installer_environment", lambda: fact.ram)
    monkeypatch.setattr(guide.migration, "restore_plan_lock", lambda state: None)
    monkeypatch.setattr(guide.migration, "verify_source", verify)
    monkeypatch.setattr(guide.sb, "firmware_enabled", lambda: fact.secure)
    monkeypatch.setattr(guide, "local_root_encrypted", lambda host: fact.encrypted)
    monkeypatch.setattr(guide.setup, "saved_plan", lambda state: {"spec": fact.spec})
    monkeypatch.setattr(guide.setup, "plan_has_started", lambda state: fact.started)
    monkeypatch.setattr(guide.setup, "acceptance_recorded", lambda state: fact.accepted)
    monkeypatch.setattr(guide.setup, "containers_left", lambda state: fact.containers)
    monkeypatch.setattr(
        guide.setup, "next_step",
        lambda state: guide.setup.NextStep(
            host="demo", plan_id="p", action=fact.action, stage=fact.stage, reason="because", required_checks=[]
        ),
    )
    monkeypatch.setattr(media, "mounts", lambda: [{"target": "/recovery"}] if fact.mounted else [])
    monkeypatch.setattr(media, "survey", lambda spec: [DRIVE])
    monkeypatch.setattr(media, "setup", lambda *a, **k: pytest.fail("unexpected mount"))
    fact.state = tmp_path
    return fact


def answers(monkeypatch, *replies):
    pending = iter(replies)
    monkeypatch.setattr("builtins.input", lambda prompt: next(pending))


RAM = ("migrate", "--launch-ram")


@pytest.mark.parametrize("facts, state, command, copy", [
    ({}, "ready", RAM, True),
    ({"action": ACTION.ASSESS, "stage": "recovery"}, "review", RAM, True),
    ({"source_error": "moved"}, "outdated", RAM, True),
    ({"spec": {"host": "demo", "disks": [1]}}, "outdated", RAM, True),
    ({"source_error": "moved", "started": True}, "started-changed", ("migrate",), False),
    ({"started": True}, "interrupted", RAM, False),
    ({"started": True, "action": ACTION.INSTALL}, "install", RAM, False),
    ({"started": True, "action": ACTION.PREPARE_ACCESS}, "install", RAM, False),
    ({"started": True, "action": ACTION.RECOVER}, "recovery", (), False),
    ({"started": True, "action": ACTION.INSTALL_RECOVERY}, "recovery", (), False),
    ({"started": True, "action": ACTION.ACCEPT}, "installed", ("migrate",), False),
    ({"started": True, "action": ACTION.ACCEPT, "accepted": True, "containers": ["old"]},
     "accepted", ("retire-containers",), False),
    ({"started": True, "action": ACTION.ACCEPT, "accepted": True}, "complete", ("inspect", "demo"), False),
    ({"ram": True}, "ram", (), False),
    ({"secure": True}, "ready", (), False),
    ({"secure": True, "action": ACTION.ASSESS, "stage": "recovery"}, "review", ("migrate",), True),
])
def test_each_state_has_one_action(machine, facts, state, command, copy):
    vars(machine).update(facts)
    view = guide.detect(SPEC, machine.state, None, [DRIVE])
    assert (view.state, view.command, view.ask_copy) == (state, command, copy)
    assert bool(view.action) == bool(command)
    assert "--apply" not in view.command


def test_unreadable_firmware_never_offers_unsigned_boot(machine, monkeypatch):
    monkeypatch.setattr(guide.sb, "firmware_enabled", lambda: (_ for _ in ()).throw(FileNotFoundError()))
    view = guide.detect(SPEC, machine.state, None, [DRIVE])
    assert not view.command and "unreadable" in view.reason


def test_missing_drive_is_unknown_rather_than_unstarted(machine):
    machine.mounted = False
    view = guide.detect(SPEC, machine.state, None, [DRIVE])
    assert view.connect and "unknown" in view.summary and not view.command
    machine.encrypted = True
    assert guide.detect(SPEC, machine.state, None, [DRIVE]).connect
    assert guide.detect(SPEC, machine.state, None, []).command == ("inspect", "demo")


def test_missing_plan_on_encrypted_root_never_starts_a_conversion(machine):
    (machine.state / "plan.json").unlink()
    assert guide.detect(SPEC, machine.state, None, [DRIVE]).state == "unplanned"
    machine.encrypted = True
    assert guide.detect(SPEC, machine.state, None, [DRIVE]).command == ("inspect", "demo")


def test_selected_drive_is_mounted_then_passed_on(machine, monkeypatch):
    machine.mounted = False
    mounted = []

    def mount(spec, state, *, apply, device):
        mounted.append((apply, device))
        machine.mounted = True

    monkeypatch.setattr(media, "setup", mount)
    answers(monkeypatch, "", "7", "1", "", "maybe", "y")
    choice = guide.choose(SPEC, machine.state)
    assert mounted == [(True, "/dev/sdb1")]
    assert choice.command == (*RAM, "--backup", "--device", "/dev/sdb1", "--host", "demo")


def test_single_drive_is_never_selected_without_an_answer(machine, monkeypatch):
    machine.mounted = False
    answers(monkeypatch, "", "", "q")
    assert guide.choose(SPEC, machine.state) is None


def test_prepared_stick_is_used_and_failed_erase_is_not_retried(machine, monkeypatch):
    monkeypatch.setattr(guide.recovery_usb, "prepare", lambda spec, device: "/dev/sdc1")
    answers(monkeypatch, "f")
    assert guide.pick_drive(SPEC) == "/dev/sdc1"

    def fail(spec, device):
        raise ValueError("verification failed")

    monkeypatch.setattr(guide.recovery_usb, "prepare", fail)
    answers(monkeypatch, "f")
    with pytest.raises(guide.migration.MigrationError) as stop:
        guide.pick_drive(SPEC)
    assert "Never repeat an erase" in stop.value.fix


def test_other_actions_hide_steps_that_do_not_apply(machine, monkeypatch, capsys):
    answers(monkeypatch, "what", "o")
    before = guide.choose(SPEC, machine.state).steps
    assert "start" in before and not {"resume", "continue"} & set(before)
    machine.started = True
    answers(monkeypatch, "what", "o")
    after = guide.choose(SPEC, machine.state).steps
    assert "No step has started" not in capsys.readouterr().out
    assert "resume" in after and not {"start", "start-no-backup"} & set(after)


def test_backing_out_of_the_copy_question_starts_nothing(machine, monkeypatch):
    answers(monkeypatch, "", "b", "q")
    assert guide.choose(SPEC, machine.state) is None


def test_booted_bridge_explains_the_next_prompt(machine, monkeypatch):
    import json

    contract = {"host": "demo", "layout": "boot-luks",
                "initrd": {"systemd": True, "unlocks_root": True, "plaintext_bridge": True}}
    monkeypatch.setattr(guide.socket, "gethostname", lambda: "demo")
    monkeypatch.setattr(guide.Path, "read_text", lambda p: json.dumps(contract))
    assert "Plymouth" in guide.booted_root_hint("demo")
    assert not guide.booted_root_hint("other")
    machine.encrypted = True
    assert "After acceptance" in guide.booted_root_hint("demo")
    contract["initrd"]["plaintext_bridge"] = False
    assert not guide.booted_root_hint("demo")


def test_install_phase_is_not_a_repeat_conversion(machine):
    machine.action = ACTION.PREPARE_ACCESS
    machine.started = True
    view = guide.detect(SPEC, machine.state, None, [DRIVE])
    assert "finish installation" in view.action
    assert not view.ask_copy and view.command == RAM


def test_encrypted_machine_hides_first_run_choices_even_without_plan(machine):
    machine.encrypted = True
    (machine.state / "plan.json").unlink()
    assert guide.FIRST_RUN <= guide.detect(SPEC, machine.state, None, [DRIVE]).hidden
    machine.mounted = False
    for drives in ([], [DRIVE]):
        assert guide.FIRST_RUN <= guide.detect(SPEC, machine.state, None, drives).hidden
