"""Recovery-media setup cannot format or silently select unrelated storage."""

import json
from types import SimpleNamespace

import pytest

from lx_administration.storage import recovery_media as media

SPEC = {
    "host": "gc-09",
    "hardware_uuid": "host-uuid",
    "checkout": "/reviewed",
    "disks": [{"path": "/dev/system", "serial": "system"}],
}


def disk(serial="external", tran="usb", fs: str | None = "ext4", uuid=None):
    return {
        "name": "/dev/" + serial,
        "type": "disk",
        "size": 8 * media.MIN_FREE,
        "fstype": fs,
        "uuid": uuid if uuid is not None else serial + "-uuid",
        "tran": tran,
        "rm": False,
        "ro": False,
        "serial": serial,
        "mountpoints": [],
    }


def discover(monkeypatch, rows):
    monkeypatch.setattr(
        media.migration, "run", lambda *a: json.dumps({"blockdevices": rows})
    )
    return media.discover(SPEC)


def test_selection_excludes_system_unsupported_and_internal(monkeypatch):
    rows = [
        disk(),
        disk("system"),
        disk("internal", "sata"),
        disk("fat", fs="vfat"),
        disk("blank", fs=None),
    ]
    assert [m.serial for m in discover(monkeypatch, rows)] == ["external"]
    rows[0]["ro"] = True
    assert discover(monkeypatch, rows) == []


@pytest.mark.parametrize("fs", ["ntfs", "exfat", None])
def test_explicit_unsupported_partition_stops_before_mount(monkeypatch, fs):
    partition = dict(disk("sda1", fs=fs), type="part")
    rows = [dict(disk("sda", fs=None), children=[partition]), disk("other")]

    def probe(*args):
        assert args[0] == "lsblk" and "--tree=NAME" in args
        return json.dumps({"blockdevices": rows})

    monkeypatch.setattr(media.migration, "run", probe)
    monkeypatch.setattr(media, "privileged", lambda *a: pytest.fail("unexpected privileged action"))
    with pytest.raises(media.migration.MigrationError, match="/dev/sda1") as error:
        media.setup(SPEC, media.STATE_ROOT / "gc-09", apply=True, device="/dev/sda1")
    assert (fs or "no detected filesystem") in str(error.value)
    assert "ext4 or Btrfs" in str(error.value)
    assert "lsblk -fp" in (error.value.fix or "")
    assert [m.device for m in media.discover(SPEC)] == ["/dev/other"]


def test_empty_selection_names_missing_device():
    with pytest.raises(ValueError, match="/dev/sda1.*Candidates: none"):
        media.select([], "/dev/sda1")


def test_ambiguity_and_duplicate_uuid_never_choose_first(monkeypatch):
    rows = [disk(), disk("other", uuid="other-uuid")]
    candidates = discover(monkeypatch, rows)
    with pytest.raises(ValueError, match="exactly one"):
        media.select(candidates, None)
    assert media.select(candidates, "/dev/other").serial == "other"
    rows[1]["uuid"] = "external-uuid"
    assert discover(monkeypatch, rows) == []


@pytest.fixture
def setup_environment(tmp_path, monkeypatch):
    mount = tmp_path / "recovery"
    state_root = mount / "luxnix-state"
    monkeypatch.setattr(media, "MOUNT", mount)
    monkeypatch.setattr(media, "STATE_ROOT", state_root)
    selected = media.Medium(
        device="/dev/external",
        uuid="external-uuid",
        filesystem="ext4",
        serial="external",
        size_bytes=8 * media.MIN_FREE,
    )
    monkeypatch.setattr(media, "discover", lambda s, device=None: [selected])
    records = [{"target": "/", "source": "/dev/system", "fstype": "ext4"}]
    monkeypatch.setattr(media, "mounts", lambda: records)
    monkeypatch.setattr(media.migration, "source_identity", lambda p: {})
    monkeypatch.setattr(
        media.migration, "device_disks", lambda d: {1} if d == "/dev/system" else {2}
    )
    monkeypatch.setattr(media.migration, "private_path", lambda *a, **kw: None)
    monkeypatch.setattr(
        media.os,
        "statvfs",
        lambda p: SimpleNamespace(f_bavail=2 * media.MIN_FREE, f_frsize=1),
    )
    commands = []

    def privileged(program, *args):
        commands.append(program)
        if program == "cat":
            return "host-uuid"
        if program == "mkdir":
            mount.mkdir()
        if program == "mount":
            records.append(
                {
                    "target": str(mount),
                    "source": selected.device,
                    "fstype": "ext4",
                    "uuid": selected.uuid,
                    "options": "rw,nosuid,nodev",
                }
            )
        if program == "install":
            state_root.mkdir()
        return ""

    monkeypatch.setattr(media, "privileged", privileged)
    return state_root / "gc-09", commands, records, selected


