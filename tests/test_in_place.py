"""In-place encryption refuses anything risky before it touches the disk.

The conversion runs on a real disk in nixtest/in_place_encryption_vm_test.
"""

from contextlib import nullcontext
import json
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from lx_administration.storage import boot_migration as migration
from lx_administration.storage import boot_password
from lx_administration.storage import boot_setup as setup
from lx_administration.storage import in_place, boot


def test_conversion_child_keeps_operation_lock_after_controller_is_killed(tmp_path):
    lock = tmp_path / "operation.lock"
    ready = tmp_path / "child.pid"
    child_code = (
        "import os,sys,time; from pathlib import Path; "
        "Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
    )
    controller_code = """
import fcntl, sys
from pathlib import Path
from lx_administration.storage import in_place
with Path(sys.argv[1]).open('a+') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    with in_place.operation_locks(lock.fileno()):
        in_place.run(sys.executable, '-c', sys.argv[3], sys.argv[2])
"""
    controller = subprocess.Popen(
        [sys.executable, "-c", controller_code, str(lock), str(ready), child_code]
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
        with lock.open("r+") as writer:
            with pytest.raises(BlockingIOError):
                fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        if controller.poll() is None:
            controller.kill()
            controller.wait(timeout=5)
        if child is not None:
            os.kill(child, 15)


def test_failed_command_reports_partial_modification(tmp_path):
    target = tmp_path / "target"
    with pytest.raises(
        in_place.InPlaceError, match="may be partially modified"
    ) as stop:
        in_place.run(
            sys.executable,
            "-c",
            "import sys; from pathlib import Path; "
            "Path(sys.argv[1]).write_text('partial'); sys.exit(1)",
            str(target),
        )
    assert target.read_text() == "partial"
    assert "left as it is" not in str(stop.value)
    assert "Preserve the journal" in str(stop.value)


@pytest.mark.parametrize(
    "value",
    [b"short", b"has-a-hyphen12", b"contains yz letter", "pässphrase1234".encode()],
)
def test_passphrase_that_could_differ_at_the_boot_prompt_is_refused(value):
    with pytest.raises(in_place.InPlaceError):
        in_place.check_passphrase(value)


def test_layout_safe_passphrase_is_accepted():
    in_place.check_passphrase(b"correct horse battle 42")


def layout(**changes):
    return {
        "root_fs_type": "btrfs",
        "arrays": [],
        "other_encrypted": [],
        "containers": [{"name": "luxnix-secrets"}],
        "binds": {},
        "swap_partitions": [],
        "root_device": "/dev/disk/by-partlabel/nixos_root",
    } | changes


def test_supported_layout_is_accepted():
    migration.validate_in_place({"in_place": layout()})


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"root_fs_type": "ext4"}, "Btrfs root only"),
        ({"arrays": ["data"]}, "cannot convert"),
        ({"other_encrypted": ["luxnix-data"]}, "cannot convert"),
    ],
)
def test_layout_that_would_break_is_refused_at_planning(changes, message):
    with pytest.raises(migration.MigrationError, match=message):
        migration.validate_in_place({"in_place": layout(**changes)})


def spec(**changes):
    return {
        "schema_version": 1,
        "host": "gc-09",
        "checkout": "/home/admin/release",
        "hardware_uuid": "12345678-1234-1234-1234-123456789abc",
        "installation": "in-place",
        "source_retention": "in-place",
        "root_encryption": "luks2",
        "disks": [{"path": "/dev/disk/by-id/test", "serial": "s", "size_bytes": 1000}],
    } | changes


def test_in_place_requires_its_own_retention():
    migration.validate_spec(spec())
    with pytest.raises(migration.MigrationError, match="In-place requires"):
        migration.validate_spec(spec(source_retention="discard-approved"))


def test_in_place_skips_restore_stages_and_requires_backup_notice():
    plan = {"spec": spec()}
    assert migration.stage_order(plan) == ("recovery", "prepared")
    # Nothing is asked by default; strict per-host admission adds checks.
    checks = migration.required_checks("recovery", plan)
    assert checks == set()
    assert migration.required_checks("prepared", plan) == set()
    assert migration.required_checks("acceptance", plan) == set()


