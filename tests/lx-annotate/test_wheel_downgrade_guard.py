from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile

import pytest
import yaml

from nix_eval_helpers import REPO_FLAKE_URI, REPO_ROOT, eval_json

MODULE_ROOT = REPO_ROOT / "modules/nixos/services/lx-annotate-local"
spec = importlib.util.spec_from_file_location(
    "wheel_downgrade_guard", MODULE_ROOT / "scripts/wheel-downgrade-guard.py"
)
assert spec and spec.loader
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def report(name: str, version: str) -> dict:
    return {
        "version": "1",
        "install": [{"metadata": {"name": name, "version": version}}],
    }


@pytest.mark.parametrize("name", sorted(guard.PROTECTED_PACKAGES))
def test_each_protected_distribution_rejects_downgrade(name: str) -> None:
    with pytest.raises(ValueError, match="Refusing shared-runtime downgrade"):
        guard.validate_report(report(name, "1.1"), {name: guard.Version("1.2")})


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"version": "1"},
        {"version": "2", "install": []},
        {"version": "1", "install": [{}]},
        report("foo\n--no-index", "1.0"),
        report("--extra-index-url", "1.0"),
        {"version": "1", "install": [{"metadata": {"name": "lx-dtypes"}}]},
    ],
)
def test_missing_or_malformed_reports_fail_closed(payload: object) -> None:
    with pytest.raises(ValueError):
        guard.validate_report(payload, {})


def test_local_versions_and_unchanged_packages_are_preserved() -> None:
    installed = {
        "lx-dtypes": guard.Version("0.2.35+reviewed.1"),
        "endoreg-db": guard.Version("1.1.7"),
    }
    with pytest.raises(ValueError, match="downgrade"):
        guard.validate_report(report("lx_dtypes", "0.2.35"), installed)
    assert (
        guard.validate_report({"version": "1", "install": []}, installed) == installed
    )


def test_application_wheel_metadata_checked_before_resolver(tmp_path: Path) -> None:
    wheel = tmp_path / "candidate.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr(
            "lx_annotate-1.2.2.dist-info/METADATA",
            "Name: lx-annotate\nVersion: 1.2.2\n",
        )
    with pytest.raises(ValueError, match="downgrade"):
        guard.validate_wheel(wheel, "1.2.2", {"lx-annotate": guard.Version("1.3.1")})
    with pytest.raises(ValueError, match="configured packageVersion"):
        guard.validate_wheel(wheel, "1.3.1", {})


def test_override_resolution_exposes_an_already_installed_downgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = []

    def resolve(command, **kwargs):
        captured.append(command)
        # pip must report even a requested version already installed before the
        # application step; otherwise the projected .36 -> .34 downgrade hides.
        assert "--force-reinstall" in command
        return subprocess.CompletedProcess(
            command, 0, json.dumps(report("lx-dtypes", "0.2.34")), ""
        )

    monkeypatch.setattr(guard.subprocess, "run", resolve)
    with pytest.raises(ValueError, match="0.2.36 -> 0.2.34"):
        guard.check_plan(
            ["lx-dtypes==0.2.34"],
            ["--no-index", "--find-links", "/wheelhouse"],
            {"lx-dtypes": guard.Version("0.2.36")},
            no_deps=True,
        )
    assert captured[0][-5:] == [
        "lx-dtypes==0.2.34",
        "--dry-run",
        "--report",
        "-",
        "--quiet",
    ]


def test_resolver_failure_never_becomes_empty_admission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        guard.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command, 1, "", "private resolver diagnostics"
        ),
    )
    with pytest.raises(ValueError, match="no packages installed"):
        guard.check_plan(["candidate.whl"], [], {})


def test_constraints_publish_exact_local_versions_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lx_administration.utils import file_operations

    monkeypatch.setitem(sys.modules, "wheel_guard_file_operations", file_operations)
    target = tmp_path / "application.constraints"
    guard.write_constraints(target, {"lx-dtypes": guard.Version("0.2.35+reviewed.1")})
    assert target.read_text() == "lx-dtypes==0.2.35+reviewed.1\n"
    assert target.stat().st_mode & 0o777 == 0o600
    assert list(tmp_path.iterdir()) == [target]


