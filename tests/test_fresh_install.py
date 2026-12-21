"""Fresh installation must never inherit migration approval or erase on retry."""

from contextlib import contextmanager
import json
from pathlib import Path

import pytest

from lx_administration import cli
from lx_administration.storage import fresh_install as fresh
from lx_administration.storage import boot_migration as migration
from lx_administration.storage import secret_preflight


def spec(mode="fresh"):
    return {
        "schema_version": 1,
        "host": "test-host",
        "checkout": "/release",
        "hardware_uuid": "12345678-1234-1234-1234-123456789012",
        "installation": mode,
        "source_retention": {
            "fresh": "new-disks",
            "disposable": "discard-approved",
            "in-place": "in-place",
        }[mode],
        "disks": [
            {"path": "/dev/disk/by-id/test", "serial": "TEST", "size_bytes": 4096}
        ],
    }


def test_preservation_profile_cannot_reach_installer():
    with pytest.raises(fresh.Error, match="use migrate"):
        fresh.validate_profile(spec("in-place"))
    fresh.validate_profile(spec())
    fresh.validate_profile(spec("disposable"))


def test_discard_authorization_is_explicit():
    value = spec("disposable")
    value["source_retention"] = "in-place"
    with pytest.raises(fresh.Error, match="discard-approved"):
        fresh.validate_profile(value)


def test_cli_dispatch_is_separate(monkeypatch):
    calls = []
    monkeypatch.setattr(fresh, "main", calls.append)
    cli.main(["install", "--profile", "host.yml"])
    assert calls == [["--profile", "host.yml"]]


@contextmanager
def unlocked(*args, **kwargs):
    yield 123


