"""Root setup admits only in-place encryption and preserves interrupted journals."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
import yaml

from lx_administration.storage import boot_migration as migration
from lx_administration.storage import boot_setup as setup
from lx_administration.storage import secret_preflight
from tests import test_boot_migration as migration_tests

LIVE_ROOT_CHECK = setup.live_root_is_luks2


@pytest.fixture(autouse=True)
def plaintext_test_machine(monkeypatch):
    """Planning stops must not depend on the disk of the machine running tests."""
    monkeypatch.setattr(setup, "live_root_is_luks2", lambda: False)


@pytest.fixture(autouse=True)
def filesystem_checks(monkeypatch):
    """Record the read-only check instead of running btrfs on the test machine."""
    from lx_administration.storage import in_place

    checked = []
    monkeypatch.setattr(in_place, "check_filesystem", checked.append)
    return checked


@pytest.fixture
def state(tmp_path, monkeypatch):
    root, plan, progress = migration_tests.state.__wrapped__(tmp_path, monkeypatch)
    plan["spec"].update(installation="in-place", source_retention="in-place")
    plan["config"]["in_place"] = {
        "root_device": "/dev/test1", "swap_partitions": [], "containers": [],
    }
    plan["plan_id"] = migration.digest(
        {k: v for k, v in plan.items() if k != "plan_id"}
    )
    progress["plan_id"] = plan["plan_id"]
    migration.atomic_json(root / "plan.json", plan)
    migration.atomic_json(root / "progress.json", progress)
    return root, plan, progress

install_environment = migration_tests.install_environment
seed_assessment = migration_tests.seed_assessment


@pytest.fixture
def environment(install_environment, monkeypatch):
    root, plan, progress = install_environment
    mounts = {
        "/": {"uuid": "root-uuid", "fsroot": "/", "source": "/dev/mapper/cryptroot"},
        "/boot": {"uuid": "efi-uuid", "fsroot": "/", "source": "/dev/test1"},
    }
    disk = setup.BlockDevice(
        path="/dev/test",
        type="disk",
        serial="test-serial",
        size=1000,
        fstype=None,
        uuid=None,
        mountpoints=[],
    )
    calls = []
    from lx_administration.storage import in_place, boot_password
    monkeypatch.setattr(migration, "device_disks", lambda *a: {1})
    monkeypatch.setattr(in_place, "root_state", lambda *a: in_place.PLAINTEXT)
    monkeypatch.setattr(boot_password, "secret", lambda *a: b"test passphrase 1234")
    monkeypatch.setattr(setup, "snapshot_disks", lambda p: [disk])
    monkeypatch.setattr(migration, "verify_unmounted_targets", lambda p: None)
    monkeypatch.setattr(migration, "verify_layout", lambda *a: mounts)
    monkeypatch.setattr(migration, "probe_disks", lambda *a: {1})
    monkeypatch.setattr(setup, "confirmation", lambda *a, **k: calls.append("confirm"))

    def run(*args, **kwargs):
        # The intent and original metadata must be readable before execution.
        journal = setup.load_journal(root, plan)
        assert journal.phase == setup.Phase.RUNNING
        assert journal.before == [disk]
        calls.append("encrypt")
        return {"consolidated": [], "swap_unchecked": []}

    monkeypatch.setattr(in_place, "convert", run)
    # Never touch this machine's real EFI variables; see boot_hold below.
    from lx_administration.storage import migration_boot

    monkeypatch.setattr(
        migration_boot, "hold_for_migration", lambda host: {"held": False}
    )
    monkeypatch.setattr(migration_boot, "release_hold", lambda hold: None)
    # Power and header backup have their own tests; never read this machine's.
    monkeypatch.setattr(setup, "require_mains_power", lambda: None)
    monkeypatch.setattr(setup, "keep_header_backup", lambda *a: None)
    setup.prepare(root)
    return root, plan, progress, calls, mounts


HOLD = {
    "held": True,
    "previous": "nixos-generation-25.conf",
    "entry": "luxnix-migration-gc-09-67372ff722c24ad6.conf",
}


@pytest.fixture
def boot_hold(environment, monkeypatch):
    """Record boot-default changes in the same order as confirmation and writes."""
    from lx_administration.storage import migration_boot

    calls = environment[3]
    monkeypatch.setattr(
        migration_boot,
        "hold_for_migration",
        lambda host: calls.append(("hold", host)) or dict(HOLD),
    )
    monkeypatch.setattr(
        migration_boot, "release_hold", lambda hold: calls.append(("release", hold))
    )
    return environment


def test_boot_default_is_held_before_any_disk_change(boot_hold):
    from lx_administration.storage import migration_lifecycle as lifecycle

    root, plan, _, calls, _ = boot_hold
    setup.provision(root, apply=True)
    assert calls == ["confirm", ("hold", "gc-09"), "encrypt"]
    record = lifecycle.load(root, plan["plan_id"])
    assert record["evidence"]["boot_default_hold"]["entry"] == HOLD["entry"]


@pytest.mark.parametrize(
    ("after", "released"), [("plaintext", True), ("encrypting", False)]
)
def test_failed_conversion_restores_default_only_while_root_is_plain(
    boot_hold, monkeypatch, after, released
):
    from lx_administration.storage import in_place

    root, _, _, calls, _ = boot_hold

    def fail(*a, **kw):
        monkeypatch.setattr(in_place, "root_state", lambda *a: after)
        raise in_place.InPlaceError("stopped")

    monkeypatch.setattr(in_place, "convert", fail)
    with pytest.raises(in_place.InPlaceError):
        setup.provision(root, apply=True)
    assert (("release", HOLD) in calls) is released


def test_unheld_conversion_warns_not_to_reboot(environment, capsys):
    root, _, _, calls, _ = environment
    setup.provision(root, apply=True)
    assert calls == ["confirm", "encrypt"]
    assert "Do not reboot until the install step" in capsys.readouterr().out


def test_preview_never_prompts_formats_or_changes_journal(environment):
    root, _, _, calls, _ = environment
    before = (root / "provision.json").read_bytes()
    setup.provision(root)
    assert calls == []
    assert (root / "provision.json").read_bytes() == before


def test_completed_provision_is_idempotent_and_prepare_preserves_it(environment):
    root, plan, _, calls, mounts = environment
    setup.provision(root, apply=True)
    assert calls == ["confirm", "encrypt"]
    record = setup.load_journal(root, plan)
    assert record.phase == setup.Phase.COMPLETE
    assert record.model_dump(mode="json")["mounts"] == mounts
    before = (root / "provision.json").read_bytes()
    setup.prepare(root)
    setup.provision(root, apply=True)
    assert calls == ["confirm", "encrypt"]
    assert (root / "provision.json").read_bytes() == before


def test_recovery_accepts_existing_layout_without_formatting(environment):
    root, plan, _, calls, _ = environment
    setup.save_journal(
        root,
        setup.Journal(
            plan_id=plan["plan_id"],
            phase=setup.Phase.INTERRUPTED,
            before=setup.snapshot_disks(plan),
        ),
    )
    setup.provision(root, apply=True, recover_by="named administrator")
    assert calls == ["confirm"]
    assert setup.load_journal(root, plan).recovered_by == "named administrator"
    setup.provision(root, apply=True)
    assert calls == ["confirm"]


def test_recovery_refuses_partial_layout(environment, monkeypatch):
    root, plan, _, calls, _ = environment
    setup.save_journal(
        root,
        setup.Journal(
            plan_id=plan["plan_id"],
            phase=setup.Phase.INTERRUPTED,
            before=setup.snapshot_disks(plan),
        ),
    )

    def partial(*args):
        raise migration.MigrationError("incomplete root")

    monkeypatch.setattr(migration, "verify_layout", partial)
    with pytest.raises(migration.MigrationError, match="incomplete root"):
        setup.provision(root, apply=True, recover_by="administrator")
    assert calls == []
    assert setup.load_journal(root, plan).phase == setup.Phase.INTERRUPTED


def test_cancellation_leaves_plan_unattempted(environment, monkeypatch):
    root, plan, _, calls, _ = environment

    def cancel(*a, **k):
        raise migration.MigrationError("cancelled")

    monkeypatch.setattr(setup, "confirmation", cancel)
    with pytest.raises(migration.MigrationError, match="cancelled"):
        setup.provision(root, apply=True)
    assert calls == []
    assert setup.load_journal(root, plan).phase == setup.Phase.PLANNED


@pytest.mark.parametrize(
    "gate", ["check_gates", "verify_independent_state", "verify_unmounted_targets"]
)
def test_unsafe_precondition_never_reaches_confirmation(environment, monkeypatch, gate):
    root, plan, _, calls, _ = environment

    def unsafe(*args):
        raise migration.MigrationError("unsafe")

    monkeypatch.setattr(migration, gate, unsafe)
    with pytest.raises(migration.MigrationError, match="unsafe"):
        setup.provision(root, apply=True)
    assert calls == []
    assert setup.load_journal(root, plan).phase == setup.Phase.PLANNED


def test_changed_disk_after_confirmation_stops_before_intent(environment, monkeypatch):
    root, plan, _, calls, _ = environment
    before = setup.snapshot_disks(plan)
    monkeypatch.setattr(setup, "snapshot_disks", lambda p: [] if calls else before)
    with pytest.raises(migration.MigrationError, match="changed during approval"):
        setup.provision(root, apply=True)
    assert calls == ["confirm"]
    assert setup.load_journal(root, plan).phase == setup.Phase.PLANNED


def test_intent_publication_failure_prevents_disk_write(environment, monkeypatch):
    root, _, _, calls, _ = environment

    def fail(*args, **kwargs):
        raise OSError("state disk full")

    monkeypatch.setattr(setup, "atomic_write_file", fail)
    with pytest.raises(OSError, match="full"):
        setup.provision(root, apply=True)
    assert calls == ["confirm"]


@pytest.mark.parametrize(
    "field,value", [("phase", "unknown"), ("plan_id", "b" * 64), ("extra", True)]
)
def test_corrupt_journal_fails_closed(environment, field, value):
    root, plan, _, _, _ = environment
    record = json.loads((root / "provision.json").read_text())
    record[field] = value
    (root / "provision.json").write_text(json.dumps(record))
    with pytest.raises((ValidationError, migration.MigrationError)):
        setup.load_journal(root, plan)


def test_completed_schema_requires_real_mount_evidence():
    with pytest.raises(ValidationError):
        setup.Journal(plan_id="a" * 64, phase=setup.Phase.COMPLETE)


def test_next_requires_actual_recovery_evidence(environment):
    root, _, _, calls, _ = environment
    step = setup.advance(root)
    assert step.action == setup.Action.ASSESS
    assert step.required_checks == []
    with pytest.raises(migration.MigrationError, match="Record actual recovery"):
        setup.advance(root, apply=True)
    assert calls == []


def test_sequenced_access_and_install_preserve_recorded_mount_binding(
    environment, tmp_path, monkeypatch
):
    root, plan, progress, calls, mounts = environment
    for stage in migration.stage_order(plan)[:-1]:
        seed_assessment((root, plan, progress), stage, tmp_path)
    assert setup.next_step(root).action == setup.Action.PROVISION
    setup.advance(root, apply=True)
    next_access = setup.next_step(root)
    assert next_access.action == setup.Action.PREPARE_ACCESS
    assert "automatic review" in next_access.reason and "named operator" not in next_access.reason

    def access(state, *, expected_mounts):
        assert expected_mounts == mounts
        calls.append("access")

    def review(state):
        # The automated review records the prepared assessment itself.
        calls.append("prepared-review")
        seed_assessment((root, plan, progress), "prepared", tmp_path)
        return state / "prepared-automated.json"

    monkeypatch.setattr(migration, "prepare_access", access)
    monkeypatch.setattr(migration, "prepared_review", review)
    setup.advance(root, apply=True)
    assert calls[-2:] == ["access", "prepared-review"]

    def install(state, *, expected_mounts):
        assert expected_mounts == mounts
        calls.append("install")

    monkeypatch.setattr(migration, "install", install)
    setup.advance(root, apply=True)
    assert calls[-1] == "install"


def test_prepared_mount_substitution_refused_by_native_install(
    install_environment, monkeypatch
):
    root, _, _ = install_environment
    with pytest.raises(migration.MigrationError, match="identities changed"):
        migration.install(root, expected_mounts={"/": {"uuid": "different"}})


def test_piped_confirmation_is_never_approval(state):
    _, plan, _ = state
    code = (
        "from lx_administration.storage.boot_setup import confirmation; "
        f"confirmation({plan!r})"
    )
    result = subprocess.run(
        [str(Path(".venv/bin/python").absolute()), "-c", code],
        input="ERASE gc-09\n",
        text=True,
        capture_output=True,
    )
    assert result.returncode != 0
    assert "interactive installer terminal" in result.stderr


def test_real_tty_requires_exact_host_plan_and_serial(state):
    import pexpect

    _, plan, _ = state
    code = (
        "from lx_administration.storage.boot_setup import confirmation; "
        f"confirmation({plan!r}); print('APPROVED')"
    )
    phrase = f"ENCRYPT IN PLACE gc-09 {plan['plan_id'][:12]} test-serial"
    for answer, approved in [("yes", False), (phrase, True)]:
        child = pexpect.spawn(
            str(Path(".venv/bin/python").absolute()),
            ["-c", code],
            encoding="utf-8",
            timeout=15,
        )
        child.expect_exact("> ")
        assert "TARGET COMPUTER: gc-09" in child.before
        assert "serial=test-serial" in child.before
        assert "Data policy (in-place)" in child.before
        child.sendline(answer)
        child.expect(pexpect.EOF)
        assert ("APPROVED" in child.before) is approved
        child.close()
        assert child.exitstatus == (0 if approved else 1)


def test_observe_records_only_configured_disk_and_real_hardware(
    state, monkeypatch, tmp_path
):
    _, plan, _ = state
    hardware = tmp_path / "hardware-uuid"
    hardware.write_text(plan["spec"]["hardware_uuid"])
    monkeypatch.setattr(migration, "DMI_UUID", hardware)
    monkeypatch.setattr(migration, "source_identity", lambda p: plan["source"])
    path = plan["spec"]["disks"][0]["path"]
    monkeypatch.setattr(migration, "evaluate", lambda *a: {"disks": {"root": path}})
    calls = []

    def run(*args):
        calls.append(args)
        return json.dumps(
            {
                "blockdevices": [
                    {
                        "path": "/dev/test",
                        "type": "disk",
                        "size": 1000,
                        "serial": "test-serial",
                        "fstype": None,
                        "uuid": None,
                        "mountpoints": [],
                    }
                ]
            }
        )

    monkeypatch.setattr(migration, "run", run)
    spec = setup.observe(
        Path(plan["spec"]["checkout"]), "gc-09", "disposable", "discard-approved"
    )
    assert spec["disks"] == plan["spec"]["disks"]
    assert spec["hardware_uuid"] == hardware.read_text()

    def denied(*args, **kwargs):
        raise PermissionError("restricted DMI")

    monkeypatch.setattr(Path, "read_text", denied)
    args = (Path(plan["spec"]["checkout"]), "gc-09", "disposable", "discard-approved")
    with pytest.raises(migration.MigrationError, match="do not run Devenv with sudo"):
        setup.observe(*args)
    assert setup.observe(*args, hardware_uuid=spec["hardware_uuid"]) == spec
    with pytest.raises(migration.MigrationError):
        setup.observe(*args, hardware_uuid="")

    assert calls[0][-1] == path
    assert "--nodeps" in calls[0]
    assert setup.snapshot_disks(plan)[0].serial == "test-serial"
    assert "--nodeps" not in calls[-1]
    with pytest.raises(migration.MigrationError):
        setup.observe(
            Path(plan["spec"]["checkout"]),
            "gc-09",
            "disposable",
            "new-disks",
            hardware_uuid=spec["hardware_uuid"],
        )
    with pytest.raises(migration.MigrationError, match="host name"):
        setup.observe(Path("/release"), 'gc-09"; abort', "fresh", "new-disks")


def test_invalid_transition_preserves_journal(environment):
    root, plan, _, _, _ = environment
    before = setup.journal_path(root).read_bytes()
    with pytest.raises(ValidationError):
        setup.save_journal(
            root, setup.load_journal(root, plan), phase=setup.Phase.COMPLETE
        )
    assert setup.journal_path(root).read_bytes() == before


def test_direct_provision_cli_is_removed(monkeypatch):
    monkeypatch.setattr("sys.argv", ["boot-storage-setup", "provision"])
    with pytest.raises(SystemExit) as error:
        setup.main()
    assert error.value.code == 2


def test_autoconf_target_reuses_plan_and_blocks_drift(state, tmp_path, monkeypatch):
    import yaml
    from tests.autoconf_test_support import write_config

    root, plan, _ = state
    config_path = write_config(tmp_path)
    raw = yaml.safe_load(config_path.read_text())
    raw["paths"]["nix_output"] = plan["spec"]["checkout"]
    raw["boot_storage"] = {
        "state_root": str(root.parent),
        "hosts": {
            "gc-09": {
                **{
                    k: v
                    for k, v in plan["spec"].items()
                    if k not in {"schema_version", "host", "checkout"}
                },
                "root_encryption": "luks2",
                "installation": "in-place",
            }
        },
    }
    config_path.write_text(yaml.safe_dump(raw))
    spec, selected = setup.configured_target(config_path, "gc-09")
    assert selected == root.parent / "gc-09"
    assert spec["disks"] == plan["spec"]["disks"]
    assert spec["checkout"] == plan["spec"]["checkout"]
    root.rename(selected)
    plan["spec"] = spec
    plan["plan_id"] = migration.digest(
        {k: v for k, v in plan.items() if k != "plan_id"}
    )
    migration.atomic_json(selected / "plan.json", plan)
    progress = json.loads((selected / "progress.json").read_text())
    progress["plan_id"] = plan["plan_id"]
    migration.atomic_json(selected / "progress.json", progress)
    monkeypatch.setattr(migration, "source_identity", lambda p: plan["source"])
    assert setup.configured_target(config_path, "gc-09") == (spec, selected)

    raw["boot_storage"]["hosts"]["gc-09"]["disks"][0]["serial"] = "changed"
    config_path.write_text(yaml.safe_dump(raw))
    # A started plan is never replaced; the stop names what to restore.
    progress["install"]["status"] = "running"
    migration.atomic_json(selected / "progress.json", progress)
    with pytest.raises(migration.MigrationError, match="changed disks after") as stop:
        setup.configured_target(config_path, "gc-09")
    assert str(selected / "plan.json") in stop.value.fix

    # An unstarted outdated plan is set aside, never deleted, and saved anew.
    progress["install"]["status"] = "pending"
    migration.atomic_json(selected / "progress.json", progress)
    (selected / "migration-settings.yml").write_text("old target")
    fake_plan_build(monkeypatch, plan)
    changed, _ = setup.configured_target(config_path, "gc-09")
    assert migration.load_plan(selected)["spec"] == changed
    assert changed["disks"][0]["serial"] == "changed"
    assert not (selected / "migration-settings.yml").exists()
    previous, = (selected.parent / ".plan-history").iterdir()
    assert migration.load_plan(previous) == plan
    with pytest.raises(migration.MigrationError, match="gc-02 has no boot storage"):
        setup.configured_target(config_path, "gc-02")
    raw["boot_storage"]["state_root"] = None
    config_path.write_text(yaml.safe_dump(raw))
    with pytest.raises(migration.MigrationError, match="No recovery location"):
        setup.configured_target(config_path, "gc-09")


def test_an_unconfigured_host_names_every_missing_step_at_once(tmp_path):
    from tests.autoconf_test_support import write_config

    config_path = write_config(tmp_path)
    host_vars = tmp_path / "ansible/inventory/host_vars/gc-10.yml"
    host_vars.write_text(
        "host_luxnix:\n"
        "  storage.operatorUnlocked.layout: '\"legacy-containers\"'\n"
    )
    with pytest.raises(migration.MigrationError) as stop:
        setup.target_spec(config_path, "gc-10")
    message, fix = str(stop.value), stop.value.fix
    assert "nothing was planned" in message
    assert "1. gc-10 is still set to legacy-containers" in message
    assert "2. gc-10 has no boot storage entry" in message
    assert str(host_vars) in fix and "autoconf:generate" in fix
    assert "product_uuid" in fix and "systems/x86_64-linux/gc-10/disks.nix" in fix
    assert setup.SELECTING_DOC in fix

    # Once the layout is selected, only the missing entry remains.
    host_vars.write_text(
        "host_luxnix:\n  storage.operatorUnlocked.layout: '\"boot-luks\"'\n"
    )
    with pytest.raises(migration.MigrationError, match="no boot storage entry;"):
        setup.target_spec(config_path, "gc-10")
    text = migration.explain_stop(stop.value)
    assert "retain its saved progress and backups" in text


def test_an_already_encrypted_host_without_a_plan_is_sent_to_inspection(
    monkeypatch, tmp_path
):
    from tests.autoconf_test_support import write_config

    config_path = write_config(tmp_path)
    monkeypatch.setattr(setup.socket, "gethostname", lambda: "gc-10.example")
    monkeypatch.setattr(setup, "live_root_is_luks2", lambda: True)
    for call in (setup.target_spec, lambda c, _host: setup.current_host(c)):
        with pytest.raises(migration.MigrationError, match="already LUKS2") as stop:
            call(config_path, "gc-10")
        assert "luxnix inspect gc-10" in stop.value.fix
        assert setup.REMOTE_UNLOCK_DOC in stop.value.fix
    # Another machine's disk says nothing about the named host.
    monkeypatch.setattr(setup.socket, "gethostname", lambda: "controller")
    with pytest.raises(migration.MigrationError, match="no boot storage entry"):
        setup.target_spec(config_path, "gc-10")


def test_live_root_detection_needs_a_luks2_parent_and_fails_closed(monkeypatch):
    def tree(parent):
        node = {"name": "cryptroot", "type": "crypt", "children": [parent]}
        return json.dumps({"blockdevices": [node]})

    outputs = {}
    monkeypatch.setattr(
        setup.subprocess,
        "run",
        lambda command, **k: SimpleNamespace(stdout=outputs[command[0]]),
    )
    outputs["findmnt"] = "/dev/mapper/cryptroot\n"
    outputs["lsblk"] = tree({"fstype": "crypto_LUKS", "fsver": "2"})
    assert LIVE_ROOT_CHECK()
    outputs["lsblk"] = tree({"fstype": "crypto_LUKS", "fsver": "1"})
    assert not LIVE_ROOT_CHECK()
    outputs["lsblk"] = json.dumps(
        {"blockdevices": [{"name": "nvme0n1p3", "type": "part", "fstype": "btrfs"}]}
    )
    assert not LIVE_ROOT_CHECK()
    outputs["lsblk"] = "not json"
    assert not LIVE_ROOT_CHECK()


def test_a_started_plan_survives_a_moved_checkout(monkeypatch, tmp_path):
    monkeypatch.setattr(migration, "private_path", lambda *a, **k: None)
    spec = {"host": "gc-09", "checkout": "/release"}
    monkeypatch.setattr(
        setup, "saved_plan", lambda state: {"spec": spec, "source": {"revision": "a"}}
    )
    monkeypatch.setattr(setup, "plan_has_started", lambda state: True)
    monkeypatch.setattr(setup, "stopped_before_any_change", lambda state: False)
    monkeypatch.setattr(
        migration, "source_identity", lambda p: pytest.fail("a started plan is kept")
    )
    setup.refresh_plan(tmp_path / "gc-09", dict(spec))


def test_surviving_conversion_blocks_writer_and_plan_replacement(
    install_environment, tmp_path
):
    root, plan, _ = install_environment
    ready = tmp_path / "child.pid"
    child_code = (
        "import os,sys,time; from pathlib import Path; "
        "Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
    )
    controller_code = """