def _wheel(
    wheelhouse: Path, name: str, version: str, requires: str = "", *,
    tag: str = "py3-none-any", hls_contract: str = "hls_state_v1",
) -> Path:
    root = f"{name}-{version}"
    wheel = wheelhouse / f"{root}-py3-none-any.whl"
    with ZipFile(wheel, "w") as archive:
        archive.writestr(
            f"{root}.dist-info/METADATA",
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{requires}",
        )
        archive.writestr(
            f"{root}.dist-info/WHEEL",
            f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {tag}\n",
        )
        if name == "endoreg_db":
            archive.writestr(
                "endoreg_db/utils/rust_backend.py",
                "def has_native_capability(name, contract):\n"
                f"    return (name, contract) == ('hls_state_machine', {hls_contract!r})\n",
            )
        if name == "lx_annotate":
            archive.writestr(
                f"{root}.dist-info/entry_points.txt",
                "[console_scripts]\n" + "".join(
                    f"lx-annotate-{command} = lx_annotate.cli:{command.replace('-', '_')}\n"
                    for command in (
                        "web", "worker", "migrate", "manage", "celery", "watch",
                        "load-base-data", "export-frames", "import-sap", "provision-hub-nodes",
                    )
                ),
            )
            archive.writestr(
                "lx_annotate/settings/settings_base.py",
                "from endoreg_db.utils.paths import get_runtime_paths\npaths = get_runtime_paths()\n",
            )
            archive.writestr("lx_annotate/staticfiles/main.js", "export {};")
            archive.writestr(
                "lx_annotate/staticfiles/.vite/manifest.json",
                '{"src/main.ts":{"file":"main.js","isEntry":true}}',
            )
        archive.writestr(
            f"{root}.dist-info/RECORD", "".join(f"{key},,\n" for key in archive.namelist())
        )
    return wheel


def test_offline_pip_replays_admitted_dependencies_and_separate_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lx_administration.utils import file_operations

    monkeypatch.setitem(sys.modules, "wheel_guard_file_operations", file_operations)

    app = _wheel(tmp_path, "lx_annotate", "1.0", "Requires-Dist: lx_test_helper>=1\n")
    _wheel(tmp_path, "lx_test_helper", "1.0")
    _wheel(tmp_path, "lx_test_helper", "2.0")
    offline = ["--no-index", "--ignore-installed", "--find-links", str(tmp_path)]
    app_plan = guard.check_plan([str(app)], offline, {})
    override = ["lx-test-helper==1.0"]
    override_plan = guard.check_plan(override, offline, app_plan, no_deps=True)
    assert app_plan["lx-test-helper"] == guard.Version("2.0")
    assert override_plan["lx-test-helper"] == guard.Version("1.0")

    # A new wheel appears between resolution and execution.
    _wheel(tmp_path, "lx_test_helper", "3.0")
    for step, requirements, plan in [
        ("application", [str(app)], app_plan),
        ("override", override, override_plan),
    ]:
        constraints = tmp_path / f"{step}.constraints"
        guard.write_constraints(constraints, plan)
        replay = guard.check_plan(
            requirements, [*offline, "--constraint", str(constraints)], {}, no_deps=step == "override"
        )
        assert replay["lx-test-helper"] == plan["lx-test-helper"]


def test_installs_use_separate_validated_constraints() -> None:
    source = (MODULE_ROOT / "config.nix").read_text()
    guard_position = source.index("${wheelDowngradeGuard}/guard.py")
    installs = [
        line
        for line in source.splitlines()
        if '/bin/pip"}' in line and " install " in line
    ]
    assert len(installs) == 3
    assert all(source.index(line) > guard_position for line in installs)
    assert all(
        '--constraint "$application_constraints"' in line for line in installs[:2]
    )
    assert '--constraint "$override_constraints"' in installs[2]
    assert "--force-reinstall" in installs[2]


def test_schema_compatibility_precedes_migration_and_legacy_repair() -> None:
    source = (MODULE_ROOT / "subservices/lx-annotate-migrate.nix").read_text()
    script = source[source.index("set -euo pipefail") :]
    assert script.index("check_migration_compatibility") < script.index(
        "migrate --noinput"
    )
    assert script.rindex("check_migration_compatibility") < script.index(
        'call_command("repair_legacy_migration_history"'
    )
    assert (
        "check_migration_compatibility"
        in (MODULE_ROOT / "subservices/lx-annotate-preflight.nix").read_text()
    )