@pytest.fixture
def execution(monkeypatch, tmp_path):
    plan = {
        "spec": spec("disposable"),
        "source": {"revision": "abc"},
        "config": {
            "admin": {"hash_file": "/admin"},
            "closure": "/closure",
            "mounts": {},
        },
        "disko_script": "/disko",
        "partition_devices": [],
    }
    monkeypatch.setattr(migration, "installer_lock", unlocked)
    monkeypatch.setattr(migration, "locked_state", unlocked)
    monkeypatch.setattr(fresh, "preflight", lambda *a, **kw: ({1}, {"/admin": b"hash"}))
    monkeypatch.setattr(secret_preflight, "verify_admin_password", lambda *a: None)
    monkeypatch.setattr(fresh, "confirm", lambda *a: None)
    calls = []
    monkeypatch.setattr(fresh.subprocess, "run", lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(migration, "verify_layout", lambda *a: {"/": "uuid"})
    monkeypatch.setattr(migration, "verify_target", lambda *a: {"/": "uuid"})
    monkeypatch.setattr(fresh, "publish_credentials", lambda *a: None)
    return plan, tmp_path, calls


def test_cancel_never_runs_disko(execution, monkeypatch):
    plan, state, calls = execution

    def cancel(*a):
        raise fresh.Error("cancelled")

    monkeypatch.setattr(fresh, "confirm", cancel)
    with pytest.raises(fresh.Error, match="cancelled"):
        fresh.install(plan, state, state, apply=True)
    assert not calls
    assert not (state / "fresh-install.json").exists()


def test_changed_disk_after_prompt_never_runs_disko(execution, monkeypatch):
    plan, state, calls = execution
    probes = iter([({1}, {"/admin": b"hash"}), ({2}, {"/admin": b"hash"})])
    monkeypatch.setattr(fresh, "preflight", lambda *a, **kw: next(probes))
    with pytest.raises(fresh.Error, match="changed"):
        fresh.install(plan, state, state, apply=True)
    assert not calls


@pytest.mark.parametrize(
    "status", ["formatting", "interrupted", "installed-awaiting-cold-boot"]
)
def test_any_existing_attempt_refuses_formatting(execution, status):
    plan, state, calls = execution
    (state / "fresh-install.json").write_text(json.dumps({"status": status}))
    with pytest.raises(fresh.Error, match="already started"):
        fresh.install(plan, state, state, apply=True)
    assert not calls


def test_failure_durable_before_child_and_never_reformatted(execution, monkeypatch):
    plan, state, calls = execution

    def failure(*args, **kwargs):
        assert (
            json.loads((state / "fresh-install.json").read_text())["status"]
            == "formatting"
        )
        assert kwargs["pass_fds"] == (123,)
        assert "IN_DISKO_TEST" not in kwargs["env"]
        assert "password" not in kwargs["env"]
        calls.append(args)
        raise fresh.Error("power lost")

    monkeypatch.setenv("IN_DISKO_TEST", "1")
    monkeypatch.setenv("password", "must-not-inherit")
    monkeypatch.setattr(fresh.subprocess, "run", failure)
    with pytest.raises(fresh.Error, match="power lost"):
        fresh.install(plan, state, state, apply=True)
    assert (
        json.loads((state / "fresh-install.json").read_text())["status"]
        == "interrupted"
    )
    with pytest.raises(fresh.Error, match="already started"):
        fresh.install(plan, state, state, apply=True)
    assert len(calls) == 1


def test_wrong_admin_password_prevents_erasure(execution, monkeypatch):
    plan, state, calls = execution

    def refuse(*a):
        raise fresh.Error("wrong password")

    monkeypatch.setattr(secret_preflight, "verify_admin_password", refuse)
    with pytest.raises(fresh.Error, match="wrong password"):
        fresh.install(plan, state, state, apply=True)
    assert not calls


@pytest.mark.parametrize("occupied", [False, True])
def test_preview_never_locks_or_creates_state(execution, monkeypatch, capsys, occupied):
    monkeypatch.setattr(fresh, "verify_existing_arrays", lambda *a: None)
    plan, state, calls = execution
    monkeypatch.setattr(migration, "probe_disks", lambda *a: {1})
    monkeypatch.setattr(migration, "verify_installer", lambda *a: None)
    monkeypatch.setattr(migration, "verify_unmounted_targets", lambda *a: None)
    root = state / "mnt"
    root.mkdir()
    monkeypatch.setattr(fresh, "Path", lambda path: root if path == "/mnt" else Path(path))
    if occupied:
        (root / "usb").mkdir()
        with pytest.raises(fresh.Error, match="unused"):
            fresh.install(plan, state / "absent", state, apply=False)
        assert not calls and not (state / "absent").exists()
        return
    fresh.install(plan, state / "absent", state, apply=False)
    assert not calls and not (state / "absent").exists()
    output = capsys.readouterr().out
    assert "test-host from revision abc" in output
    assert "WOULD ERASE /dev/disk/by-id/test — serial TEST — 4096 bytes" in output
    assert "No changes made" in output and "have not been checked" in output


def test_mutable_plan_is_rejected(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text("{}")
    with pytest.raises(fresh.Error, match="immutable"):
        fresh.load_plan(plan)


@pytest.fixture
def credential_root(tmp_path, monkeypatch):
    original = fresh.Path
    monkeypatch.setattr(
        fresh, "Path", lambda p: tmp_path if p == "/mnt" else original(p)
    )
    monkeypatch.setattr(fresh, "encrypted_storage", lambda p: False)
    monkeypatch.setattr(
        migration, "target_private", lambda p, **kw: tmp_path / p.lstrip("/")
    )
    return tmp_path


def test_credential_copy_never_overwrites_existing(credential_root):
    tmp_path = credential_root
    fresh.publish_credentials({"/secret/key": b"existing"})
    with pytest.raises(fresh.Error, match="differs"):
        fresh.publish_credentials({"/secret/key": b"replacement"})
    assert (tmp_path / "secret/key").read_bytes() == b"existing"
    assert (tmp_path / "secret/key").stat().st_mode & 0o777 == 0o600


def test_credential_destination_cannot_escape(tmp_path, monkeypatch):
    original = fresh.Path
    monkeypatch.setattr(
        fresh, "Path", lambda p: tmp_path if p == "/mnt" else original(p)
    )
    (tmp_path / "secret").symlink_to(tmp_path.parent, target_is_directory=True)
    with pytest.raises(fresh.Error, match="symbolic"):
        fresh.publish_credentials({"/secret/key": b"secret"})


def test_nix_literals_preserve_interpolation_characters():
    assert fresh.nix_string("serial-${danger}") == '"serial-\\${danger}"'


def test_inspect_dispatch_does_not_enter_migration(monkeypatch):
    calls = []
    monkeypatch.setattr(fresh, "main", calls.append)
    cli.main(["inspect", "gc-02"])
    assert calls == [["--inspect", "gc-02"]]


@pytest.mark.nix_eval  # migration.evaluate runs nix eval
def test_current_host_credential_contract_evaluates():
    # Exercise the actual Nix option graph: retired application LUKS options
    # previously made every annotation-host plan fail during evaluation.
    config = migration.evaluate(Path(__file__).resolve().parents[1], "gc-02")
    paths = {item["path"] for item in config["secret_contract"]["items"]}
    assert config["admin"]["hash_file"] in paths
    assert not {"encrypted-data-key", "encrypted-data-uuid"} & {
        item["id"] for item in config["secret_contract"]["items"]
    }


def test_inspect_refuses_wrong_live_mount(monkeypatch):
    import socket
    from lx_administration.storage import boot

    monkeypatch.setattr(socket, "gethostname", lambda: "test-host")
    monkeypatch.setattr(
        migration,
        "evaluate",
        lambda *a: {
            "mounts": {
                "/": {
                    "device": "/dev/mapper/cryptroot",
                    "fsType": "btrfs",
                    "options": [],
                }
            },
            "crypttab": "",
        },
    )

    def wrong(*args, **kwargs):
        raise ValueError("Wrong backing device")

    monkeypatch.setattr(boot, "verify_mount", wrong)
    monkeypatch.setattr(
        migration, "verify_accounts", lambda *a: pytest.fail("stop first")
    )
    with pytest.raises(ValueError, match="Wrong backing device"):
        fresh.inspect("test-host", Path("/release"))


def test_inspection_never_certifies_the_plaintext_bridge(monkeypatch, capsys):
    from types import SimpleNamespace
    from lx_administration.storage import boot

    device = "/dev/mapper/cryptroot"
    monkeypatch.setattr(boot, "os", SimpleNamespace(stat=lambda path: SimpleNamespace(st_rdev=1)))
    root = {"device": device, "fsType": "ext4", "options": []}
    monkeypatch.setattr("socket.gethostname", lambda: "test-host")
    monkeypatch.setattr(migration, "evaluate", lambda *a: {"mounts": {"/": root}, "crypttab": ""})
    monkeypatch.setattr(migration, "verify_accounts", lambda *a: pytest.fail("unverified root"))
    monkeypatch.setattr(boot, "probe", lambda *a: {"filesystems": [{"source": device, "fstype": "ext4"}]})
    monkeypatch.setattr(boot, "encrypted_storage", lambda path: True)
    boot.verify_mount("/", device, "ext4")  # The migration path still accepts the authorized bridge.
    with pytest.raises(ValueError, match="Plaintext root bridge.*devenv shell luxnix setup"):
        fresh.inspect("test-host", Path("/release"))
    assert "verified" not in capsys.readouterr().out


def test_inspection_needs_a_root_mount(monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "test-host")
    monkeypatch.setattr(migration, "evaluate", lambda *a: {"mounts": {}, "crypttab": ""})
    with pytest.raises(fresh.Error, match="persistent root mount"):
        fresh.inspect("test-host", Path("/release"))


def test_foreign_partition_label_is_rejected_before_formatting(monkeypatch):
    plan = {
        "partition_devices": ["/dev/disk/by-partlabel/root"],
        "config": {"mounts": {}},
    }
    monkeypatch.setattr(fresh.os.path, "exists", lambda p: True)
    monkeypatch.setattr(migration, "device_disks", lambda p: {2})
    with pytest.raises(fresh.Error, match="another disk"):
        fresh.verify_named_devices(plan, {1})
    fresh.verify_named_devices(plan, {2})


def test_migration_journal_is_never_reused(execution):
    plan, state, calls = execution
    (state / "plan.json").write_text("preservation evidence")
    with pytest.raises(fresh.Error, match="Migration state"):
        fresh.install(plan, state, state, apply=True)
    assert not calls
    assert (state / "plan.json").read_text() == "preservation evidence"


@pytest.mark.parametrize(
    "crypttab", ["", "\n \n", "# no secondary disks\n  # root only\n"]
)
def test_root_only_inspection_accepts_empty_contract(monkeypatch, crypttab, capsys):
    from lx_administration.storage import boot

    calls = []
    monkeypatch.setattr("socket.gethostname", lambda: "test-host")
    monkeypatch.setattr(
        migration,
        "evaluate",
        lambda *a: {
            "mounts": {
                "/": {
                    "device": "/dev/mapper/cryptroot",
                    "fsType": "btrfs",
                    "options": [],
                }
            },
            "crypttab": crypttab,
        },
    )
    monkeypatch.setattr(boot, "verify_mount", lambda *a, **k: calls.append("mount"))
    monkeypatch.setattr(
        boot, "verify_unlock", lambda *a: pytest.fail("no secondary disk")
    )
    monkeypatch.setattr(
        migration, "verify_accounts", lambda *a: calls.append("account")
    )
    fresh.inspect("test-host", Path("/release"))
    assert calls == ["mount", "account"]
    assert "no changes made" in capsys.readouterr().out


@pytest.mark.parametrize(
    "crypttab", ["data /dev/disk/by-id/data", "data /dev/data /key luks extra"]
)
def test_inspection_rejects_malformed_substantive_contract(monkeypatch, crypttab):
    monkeypatch.setattr("socket.gethostname", lambda: "test-host")
    monkeypatch.setattr(
        migration, "evaluate", lambda *a: {"mounts": {}, "crypttab": crypttab}
    )
    with pytest.raises(fresh.Error, match="secondary-key contract"):
        fresh.inspect("test-host", Path("/release"))


@pytest.fixture
def recovery(execution, monkeypatch):
    plan, state, calls = execution
    monkeypatch.setattr(migration, "private_path", lambda *a, **k: None)
    monkeypatch.setattr(migration, "probe_disks", lambda *a: {1})
    monkeypatch.setattr(migration, "verify_installer", lambda *a: None)
    monkeypatch.setattr(fresh, "independent", lambda *a: None)
    monkeypatch.setattr(fresh, "credential_files", lambda *a: {"/admin": b"hash"})
    monkeypatch.setattr(fresh, "verify_credential_copies", lambda *a, **k: None)
    monkeypatch.setattr(fresh, "publish_credentials", lambda *a, **k: None)
    original_path = fresh.Path
    monkeypatch.setattr(
        fresh,
        "Path",
        lambda p: (
            FakeProfile()
            if p == "/mnt/nix/var/nix/profiles/system"
            else original_path(p)
        ),
    )
    return plan, state, calls


class FakeProfile:
    def resolve(self):
        return "/closure"


@pytest.mark.parametrize("interrupt", ["credentials", "install"])
def test_resume_continues_checkpoint_without_formatting(
    recovery, monkeypatch, interrupt
):
    plan, state, calls = recovery
    original_publish = fresh.publish_credentials

    def fail_publish(*a, **k):
        raise fresh.Error("interrupted credential copy")

    def run(args, **kwargs):
        calls.append(args)
        if args[0] == "nixos-install" and interrupt == "install":
            raise fresh.Error("interrupted system installation")

    monkeypatch.setattr(fresh.subprocess, "run", run)
    if interrupt == "credentials":
        monkeypatch.setattr(fresh, "publish_credentials", fail_publish)
    with pytest.raises(fresh.Error, match="interrupted"):
        fresh.install(plan, state, state, apply=True)
    record = json.loads((state / "fresh-install.json").read_text())
    assert record["status"] == "interrupted" and record["mounts"] == {"/": "uuid"}
    monkeypatch.setattr(fresh, "publish_credentials", original_publish)
    monkeypatch.setattr(fresh.subprocess, "run", lambda args, **k: calls.append(args))
    before = (state / "fresh-install.json").read_bytes()
    fresh.install(plan, state, state, apply=False, resume=True)
    assert (state / "fresh-install.json").read_bytes() == before
    fresh.install(plan, state, state, apply=True, resume=True)
    assert sum(args[0] == "/disko" for args in calls) == 1
    assert (
        json.loads((state / "fresh-install.json").read_text())["status"]
        == "installed-awaiting-cold-boot"
    )


@pytest.mark.parametrize(
    "change", ["plan", "mounts", "checkpoint", "hardware", "credentials"]
)
def test_resume_refuses_changed_or_uncertain_target(recovery, monkeypatch, change):
    plan, state, calls = recovery
    record = {
        "plan_id": migration.digest(plan),
        "status": "interrupted",
        "mounts": {"/": "uuid"},
    }
    if change == "plan":
        record["plan_id"] = "other-plan"
    elif change == "mounts":
        record["mounts"] = {"/": "other-filesystem"}
    elif change == "checkpoint":
        record.pop("mounts")
    elif change == "hardware":
        monkeypatch.setattr(
            migration,
            "probe_disks",
            lambda *a: (_ for _ in ()).throw(fresh.Error("wrong hardware")),
        )
    else:
        monkeypatch.setattr(
            fresh,
            "verify_credential_copies",
            lambda *a, **k: (_ for _ in ()).throw(
                fresh.Error("conflicting credential")
            ),
        )
    (state / "fresh-install.json").write_text(json.dumps(record))
    before = (state / "fresh-install.json").read_bytes()
    with pytest.raises(fresh.Error):
        fresh.install(plan, state, state, apply=True, resume=True)
    assert not calls
    assert (state / "fresh-install.json").read_bytes() == before


def test_partial_credentials_preserved_and_conflicts_precede_missing_writes(
    credential_root,
):
    tmp_path = credential_root
    fresh.publish_credentials({"/key": b"original"})
    before = (tmp_path / "key").stat()
    fresh.publish_credentials({"/key": b"original", "/other": b"missing"})
    after = (tmp_path / "key").stat()
    assert before.st_ino == after.st_ino and before.st_mtime_ns == after.st_mtime_ns
    with pytest.raises(fresh.Error, match="differs"):
        fresh.publish_credentials({"/new": b"must-not-write", "/key": b"replacement"})
    assert not (tmp_path / "new").exists()


def test_fresh_children_inherit_global_and_stable_state_locks(recovery, monkeypatch):
    plan, state, calls = recovery

    @contextmanager
    def state_lock(*args, **kwargs):
        yield 456

    def run(args, **kwargs):
        assert kwargs["pass_fds"] == (123, 456)
        calls.append(args)

    monkeypatch.setattr(migration, "locked_state", state_lock)
    monkeypatch.setattr(fresh.subprocess, "run", run)
    fresh.install(plan, state, state, apply=True)
    assert [args[0] for args in calls] == ["/disko", "nixos-install"]


@pytest.mark.nix_eval  # migration.evaluate runs nix eval
def test_gc10_both_installation_workflows_evaluate():
    config = migration.evaluate(Path(__file__).resolve().parents[1], "gc-10")
    assert len(config["disks"]) == 2
    assert config["in_place"]["arrays"] == []
    assert config["in_place"]["secondary"] == [
        {
            "name": "luxnix-app-storage",
            "device": "/dev/disk/by-partlabel/btrfs_data01_p1",
            "fs_type": "btrfs",
        }
    ]
    assert "/run/media/admin/Backup-24-11" not in config["mounts"]
    assert (
        config["mounts"]["/var/lib/lx-annotate"]["device"]
        == "/dev/mapper/luxnix-app-storage"
    )
    migration.validate_in_place(config)
    fresh.validate_config(config)


@pytest.mark.parametrize("disks", [{"system": "/dev/disk/by-id/other"}, {"system": "/dev/system", "data": "/dev/data"}])
def test_preparation_requires_exact_selection(monkeypatch, tmp_path, disks):
    import yaml

    value = spec("disposable")
    profile = tmp_path / "profile.yml"
    profile.write_text(yaml.safe_dump(value))
    monkeypatch.setattr(migration, "source_identity", lambda p: {})
    monkeypatch.setattr(
        migration,
        "evaluate",
        lambda *a: {"disks": disks},
    )
    monkeypatch.setattr(fresh, "validate_config", lambda c: None)
    monkeypatch.setattr(migration, "run", lambda *a, **k: pytest.fail("no build"))
    with pytest.raises(fresh.Error, match="every evaluated"):
        fresh.prepare(profile)


def test_iso_build_uses_validated_bundle_and_reports_digest(tmp_path, monkeypatch, capsys):
    profile = tmp_path / "host.yml"
    profile.write_text(json.dumps(spec()))
    disk = spec()["disks"][0]["path"]
    monkeypatch.setattr(migration, "source_identity", lambda path: {"revision": "abc"})
    monkeypatch.setattr(migration, "evaluate", lambda *a: {"disks": {"system": disk}})
    monkeypatch.setattr(fresh, "validate_config", lambda config: None)
    image = tmp_path / "iso/luxnix-test-host-abc.iso"
    image.parent.mkdir()
    image.write_bytes(b"fixture")
    calls = []
    monkeypatch.setattr(migration, "run", lambda *args, **kw: calls.append(args) or str(tmp_path))
    cli.main(["install", "--profile", str(profile), "--iso"])
    command, = calls
    assert command[:2] == ("nix", "build") and "--no-update-lock-file" in command
    assert all(command[command.index(flag) + 1] == "1" for flag in (
        "--max-jobs", "--cores", "max-substitution-jobs"
    ))
    assert "isoNixpkgs = f.inputs.nixpkgs" in command[-1]
    output = capsys.readouterr().out
    assert str(image) in output and migration.file_digest(image) in output
    assert "No USB written" in output


@pytest.mark.parametrize("extra", [[], ["--check-profile", "p"], ["--profile", "p", "--apply"]])
def test_iso_is_build_only(extra, monkeypatch):
    monkeypatch.setattr(fresh, "prepare", lambda *a, **k: pytest.fail("unexpected build"))
    with pytest.raises(SystemExit) as stopped:
        cli.main(["install", "--iso", *extra])
    assert stopped.value.code == 2


def test_iso_rejects_missing_empty_or_ambiguous_image(tmp_path, monkeypatch):
    monkeypatch.setattr(fresh, "prepare", lambda *a, **k: str(tmp_path))
    directory = tmp_path / "iso"
    directory.mkdir()
    for name in (None, "empty.iso", "another.iso"):
        if name:
            (directory / name).touch()
        with pytest.raises(fresh.Error, match="one nonempty"):
            fresh.prepare_iso(tmp_path / "profile.yml")


def test_check_profile_offline(tmp_path, monkeypatch, capsys):
    profile = tmp_path / "host.yml"
    profile.write_text(json.dumps(spec()))
    monkeypatch.setattr(
        migration, "source_identity", lambda *_: pytest.fail("release access")
    )
    monkeypatch.setattr(
        fresh.subprocess, "run", lambda *a, **k: pytest.fail("external command")
    )
    args = ["install", "--check-profile", str(profile)]
    cli.main(args)
    output = capsys.readouterr().out
    assert "test-host (fresh)" in output and "Disk count: 1" in output
    assert "hardware unchecked" in output
    for extra in (["--apply"], ["--profile", str(profile)], ["--inspect", "test-host"]):
        with pytest.raises(SystemExit) as stopped:
            cli.main(args + extra)
        assert stopped.value.code == 2


@pytest.mark.parametrize("key", ["host", "serial"])
@pytest.mark.parametrize("option", ["--profile", "--check-profile"])
def test_profile_rejects_duplicate_keys_before_release(
    tmp_path, monkeypatch, capsys, key, option
):
    profile = tmp_path / "host.yml"
    profile.write_text(
        json.dumps(spec()).replace(f'"{key}":', f'"{key}": "ignored", "{key}":')
    )
    monkeypatch.setattr(
        migration, "source_identity", lambda *_: pytest.fail("release access")
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main(["install", option, str(profile)])
    assert stopped.value.code == 1
    error = capsys.readouterr().err
    assert "duplicate keys" in error and "ignored" not in error


@pytest.mark.parametrize(
    "change",
    [
        {"checkout": "relative"},
        {"hardware_uuid": "-" * 36},
        {"installation": []},
        {"schema_version": True},
        {"disks": [spec()["disks"][0] | {"path": "/dev/disk/by-id/.."}]},
    ],
)
def test_invalid_profile_fields(change):
    with pytest.raises(ValueError):
        fresh.validate_profile(spec() | change)


def test_interrupted_delivery_converges_without_rewrites(credential_root, monkeypatch):
    values = {"/one": b"first", "/two": b"second"}
    create = fresh.atomic_create_file

    def interrupt(**kwargs):
        create(**kwargs)
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(fresh, "atomic_create_file", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            fresh.publish_credentials(values)
    first = (credential_root / "one").stat()
    fresh.publish_credentials(values)
    monkeypatch.setattr(
        fresh, "atomic_create_file", lambda **kw: pytest.fail("rewrite")
    )
    fresh.publish_credentials(values)
    assert (credential_root / "one").stat().st_ino == first.st_ino
    assert (credential_root / "two").read_bytes() == values["/two"]


def test_plaintext_destination_blocks_entire_batch(credential_root, monkeypatch):
    monkeypatch.setattr(fresh, "encrypted_storage", lambda path: path.name == "two")
    with pytest.raises(fresh.Error, match="encrypted"):
        fresh.publish_credentials({"/one": b"first", "/two": b"second"})
    assert not list(credential_root.iterdir())


@pytest.mark.parametrize("apply", [False, True])
def test_completed_resume_requires_all_credentials(recovery, monkeypatch, apply):
    plan, state, calls = recovery
    journal = state / "fresh-install.json"
    journal.write_text(
        json.dumps(
            {
                "plan_id": migration.digest(plan),
                "status": "installed-awaiting-cold-boot",
                "mounts": {"/": "uuid"},
            }
        )
    )
    before = journal.read_bytes()

    def missing(values, *, allow_missing=False):
        if not allow_missing:
            raise fresh.Error("missing credential")

    monkeypatch.setattr(fresh, "verify_credential_copies", missing)
    with pytest.raises(fresh.Error, match="missing credential"):
        fresh.install(plan, state, state, apply=apply, resume=True)
    assert not calls and journal.read_bytes() == before


def test_install_detects_credential_drift_before_completion(recovery, monkeypatch):
    plan, state, calls = recovery

    def check(values):
        assert calls[-1][0][0][0] == "nixos-install"
        raise fresh.Error("credential drift")

    monkeypatch.setattr(fresh, "verify_credential_copies", check)
    with pytest.raises(fresh.Error, match="credential drift"):
        fresh.install(plan, state, state, apply=True)
    assert (
        json.loads((state / "fresh-install.json").read_text())["status"]
        == "interrupted"
    )


def test_empty_nested_credential_directory_is_not_delivery(tmp_path, monkeypatch):
    (tmp_path / "keys" / "empty").mkdir(parents=True)
    monkeypatch.setattr(migration, "private_path", lambda *a, **k: None)
    monkeypatch.setattr(fresh, "encrypted_storage", lambda path: False)
    config = {
        "admin": {"hash_file": "/password", "source": None},
        "secret_contract": {"items": [{"path": "/keys"}]},
    }
    with pytest.raises(fresh.Error, match="Empty provisioning"):
        fresh.credential_files({"config": config}, tmp_path)


def test_missing_copy_fails_final_verification(credential_root, monkeypatch):
    monkeypatch.setattr(fresh, "atomic_create_file", lambda **kw: None)
    with pytest.raises(fresh.Error, match="Missing provisioned credential"):
        fresh.publish_credentials({"/one": b"first"})


@pytest.mark.parametrize("mode", ["fresh", "disposable"])
def test_profile_from_declared_disks_is_private_and_exclusive(mode, tmp_path, monkeypatch):
    from lx_administration.storage import boot_setup

    expected = spec(mode)
    expected.update(checkout=str(Path.cwd()), root_encryption="luks2")
    expected["disks"].append({"path": "/dev/disk/by-id/data", "serial": "0012", "size_bytes": 8192})
    selected = {disk["path"]: disk for disk in expected["disks"]}
    monkeypatch.setattr(migration, "source_identity", lambda checkout: {})
    monkeypatch.setattr(migration, "evaluate", lambda *a: {"disks": dict(enumerate(selected))})

    def inspect_disk(path, *, children):
        assert not children
        disk = selected[path]
        return boot_setup.BlockDevice(
            path=path,
            type="disk",
            size=disk["size_bytes"],
            serial=disk["serial"],
            fstype=None,
            uuid=None,
            mountpoints=[],
        )

    monkeypatch.setattr(boot_setup, "inspect_disk", inspect_disk)
    output = tmp_path / "host.yml"
    args = [
        "profile",
        expected["host"],
        "--" + expected["source_retention"],
        "--output",
        str(output),
        "--hardware-uuid",
        expected["hardware_uuid"],
    ]
    cli.main(args)
    assert fresh.read_profile(output) == expected
    assert output.stat().st_mode & 0o777 == 0o600
    before = output.stat().st_ino
    with pytest.raises(SystemExit) as stopped:
        cli.main(args)
    assert stopped.value.code == 1
    assert output.stat().st_ino == before


@pytest.mark.parametrize("options", [[], ["--new-disks", "--discard-approved"], ["--new-disks", "--apply"]])
def test_profile_requires_one_explicit_selection(options, tmp_path):
    output = tmp_path / "host.yml"
    with pytest.raises(SystemExit) as stopped:
        cli.main(["profile", "test-host", "--output", str(output), *options])
    assert stopped.value.code == 2 and not output.exists()


def test_bundle_lists_only_required_paths(monkeypatch, capsys):
    plan = {
        "config": {
            "admin": {"hash_file": "/boot-copy", "source": "/source"},
            "secret_contract": {"items": [{"path": "/source"}, {"path": "/app/key"}]},
        }
    }
    monkeypatch.setattr(fresh, "load_plan", lambda _: plan)
    monkeypatch.setattr(fresh, "credential_files", lambda *a: pytest.fail("credential access"))
    args = ["--plan", "/bundle", "--list-credentials"]
    fresh.main(args)
    output = capsys.readouterr()
    assert output.out.splitlines() == ["/app/key", "/boot-copy", "/source"]
    assert "--apply" in output.err and output.err.endswith("/boot-copy /source\n")
    with pytest.raises(SystemExit) as stopped:
        fresh.main([*args, "--apply"])
    assert stopped.value.code == 2


def test_profile_refuses_checkout_output_before_probing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(migration, "source_identity", lambda *_: pytest.fail("unexpected probe"))
    with pytest.raises(SystemExit) as stopped:
        cli.main(["profile", "test-host", "--new-disks", "--output", "host.yml"])
    assert stopped.value.code == 2 and not (tmp_path / "host.yml").exists()


def test_console_access_without_ssh_preserves_remote_and_migration_checks(monkeypatch, tmp_path):
    admin: dict = dict(normal=True, wheel=True, hash_file="/hash", keys=[])
    config: dict = dict(admin=admin, disks={}, remote_unlock={"enable": False}, secure_boot=False,
                  resume_device="", swap_devices=[],
                  in_place=dict(root_fs_type="btrfs", arrays=[], other_encrypted=[]),
                  mounts={}, secret_contract=dict(vault_server=False, openbao=False))
    fresh.validate_config(config)
    monkeypatch.setattr(migration, "target_private", lambda path, root: tmp_path / "hash")
    checked = []
    monkeypatch.setattr(migration, "account_hash", checked.append)
    plan = {"config": config, "spec": {"installation": "fresh"}}
    migration.verify_accounts(plan)
    assert checked == [tmp_path / "hash"]
    for installation, remote in (("fresh", True), ("in-place", False)):
        plan["spec"]["installation"] = installation
        config["remote_unlock"]["enable"] = remote
        with pytest.raises(fresh.Error, match="SSH"):
            migration.verify_accounts(plan)
    config["remote_unlock"]["enable"] = False
    admin["hash_file"] = None
    with pytest.raises(fresh.Error, match="password"):
        fresh.validate_config(config)


@pytest.fixture
def initial_admin(tmp_path, monkeypatch):
    plan = {
        "spec": spec(),
        "config": {
            "admin": {"name": "admin", "hash_file": "/boot/hash", "source": "/vault/hash"},
            "secret_contract": {"items": [{"path": "/boot/hash", "kind": "account"}]},
        },
    }
    monkeypatch.setattr(migration, "private_path", lambda *a, **k: None)
    monkeypatch.setattr(fresh, "encrypted_storage", lambda path: False)
    monkeypatch.setattr(fresh.sys.stdin, "isatty", lambda: True)
    return plan, tmp_path


@pytest.mark.parametrize("source", [None, "/vault/hash"])
def test_first_password_before_erase(initial_admin, source, monkeypatch, capsys):
    plan, media = initial_admin
    plan["config"]["admin"]["source"] = source
    password = "test-only initial password"
    entries = iter([password, password, password])
    monkeypatch.setattr(fresh.getpass, "getpass", lambda prompt: next(entries))
    monkeypatch.setattr(migration, "installer_lock", unlocked)
    monkeypatch.setattr(migration, "locked_state", unlocked)
    monkeypatch.setattr(
        fresh, "preflight",
        lambda plan, state, root, **kw: ({1}, fresh.credential_files(plan, root, **kw)),
    )

    def cancel(*args):
        raise fresh.Error("cancelled")

    monkeypatch.setattr(fresh, "confirm", cancel)
    for _ in range(2):
        with pytest.raises(fresh.Error, match="cancelled"):
            fresh.install(plan, media, media, apply=True)
        values = fresh.credential_files(plan, media)
        assert len(values) == (2 if source else 1)
        assert len(set(values.values())) == 1
        assert values["/boot/hash"].startswith(b"$6$")
        for name in values:
            assert (media / name.lstrip("/")).stat().st_mode & 0o777 == 0o600
    assert next(entries, None) is None
    assert password not in str(capsys.readouterr())


@pytest.mark.parametrize("problem", ["short", "mismatch", "plaintext", "linked", "no-terminal"])
def test_initial_password_refusal_writes_nothing(initial_admin, monkeypatch, problem):
    plan, media = initial_admin
    entries = iter(["short"] if problem == "short" else ["test-only password", "different"])
    monkeypatch.setattr(fresh.getpass, "getpass", lambda prompt: next(entries))
    if problem == "plaintext":
        monkeypatch.setattr(fresh, "encrypted_storage", lambda path: True)
    if problem == "linked":
        (media / "vault").symlink_to(media)
    if problem == "no-terminal":
        monkeypatch.setattr(fresh.sys.stdin, "isatty", lambda: False)
    with pytest.raises(fresh.Error):
        fresh.initialize_admin(plan, media)
    assert not list(media.rglob("hash"))


def test_partial_or_resume_requires_staged_hashes(initial_admin):
    plan, media = initial_admin
    with pytest.raises(FileNotFoundError):
        fresh.credential_files(plan, media)
    (media / "vault").mkdir()
    existing = media / "vault/hash"
    existing.write_bytes(b"existing")
    with pytest.raises(FileNotFoundError):
        fresh.credential_files(plan, media, allow_new_admin=True)
    assert existing.read_bytes() == b"existing"


def test_first_password_still_requires_other_credentials(initial_admin):
    plan, media = initial_admin
    plan["config"]["secret_contract"]["items"].append({"path": "/client", "kind": "account"})
    with pytest.raises(FileNotFoundError, match="client"):
        fresh.credential_files(plan, media, allow_new_admin=True)
    assert not list(media.iterdir())


@pytest.fixture
def live_console(initial_admin, monkeypatch):
    plan, parent = initial_admin
    plan["source"] = {"revision": "abc"}
    state, credentials = parent / "state", parent / "credentials"
    credentials.mkdir()
    monkeypatch.setattr(fresh.os, "geteuid", lambda: 0)
    monkeypatch.setattr(fresh, "Path", lambda path: parent if path == "/sys/firmware/efi" else Path(path))
    monkeypatch.setattr(fresh, "live_disks", lambda plan: {1})
    monkeypatch.setattr(fresh, "check_target", lambda plan: {1})
    monkeypatch.setattr(fresh, "independent", lambda *args: None)
    calls = []
    monkeypatch.setattr(fresh, "install", lambda *args, **kw: calls.append((args, kw)))
    monkeypatch.setattr(fresh, "load_plan", lambda _: plan)

    def run(*answers):
        monkeypatch.setattr(fresh.sys.stdout, "isatty", lambda: True)
        replies = iter(["p", str(state), str(credentials), *answers])
        monkeypatch.setattr("builtins.input", lambda prompt: next(replies))
        fresh.main(["--plan", "/bundle", "--guide"])

    return run, plan, state, credentials, calls


def test_live_guide_requires_explicit_choice_after_checks(live_console, capsys):
    run, plan, state, credentials, calls = live_console
    run("", "", "q")
    assert not calls and not state.exists() and not list(credentials.iterdir())
    output = capsys.readouterr().out
    assert "WOULD ERASE" in output and "first administrator password" in output
    run("", "c")
    assert calls == [((plan, state, credentials), {"apply": True, "resume": False})]


def test_live_guide_reports_all_missing_inputs_without_contents(live_console, capsys):
    run, plan, state, credentials, calls = live_console
    plan["config"]["secret_contract"]["items"].extend([{"path": "/app"}, {"path": "/client"}])
    run("", "q")
    output = capsys.readouterr().out
    assert "Missing staged credentials" in output and "/app, /client" in output
    assert not calls and not state.exists()


def test_live_guide_stays_in_recovery_after_failed_check(live_console, monkeypatch):
    run, plan, state, credentials, calls = live_console
    state.mkdir()
    journal = state / "fresh-install.json"
    journal.touch()
    attempts = []

    def preview(*args):
        attempts.append(args)
        if len(attempts) == 1:
            journal.unlink()
            raise fresh.Error("media unavailable")
        raise fresh.Error("missing checkpoint")

    monkeypatch.setattr(fresh, "preview_recovery", preview)
    run("", "", "q")
    assert len(attempts) == 1 and not calls
    journal.touch()
    monkeypatch.setattr(fresh, "preview_recovery", lambda *args: False)
    run("", "c")
    assert calls == [((plan, state, credentials), {"apply": True, "resume": True})]


@pytest.mark.parametrize("extra", [["--apply"], ["--resume"], ["--list-credentials"], ["--state", "/data"]])
def test_live_guide_rejects_mixed_modes(extra):
    with pytest.raises(SystemExit) as stopped:
        fresh.main(["--plan", "/bundle", "--guide", *extra])
    assert stopped.value.code == 2


def test_live_guide_blocks_legacy_boot_before_probing(live_console, monkeypatch, capsys):
    run, _, state, _, calls = live_console
    monkeypatch.setattr(fresh, "Path", lambda path: state if path == "/sys/firmware/efi" else Path(path))
    monkeypatch.setattr(fresh, "live_disks", lambda plan: pytest.fail("unexpected disk access"))
    with pytest.raises(SystemExit) as stopped:
        run()
    assert stopped.value.code == 1 and "UEFI" in capsys.readouterr().err
    assert not calls and not state.exists()


def test_live_guide_rechecks_failed_media_without_applying(live_console, monkeypatch, capsys):
    run, _, state, _, calls = live_console
    attempts = []

    def refuse(path, disks):
        attempts.append(path)
        raise fresh.Error("media overlaps installation disks")

    monkeypatch.setattr(fresh, "independent", refuse)
    run("", "c", "", "q")
    assert attempts == [state.parent, state.parent]
    assert "overlaps installation disks" in capsys.readouterr().out
    assert not calls and not state.exists()


@pytest.mark.parametrize(
    "resume,swaps,accepted",
    [
        ("", [], True),
        ("/dev/mapper/cryptswap", ["/dev/mapper/cryptswap"], True),
        ("/dev/disk/by-label/nixos", [], False),
        ("/dev/disk/by-label/nixos", ["/dev/mapper/cryptswap"], False),
    ],
)
def test_resume_device_must_be_configured_swap(resume, swaps, accepted):
    admin: dict = dict(normal=True, wheel=True, hash_file="/hash", keys=["key"])
    config: dict = dict(admin=admin, disks={}, remote_unlock={"enable": False}, secure_boot=False,
                  resume_device=resume, swap_devices=swaps,
                  in_place=dict(root_fs_type="btrfs", arrays=[], other_encrypted=[]),
                  mounts={}, secret_contract=dict(vault_server=False, openbao=False))
    if accepted:
        fresh.validate_config(config)
    else:
        with pytest.raises(fresh.Error, match="resumeDevice"):
            fresh.validate_config(config)