import os, sys
from pathlib import Path
from lx_administration.storage import boot_migration as m, in_place
m.private_path = lambda *a, **k: None
m.os.geteuid = lambda: 0
original_fstat = os.fstat
def root_fstat(fd):
    values = list(original_fstat(fd)); values[4] = 0
    return os.stat_result(values)
m.os.fstat = root_fstat
m.INSTALL_LOCK = Path(sys.argv[1])
with m.installer_lock() as global_fd, m.locked_state(Path(sys.argv[2])) as state_fd:
    with in_place.operation_locks(global_fd, state_fd):
        in_place.run(sys.executable, '-c', sys.argv[4], sys.argv[3])
"""
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    controller = subprocess.Popen(
        [sys.executable, "-c", controller_code, str(migration.INSTALL_LOCK),
         str(root), str(ready), child_code]
    )
    child = None
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < deadline:
            assert controller.poll() is None
            time.sleep(0.01)
        assert ready.exists(), "conversion child did not start"
        child = int(ready.read_text())
        controller.kill()
        controller.wait(timeout=5)
        os.kill(child, 0)
        with pytest.raises(migration.MigrationError, match="Another installer"):
            with migration.installer_lock():
                pytest.fail("surviving child must retain machine serialization")
        with pytest.raises(migration.MigrationError, match="recovery location"):
            with migration.locked_state(root):
                pytest.fail("surviving child must block another state writer")
        with pytest.raises(migration.MigrationError, match="recovery location"):
            setup.refresh_plan(root, plan["spec"] | {"checkout": "/changed"})
        assert {p.name: p.read_bytes() for p in root.iterdir()} == before
        assert not list(root.parent.glob("state.superseded-*"))
    finally:
        if controller.poll() is None:
            controller.kill()
            controller.wait(timeout=5)
        if child is not None:
            os.kill(child, 15)


def fake_plan_build(monkeypatch, plan):
    config = plan["config"] | {
        "disks": {"root": plan["spec"]["disks"][0]["path"]},
        "in_place": {"root_fs_type": "btrfs", "arrays": [], "other_encrypted": []},
    }
    run = migration.run
    monkeypatch.setattr(migration, "source_identity", lambda _: {"revision": "new", "lock_sha256": "def"})
    monkeypatch.setattr(migration, "evaluate", lambda *a: config)
    monkeypatch.setattr(migration, "publish_source", lambda *a: None)
    monkeypatch.setattr(migration, "installer_environment", lambda: False)
    monkeypatch.setattr(migration, "run", lambda *a, **kw: config["closure"] if a[0] == "nix" else run(*a, **kw))


@pytest.mark.parametrize("failure", [None, "build", "exchange"])
def test_plan_update_is_atomic_and_reuses_settings(state, monkeypatch, failure):
    root, plan, progress = state
    setup.prepare(root)
    settings = root / "migration-settings.yml"
    settings.write_text("reviewed settings")
    progress["attestations"]["recovery"] = {"plan_id": plan["plan_id"]}
    migration.atomic_json(root / "progress.json", progress)
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    fake_plan_build(monkeypatch, plan)
    run = migration.run
    calls = []

    def checked(*args, **kwargs):
        calls.append(args[0])
        assert migration.load_plan(root) == plan
        check = subprocess.run(
            [sys.executable, "-c",
             "import fcntl,os,sys; "
             "fcntl.flock(os.open(sys.argv[1],os.O_RDONLY),"
             "fcntl.LOCK_EX|fcntl.LOCK_NB)",
             str(root.parent)], capture_output=True,
        )
        assert check.returncode != 0
        if args[0] == {"build": "nix", "exchange": "mv"}.get(failure):
            raise migration.MigrationError("failed")
        return run(*args, **kwargs)

    monkeypatch.setattr(migration, "run", checked)
    if failure:
        with pytest.raises(migration.MigrationError, match="failed"):
            setup.refresh_plan(root, plan["spec"])
        assert {p.name: p.read_bytes() for p in root.iterdir()} == before
        return
    setup.refresh_plan(root, plan["spec"])
    updated = migration.load_plan(root)
    assert updated["source"]["revision"] == "new"
    assert migration.load_progress(root, updated)["attestations"] == {}
    assert setup.load_journal(root, updated).phase == setup.Phase.PLANNED
    assert settings.read_text() == "reviewed settings"
    assert settings.stat().st_mode & 0o777 == 0o600
    previous, = (root.parent / ".plan-history").iterdir()
    assert {p.name: p.read_bytes() for p in previous.iterdir()} == before
    setup.refresh_plan(root, plan["spec"])
    assert calls == ["nix", "mv"]
    assert not list(root.parent.glob("*.superseded-*"))


@pytest.mark.parametrize("argv", [
    ["status"], ["next"], ["verify"], ["run"], ["advance"],
    ["recover", "--assessor", "reviewer"], ["setup-media"],
])
def test_inspection_preserves_plan_and_journals(state, monkeypatch, argv):
    root, plan, _ = state
    setup.prepare(root)
    # Make the saved source stale: inspection must not replace it as a repair.
    monkeypatch.setattr(migration, "source_identity", lambda p: {"revision": "new"})
    monkeypatch.setattr(setup, "current_host", lambda c: plan["spec"]["host"])
    monkeypatch.setattr(setup, "target_spec", lambda *a: (plan["spec"], root))
    monkeypatch.setattr(
        setup, "configured_target", lambda *a: pytest.fail("inspection replaced plan")
    )
    monkeypatch.setattr(
        migration, "verify_root_guard", lambda *a, **k: {"root": "encrypted"}
    )
    monkeypatch.setattr(
        "lx_administration.storage.recovery_media.setup", lambda *a, **k: None
    )
    before = {str(p.relative_to(root.parent)): p.read_bytes()
              for p in root.parent.rglob("*") if p.is_file()}
    try:
        setup.main(argv)
    except SystemExit as stop:
        assert stop.code == 1  # Stale evidence may stop an observation, never fix it.
    after = {str(p.relative_to(root.parent)): p.read_bytes()
             for p in root.parent.rglob("*") if p.is_file()}
    assert after == before


def test_plan_cli_uses_autoconf_without_spec_or_state(monkeypatch, capsys):
    from pathlib import Path

    calls = []
    spec, state = {"host": "gc-09"}, Path("/independent/gc-09")
    monkeypatch.setattr(
        "sys.argv", ["boot-storage-setup", "plan", "--host", "gc-09", "--json"]
    )
    monkeypatch.setattr(setup, "configured_target", lambda p, h: (spec, state))
    monkeypatch.setattr(migration, "plan_spec", lambda s, p: calls.append((s, p)))
    monkeypatch.setattr(migration, "publish_source", lambda *a: None)
    monkeypatch.setattr(setup, "prepare", lambda p: calls.append(p))
    monkeypatch.setattr(
        setup,
        "next_step",
        lambda p: setup.NextStep(
            action=setup.Action.ASSESS,
            host="gc-09",
            plan_id="test",
            reason="Recovery evidence required",
        ),
    )
    setup.main()
    assert calls == [(spec, state), state]
    assert json.loads(capsys.readouterr().out)["action"] == "assess"


def test_guidance_covers_all_existing_assessment_contracts():
    assert set(setup.guidance()) == migration.ALL_CHECKS
    assert all(setup.guidance().values())


HOST_SETTINGS = {
    "hardware_uuid": "12345678-1234-1234-1234-123456789abc",
    "root_encryption": "luks2",
    "installation": "in-place",
    "source_retention": "in-place",
    "disks": [
        {"path": "/dev/disk/by-id/test-disk", "serial": "s", "size_bytes": 1000}
    ],
}


def test_unset_admission_keeps_existing_plan_specs_unchanged():
    from lx_administration.autoconf.config import BootStorageHost

    host = BootStorageHost.model_validate(HOST_SETTINGS)
    assert "admission" not in host.model_dump(mode="json", exclude_none=True)
    strict = BootStorageHost.model_validate(
        HOST_SETTINGS
        | {"admission": {"backup": "restore-tested", "staged_boot": "required"}}
    ).model_dump(mode="json", exclude_none=True)
    # Unset fields carry their fleet defaults, so the spec is always complete.
    assert strict["admission"] == migration.ADMISSION_DEFAULTS | {
        "staged_boot": "required"
    }
    migration.validate_spec(strict | {"schema_version": 1, "host": "gc-06",
                                      "checkout": "/release"})  # fmt: skip
    with pytest.raises(ValidationError):
        BootStorageHost.model_validate(
            HOST_SETTINGS | {"admission": {"backup": "waived"}}
        )


def test_gc_06_requires_staged_boot():
    """Staged boot protects the restart path during in-place conversion."""
    config = Path(__file__).resolve().parents[1] / "autoconf/config.yml"
    raw = yaml.safe_load(config.read_text())
    hosts = (raw.get("boot_storage") or {}).get("hosts") or {}
    if "gc-06" in hosts:
        assert hosts["gc-06"]["admission"] == {"staged_boot": "required"}


@pytest.mark.parametrize(
    "selected",
    [None, "nixos-generation-25.conf", "luxnix-migration-gc-10-67372ff722c24ad6.conf",
     "luxnix-migration-gc-09-unverified.conf"],
)  # fmt: skip
def test_strict_host_refuses_conversion_outside_its_staged_entry(
    monkeypatch, selected
):
    from lx_administration.storage import migration_boot

    monkeypatch.setattr(migration_boot, "loader_variable", lambda name: selected)
    plan = {"spec": {"host": "gc-09", "admission": {"staged_boot": "required"}}}
    with pytest.raises(migration.MigrationError, match="staged migration boot"):
        setup.require_staged_boot(plan)
    # The fleet default stays advisory and never reads firmware variables.
    monkeypatch.setattr(
        migration_boot, "loader_variable", lambda name: pytest.fail("read")
    )
    setup.require_staged_boot({"spec": {"host": "gc-09"}})


def test_strict_host_converts_from_its_staged_entry(monkeypatch):
    from lx_administration.storage import migration_boot

    monkeypatch.setattr(
        migration_boot, "loader_variable", lambda name: HOLD["entry"]
    )
    setup.require_staged_boot(
        {"spec": {"host": "gc-09", "admission": {"staged_boot": "required"}}}
    )


def test_strict_host_stops_before_approval_and_any_disk_change(
    boot_hold, monkeypatch
):
    from lx_administration.storage import migration_boot

    root, _, _, calls, _ = boot_hold
    monkeypatch.setattr(
        migration, "admission",
        lambda spec: migration.ADMISSION_DEFAULTS | {"staged_boot": "required"},
    )  # fmt: skip
    monkeypatch.setattr(
        migration_boot, "loader_variable", lambda name: "nixos-generation-25.conf"
    )
    with pytest.raises(migration.MigrationError, match="staged migration boot"):
        setup.provision(root, apply=True)
    assert calls == []


def test_strict_host_refuses_when_the_boot_default_cannot_be_held(
    boot_hold, monkeypatch
):
    from lx_administration.storage import migration_boot

    root, _, _, calls, _ = boot_hold
    monkeypatch.setattr(
        migration, "admission",
        lambda spec: migration.ADMISSION_DEFAULTS | {"staged_boot": "required"},
    )  # fmt: skip
    monkeypatch.setattr(setup, "require_staged_boot", lambda plan: None)
    monkeypatch.setattr(
        migration_boot,
        "hold_for_migration",
        lambda host: calls.append(("hold", host)) or {"held": False},
    )
    with pytest.raises(migration.MigrationError, match="could not be held"):
        setup.provision(root, apply=True)
    assert "encrypt" not in calls


def test_status_remains_machine_readable(state, monkeypatch, capsys):
    root, plan, _ = state
    monkeypatch.setattr(
        "sys.argv", ["boot-storage-setup", "status", "--host", "gc-09", "--json"]
    )
    monkeypatch.setattr(setup, "configured_target", lambda *a: (plan["spec"], root))
    monkeypatch.setattr(migration, "status", lambda p: {"plan_id": plan["plan_id"]})
    setup.main()
    assert json.loads(capsys.readouterr().out) == {"plan_id": plan["plan_id"]}


def test_human_output_explains_recovery_and_exact_next_command(state, capsys):
    root, plan, _ = state
    step = setup.NextStep(
        action=setup.Action.ASSESS,
        host="gc-09",
        plan_id=plan["plan_id"],
        stage="recovery",
        reason="Operator review required",
        required_checks=["minimal_usb_booted"],
    )
    setup.show_step(step, root, Path("/reviewed/autoconf/config.yml"))
    output = capsys.readouterr().out
    assert "NixOS Minimal USB" in output
    assert "devenv shell luxnix storage review" in output
    assert str(root / "recovery-notes.txt") in output
    assert "Rerunning plan will not complete" in output
    assert "--apply" not in output


@pytest.mark.parametrize("answer", ["VERIFIED", "yes"])
def test_review_requires_explicit_checks_and_delegates_attestation(
    state, monkeypatch, answer
):
    root, plan, _ = state
    report = root / "notes.txt"
    report.write_text("Operator tested console and recorded the actual result.")
    step = setup.NextStep(
        action=setup.Action.ASSESS,
        host="gc-09",
        plan_id=plan["plan_id"],
        stage="recovery",
        reason="Operator review required",
        required_checks=["minimal_usb_booted"],
    )
    monkeypatch.setattr(setup, "next_step", lambda p: step)
    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    recorded = []
    monkeypatch.setattr(
        migration,
        "attest",
        lambda s, stage, evidence, assessor, **k: recorded.append(
            (stage, json.loads(evidence.read_text()), assessor)
        ),
    )
    if answer == "VERIFIED":
        setup.review(root, "operator", report)
        assert recorded[0][0] == "recovery"
        assert recorded[0][1]["checks"] == {"minimal_usb_booted": True}
        assert recorded[0][1]["artifacts"] == [str(report)]
        assert recorded[0][2] == "operator"
    else:
        with pytest.raises(migration.MigrationError, match="cancelled"):
            setup.review(root, "operator", report)
        assert not recorded and not list(root.glob("*-review-*.json"))


def test_review_rejects_piped_approval(state, monkeypatch):
    root, _, _ = state
    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: False)
    with pytest.raises(migration.MigrationError, match="interactive"):
        setup.review(root, "operator", root / "notes.txt")


@pytest.mark.parametrize("changed", [False, True])
def test_review_rejects_empty_or_changed_notes(state, monkeypatch, changed):
    root, plan, _ = state
    report = root / "notes.txt"
    report.write_text("actual initial notes" if changed else "")
    step = setup.NextStep(
        action=setup.Action.ASSESS,
        host="gc-09",
        plan_id=plan["plan_id"],
        stage="recovery",
        reason="Review required",
        required_checks=["minimal_usb_booted"],
    )
    monkeypatch.setattr(setup, "next_step", lambda p: step)
    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: True)

    def confirm(prompt):
        report.write_text("changed while reviewing")
        return "VERIFIED"

    monkeypatch.setattr("builtins.input", confirm)
    with pytest.raises(migration.MigrationError, match="changed|actual test results"):
        setup.review(root, "operator", report)
    assert not list(root.glob("*-review-*.json"))


@pytest.fixture
def workflow_environment(state, monkeypatch):
    from lx_administration.storage import recovery_media

    root, plan, _ = state
    calls = []
    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(recovery_media, "setup", lambda *a, **k: calls.append("media"))
    monkeypatch.setattr(migration, "plan_spec", lambda *a: calls.append("plan"))
    monkeypatch.setattr(migration, "source_identity", lambda _: plan["source"])
    # Publishing the plan's source has its own coverage in test_boot_migration.py.
    monkeypatch.setattr(migration, "publish_source", lambda *a: None)
    monkeypatch.setattr(setup, "prepare", lambda *a: calls.append("journal"))
    monkeypatch.setattr(setup, "show_step", lambda *a, **k: None)
    return root, plan, calls


def test_workflow_preview_never_prepares_or_reviews(workflow_environment, monkeypatch):
    root, plan, calls = workflow_environment
    monkeypatch.setattr(
        setup,
        "next_step",
        lambda p: setup.NextStep(
            action=setup.Action.ASSESS,
            host="gc-09",
            plan_id=plan["plan_id"],
            reason="review",
        ),
    )
    setup.run_workflow(plan["spec"], root, Path("/config"), apply=False)
    assert calls == []


@pytest.mark.parametrize("mode", ["disposable", "migration", "fresh", None])
def test_retired_mode_stops_before_recovery_discovery(
    workflow_environment, monkeypatch, mode
):
    from lx_administration.storage import recovery_media
    root, plan, calls = workflow_environment
    spec = plan["spec"] | {"installation": mode}
    monkeypatch.setattr(recovery_media, "setup",
                        lambda *a, **k: pytest.fail("must reject before discovery"))
    with pytest.raises(migration.MigrationError, match="Only in-place"):
        setup.run_workflow(spec, root / "not-created", Path("/config"), apply=False)
    assert not (root / "not-created").exists()
    assert calls == []


@pytest.mark.parametrize(
    "action",
    [
        setup.Action.PROVISION,
        setup.Action.RECOVER,
        setup.Action.PREPARE_ACCESS,
        setup.Action.INSTALL,
    ],
)
def test_installer_guidance_uses_native_python_not_devenv(
    state, capsys, action, monkeypatch
):
    root, plan, _ = state
    step = setup.NextStep(
        action=action,
        host="gc-09",
        plan_id=plan["plan_id"],
        reason="Installer required",
    )
    monkeypatch.setattr(migration, "installer_environment", lambda: True)
    setup.show_step(step, root, Path("/reviewed/config.yml"))
    output = capsys.readouterr().out
    assert "python -m lx_administration.storage.boot_setup" in output
    assert "--config /reviewed/config.yml" in output
    next_action = (
        "luxnix-migration recover" if action == setup.Action.RECOVER
        else "luxnix-migration run --apply"
    )
    assert next_action in output
    assert "Do not guess or mark it VERIFIED" in output


def test_live_run_uses_the_same_backup_guide_then_hands_off(
    workflow_environment, monkeypatch, capsys
):
    from lx_administration.storage import boot_guide

    root, plan, calls = workflow_environment
    step = setup.NextStep(
        action=setup.Action.ASSESS,
        host="gc-09",
        plan_id=plan["plan_id"],
        reason="review",
        stage="recovery",
    )
    monkeypatch.setattr(setup, "next_step", lambda p: step)

    def reviewed(spec, state, custody):
        assert spec == plan["spec"] and state == root and custody is None
        calls.append("guide")
        step.action = setup.Action.PROVISION
        step.stage = None

    monkeypatch.setattr(boot_guide, "recovery_stage", reviewed)
    setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)
    assert calls == ["media", "plan", "journal", "guide"]
    output = capsys.readouterr().out
    assert "migration-boot prepare --allow-unverified-boot --apply" in output


@pytest.mark.parametrize(
    "action", [setup.Action.RECOVER, setup.Action.INSTALL_RECOVERY]
)
def test_workflow_never_retries_interrupted_writes(
    workflow_environment, monkeypatch, action
):
    root, plan, calls = workflow_environment
    monkeypatch.setattr(
        setup,
        "next_step",
        lambda p: setup.NextStep(
            action=action, host="gc-09", plan_id=plan["plan_id"], reason="interrupted"
        ),
    )
    monkeypatch.setattr(setup, "advance", lambda *a, **k: pytest.fail("must not retry"))
    setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)
    assert calls == ["media", "plan", "journal"]


def test_workflow_installs_then_stops_for_physical_boot(
    workflow_environment, monkeypatch, capsys
):
    root, plan, calls = workflow_environment
    monkeypatch.setattr(
        setup,
        "next_step",
        lambda p: setup.NextStep(
            action=setup.Action.INSTALL,
            host="gc-09",
            plan_id=plan["plan_id"],
            reason="ready",
        ),
    )
    monkeypatch.setattr(setup.os, "geteuid", lambda: 0)
    monkeypatch.setattr(migration, "mount_record", lambda p: {"fstype": "tmpfs"})
    monkeypatch.setattr(setup, "advance", lambda *a, **k: calls.append("install"))
    setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)
    assert calls[-1] == "install"
    assert "Shut down the temporary migration system" in capsys.readouterr().out


def test_current_host_matches_hostname_or_unique_installer_hardware(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace

    settings = SimpleNamespace(hardware_uuid="known-hardware")
    monkeypatch.setattr(
        setup.AutoconfConfig,
        "load",
        lambda p: SimpleNamespace(
            boot_storage=SimpleNamespace(hosts={"gc-09": settings})
        ),
    )
    monkeypatch.setattr(setup.socket, "gethostname", lambda: "gc-09")
    assert setup.current_host(Path("/config")) == "gc-09"
    hardware = tmp_path / "uuid"
    hardware.write_text("known-hardware")
    monkeypatch.setattr(migration, "DMI_UUID", hardware)
    monkeypatch.setattr(setup.socket, "gethostname", lambda: "nixos")
    assert setup.current_host(Path("/config")) == "gc-09"
    hardware.write_text("unknown-hardware")
    with pytest.raises(migration.MigrationError, match="exactly one"):
        setup.current_host(Path("/config"))


def test_workflow_orders_provision_access_and_install(
    workflow_environment, monkeypatch
):
    root, plan, calls = workflow_environment
    stages = [setup.Action.PROVISION, setup.Action.PREPARE_ACCESS, setup.Action.INSTALL]
    index = [0]
    monkeypatch.setattr(
        setup,
        "next_step",
        lambda p: setup.NextStep(
            action=stages[index[0]],
            stage="prepared" if index[0] == 1 else None,
            host="gc-09",
            plan_id=plan["plan_id"],
            reason="ready",
        ),
    )
    monkeypatch.setattr(migration, "installer_environment", lambda: True)

    def advance(*args, **kwargs):
        calls.append(stages[index[0]].value)
        index[0] += 1

    monkeypatch.setattr(setup, "advance", advance)
    monkeypatch.setattr(
        setup, "review", lambda *a: pytest.fail("the review is automatic")
    )
    setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)
    assert calls == ["media", "provision", "prepare-access", "install"]


def test_installer_run_pauses_before_writes_when_recovery_review_is_pending(
    workflow_environment, monkeypatch, capsys
):
    root, plan, calls = workflow_environment
    monkeypatch.setattr(migration, "installer_environment", lambda: True)
    monkeypatch.setattr(
        setup, "next_step", lambda _: setup.NextStep(
            action=setup.Action.ASSESS,
            stage="recovery",
            host=plan["spec"]["host"],
            plan_id=plan["plan_id"],
            reason="review",
        ),
    )
    monkeypatch.setattr(
        setup, "write_notes", lambda _: pytest.fail("must exit for review")
    )
    monkeypatch.setattr(setup, "advance", lambda *a, **k: pytest.fail("must not write"))
    setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)
    assert calls == ["media"]
    assert "Recovery review is pending" in capsys.readouterr().out


def test_completed_install_rerun_in_ram_only_shows_normal_boot(
    workflow_environment, monkeypatch, capsys
):
    root, plan, calls = workflow_environment
    monkeypatch.setattr(migration, "installer_environment", lambda: True)
    monkeypatch.setattr(setup, "next_step", lambda _: setup.NextStep(
        action=setup.Action.ACCEPT, stage="acceptance", host=plan["spec"]["host"],
        plan_id=plan["plan_id"], reason="accepted",
    ))
    monkeypatch.setattr(
        setup, "accept_installed", lambda _: pytest.fail("still in RAM")
    )
    setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)
    assert calls == ["media"]
    assert "Installation already finished" in capsys.readouterr().out


def test_prepared_target_reopens_after_restart(state, monkeypatch):
    from contextlib import nullcontext

    root, plan, _ = state
    from lx_administration.storage import boot_password, in_place

    records = {
        "/": {"uuid": "root-uuid", "fsroot": "/", "source": "/dev/mapper/cryptroot"},
        "/boot": {"uuid": "boot-uuid", "fsroot": "/", "source": "/dev/boot"},
    }
    record = setup.Journal.model_construct(
        plan_id=plan["plan_id"], phase=setup.Phase.COMPLETE,
        mounts={
            name: setup.MountIdentity.model_validate(v) for name, v in records.items()
        },
    )
    plan["config"]["in_place"] = {"root_device": "/dev/saved", "swap_partitions": ["/dev/swap"]}
    plan["config"]["crypttab"] = "cryptswap /dev/swap /etc/luks-keys/cryptswap.key luks"
    plan["config"]["mounts"] = {}
    calls = []
    monkeypatch.setattr(setup, "load_journal", lambda *a: record)
    monkeypatch.setattr(migration, "load_plan", lambda _: plan)
    monkeypatch.setattr(migration, "installer_environment", lambda: True)
    monkeypatch.setattr(setup.os.path, "ismount", lambda _: False)
    monkeypatch.setattr(setup.Path, "iterdir", lambda _: iter(()))
    monkeypatch.setattr(migration, "installer_lock", lambda: nullcontext(1))
    monkeypatch.setattr(migration, "check_gates", lambda *a: {1})
    monkeypatch.setattr(migration, "verify_independent_state", lambda *a: None)
    monkeypatch.setattr(migration, "verify_unmounted_targets", lambda *a: None)
    monkeypatch.setattr(migration, "device_disks", lambda _: {1})
    monkeypatch.setattr(migration, "verify_layout", lambda *a: records)
    monkeypatch.setattr(boot_password, "secret", lambda _: b"test-passphrase")
    monkeypatch.setattr(in_place, "open_root", lambda device, _: calls.append(device))
    monkeypatch.setattr(in_place, "filesystem_uuid", lambda _: "root-uuid")
    monkeypatch.setattr(in_place, "mount_target", lambda *a: calls.append("mount"))
    monkeypatch.setattr(in_place, "prepare_swap", lambda device, root, *, approved_kind: calls.append(device))
    assert setup.prepared_mounts(root) == records
    assert calls == ["/dev/saved", "mount", "/dev/swap"]


@pytest.mark.parametrize("required", [False, True])
def test_final_review_respects_advisory_storage_check(monkeypatch, capsys, required):
    check = "luxnix-storage-check-nginx.service"

    def run(argv, **kwargs):
        if argv[1] == "list-units":
            output = f"{check} loaded failed failed Storage check\n"
        else:
            assert argv[-1] == "nginx.service"
            output = f"Wants={check}\nRequires={check if required else ''}\n"
        return subprocess.CompletedProcess(argv, 0, stdout=output)

    monkeypatch.setattr(setup.subprocess, "run", run)
    findings = setup.acceptance_findings({"config": {"mounts": {}, "crypttab": ""}})
    assert findings == ([f"failed unit: {check}"] if required else [])
    assert ("Storage warning" in capsys.readouterr().err) is not required


def test_install_retry_reuses_current_review(state, monkeypatch, capsys):
    root, plan, _ = state
    step = setup.NextStep(
        action=setup.Action.INSTALL_RECOVERY,
        host=plan["spec"]["host"],
        plan_id=plan["plan_id"],
        reason="interrupted",
        stage="install-recovery",
    )
    checked = []
    monkeypatch.setattr(
        migration, "check_attestation", lambda stage, *a: checked.append(stage)
    )
    monkeypatch.setattr(setup, "write_notes", lambda _: pytest.fail("already reviewed"))
    assert setup.review_install_retry(root, step)
    assert checked == ["prepared", "install-recovery"]
    assert "Using the saved review" in capsys.readouterr().out


def test_retry_hint_omits_only_the_host_injected_by_ram_launcher(monkeypatch):
    argv = ["run", "--apply", "--retry-install", "--host", "gc-06"]
    monkeypatch.setattr(migration, "installer_environment", lambda: True)
    assert setup.retry_command("run", argv).endswith(f"`{setup.INSTALL_RETRY}`")
    assert setup.retry_command("next", ["next"]).endswith("`luxnix-migration next`")
    monkeypatch.setattr(migration, "installer_environment", lambda: False)
    assert setup.retry_command("run", argv).endswith("--retry-install --host gc-06`")


def test_retry_install_flag_cannot_start_encryption(workflow_environment, monkeypatch):
    root, plan, calls = workflow_environment
    monkeypatch.setattr(migration, "installer_environment", lambda: True)
    monkeypatch.setattr(setup, "next_step", lambda _: setup.NextStep(
        action=setup.Action.PROVISION, host=plan["spec"]["host"],
        plan_id=plan["plan_id"], reason="ready",
    ))
    monkeypatch.setattr(setup, "advance", lambda *a, **k: pytest.fail("must not write"))
    with pytest.raises(migration.MigrationError, match="no interrupted installation"):
        setup.run_workflow(
            plan["spec"], root, Path("/config"), apply=True, retry_install=True
        )
    assert calls == ["media"]


def test_workflow_apply_requires_terminal_before_media(
    workflow_environment, monkeypatch
):
    root, plan, calls = workflow_environment
    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: False)
    with pytest.raises(migration.MigrationError, match="interactive terminal"):
        setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)
    assert calls == []


@pytest.mark.parametrize("mode", ["fresh", "disposable", "migration", None])
@pytest.mark.parametrize("action", ["prepare", "provision", "next_step"])
def test_saved_destructive_plan_cannot_reach_execution(
    state, monkeypatch, mode, action
):
    root, plan, progress = state
    plan["spec"].update(installation=mode, source_retention="old-disks")
    if mode is None:
        del plan["spec"]["installation"]
    else:
        plan["spec"]["source_retention"] = {
            "fresh": "new-disks", "disposable": "discard-approved",
            "migration": "old-disks"
        }[mode]
    plan["plan_id"] = migration.digest(
        {k: v for k, v in plan.items() if k != "plan_id"}
    )
    progress["plan_id"] = plan["plan_id"]
    migration.atomic_json(root / "plan.json", plan)
    migration.atomic_json(root / "progress.json", progress)
    from contextlib import nullcontext
    monkeypatch.setattr(migration, "installer_lock", lambda: nullcontext(1))
    monkeypatch.setattr(migration, "verify_source",
                        lambda *a: pytest.fail("must reject before execution checks"))
    with pytest.raises(migration.MigrationError, match="Only in-place"):
        getattr(setup, action)(root)
    assert not (root / "provision.json").exists()


@pytest.mark.parametrize("mode", ["fresh", "disposable", "migration"])
def test_autoconf_and_cli_reject_destructive_modes(state, monkeypatch, mode):
    from lx_administration.autoconf.config import BootStorageHost
    _, plan, _ = state
    fields = {k: plan["spec"][k] for k in BootStorageHost.model_fields
              if k in plan["spec"]}
    fields.update(root_encryption="luks2", installation=mode)
    with pytest.raises(ValidationError):
        BootStorageHost.model_validate(fields)
    monkeypatch.setattr(setup.sys, "argv", [
        "boot-storage-setup", "observe", "--checkout", "/nonexistent",
        "--host", "gc-09", "--installation", mode, "--source-retention", "in-place",
    ])
    with pytest.raises(SystemExit) as failure:
        setup.main()
    assert failure.value.code == 2


@pytest.mark.parametrize("failure", [RuntimeError("interrupted"), KeyboardInterrupt()])
def test_interrupted_conversion_preserves_journal_and_resumes(
    environment, monkeypatch, failure
):
    from lx_administration.storage import in_place
    root, plan, _, calls, _ = environment
    original = in_place.convert
    def fail(*a, **kw):
        assert setup.load_journal(root, plan).phase == setup.Phase.RUNNING
        raise failure
    monkeypatch.setattr(in_place, "convert", fail)
    with pytest.raises(type(failure)):
        setup.provision(root, apply=True)
    assert setup.load_journal(root, plan).phase == setup.Phase.INTERRUPTED
    assert setup.next_step(root).action == setup.Action.PROVISION
    monkeypatch.setattr(in_place, "root_state", lambda *a: in_place.ENCRYPTING)
    monkeypatch.setattr(in_place, "convert", original)
    setup.provision(root, apply=True)
    assert calls == ["confirm", "confirm", "encrypt"]
    assert setup.load_journal(root, plan).phase == setup.Phase.COMPLETE


def test_output_says_a_plan_is_not_encryption_and_shows_progress(
    state, capsys, monkeypatch
):
    root, _, _ = state

    def missing(state):
        raise migration.MigrationError("run preflight first")

    monkeypatch.setattr(setup.migration, "require_preflight", missing)
    step = setup.next_step(root)
    assert step.action == setup.Action.ASSESS and step.stage == "recovery"
    setup.show_step(step, root, Path("/config.yml"))
    output = capsys.readouterr().out
    assert "Saved plan:" in output
    assert "A saved plan is not proof of encryption" in output
    assert "First prove the required secrets survive" in output
    assert "Do this next: run devenv shell luxnix migrate" in output


def test_passed_preflight_is_shown_as_done(state, capsys, monkeypatch):
    root, _, _ = state
    monkeypatch.setattr(setup.migration, "require_preflight", lambda state: None)
    setup.show_step(setup.next_step(root), root, Path("/config.yml"))
    output = capsys.readouterr().out
    assert "Secret preflight has passed" in output
    assert "First prove" not in output


def test_success_keeps_json_output_parseable(capsys):
    setup.success("done")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "SUCCESS: done" in captured.err


def test_installer_continues_the_saved_plan_without_replanning(
    workflow_environment, monkeypatch
):
    root, plan, calls = workflow_environment
    monkeypatch.setattr(migration, "installer_environment", lambda: True)
    monkeypatch.setattr(setup, "drive", lambda state, config: calls.append("drive"))
    setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)
    assert calls == ["media", "drive"]
    (root / "plan.json").unlink()
    with pytest.raises(migration.MigrationError, match="No saved plan"):
        setup.run_workflow(plan["spec"], root, Path("/config"), apply=True)


def power_supplies(tmp_path, monkeypatch, **supplies):
    for name, (kind, online) in supplies.items():
        supply = tmp_path / "power_supply" / name
        supply.mkdir(parents=True)
        (supply / "type").write_text(kind + "\n")
        if online is not None:
            (supply / "online").write_text(f"{online}\n")
    monkeypatch.setattr(setup, "POWER_SUPPLIES", tmp_path / "power_supply")


@pytest.mark.parametrize(
    ("supplies", "refused"),
    [
        ({}, False),
        ({"BAT0": ("Battery", None), "AC": ("Mains", 1)}, False),
        ({"BAT0": ("Battery", None), "ucsi": ("USB", 1)}, False),
        ({"BAT0": ("Battery", None), "AC": ("Mains", 0)}, True),
        ({"BAT0": ("Battery", None)}, True),
        ({"AC": ("Mains", 0)}, False),
    ],
)
def test_conversion_needs_mains_power_on_battery_machines(
    tmp_path, monkeypatch, supplies, refused
):
    power_supplies(tmp_path, monkeypatch, **supplies)
    if refused:
        with pytest.raises(migration.MigrationError, match="runs on battery"):
            setup.require_mains_power()
    else:
        setup.require_mains_power()


def test_battery_refusal_comes_before_confirmation(environment, monkeypatch):
    root, plan, _, calls, _ = environment

    def battery():
        raise migration.MigrationError("This machine runs on battery")

    monkeypatch.setattr(setup, "require_mains_power", battery)
    with pytest.raises(migration.MigrationError, match="battery"):
        setup.provision(root, apply=True)
    assert calls == []
    assert setup.load_journal(root, plan).phase == setup.Phase.PLANNED


def test_converted_header_is_backed_up_and_recorded(state, monkeypatch, capsys):
    from lx_administration.storage import boot_password
    from lx_administration.storage import migration_lifecycle as lifecycle

    root, plan, _ = state
    backups = []

    def backup(device, state, prefix):
        path = state / (prefix + "x") / "luks.header"
        path.parent.mkdir()
        path.write_bytes(b"header")
        backups.append((device, prefix))
        return path

    monkeypatch.setattr(boot_password, "backup_header", backup)
    setup.keep_header_backup(root, plan, "/dev/test1")
    assert backups == [("/dev/test1", "header-after-conversion-")]
    record = lifecycle.load(root, plan["plan_id"])["evidence"]["luks_header_backup"]
    assert record["path"].endswith("luks.header") and len(record["sha256"]) == 64
    assert "Copy it into encrypted custody" in capsys.readouterr().out


def test_failed_header_backup_warns_but_never_undoes_the_conversion(
    state, monkeypatch, capsys
):
    from lx_administration.storage import boot_password

    root, plan, _ = state

    def fail(*a):
        raise ValueError("LUKS header backup failed")

    monkeypatch.setattr(boot_password, "backup_header", fail)
    setup.keep_header_backup(root, plan, "/dev/test1")
    assert "WARNING: no LUKS header backup was saved" in capsys.readouterr().out


def test_disk_inspection_keeps_partitions_nested_under_the_disk(monkeypatch):
    """util-linux 2.42 prints a flat list unless the tree column is named."""
    seen = []
    tree = {
        "blockdevices": [
            {
                "path": "/dev/nvme0n1", "type": "disk", "serial": "s", "size": 10,
                "fstype": None, "uuid": None, "mountpoints": [None],
                "children": [
                    {
                        "path": "/dev/nvme0n1p2", "type": "part", "serial": None,
                        "size": 9, "fstype": "btrfs", "uuid": "u",
                        "mountpoints": ["/"],
                    }
                ],
            }
        ]
    }

    def run(*args, **kwargs):
        seen.append(args)
        return json.dumps(tree)

    monkeypatch.setattr(migration, "run", run)
    disk = setup.inspect_disk("/dev/disk/by-id/test")
    assert "--tree=PATH" in seen[0]
    assert [child.path for child in disk.children] == ["/dev/nvme0n1p2"]


@pytest.mark.parametrize(
    "kind,phase,replaced",
    [
        ("btrfs", setup.Phase.INTERRUPTED, True),
        ("btrfs", setup.Phase.RUNNING, True),
        ("crypto_LUKS", setup.Phase.INTERRUPTED, False),
        ("btrfs", setup.Phase.PLANNED, True),
    ],
)
def test_run_stopped_before_any_disk_change_does_not_pin_the_old_source(
    environment, monkeypatch, capsys, kind, phase, replaced
):
    """Only a still-plaintext target lets a newer checkout replace the plan."""
    root, plan, *_ = environment
    before = [] if phase == setup.Phase.PLANNED else setup.snapshot_disks(plan)
    setup.save_journal(
        root, setup.Journal(plan_id=plan["plan_id"], phase=phase, before=before)
    )
    commands = []

    def privileged(*command):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout=f"{kind}\n".encode())

    monkeypatch.setattr(secret_preflight, "privileged", privileged)
    fake_plan_build(monkeypatch, plan)
    setup.refresh_plan(root, plan["spec"])
    assert (migration.load_plan(root)["plan_id"] != plan["plan_id"]) == replaced
    probed = [c for c in commands if c[:2] == ("blkid", "-p")]
    # An unstarted plan needs no probe; an attempted one is judged by the disk.
    assert bool(probed) == (phase != setup.Phase.PLANNED)
    if probed and replaced:
        assert "stopped before any disk change" in capsys.readouterr().err


def test_acceptance_lists_every_observable_failure(monkeypatch):
    plan = {"config": {
        "mounts": {"/": {"fsType": "btrfs"}, "/tmp": {"fsType": "tmpfs"},
                   "/data": {"fsType": "btrfs"}},
        "crypttab": "data /dev/disk/by-partlabel/data /etc/luks-keys/data.key luks\n",
    }}  # fmt: skip
    monkeypatch.setattr(setup.os.path, "ismount", lambda path: path == "/")
    monkeypatch.setattr(setup.Path, "exists", lambda self: False)
    monkeypatch.setattr(
        setup.subprocess, "run",
        lambda *a, **k: setup.subprocess.CompletedProcess(
            a, 0, stdout="nginx.service loaded failed failed nginx\n"),
    )  # fmt: skip
    assert setup.acceptance_findings(plan) == [
        "/data is not mounted",
        "encrypted volume data is not unlocked",
        "failed unit: nginx.service",
    ]


def test_acceptance_passes_without_questions_on_a_healthy_boot(state, monkeypatch):
    root, plan, _ = state
    step = setup.NextStep(
        action=setup.Action.ACCEPT, host="gc-09", plan_id=plan["plan_id"],
        stage="acceptance", reason="accept", required_checks=[],
    )  # fmt: skip
    monkeypatch.setattr(setup, "next_step", lambda p: step)
    monkeypatch.setattr(migration, "verify_booted", lambda plan: None)
    monkeypatch.setattr(setup, "acceptance_findings", lambda plan: [])
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked a question"))
    recorded = []
    monkeypatch.setattr(
        migration, "attest",
        lambda s, stage, evidence, assessor, *, kind: recorded.append((stage, kind)),
    )  # fmt: skip
    setup.accept_installed(root)
    assert recorded == [("acceptance", "automated-check")]


def test_acceptance_refuses_failures_before_recording(state, monkeypatch):
    root, plan, _ = state
    step = setup.NextStep(
        action=setup.Action.ACCEPT, host="gc-09", plan_id=plan["plan_id"],
        stage="acceptance", reason="accept", required_checks=[],
    )  # fmt: skip
    monkeypatch.setattr(setup, "next_step", lambda p: step)
    monkeypatch.setattr(migration, "verify_booted", lambda plan: None)
    monkeypatch.setattr(setup, "acceptance_findings", lambda plan: ["failed unit: x"])
    monkeypatch.setattr(migration, "attest", lambda *a, **k: pytest.fail("recorded"))
    with pytest.raises(migration.MigrationError, match="failed unit: x"):
        setup.accept_installed(root)


def test_swap_runs_only_after_conversion_and_before_completion(environment, monkeypatch, tmp_path):
    from lx_administration.storage import in_place

    root, plan, _, calls, _ = environment
    device = str(tmp_path / "swap")
    Path(device).touch()
    plan["config"]["in_place"]["swap_partitions"] = [device]
    plan["config"]["crypttab"] = f"cryptswap {device} /etc/luks-keys/cryptswap.key luks"
    monkeypatch.setattr(migration, "load_plan", lambda _: plan)
    monkeypatch.setattr(in_place, "swap_kind", lambda _: "swap")
    convert = in_place.convert

    def convert_root(layout, *args, **kwargs):
        assert not layout["swap_partitions"]
        return convert(layout, *args, **kwargs)

    def prepare_swap(path, target, *, approved_kind):
        assert setup.load_journal(root, plan).phase == setup.Phase.RUNNING
        calls.append((path, target, approved_kind))

    monkeypatch.setattr(in_place, "convert", convert_root)
    monkeypatch.setattr(in_place, "prepare_swap", prepare_swap)
    setup.provision(root)
    assert not calls
    setup.provision(root, apply=True)
    setup.provision(root, apply=True)
    assert calls == ["confirm", "encrypt", (device, Path("/mnt"), "swap")]


@pytest.mark.parametrize("absent", [True, False])
def test_optional_swap_unavailable_does_not_block_root(environment, monkeypatch, tmp_path, absent):
    from lx_administration.storage import in_place

    root, plan, _, calls, _ = environment
    device = tmp_path / "swap"
    if not absent:
        device.touch()
    config = plan["config"]
    config["optional_swap"] = True
    config["in_place"]["swap_partitions"] = [str(device)]
    config["crypttab"] = f"cryptswap {device} /etc/luks-keys/cryptswap.key luks,nofail"
    monkeypatch.setattr(migration, "load_plan", lambda _: plan)
    monkeypatch.setattr(in_place, "swap_kind", lambda _: "crypto_LUKS")
    exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda p: p.name != "cryptswap.key" and exists(p))
    monkeypatch.setattr(in_place, "prepare_swap", lambda *a, **k: pytest.fail("no swap writes"))
    setup.provision(root, apply=True)
    assert setup.load_journal(root, plan).phase == setup.Phase.COMPLETE
    assert calls == ["confirm", "encrypt"]


def test_acceptance_warns_only_for_optional_swap(monkeypatch, capsys):
    config = {
        "mounts": {}, "optional_swap": True, "in_place": {"swap_partitions": ["/dev/swap"]},
        "crypttab": "cryptswap /dev/swap /etc/luks-keys/cryptswap.key luks,nofail",
    }
    monkeypatch.setattr(setup.Path, "exists", lambda p: False)
    monkeypatch.setattr(setup, "storage_check_is_advisory", lambda _: False)
    failed = "dev-mapper-cryptswap.swap\nsystemd-cryptsetup@cryptswap.service\napp.service\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=failed))
    assert setup.acceptance_findings({"config": config}) == ["failed unit: app.service"]
    assert "cryptswap" in capsys.readouterr().err


def test_verify_reports_unlock_settings_after_root_verification(state, monkeypatch, capsys):
    from lx_administration.storage import generation_check

    root, plan, _ = state
    calls = []
    monkeypatch.setattr(setup.os.path, "ismount", lambda path: path == "/mnt")
    monkeypatch.setattr(migration, "verify_root_guard", lambda *a, **k: {"partition": "/dev/test1"})
    monkeypatch.setattr(generation_check, "report", lambda p, path: calls.append((p["plan_id"], path)))
    setup.verify_hardware(root)
    assert calls == [(plan["plan_id"], Path("/mnt"))]
    setup.show_target(plan["spec"], stream=sys.stdout)
    assert "matching LUKS2 initrd" in capsys.readouterr().out