def test_preview_then_setup_and_repeat_preserve_media(setup_environment):
    state, commands, _, _ = setup_environment
    media.setup(SPEC, state, apply=False)
    assert commands == []
    media.setup(SPEC, state, apply=True)
    assert commands == ["cat", "mkdir", "mount", "install"]
    commands.clear()
    media.setup(SPEC, state, apply=True)
    assert commands == ["cat"]


def test_repeat_reuses_mounted_drive_when_more_drives_are_connected(
    setup_environment, monkeypatch
):
    state, commands, _, selected = setup_environment
    media.setup(SPEC, state, apply=True)
    commands.clear()
    other = selected.model_copy(update={"device": "/dev/another", "uuid": "another"})
    monkeypatch.setattr(media, "discover", lambda _, device=None: [other, selected])
    media.setup(SPEC, state, apply=True)
    assert commands == ["cat"]


@pytest.mark.parametrize("problem", ["full", "wrong-uuid", "readonly", "target-disk"])
def test_bad_mount_cannot_create_state(setup_environment, monkeypatch, problem):
    state, commands, records, selected = setup_environment
    media.MOUNT.mkdir()
    records.append(
        {
            "target": str(media.MOUNT),
            "source": selected.device,
            "fstype": "ext4",
            "uuid": selected.uuid,
            "options": "rw",
        }
    )
    if problem == "full":
        monkeypatch.setattr(media.os, "statvfs", lambda p: SimpleNamespace(f_bavail=0, f_frsize=1))
    elif problem == "wrong-uuid":
        records[-1]["uuid"] = "different"
    elif problem == "readonly":
        records[-1]["options"] = "ro"
    else:
        monkeypatch.setattr(media.migration, "device_disks", lambda d: {1})
    with pytest.raises(ValueError):
        media.setup(SPEC, state, apply=True)
    assert "install" not in commands
    assert not state.parent.exists()


def test_existing_files_are_not_hidden(setup_environment):
    state, commands, _, _ = setup_environment
    media.MOUNT.mkdir()
    (media.MOUNT / "existing").write_text("retain")
    with pytest.raises(ValueError, match="hide existing"):
        media.setup(SPEC, state, apply=True)
    assert commands == ["cat"]


def test_wrong_host_stops_before_mount(setup_environment, monkeypatch):
    state, _, _, _ = setup_environment
    monkeypatch.setattr(media, "privileged", lambda *a: "different-host")
    with pytest.raises(ValueError, match="hardware"):
        media.setup(SPEC, state, apply=True)
    assert not state.parent.exists()