@pytest.mark.parametrize(
    ("migration_status", "retry_status", "backfill_status"),
    [(0, 0, 0), (3, 0, 0), (1, 0, 0), (0, 0, 1), (1, 1, 0), (1, 3, 0)],
)
@pytest.mark.parametrize(("site_node", "require_timelines"), [(True, True), (True, False), (False, False)])
def test_pts_failure_does_not_trigger_schema_repair(
    migration_status: int, retry_status: int, backfill_status: int, site_node: bool, require_timelines: bool,
) -> None:
    source = (MODULE_ROOT / "subservices/lx-annotate-migrate.nix").read_text()
    script = source.split("set -euo pipefail", 1)[1].split("\n  '';", 1)[0]
    script = script.replace(
        "${effectiveRuntimePackage}/bin/lx-annotate-manage", "manage"
    ).replace(
        "${lib.boolToString cfg.runtime.requireVideoTimelineBackfill}",
        "true" if require_timelines else "false",
    )
    background = site_node and not require_timelines
    script = re.sub(
        r'\$\{\s*lib\.boolToString\s*\(\s*cfg\.runtime\.deploymentRole == "site_node"'
        r' && !cfg\.runtime\.requireVideoTimelineBackfill\s*\)\s*\}',
        "true" if background else "false",
        script,
    )
    # Exercise the actual shell control flow with deterministic command outcomes.
    script = script.replace("exec manage", "manage")
    command = f"""
manage() {{
  if [ "$1" = shell ] && [[ "${{3:-}}" == *"call_command(Command()"* ]]; then
    set -- schema-only
  fi
  echo "$1"
  if [ "$1" = backfill_video_timelines ]; then
    return {backfill_status}
  fi
  if [ "$1" = migrate ] || [ "$1" = schema-only ]; then
    if [ "${{attempted:-0}}" = 0 ]; then
      attempted=1
      return {migration_status}
    fi
    return {retry_status}
  fi
  return 0
}}
set -euo pipefail
{script}
"""
    result = subprocess.run(["bash", "-c", command], capture_output=True, text=True)
    final_migration = retry_status if migration_status == 1 else migration_status
    if final_migration == 1:
        exit_status = 1
    elif final_migration == 3:
        exit_status = 3 if require_timelines or background else 0
    else:
        exit_status = backfill_status if require_timelines else 0
    assert result.returncode == exit_status, result.stderr
    assert result.stdout.splitlines().count("shell") == (1 if migration_status == 1 else 0)
    commands = result.stdout.splitlines()
    assert commands.count("backfill_video_timelines") == (1 if not background and not final_migration else 0)
    assert ("migrate" in commands) != background
    assert ("schema-only" in commands) == background


def test_rendered_guard_ships_filesystem_helper_and_schema_gates() -> None:
    rendered = eval_json(
        """
        let
          f = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          c = f.nixosConfigurations.gc-02.config;
        in {
          runtime = builtins.readFile
            "${c.services.lx-annotate.package}/libexec/lx-annotate-wheel-runtime-lib";
          migrate = builtins.readFile
            c.systemd.services.lx-annotate-migrate.serviceConfig.ExecStart;
          preflight = builtins.readFile
            c.systemd.services.lx-annotate-preflight.serviceConfig.ExecStart;
        }
        """
    )
    match = re.search(r"(/nix/store/[^\s]+/guard.py)", rendered["runtime"])
    assert match
    guard_path = Path(match[1])
    assert (
        guard_path.read_bytes()
        == (MODULE_ROOT / "scripts/wheel-downgrade-guard.py").read_bytes()
    )
    assert (
        guard_path.with_name("wheel_guard_file_operations.py").read_bytes()
        == (REPO_ROOT / "lx_administration/utils/file_operations.py").read_bytes()
    )
    helper_spec = importlib.util.spec_from_file_location(
        "rendered_guard_helpers", guard_path.with_name("wheel_guard_file_operations.py")
    )
    assert helper_spec and helper_spec.loader
    helper = importlib.util.module_from_spec(helper_spec)
    helper_spec.loader.exec_module(helper)
    assert callable(helper.atomic_write_file)
    assert rendered["migrate"].index("check_migration_compatibility") < rendered[
        "migrate"
    ].index("migrate --noinput")
    assert "check_migration_compatibility" in rendered["preflight"]