def test_operator_is_told_to_back_up_and_nothing_says_erase(capsys):
    setup.show_target(spec())
    output = capsys.readouterr().out
    assert "Hardware failure can damage data" in output
    assert "Keep existing data. Encryption changes the selected disk in place." in output
    assert "erases" not in output


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/var/lib/secrets.luks", "root/var/lib/secrets.luks"),
        ("/home/admin/x", "home/admin/x"),
    ],
)
def test_container_path_is_found_below_its_subvolume(path, expected):
    mounts = {
        "/": {"options": ["subvol=root"]},
        "/home": {"options": ["subvol=home"]},
    }
    assert in_place.subvolume_path(mounts, path) == expected


def test_consolidation_publishes_a_compared_copy_and_keeps_old_content(tmp_path):
    source = tmp_path / "container/managed-secrets"
    source.mkdir(parents=True)
    (source / "salt").write_text("host-issued")
    source.chmod(0o750)
    destination = tmp_path / "root/etc/secrets/vault"
    destination.mkdir(parents=True)
    (destination / "stale").write_text("from the old root")
    marker = tmp_path / "root/state/etc__secrets__vault"
    in_place.consolidate_target(source, destination, marker)
    assert (destination / "salt").read_text() == "host-issued"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o750
    aside = destination.with_name("vault.pre-consolidation")
    assert (aside / "stale").read_text() == "from the old root"
    assert not destination.with_name("vault.consolidating").exists()
    assert marker.exists()
    assert (source / "salt").read_text() == "host-issued"