@pytest.mark.parametrize("apply,fail", [(False, False), (True, False), (True, True)])
def test_cli_plans_only_after_successful_media_setup(
    monkeypatch, tmp_path, apply, fail
):
    from lx_administration.storage import boot_setup

    calls = []
    state = tmp_path / "gc-09"
    monkeypatch.setattr(
        "sys.argv",
        ["boot-storage-setup", "setup-media", "--host", "gc-09"]
        + (["--apply"] if apply else []),
    )
    monkeypatch.setattr(boot_setup, "configured_target", lambda *a: (SPEC, state))
    monkeypatch.setattr(boot_setup, "show_target", lambda *a, **k: None)
    monkeypatch.setattr(boot_setup, "show_step", lambda *a, **k: None)

    def prepare_media(*args, **kwargs):
        calls.append("media")
        if fail:
            raise ValueError("mount failed")

    monkeypatch.setattr(media, "setup", prepare_media)
    monkeypatch.setattr(media.migration, "plan_spec", lambda *a: calls.append("plan"))
    monkeypatch.setattr(media.migration, "publish_source", lambda *a: None)
    monkeypatch.setattr(boot_setup, "prepare", lambda *a: calls.append("journal"))
    monkeypatch.setattr(
        boot_setup,
        "next_step",
        lambda *a: boot_setup.NextStep(
            action=boot_setup.Action.ASSESS,
            host="gc-09",
            plan_id="test",
            reason="Evidence required",
        ),
    )
    if fail:
        with pytest.raises(SystemExit) as error:
            boot_setup.main()
        assert error.value.code == 1
    else:
        boot_setup.main()
    assert calls == (["media", "plan", "journal"] if apply and not fail else ["media"])


def test_drive_change_after_mount_cannot_create_state(setup_environment, monkeypatch):
    state, commands, _, selected = setup_environment

    def discover(spec, device=None):
        return [selected.model_copy(update={"serial": "changed"})] if "mount" in commands else [selected]

    monkeypatch.setattr(media, "discover", discover)
    with pytest.raises(ValueError, match="identity changed"):
        media.setup(SPEC, state, apply=True)
    assert "mount" in commands and "install" not in commands
    assert not state.parent.exists()