@pytest.mark.parametrize(
    ("stderr", "category"),
    [
        (
            "ERROR: No matching distribution found for endoreg-db==1.3.15",
            "distribution_unavailable",
        ),
        ("ERROR: ResolutionImpossible", "dependency_conflict"),
        ("CERTIFICATE_VERIFY_FAILED", "tls_verification_failed"),
        (
            "NewConnectionError\n"
            "ERROR: No matching distribution found for endoreg-db==1.3.15",
            "index_unreachable",
        ),
        ("No space left on device", "storage_full"),
        ("Permission denied", "permission_denied"),
        ("private build failure", "resolver_error"),
    ],
)
def test_resolver_errors_have_safe_actionable_categories(
    stderr: str, category: str
) -> None:
    summary = guard.resolver_failure_summary(stderr)
    assert f"category={category}" in summary
    assert "private" not in summary


def test_missing_requirement_is_reported_without_index_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stderr = (
        "Looking in indexes: https://user:secret@index.invalid/simple?token=secret\n"
        "ERROR: No matching distribution found for endoreg-db==1.3.15\n"
    )
    monkeypatch.setattr(
        guard.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", stderr),
    )
    with pytest.raises(ValueError) as error:
        guard.check_plan(["candidate.whl"], [], {})
    assert "requirements=endoreg-db==1.3.15" in str(error.value)
    assert "phase=application" in str(error.value)
    assert "secret" not in str(error.value)
    assert "index.invalid" not in str(error.value)
    assert "no packages installed" in str(error.value)


@pytest.mark.parametrize(
    "requirement",
    [
        "package @ https://user:secret@example.invalid/wheel.whl",
        "/private/secret.whl",
        "package==1.0 https://user:secret@example.invalid",
    ],
)
def test_unrecognized_requirement_text_is_never_echoed(requirement: str) -> None:
    summary = guard.resolver_failure_summary(
        "ERROR: No matching distribution found for " + requirement
    )
    assert "secret" not in summary
    assert "example.invalid" not in summary
    assert "requirements=" not in summary


def test_check_only_does_not_write_constraints(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "guard.py",
            "--wheel",
            str(tmp_path / "candidate.whl"),
            "--expected-version",
            "1.3.13",
            "--check-only",
        ],
    )
    monkeypatch.setattr(guard, "installed_versions", lambda: {})
    monkeypatch.setattr(guard, "validate_wheel", lambda *args: None)
    monkeypatch.setattr(guard, "check_plan", lambda *args, **kwargs: {})

    def unexpected_write(*args):
        raise AssertionError("Read-only admission wrote constraints")

    monkeypatch.setattr(guard, "write_constraints", unexpected_write)
    guard.main()
    assert list(tmp_path.iterdir()) == []


def test_online_preparation_waits_for_network_and_offline_does_not() -> None:
    rendered = eval_json("""
      let
        f = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        c = f.nixosConfigurations.gc-02.config;
        offline = (f.nixosConfigurations.gc-02.extendModules {
          modules = [({ lib, ... }: {
            services.luxnix.lxAnnotateLocal.runtime.wheelhousePath =
              lib.mkForce /var/lib/lx-annotate/wheelhouse;
          })];
        }).config;
      in {
        onlineAfter = c.systemd.services.lx-annotate-wheel-runtime.after;
        onlineWants = c.systemd.services.lx-annotate-wheel-runtime.wants;
        offlineAfter = offline.systemd.services.lx-annotate-wheel-runtime.after;
        requires = c.systemd.services.lx-annotate-wheel-runtime.requires;
        activationCompatibility = builtins.fromJSON
          c.environment.etc."luxnix/activation-compatibility.json".text;
      }
    """)
    assert "network-online.target" in rendered["onlineAfter"]
    assert "network-online.target" in rendered["onlineWants"]
    assert "network-online.target" not in rendered["offlineAfter"]
    assert "lx-annotate-runtime-env.service" in rendered["requires"]
    # Acknowledged activation now binds rollback to the evaluated stateful footprint.
    # Failure/acknowledgement behavior is exercised by tests/test_activation.py.
    assert rendered["activationCompatibility"]["version"] == 1
    assert set(rendered["activationCompatibility"]) == {
        "version",
        "activation",
        "units",
        "etc",
        "filesystems",
    }