@pytest.mark.parametrize("after_publish", [False, True])
def test_resume_publication_without_recopy(tmp_path, monkeypatch, after_publish):
    source, destination, marker = (
        tmp_path / name for name in ("src", "dst", "state/dst")
    )
    source.mkdir()
    destination.mkdir()
    (source / "record").write_text("new")
    (destination / "record").write_text("old")
    rename = os.rename

    def interrupt(src, dst):
        if dst == (marker if after_publish else destination):
            raise InterruptedError
        rename(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", interrupt)
        with pytest.raises(InterruptedError):
            in_place.consolidate_target(source, destination, marker)
    assert not marker.exists()
    copy = destination if after_publish else tmp_path / "dst.consolidating"
    inode = copy.stat().st_ino
    (copy / "record").write_text("conflict")
    with pytest.raises(in_place.InPlaceError, match="diff"):
        in_place.consolidate_target(source, destination, marker)
    assert not marker.exists()
    (copy / "record").write_text("new")
    in_place.consolidate_target(source, destination, marker)
    in_place.consolidate_target(source, destination, marker)
    assert marker.read_text() == "consolidated\n"
    assert destination.stat().st_ino == inode
    assert (tmp_path / "dst.pre-consolidation/record").read_text() == "old"


def test_untrusted_pending_copy_cannot_complete_publication(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    destination = tmp_path / "dst"
    destination.mkdir()
    marker = tmp_path / "state/dst"
    pending = marker.parent / ".publishing/dst"
    pending.parent.mkdir(parents=True)
    pending.write_bytes(b"")
    with pytest.raises(in_place.InPlaceError, match="unsafe consolidation copy"):
        in_place.consolidate_target(source, destination, marker)
    pending.unlink()
    pending.symlink_to(source)
    with pytest.raises(in_place.InPlaceError, match="Unsafe consolidation path"):
        in_place.consolidate_target(source, destination, marker)
    assert not marker.exists()


def test_consolidation_state_never_touches_boot_password_state(tmp_path):
    # Nesting it there once left that directory group-readable, failing the install.
    state = in_place.CONSOLIDATION_STATE
    assert boot_password.STATE not in state.parents
    assert state != boot_password.STATE
    source = tmp_path / "source"
    source.mkdir()
    in_place.consolidate_target(source, tmp_path / "root/target", tmp_path / "s/marker")
    assert stat.S_IMODE((tmp_path / "s").stat().st_mode) == 0o700


def test_empty_mount_point_is_replaced_without_an_aside(tmp_path):
    source = tmp_path / "container/application"
    source.mkdir(parents=True)
    (source / "record").write_text("data")
    destination = tmp_path / "root/var/lib/lx-annotate"
    destination.mkdir(parents=True)
    in_place.consolidate_target(source, destination, tmp_path / "state/marker")
    assert (destination / "record").read_text() == "data"
    assert not destination.with_name("lx-annotate.pre-consolidation").exists()


def test_failed_copy_leaves_the_destination_untouched(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "new").write_text("new")
    destination = tmp_path / "destination"
    destination.mkdir()
    (destination / "old").write_text("old")
    real = in_place.run

    def fail_compare(*args, **kwargs):
        if args[0] == "diff":
            raise in_place.InPlaceError("differs")
        return real(*args, **kwargs)

    monkeypatch.setattr(in_place, "run", fail_compare)
    marker = tmp_path / "state/marker"
    with pytest.raises(in_place.InPlaceError):
        in_place.consolidate_target(source, destination, marker)
    assert (destination / "old").read_text() == "old"
    assert not (destination / "new").exists()
    assert not marker.exists()

    staging = tmp_path / "destination.consolidating"
    (staging / "partial").write_text("interrupted")
    monkeypatch.setattr(in_place, "run", real)
    in_place.consolidate_target(source, destination, marker)
    assert (destination / "new").read_text() == "new"
    assert not (destination / "partial").exists()
    assert (tmp_path / "destination.pre-consolidation/old").read_text() == "old"


def test_untracked_staging_directory_is_preserved(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    staging = tmp_path / "target.consolidating"
    staging.mkdir()
    (staging / "original").write_text("retain")
    with pytest.raises(in_place.InPlaceError, match="Untracked staging"):
        in_place.consolidate_target(source, tmp_path / "target", tmp_path / "state/m")
    assert (staging / "original").read_text() == "retain"
    assert not (tmp_path / "state").exists()


def test_existing_aside_is_never_overwritten(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    destination = tmp_path / "destination"
    destination.mkdir()
    (destination / "old").write_text("old")
    aside = tmp_path / "destination.pre-consolidation"
    aside.mkdir()
    (aside / "earlier").write_text("earlier")
    with pytest.raises(in_place.InPlaceError, match="do not overwrite"):
        in_place.consolidate_target(source, destination, tmp_path / "marker")
    assert (destination / "old").exists()
    assert (aside / "earlier").exists()


def retire_fixture(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    target = tmp_path / "var/lib/lx-annotate"
    target.mkdir(parents=True)
    (target / "record").write_text("data")
    container = tmp_path / "app.luks"
    container.write_text("header")
    monkeypatch.setattr(in_place, "CONSOLIDATION_STATE", state)
    monkeypatch.setattr(in_place, "run", lambda *a, **k: "")
    binds = {str(target): {"volume": "app", "directory": "application"}}
    return (
        [{"name": "app", "container": str(container)}],
        binds,
        container,
        target,
        state,
    )


def test_retire_refuses_while_data_was_not_consolidated(tmp_path, monkeypatch):
    containers, binds, container, _, _ = retire_fixture(tmp_path, monkeypatch)
    with pytest.raises(in_place.InPlaceError, match="not consolidated"):
        in_place.retire_containers(containers, binds)
    assert container.exists()


@pytest.mark.parametrize(
    "damage", ["empty", "wrong", "link", "missing", "pending", "fifo"]
)
def test_invalid_completion_blocks_retry_and_retirement(tmp_path, monkeypatch, damage):
    containers, binds, container, target, state = retire_fixture(tmp_path, monkeypatch)
    marker = in_place.consolidation_marker(state, str(target))
    if damage == "link":
        marker.symlink_to(container)
    elif damage == "fifo":
        os.mkfifo(marker)
    else:
        marker.write_bytes(
            {"empty": b"", "wrong": b"copying\n"}.get(damage, b"consolidated\n")
        )
        if damage == "missing":
            target.rename(tmp_path / "moved")
        elif damage == "pending":
            (state / ".publishing").mkdir()
            (state / ".publishing" / marker.name).write_bytes(b"copying\n")
    with pytest.raises(in_place.InPlaceError, match="consolidation"):
        in_place.consolidate_containers(containers, binds, {}, Path("/"))
    with pytest.raises(in_place.InPlaceError, match="consolidation"):
        in_place.retire_containers(containers, binds)
    assert container.exists()


def test_prepared_review_refuses_truncated_record(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    (state / "provision.json").write_text('{"phase":"complete"}')
    (tmp_path / "data").mkdir()
    markers = tmp_path / in_place.CONSOLIDATION_STATE.relative_to("/")
    markers.mkdir(parents=True)
    (markers / "data").touch()
    plan = {"config": {"in_place": layout(containers=[], binds={"/data": {}})}}
    monkeypatch.setattr(migration, "locked_state", lambda path: nullcontext())
    monkeypatch.setattr(migration, "load_plan", lambda path: plan)
    for check in (
        "load_progress",
        "verify_source",
        "probe_disks",
        "verify_target",
        "require_closure",
        "verify_root_guard",
    ):
        monkeypatch.setattr(migration, check, lambda *args: None)
    with pytest.raises(in_place.InPlaceError, match="Invalid consolidation evidence"):
        migration.prepared_review(state, tmp_path)
    assert not list(state.glob("prepared-*.json"))


def test_retire_refuses_while_the_container_is_attached(tmp_path, monkeypatch):
    containers, binds, container, _, _ = retire_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(in_place, "run", lambda *a, **k: "/dev/loop0: attached")
    with pytest.raises(in_place.InPlaceError, match="still attached"):
        in_place.retire_containers(containers, binds)
    assert container.exists()


def test_retire_deletes_only_consolidated_containers(tmp_path, monkeypatch):
    containers, binds, container, target, state = retire_fixture(tmp_path, monkeypatch)
    (state / str(target).strip("/").replace("/", "__")).write_text("consolidated")
    assert in_place.retire_containers(containers, binds) == [str(container)]
    assert not container.exists()
    assert (target / "record").read_text() == "data"


def test_retire_requires_recorded_physical_acceptance(tmp_path, monkeypatch):
    root = tmp_path / "state"
    root.mkdir()
    (root / ".lock").touch(mode=0o600)
    payload = {
        "schema_version": 1,
        "spec": spec(),
        "source": {"revision": "abc", "lock_sha256": "def"},
        "config": {"in_place": layout(), "crypttab": "", "mounts": {}},
    }
    plan = payload | {"plan_id": migration.digest(payload)}
    migration.atomic_json(root / "plan.json", plan)
    migration.atomic_json(
        root / "progress.json",
        {
            "plan_id": plan["plan_id"],
            "attestations": {},
            "install": {"status": "complete"},
        },
    )
    monkeypatch.setattr(migration, "private_path", lambda *a, **k: None)
    with pytest.raises(migration.MigrationError, match="acceptance"):
        setup.retire_containers(root, apply=True)


def test_swap_is_only_erased_when_it_is_really_swap(monkeypatch):
    calls = []

    class Result:
        def __init__(self, kind):
            self.stdout = kind
            self.returncode = 0

    kinds = {
        "/dev/swap": "swap",
        "/dev/other": "btrfs",
        "/dev/encrypted": "crypto_LUKS",
    }
    monkeypatch.setattr(
        in_place.subprocess, "run", lambda args, **k: Result(kinds[args[-1]])
    )
    monkeypatch.setattr(in_place, "run", lambda *a, **k: calls.append(a) or "")
    assert in_place.erase_plaintext_swap(list(kinds)) == (["/dev/swap"], [])
    assert [c[-1] for c in calls] == ["/dev/swap"]


@pytest.mark.parametrize(
    "kind,required,expected",
    [
        ("btrfs", None, in_place.PLAINTEXT),
        ("crypto_LUKS", [], in_place.ENCRYPTED),
        ("crypto_LUKS", ["online-reencrypt-v2"], in_place.ENCRYPTING),
    ],
)
def test_state_comes_from_the_partition_metadata(monkeypatch, kind, required, expected):
    def fake(*args, **kwargs):
        if args[0] == "blkid":
            return kind
        return json.dumps({"config": {"requirements": {"mandatory": required}}})

    monkeypatch.setattr(in_place, "run", fake)
    assert in_place.root_state("/dev/test") == expected


def test_an_unknown_partition_is_never_touched(monkeypatch):
    monkeypatch.setattr(in_place, "run", lambda *a, **k: "ext4")
    with pytest.raises(in_place.InPlaceError, match="stop and inspect"):
        in_place.root_state("/dev/test")


def test_wrong_container_passphrase_stops_before_the_disk_changes(monkeypatch):
    calls = []
    monkeypatch.setattr(in_place, "root_state", lambda device: in_place.PLAINTEXT)
    monkeypatch.setattr(in_place, "filesystem_uuid", lambda device: "uuid")

    def refuse(*a, **k):
        raise in_place.InPlaceError("does not open")

    monkeypatch.setattr(in_place, "verify_containers_before_change", refuse)
    monkeypatch.setattr(in_place, "shrink_filesystem", lambda d: calls.append("shrink"))
    monkeypatch.setattr(in_place, "encrypt", lambda *a, **k: calls.append("encrypt"))
    with pytest.raises(in_place.InPlaceError):
        in_place.convert(
            layout(),
            {},
            root_passphrase=b"correct horse battle",
            container_passphrases={"luxnix-secrets": b"wrong"},
            root=Path("/nonexistent"),
        )
    assert calls == []


def test_unsafe_root_passphrase_stops_before_anything_else(monkeypatch):
    monkeypatch.setattr(in_place, "root_state", lambda device: in_place.PLAINTEXT)
    with pytest.raises(in_place.InPlaceError, match="boot prompt"):
        in_place.convert(
            layout(),
            {},
            root_passphrase=b"zzzzzzzzzzzzzzzz",
            container_passphrases={},
            root=Path("/nonexistent"),
        )


@pytest.mark.parametrize(
    "reserved,devices,resize_ok",
    [(n, "1", True) for n in (0, 16, 32, 64)]
    + [(0, "2", False), (0, "unknown", False), (0, "1", False)],
)
def test_header_space_is_reserved_once(
    monkeypatch, tmp_path, reserved, devices, resize_ok
):
    capacity = 1024**3
    size = capacity - reserved * 1024**2
    resizes = []

    def run(*args, **kwargs):
        nonlocal size
        if args[0] == "blockdev":
            return str(capacity)
        if args[1:3] == ("inspect-internal", "dump-super"):
            return f"num_devices\t{devices}\ndev_item.total_bytes\t{size}"
        if args[1:3] == ("filesystem", "resize"):
            assert devices == "1"
            if resize_ok:
                size = int(args[3])
            resizes.append(size)
        else:
            assert args == ("sync",)

    monkeypatch.setattr(in_place, "run", run)
    monkeypatch.setattr(in_place, "check_filesystem", lambda d: None)
    monkeypatch.setattr(in_place, "mounted", lambda *a: nullcontext(tmp_path))
    if not resize_ok:
        with pytest.raises(in_place.InPlaceError, match="single-device|reserve enough"):
            in_place.shrink_filesystem("/dev/test")
        return
    in_place.shrink_filesystem("/dev/test")
    in_place.shrink_filesystem("/dev/test")
    assert resizes == ([capacity - 32 * 1024**2] if reserved < 32 else [])


def test_interrupted_conversion_resumes_and_never_shrinks_again(monkeypatch):
    calls = []
    states = iter([in_place.ENCRYPTING, in_place.ENCRYPTED])
    monkeypatch.setattr(in_place, "root_state", lambda device: next(states))
    monkeypatch.setattr(in_place, "shrink_filesystem", lambda d: calls.append("shrink"))
    monkeypatch.setattr(
        in_place, "encrypt", lambda d, p, *, resume: calls.append(("encrypt", resume))
    )

    class Stop(Exception):
        pass

    def stop(*a, **k):
        raise Stop

    monkeypatch.setattr(in_place, "open_root", stop)
    with pytest.raises(Stop):
        in_place.convert(
            layout(),
            {},
            root_passphrase=b"zz-any-existing-value",
            container_passphrases={},
            root=Path("/nonexistent"),
        )
    assert calls == [("encrypt", True)]


def test_interrupted_journal_offers_resume_not_a_formatter(monkeypatch, tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    (root / ".lock").touch(mode=0o600)
    payload = {
        "schema_version": 1,
        "spec": spec(),
        "source": {"revision": "abc", "lock_sha256": "def"},
        "config": {
            "closure": "/nix/store/" + "a" * 32 + "-nixos-system-gc-09",
            "secure_boot": False,
            "mounts": {},
            "crypttab": "",
            "in_place": layout(),
            "provisioner": "/nix/store/" + "a" * 32 + "-disko",
        },
    }
    plan = payload | {"plan_id": migration.digest(payload)}
    migration.atomic_json(root / "plan.json", plan)
    migration.atomic_json(
        root / "progress.json",
        {
            "plan_id": plan["plan_id"],
            "attestations": {},
            "install": {"status": "pending"},
        },
    )
    monkeypatch.setattr(migration, "private_path", lambda *a, **k: None)
    monkeypatch.setattr(setup.migration, "verify_source", lambda *a: None)
    setup.save_journal(root, setup.Journal(plan_id=plan["plan_id"]))
    record = setup.load_journal(root, plan)
    disk = setup.BlockDevice(
        path="/dev/test",
        type="disk",
        serial="s",
        size=1000,
        fstype=None,
        uuid=None,
        mountpoints=[],
    )
    setup.save_journal(root, record, phase=setup.Phase.RUNNING, before=[disk])
    record = setup.load_journal(root, plan)
    setup.save_journal(root, record, phase=setup.Phase.INTERRUPTED)
    step = setup.next_step(root)
    assert step.action == setup.Action.PROVISION
    assert "resume" in step.reason


def probes(monkeypatch, *results):
    answers = iter(results)

    class Probe:
        def __init__(self, returncode, stdout):
            self.returncode, self.stdout = returncode, stdout

    monkeypatch.setattr(
        in_place.subprocess, "run", lambda *a, **k: Probe(*next(answers))
    )


def test_swap_is_erased_and_other_partitions_are_left_alone(monkeypatch):
    erased = []
    monkeypatch.setattr(in_place, "run", lambda *a, **k: erased.append(a[-1]))
    probes(monkeypatch, (0, "swap\n"), (2, ""), (0, "ext4\n"))
    assert in_place.erase_plaintext_swap(["/a", "/b", "/c"]) == (["/a"], [])
    assert erased == ["/a"]


def test_a_failed_probe_is_reported_without_ending_the_conversion(monkeypatch):
    monkeypatch.setattr(in_place, "run", lambda *a, **k: pytest.fail("never erase"))
    probes(monkeypatch, (1, ""))
    assert in_place.erase_plaintext_swap(["/a"]) == ([], ["/a"])


def test_a_failed_erase_is_reported_without_ending_the_conversion(monkeypatch):
    def fail(*a, **k):
        raise in_place.InPlaceError("blkdiscard failed")

    monkeypatch.setattr(in_place, "run", fail)
    probes(monkeypatch, (0, "swap\n"))
    assert in_place.erase_plaintext_swap(["/a"]) == ([], ["/a"])


def test_gc10_independent_secondary_layout_is_accepted():
    secondary = [
        {"name": "luxnix-app-storage", "device": "/dev/data", "fs_type": "btrfs"}
    ]
    migration.validate_in_place(
        {
            "in_place": layout(
                other_encrypted=["luxnix-app-storage"], secondary=secondary
            )
        }
    )
    secondary[0]["fs_type"] = "ext4"
    with pytest.raises(migration.MigrationError):
        migration.validate_in_place(
            {
                "in_place": layout(
                    other_encrypted=["luxnix-app-storage"], secondary=secondary
                )
            }
        )


def test_multidisk_preflight_rejects_capacity_on_data_disk(tmp_path, monkeypatch):
    from contextlib import contextmanager

    system, data, source = (tmp_path / p for p in ("system", "data", "container"))
    for path in (system, data / "storage", source / "application"):
        path.mkdir(parents=True)
    (data / "storage/app.luks").touch()
    mounts = {
        "/": {"device": "/dev/mapper/cryptroot", "options": ["subvol=root"]},
        "/data": {"device": "/dev/mapper/app", "options": ["subvol=storage"]},
        "/var/lib/app": {
            "device": "/dev/mapper/app",
            "options": ["subvol=application"],
        },
    }

    @contextmanager
    def tops(*a, **k):
        yield {"/dev/mapper/cryptroot": system, "/dev/mapper/app": data}

    @contextmanager
    def container(path, *a):
        assert path == data / "storage/app.luks"
        yield source

    monkeypatch.setattr(in_place, "volume_tops", tops)
    monkeypatch.setattr(in_place, "opened_container", container)
    monkeypatch.setattr(in_place, "run", lambda *a: "100 source")
    monkeypatch.setattr(
        in_place, "free_bytes", lambda top: 10**12 if top == system else 1
    )
    value = layout(
        containers=[{"name": "app", "container": "/data/app.luks"}],
        binds={"/var/lib/app": {"volume": "app", "directory": "application"}},
    )
    with pytest.raises(in_place.InPlaceError, match="lacks space"):
        in_place.preflight_volumes([], value, mounts, b"passphrase", {"app": b"old"})


def test_multidisk_source_failure_never_starts_encryption(monkeypatch, tmp_path):
    value = layout(secondary=[{"name": "app", "device": "/dev/data"}])
    monkeypatch.setattr(in_place, "root_state", lambda d: in_place.PLAINTEXT)

    def refuse(*a):
        raise in_place.InPlaceError("missing source")

    monkeypatch.setattr(in_place, "preflight_volumes", refuse)
    monkeypatch.setattr(
        in_place, "encrypt", lambda *a, **k: pytest.fail("no encryption")
    )
    with pytest.raises(in_place.InPlaceError, match="missing source"):
        in_place.convert(
            value,
            {},
            root_passphrase=b"safe passphrase",
            container_passphrases={},
            root=tmp_path,
        )


def test_secondary_key_resume_reuses_existing_key(tmp_path, monkeypatch):
    volume = {"name": "app", "device": "/dev/data"}
    key = tmp_path / "etc/luks-keys/app.key"
    key.parent.mkdir(parents=True)
    key.write_bytes(bytes(range(64)))
    key.chmod(0o600)
    monkeypatch.setattr(boot, "encrypted_storage", lambda p: None)
    monkeypatch.setattr(boot, "verify_key", lambda *a: None)
    monkeypatch.setattr(
        in_place.boot_password, "accepts", lambda d, value: value == bytes(range(64))
    )
    monkeypatch.setattr(
        in_place, "with_key", lambda *a, **k: pytest.fail("already enrolled")
    )
    in_place.enroll_secondary_keys([volume], tmp_path)
    assert key.read_bytes() == bytes(range(64))


def test_secondary_key_enrollment_and_verification(tmp_path, monkeypatch):
    monkeypatch.setattr(boot, "encrypted_storage", lambda p: None)
    monkeypatch.setattr(boot, "verify_key", lambda *a: None)
    probes = iter([False, True])
    monkeypatch.setattr(in_place.boot_password, "accepts", lambda *a: next(probes))
    calls = []
    monkeypatch.setattr(in_place, "with_key", lambda *a: calls.append(a))
    in_place.enroll_secondary_keys(
        [{"name": "app", "device": "/dev/data"}], tmp_path, b"recovery"
    )
    key = tmp_path / "etc/luks-keys/app.key"
    assert len(key.read_bytes()) == 64
    assert key.stat().st_mode & 0o777 == 0o600
    assert calls == [(b"recovery", "luksAddKey", "/dev/data", str(key))]


def test_failed_key_publication_never_leaves_a_partial_key(tmp_path, monkeypatch):
    volume = {"name": "app", "device": "/dev/data"}
    key = tmp_path / "etc/luks-keys/app.key"
    monkeypatch.setattr(boot, "encrypted_storage", lambda p: None)

    def interrupt(fd):
        raise InterruptedError

    monkeypatch.setattr(os, "fsync", interrupt)
    with pytest.raises(InterruptedError):
        in_place.enroll_secondary_keys([volume], tmp_path)
    assert not key.exists()


def test_secondary_key_helper_has_no_yaml_runtime_dependency():
    source = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import sys, importlib.abc
from pathlib import Path
class NoYaml(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, *args):
        if fullname == 'yaml':
            raise ImportError('YAML is not part of this recovery runtime')
sys.meta_path.insert(0, NoYaml())
sys.path.insert(0, sys.argv[1])
from lx_administration.storage.in_place import enroll_secondary_keys
enroll_secondary_keys([], Path('/unused'))
""",
            str(source),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture
def check(tmp_path, monkeypatch):
    monkeypatch.setattr(in_place, "CHECK_LOGS", tmp_path / "logs")
    monkeypatch.setattr(in_place, "_checked", set())
    commands, statuses = [], []

    def run(command, stdout, **kwargs):
        commands.append(command)
        stdout.write("root 5 inode 257 errors 100\n")
        return SimpleNamespace(returncode=statuses.pop(0))

    monkeypatch.setattr(in_place.subprocess, "run", run)
    return commands, statuses, tmp_path / "logs" / "btrfs-check-test.log"


def test_filesystem_check_runs_once_and_keeps_a_private_report(check):
    commands, statuses, log = check
    statuses.append(0)
    in_place.check_filesystem("/dev/test")
    in_place.check_filesystem("/dev/test")
    assert commands == [["btrfs", "check", "--readonly", "/dev/test"]]
    assert log.stat().st_mode & 0o777 == 0o600
    assert log.parent.stat().st_mode & 0o777 == 0o700


def test_failed_filesystem_check_names_its_report_without_relaying_it(check):
    commands, statuses, log = check
    statuses.append(1)
    with pytest.raises(in_place.InPlaceError) as stop:
        in_place.check_filesystem("/dev/test")
    assert str(log) in str(stop.value) and "exit 1" in str(stop.value)
    assert "inode" not in str(stop.value) and "inode 257" in log.read_text()
    assert len(commands) == 1


def test_filesystem_check_killed_for_memory_repeats_in_low_memory_mode(check, capsys):
    commands, statuses, _ = check
    statuses.extend([-9, 0])
    in_place.check_filesystem("/dev/test")
    assert commands[1] == ["btrfs", "check", "--readonly", "--mode=lowmem", "/dev/test"]
    assert "low-memory mode" in capsys.readouterr().out
    statuses.extend([-9, -9])
    with pytest.raises(in_place.InPlaceError, match="stopped by signal 9"):
        in_place.check_filesystem("/dev/other")


def test_swap_requires_the_planned_device_and_key():
    config = {"in_place": {"swap_partitions": ["/dev/swap"]}, "crypttab": ""}
    assert in_place.planned_swap(config) is None
    for line in [
        "cryptswap /dev/data /etc/luks-keys/cryptswap.key luks",
        "cryptswap /dev/swap /etc/luks-keys/data.key luks",
        "data /dev/swap /etc/luks-keys/data.key luks",
    ]:
        with pytest.raises(in_place.InPlaceError):
            in_place.planned_swap(dict(config, crypttab=line))


@pytest.fixture
def swap_commands(monkeypatch):
    commands = []
    results = {"lsblk": "part", "/dev/swap": "swap", "/dev/mapper/cryptswap": "swap"}

    def run(*args, **kwargs):
        commands.append(args)
        return results.get(args[0], results.get(args[-1], ""))

    exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda p: str(p) != "/dev/mapper/cryptswap" and exists(p))
    monkeypatch.setattr(in_place, "run", run)
    monkeypatch.setattr(boot, "encrypted_storage", lambda _: None)
    monkeypatch.setattr(boot, "verify_key", lambda _: None)
    monkeypatch.setattr(boot, "verify_unlock", lambda key: commands.append(("verify", key)))
    return commands, results


def test_swap_is_encrypted_once_reopened_by_key_and_never_activated(tmp_path, swap_commands):
    commands, results = swap_commands
    in_place.prepare_swap("/dev/swap", tmp_path, approved_kind="swap")
    key = tmp_path / "etc/luks-keys/cryptswap.key"
    secret = key.read_bytes()
    assert len(secret) == 64 and stat.S_IMODE(key.stat().st_mode) == 0o600
    assert [cmd[1] if cmd[0] == "cryptsetup" else cmd[0] for cmd in commands] == [
        "lsblk",
        "blkid",
        "blkdiscard",
        "luksFormat",
        "open",
        "verify",
        "mkswap",
        "blkid",
    ]
    assert commands[-2] == ("mkswap", "/dev/mapper/cryptswap")
    commands.clear()
    results["/dev/swap"] = "crypto_LUKS"
    in_place.prepare_swap("/dev/swap", tmp_path)
    assert key.read_bytes() == secret
    assert [cmd[0] for cmd in commands] == ["lsblk", "blkid", "cryptsetup", "verify", "blkid"]
    assert commands[2][1] == "open" and str(key) in commands[2]


@pytest.mark.parametrize("kind", ["crypto_LUKS", "swap", "ext4", "", "btrfs"])
def test_swap_resume_never_creates_a_key_or_formats(tmp_path, swap_commands, kind):
    commands, results = swap_commands
    results["/dev/swap"] = kind
    with pytest.raises(in_place.InPlaceError):
        in_place.prepare_swap("/dev/swap", tmp_path)
    assert [cmd[0] for cmd in commands] == ["lsblk", "blkid"]
    assert not (tmp_path / "etc/luks-keys").exists()


@pytest.mark.parametrize("state", ["part [SWAP]", "part /mnt", "part\ncrypt", "disk"])
def test_swap_rejects_mounted_open_or_nonpartition_targets(tmp_path, swap_commands, state):
    commands, results = swap_commands
    results["lsblk"] = state
    with pytest.raises(in_place.InPlaceError):
        in_place.prepare_swap("/dev/swap", tmp_path, approved_kind="swap")
    assert [cmd[0] for cmd in commands] == ["lsblk"]


@pytest.mark.parametrize("failure", ["open", "verify", "mkswap", "signature"])
def test_failed_swap_only_closes_its_own_mapping(tmp_path, swap_commands, monkeypatch, failure):
    commands, results = swap_commands
    run = in_place.run

    def fail(*args, **kwargs):
        if args[0] == failure or args[:2] == ("cryptsetup", failure):
            raise in_place.InPlaceError("injected failure")
        return run(*args, **kwargs)

    monkeypatch.setattr(in_place, "run", fail)
    monkeypatch.setattr(boot, "verify_unlock", lambda key: fail("verify"))
    results["/dev/mapper/cryptswap"] = ""
    with pytest.raises(in_place.InPlaceError):
        in_place.prepare_swap("/dev/swap", tmp_path, approved_kind="swap")
    assert (commands[-1] == ("cryptsetup", "close", "cryptswap")) == (failure != "open")