@pytest.fixture
def disposable(tmp_path, monkeypatch):
    from lx_administration.storage import recovery_usb as usb

    link = tmp_path / "usb-Demo"
    part = tmp_path / "usb-Demo-part1"
    link.touch()
    part.touch()
    child: dict = dict(
        disk("stick1", fs="iso9660"),
        name=str(part),
        type="part",
        partn=1,
        label="installer",
        mountpoints=["/run/media/admin/installer"],
    )
    drive: dict = dict(disk("stick", fs=None), name=str(link), rm=True, label=None, children=[child])
    drive["disk-seq"] = 12
    calls = []

    def privileged(program, *args, stdin=None):
        calls.append(program)
        if program == "umount":
            child["mountpoints"] = [None]
        if program == "sfdisk" and "--verify" not in args:
            assert stdin == usb.LAYOUT
            child.update(fstype=None, label=None)
        if program == "mkfs.ext4":
            assert args[-1] == str(part) and "-F" not in args
            child.update(fstype="ext4", label=usb.LABEL)
        return ""

    monkeypatch.setattr(usb, "usb_path", lambda name: str(link))
    monkeypatch.setattr(usb, "os", SimpleNamespace(access=lambda *a: True, X_OK=1))
    monkeypatch.setattr(usb.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(media, "excluded_disks", lambda spec: {1})
    monkeypatch.setattr(media.migration, "device_disks", lambda name: {2})
    monkeypatch.setattr(media, "block_tree", lambda: [drive])
    monkeypatch.setattr(media, "privileged", privileged)
    monkeypatch.setattr("builtins.input", lambda prompt: "ERASE USB gc-09 stick")
    return usb, drive, child, calls


def test_disposable_stick_is_verified_and_cannot_be_repeated(disposable, capsys):
    usb, _, _, calls = disposable
    usb.prepare(SPEC, "stick")
    assert calls == ["umount", "wipefs", "udevadm", "sfdisk", "udevadm", "sfdisk", "mkfs.ext4", "udevadm", "e2fsck"]
    assert "Verified LX_RECOVERY" in capsys.readouterr().out
    calls.clear()
    with pytest.raises(ValueError, match="already prepared"):
        usb.prepare(SPEC, "stick")
    assert not calls


@pytest.mark.parametrize("answer", ["", "yes", "ERASE USB gc-06 stick", "ERASE USB gc-09 other"])
def test_disposable_cancel_before_unmount(disposable, monkeypatch, answer):
    usb, _, _, calls = disposable
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    usb.prepare(SPEC, "stick")
    assert not calls


@pytest.mark.parametrize(
    "problem",
    [
        "target",
        "internal",
        "fixed",
        "readonly",
        "serial",
        "swap",
        "root",
        "recovery",
        "mapped",
        "replacement",
        "unmount",
        "partition",
        "fsck",
    ],
)
def test_disposable_refusals(disposable, monkeypatch, problem, capsys):
    usb, drive, part, calls = disposable
    if problem == "target":
        monkeypatch.setattr(media.migration, "device_disks", lambda name: {1})
    elif problem == "replacement":

        def replace(prompt):
            drive["disk-seq"] += 1
            return "ERASE USB gc-09 stick"

        monkeypatch.setattr("builtins.input", replace)
    elif problem in {"swap", "root", "recovery"}:
        part["mountpoints"] = [{"swap": "[SWAP]", "root": "/", "recovery": "/recovery"}[problem]]
    elif problem == "mapped":
        part["type"] = "crypt"
    elif problem == "partition":
        part["partn"] = 2
    elif problem in {"unmount", "fsck"}:
        run = media.privileged

        def fail(program, *args, **kwargs):
            if program == ("umount" if problem == "unmount" else "e2fsck"):
                raise OSError("failed")
            return run(program, *args, **kwargs)

        monkeypatch.setattr(media, "privileged", fail)
    else:
        drive.update(
            {
                "internal": {"tran": "nvme"},
                "fixed": {"rm": False},
                "readonly": {"ro": True},
                "serial": {"serial": None},
            }[problem]
        )
    with pytest.raises((ValueError, OSError)):
        usb.prepare(SPEC, "stick")
    assert "Verified LX_RECOVERY" not in capsys.readouterr().out
    if problem != "fsck":
        assert "mkfs.ext4" not in calls
    if problem not in {"partition", "fsck"}:
        assert not calls


def test_survey_explains_every_disk_and_agrees_with_discovery(monkeypatch):
    system = dict(disk("stick", fs="ext4"), mountpoints=["/"])
    rows = [
        disk(),
        disk("system"),
        disk("internal", "sata"),
        disk("fat", fs="vfat"),
        disk("blank", fs=None),
        dict(disk("locked"), ro=True),
        dict(disk("anonymous"), serial=None),
        system,
        dict(disk("zram0", tran=None), serial=None),
    ]
    expected = [medium.serial for medium in discover(monkeypatch, rows)]
    drives = media.survey(SPEC)
    assert [drive.serial for drive in drives if drive.media] == expected == ["external"]
    reasons = {drive.name: drive.reason for drive in drives if not drive.media}
    assert reasons == {
        "/dev/system": "encryption target",
        "/dev/internal": "internal disk",
        "/dev/fat": "needs ext4 or Btrfs, found vfat",
        "/dev/blank": "needs ext4 or Btrfs, found no filesystem",
        "/dev/locked": "read-only",
        "/dev/anonymous": "no serial number, cannot be identified",
        "/dev/stick": "used by the running system",
    }


def test_numbered_usb_choice_still_needs_the_typed_phrase(disposable, monkeypatch, tmp_path, capsys):
    usb, drive, child, calls = disposable
    links = [tmp_path / "usb-Demo", tmp_path / "usb-Demo-part1"]
    monkeypatch.setattr(usb.Path, "glob", lambda self, pattern: links)
    answers = iter(["9", "1", "no"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert usb.prepare(SPEC, None) is None
    assert not calls and "1 " in capsys.readouterr().out
    answers = iter(["1", "ERASE USB gc-09 stick"])
    assert usb.prepare(SPEC, None) == child["name"]
    assert "mkfs.ext4" in calls
    calls.clear()
    answers = iter([""])
    assert usb.prepare(SPEC, None) is None
    assert not calls


def test_partition_link_missing_stops_before_mkfs(disposable, monkeypatch):
    usb, _, child, calls = disposable
    privileged = media.privileged

    def partition(*args, **kwargs):
        result = privileged(*args, **kwargs)
        if "--verify" in args:
            usb.Path(child["name"]).unlink()
        return result

    monkeypatch.setattr(media, "privileged", partition)
    with pytest.raises(ValueError, match="Unexpected USB partition layout"):
        usb.prepare(SPEC, "stick")
    assert "mkfs.ext4" not in calls