@pytest.mark.parametrize("persisted", ["active", "older", None])
def test_managed_deployment_detects_unpersisted_activation(tmp_path: Path, persisted):
    handlers = yaml.safe_load(
        (REPO_ROOT / "ansible/roles/managed/handlers/main.yml").read_text()
    )
    deploy = next(item for item in handlers if item["name"] == "Run nho")
    assert (
        "sudo nixos-rebuild switch --flake"
        in deploy["ansible.builtin.expect"]["command"]
    )
    check = next(item for item in handlers if item.get("listen") == "Run nho")
    active = tmp_path / "active"
    active.mkdir()
    older = tmp_path / "older"
    older.mkdir()
    profile = tmp_path / "system"
    if persisted is not None:
        profile.symlink_to(tmp_path / persisted)
    script = (
        check["ansible.builtin.shell"]
        .replace("/run/current-system", str(active))
        .replace("/nix/var/nix/profiles/system", str(profile))
    )
    result = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    assert (result.returncode == 0) == (persisted == "active")


def test_offline_store_admission_and_failed_replacement(tmp_path: Path) -> None:
    import shutil
    import signal
    import time

    scripts = MODULE_ROOT / "scripts"
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    build = tmp_path / "build"
    build.mkdir()
    stamp = tmp_path / "stamp"
    release = tmp_path / "release"
    shutil.copy(scripts / "wheel-downgrade-guard.py", build / "guard.py")
    shutil.copy(REPO_ROOT / "lx_administration/utils/file_operations.py", build / "wheel_guard_file_operations.py")

    requires = "Requires-Dist: lx-dtypes\nRequires-Dist: endoreg-db\n"
    _wheel(wheelhouse, "onnxruntime", "1.0")
    _wheel(wheelhouse, "onnxruntime_gpu", "1.0")
    app = _wheel(wheelhouse, "lx_annotate", "1.0", requires + "Requires-Dist: onnxruntime\n")
    _wheel(wheelhouse, "lx_dtypes", "1.0")
    db = _wheel(wheelhouse, "endoreg_db", "1.0")
    env = dict(
        os.environ, wheel=str(app), wheelhouse=str(wheelhouse), python=sys.executable,
        checker=str(scripts / "wheel-static-check.py"), guard=str(build / "guard.py"),
        version="1.0", overrides="[]", TMPDIR=str(build), out=str(release),
    )
    stage = ["bash", str(scripts / "offline-wheel.sh")]
    subprocess.run(stage, env=env, check=True, timeout=60)
    assert not stamp.exists()
    assert (release / "staticfiles/main.js").is_file()
    def admission(path: Path, version: str) -> list[str]:
        return [
            str(path / "bin/python"), "-sE", env["guard"], "--publish-store", str(tmp_path / "legacy"),
            "--expected-version", version, "--previous-stamp", str(stamp),
        ]

    publish = admission(release, "1.0")
    check = [publish[0], "-IB", *publish[2:], "--check-only"]
    subprocess.run(check, check=True)
    assert not stamp.exists()
    subprocess.run(publish, check=True)
    admitted = stamp.read_bytes()
    assert admitted.startswith(f"store:{release}\n".encode())

    gpu = requires + "Requires-Dist: onnxruntime-gpu\n"
    conflict = _wheel(wheelhouse, "lx_annotate", "1.2", gpu + "Requires-Dist: onnxruntime\n")
    rejected = subprocess.run(
        stage, env={**env, "wheel": str(conflict), "version": "1.2", "out": str(tmp_path / "conflict")},
        capture_output=True, text=True, timeout=60,
    )
    assert rejected.returncode and "Conflicting ONNX Runtime providers" in rejected.stderr
    assert stamp.read_bytes() == admitted

    # Repackaging the same version with a compatible tag removes the pip warning.
    # Both variants still need to match the admitted archive.
    unknown = _wheel(wheelhouse, "lx_annotate", "1.3", requires + "Requires-Dist: decord==0.6.0\n")
    for tag in ("cp36-cp36m-manylinux2010_x86_64", "py3-none-any"):
        _wheel(wheelhouse, "decord", "0.6.0", tag=tag)
        rejected = subprocess.run(
            stage, env={**env, "wheel": str(unknown), "version": "1.3", "out": str(tmp_path / tag)},
            capture_output=True, text=True, timeout=60,
        )
        assert rejected.returncode and "Unrecognized Decord wheel" in rejected.stderr
        assert stamp.read_bytes() == admitted

    # A rebuilt generation with unchanged protected versions can roll back.
    rebuilt = tmp_path / "rebuilt"
    subprocess.run(stage, env={**env, "out": str(rebuilt)}, check=True, timeout=60)
    subprocess.run(admission(rebuilt, "1.0"), check=True)
    assert stamp.read_bytes().startswith(f"store:{rebuilt}\n".encode())
    subprocess.run(publish, check=True)
    assert stamp.read_bytes() == admitted

    db.unlink()
    failed = subprocess.run(stage, env={**env, "out": str(tmp_path / "replacement")}, timeout=60)
    assert failed.returncode != 0
    assert stamp.read_bytes() == admitted
    subprocess.run([publish[0], "-m", "pip", "check"], check=True)
    # Even a resolvable backend version can lack the required native contract.
    _wheel(wheelhouse, "endoreg_db", "1.1", hls_contract="hls_state_v0")
    incompatible = tmp_path / "incompatible"
    rejected = subprocess.run(
        stage, env={**env, "out": str(incompatible)}, capture_output=True, text=True, timeout=60,
    )
    assert rejected.returncode and "Missing native capability: hls_state_machine/hls_state_v1" in rejected.stderr
    assert not (incompatible / "staticfiles").exists()
    assert stamp.read_bytes() == admitted

    # Kill the actual installer midway through creating a new generation.
    _wheel(wheelhouse, "endoreg_db", "1.1")
    upgrade = _wheel(wheelhouse, "lx_annotate", "1.1", gpu)
    interrupted = tmp_path / "interrupted"
    env.update(wheel=str(upgrade), version="1.1", out=str(interrupted))
    with subprocess.Popen(stage, env=env, start_new_session=True) as installer:
        deadline = time.monotonic() + 30
        try:
            while not (interrupted / "pyvenv.cfg").exists():
                assert installer.poll() is None and time.monotonic() < deadline
                time.sleep(0.01)
        finally:
            if installer.poll() is None:
                os.killpg(installer.pid, signal.SIGKILL)
        assert installer.wait(timeout=10) == -signal.SIGKILL
    assert stamp.read_bytes() == admitted
    subprocess.run([publish[0], "-m", "pip", "check"], check=True)

    next_release = tmp_path / "next"
    subprocess.run(stage, env={**env, "out": str(next_release)}, check=True, timeout=60)
    assert stamp.read_bytes() == admitted
    subprocess.run(admission(next_release, "1.1"), check=True)
    assert guard.previous_versions(stamp, None)["endoreg-db"] == guard.Version("1.1")
    newer = stamp.read_bytes()
    for command in (check, publish):
        rejected = subprocess.run(command, capture_output=True, text=True)
        assert rejected.returncode != 0
        assert "downgrade" in rejected.stderr
        assert stamp.read_bytes() == newer


@pytest.mark.parametrize("record", ["", "sto", "store:/release\n", "store:/release\n{}\n", "garbage\n"])
def test_corrupt_release_stamp_is_not_a_legacy_install(tmp_path, record):
    stamp = tmp_path / "stamp"
    stamp.write_text(record)
    with pytest.raises(ValueError):
        guard.previous_versions(stamp, None)


def test_store_to_mutable_checks_unchanged_dependencies(tmp_path, monkeypatch):
    stamp = tmp_path / "stamp"
    versions = {name: "2.0" for name in guard.PROTECTED_PACKAGES}
    stamp.write_text("store:/release\n" + json.dumps(versions, sort_keys=True) + "\n")
    app = _wheel(tmp_path, "lx_annotate", "2.0")
    monkeypatch.setattr(sys, "argv", [
        "guard", "--wheel", str(app), "--expected-version", "2.0", "--previous-stamp", str(stamp),
        "--check-only", "--", "--no-index",
    ])
    baseline = {key: guard.Version(value) for key, value in versions.items()}
    monkeypatch.setattr(guard, "installed_versions", lambda: baseline)
    guard.main()
    baseline["lx-dtypes"] = guard.Version("1.0")
    with pytest.raises(ValueError, match="downgrade"):
        guard.main()


@pytest.mark.parametrize("linked", ["directory", "wheel"])
def test_offline_store_rejects_unbound_links(tmp_path, linked):
    source = tmp_path / "source"
    source.mkdir()
    wheel = _wheel(source, "lx_test_helper", "1.0")
    wheels = tmp_path / "wheels"
    if linked == "directory":
        wheels.symlink_to(source)
    else:
        wheels.mkdir()
        (wheels / wheel.name).symlink_to(wheel)
    result = subprocess.run(
        ["bash", str(MODULE_ROOT / "scripts/offline-wheel.sh")],
        env={"PATH": os.environ["PATH"], "wheelhouse": str(wheels), "out": str(tmp_path / "release")},
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode and "without symlinks" in result.stderr
    assert not (tmp_path / "release").exists()


def test_store_wheelhouse_selects_immutable_assets_and_runtime(tmp_path):
    wheel = _wheel(tmp_path, "lx_test_helper", "1.0")
    digest = subprocess.check_output(["nix", "hash", "path", str(tmp_path)], text=True).strip()
    fixture = """
      let
        f = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        pkgs = f.inputs.nixpkgs.legacyPackages.x86_64-linux;
        source = builtins.path { path = __SOURCE__; name = "test-wheels"; };
        wheelhouse = attrs: pkgs.runCommand "offline-input" attrs "cp -R ${source} $out";
        pinned = { outputHashMode = "recursive"; outputHashAlgo = "sha256"; outputHash = __PIN__; };
        configured = attrs: (f.nixosConfigurations.gc-02.extendModules {
          modules = [({ lib, ... }: {
            services.luxnix.lxAnnotateLocal.runtime.wheelhousePath =
              lib.mkForce (wheelhouse attrs);
          })];
        }).config;
        c = configured pinned;
        app = c.services.lx-annotate;
        hostname = c.services.luxnix.lxAnnotateLocal.django.hostname;
      in
    """.replace("__SOURCE__", json.dumps(str(tmp_path))).replace("__PIN__", json.dumps(digest))
    rendered = eval_json(fixture + """{
        preflight = c.environment.etc."luxnix/wheel-preflight".source.text;
        unpinned = (builtins.tryEval (configured {}).services.lx-annotate.package.buildCommand).success;
        runtime = app.package.buildCommand;
        django = app.extraEnv.DJANGO_STATIC_ROOT;
        nginx = c.services.nginx.virtualHosts.${hostname}.locations."/static/".alias;
      }
    """)
    assert not rendered["unpinned"]
    assert "/bin/python -IB " in rendered["preflight"]
    assert "--publish-store" in rendered["preflight"] and "--check-only" in rendered["preflight"]
    assert "/nix/store/" in rendered["django"] and "-lx-annotate-offline-" in rendered["django"]
    assert rendered["nginx"] == rendered["django"] + "/"
    assert rendered["django"] in rendered["runtime"]
    assert "--publish-store" in rendered["runtime"]
    assert "/bin/pip" not in rendered["runtime"]

    # The offline build below needs the builder's own inputs (stdenvNoCC) in the
    # store. Fetch them first with an unpinned build of the same command, so the
    # check does not depend on what earlier tests or the CI cache left behind.
    subprocess.run(
        ["nix", "build", "--no-link", "--impure", "--option", "builders", "", "--expr",
         fixture.replace("__LUXNIX_FLAKE_URI__", REPO_FLAKE_URI) + "wheelhouse {}"],
        timeout=600, check=True,  # uncaptured: pytest shows Nix's stderr on failure
    )

    # Keep the name and version. Changing even an unused archive must fail before staging.
    with ZipFile(wheel, "a") as archive:
        archive.writestr("lx_test_helper/changed.py", "changed = True")
    result = subprocess.run(
        ["nix", "build", "--offline", "--no-link", "--impure", "--option", "builders", "",
         "--max-jobs", "1", "--cores", "1", "--expr",
         fixture.replace("__LUXNIX_FLAKE_URI__", REPO_FLAKE_URI) + "wheelhouse pinned"],
        text=True, capture_output=True, timeout=120,
    )
    assert result.returncode and "hash mismatch" in result.stderr and digest in result.stderr
