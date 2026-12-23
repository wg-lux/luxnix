from __future__ import annotations

import os
import re
import stat
import ssl
import subprocess
import sys
import textwrap
import venv
from zipfile import ZipFile

import pytest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_NIX = (
    REPO_ROOT / "modules" / "nixos" / "services" / "lx-annotate-local" / "config.nix"
)
WHEEL_FILENAME = "0123456789abcdef0123456789abcdef-lx_annotate-0.0.3-py3-none-any.whl"
CANONICAL_WHEEL_FILENAME = "lx_annotate-0.0.3-py3-none-any.whl"
PIP_INSTALL_PREFIX = "pip:install --upgrade"


def _installed_venv(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "venv"
    venv.EnvBuilder(with_pip=True, symlinks=True).create(root)
    python = root / "bin/python"
    site = root / f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    metadata = site / "lx_annotate-1.5.5.dist-info/METADATA"
    metadata.parent.mkdir()
    metadata.write_text("Name: lx-annotate\nVersion: 1.5.5\n")
    return root, python, metadata


@pytest.mark.parametrize("broken", [False, True])
def test_python_repair_preserves_downgrade_evidence(tmp_path: Path, broken: bool):
    root, python, metadata = _installed_venv(tmp_path)
    old = tmp_path / "old-python"
    old.symlink_to(sys.executable)
    python.unlink()
    python.symlink_to(old)
    if broken:
        old.unlink()
    helper = CONFIG_NIX.parent / "scripts/wheel-python-repair.py"
    subprocess.run([sys.executable, str(helper), str(root)], check=True)
    assert python.resolve() == Path(sys.executable).resolve()
    assert metadata.read_text() == "Name: lx-annotate\nVersion: 1.5.5\n"
    guard_path = CONFIG_NIX.parent / "scripts/wheel-downgrade-guard.py"
    result = subprocess.run(
        [str(python), "-c", f"import runpy; g = runpy.run_path({str(guard_path)!r}); "
         "g['reject_downgrade']('lx-annotate', g['Version']('1.5.4'), g['installed_versions']())"],
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "Refusing shared-runtime downgrade: lx-annotate 1.5.5 -> 1.5.4" in result.stderr


def test_python_repair_rejects_abi_change_without_mutation(tmp_path: Path):
    root = tmp_path / "venv"
    (root / "bin").mkdir(parents=True)
    (root / "pyvenv.cfg").write_text("version = 2.7.18\n")
    python = root / "bin/python"
    python.symlink_to("/missing/interpreter")
    result = subprocess.run(
        [sys.executable, str(CONFIG_NIX.parent / "scripts/wheel-python-repair.py"), str(root)],
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "explicit runtime migration" in result.stderr
    assert os.readlink(python) == "/missing/interpreter"


@pytest.mark.parametrize("valid_bundle", [False, True])
def test_ca_repair_recovers_collected_store_links_without_rebinding_python(tmp_path, valid_bundle):
    root = tmp_path / "venv"
    site = root / f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    links = [site / "certifi/cacert.pem", site / "pip/_vendor/certifi/cacert.pem"]
    for link in links:
        link.parent.mkdir(parents=True)
        link.symlink_to("/nix/store/collected-ca/cacert.pem")
    (root / "pyvenv.cfg").write_text("version = 3.12.0\n")
    metadata = site / "existing-package.dist-info"
    metadata.write_text("preserve installed-version evidence")
    bundle = tmp_path / "system.crt"
    cert = ssl.create_default_context().get_ca_certs(binary_form=True)[0]
    bundle.write_text(ssl.DER_cert_to_PEM_cert(cert) if valid_bundle else "invalid CA")
    result = subprocess.run(
        [sys.executable, str(CONFIG_NIX.parent / "scripts/wheel-python-repair.py"),
         str(root), "--ca-bundle", str(bundle)], capture_output=True, text=True,
    )
    assert (result.returncode == 0) is valid_bundle
    assert metadata.read_text() == "preserve installed-version evidence"
    assert not (root / "bin").exists()
    for link in links:
        assert os.readlink(link) == (str(bundle) if valid_bundle else "/nix/store/collected-ca/cacert.pem")


def _extract_function(function_name: str) -> str:
    source = CONFIG_NIX.read_text(encoding="utf-8")
    match = re.search(
        rf"^(?P<indent>[ \t]*){function_name}\(\) \{{\n",
        source,
        flags=re.MULTILINE,
    )
    assert match is not None, f"Could not locate {function_name} in {CONFIG_NIX}"
    indent = match.group("indent")
    lines = source[match.end() :].splitlines()
    body_lines: list[str] = []
    for line in lines:
        if line.rstrip() == f"{indent}}}":
            break
        body_lines.append(line)
    else:
        raise AssertionError(
            f"Could not locate end of {function_name} in {CONFIG_NIX}"
        )

    body = textwrap.dedent("\n".join(body_lines))
    # Shell installer tests stub Python/pip; the real CA operation is covered above.
    body = body.replace(
        '"$python_bin" ${./scripts/wheel-python-repair.py} '
        '${lib.escapeShellArg runtimeWheelVenvPath} --ca-bundle "$ca_bundle"',
        'true',
    )
    body = re.sub(r"\$\{pkgs\.[^}]+\}/bin/([A-Za-z0-9_.+-]+)", r"\1", body)
    # Convert the runtime paths quoted by Nix to the test shell's variables.
    for variable in (
        "runtimeRootPath", "runtimeWheelRootPath", "runtimeWheelVenvPath",
        "runtimeStaticRootPath", "envConfDir", "envDataDir",
    ):
        body = body.replace("${lib.escapeShellArg " + variable + "}", '"${' + variable + '}"')
    body = re.sub(
        r'\$\{lib\.escapeShellArg ("\$\{runtime\w+Path\}/[^"]+")\}',
        r"\1",
        body,
    )
    replacements = {
        "config.security.pki.caBundle": '"${SYSTEM_CA_BUNDLE:-/etc/ssl/certs/ca-certificates.crt}"',
        "(builtins.toJSON wheelDependencyOverrides)": "'[]'",
        "wheelFilePath": '"${wheelFilePath}"',
        "wheelhousePath": '"${WHEELHOUSE_PATH:-}"',
        "pythonInterpreter": '"${pythonInterpreter}"',
        "packageVersion": '"${EXPECTED_PACKAGE_VERSION:-0.0.3}"',
        "wheelDependencyOverrideArgs": '"${WHEEL_DEPENDENCY_OVERRIDES:-endoreg-db==1.0.1.8}"',
        "wheelDependencyOverrideHash": '"${WHEEL_DEPENDENCY_OVERRIDES_HASH:-test-overrides-hash}"',
    }
    for expression, replacement in replacements.items():
        body = body.replace("${lib.escapeShellArg " + expression + "}", replacement)
    body = body.replace("${wheelDowngradeGuard}", "/test-wheel-downgrade-guard")
    body = body.replace(
        "${./scripts/wheel-python-repair.py}", str(CONFIG_NIX.parent / "scripts/wheel-python-repair.py")
    )
    body = body.replace("''${", "${")
    return f"{function_name}() {{\n{body}\n}}"


def _make_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.mark.parametrize("command", [
    "lx-annotate-web", "lx-annotate-worker",
    "lx-annotate-recover-data", "lx-annotate-provision-hub-nodes",
    "lx-annotate-storage-relief", "lx-annotate-acceptance", "lx-annotate-check-static",
])
@pytest.mark.parametrize("runtime_state", ["prepared", "unprepared", "missing-command"])
def test_operational_wrappers_use_prepared_wheel(
    tmp_path: Path, command: str, runtime_state: str,
):
    out = tmp_path / "wrapper"
    runtime = tmp_path / "venv"
    (out / "bin").mkdir(parents=True)
    (out / "libexec").mkdir()
    (runtime / "bin").mkdir(parents=True)
    log = tmp_path / "calls.log"
    (out / "libexec/lx-annotate-wheel-runtime-lib").write_text(
        'lx_annotate_wheel_ensure() {\n'
        '  test "$LX_ANNOTATE_WHEEL_INSTALL_ALLOWED" = false || exit 90\n'
        '  printf "ensure\\n" >> "$CALLS_LOG"\n'
        '  test "$RUNTIME_STATE" != unprepared || exit 91\n'
        '}\n'
        'lx_annotate_wheel_export_secret_env() { printf "env\\n" >> "$CALLS_LOG"; }\n'
        'lx_annotate_wheel_sync_static() { exit 92; }\n'
        'lx_annotate_wheel_exec() { exec "$@"; }\n'
    )
    if runtime_state != "missing-command":
        _make_executable(runtime / "bin" / command,
                         '#!/usr/bin/env bash\nprintf "arg:%s\\n" "$@" >> "$CALLS_LOG"\nexit 23\n')
    call = re.search(rf"^    make_entrypoint {re.escape(command)} .+$",
                     CONFIG_NIX.read_text(), re.MULTILINE)
    assert call is not None, f"Missing wheel wrapper for {command}"
    env = dict(os.environ, out=str(out), runtimeWheelVenvPath=str(runtime),
               CALLS_LOG=str(log), RUNTIME_STATE=runtime_state)
    subprocess.run(["bash", "-eu", "-c",
                    _extract_function("make_entrypoint")
                    + "\n" + call.group()], env=env, check=True)
    result = subprocess.run(
        ["bash", str(out / "bin" / command), "--config", "path with spaces", "*"],
        env=env, capture_output=True, text=True,
    )
    if runtime_state == "prepared":
        assert result.returncode == 23
        assert log.read_text().splitlines() == [
            "ensure", "env", "arg:--config", "arg:path with spaces", "arg:*",
        ]
    elif runtime_state == "unprepared":
        assert result.returncode == 91
        assert log.read_text().splitlines() == ["ensure"]
    else:
        assert result.returncode == 1
        assert f"does not expose console script: {command}" in result.stderr
        assert log.read_text().splitlines() == ["ensure", "env"]


class WheelRuntime:
    """One isolated installation, with the paths used by the Nix wrapper."""

    def __init__(self, tmp_path: Path):
        self.root = tmp_path / "runtime-root"
        self.app = self.root / "wheel-app"
        self.venv = self.app / ".venv"
        self.calls_log = tmp_path / "calls.log"
        self.fake_python = tmp_path / "fake-python"
        self.wheel = tmp_path / WHEEL_FILENAME
        self.wheel.write_bytes(b"fake-wheel")
        self.env = {
            "runtimeRootPath": str(self.root),
            "runtimeWheelRootPath": str(self.app),
            "runtimeWheelVenvPath": str(self.venv),
            "envConfDir": str(tmp_path / "conf"),
            "envDataDir": str(tmp_path / "data"),
            "runtimeStaticRootPath": str(tmp_path / "static"),
            "wheelFilePath": str(self.wheel),
            "pythonInterpreter": str(self.fake_python),
        }

    def run(self, commands: str = "lx_annotate_wheel_ensure", **env: str) -> subprocess.CompletedProcess[str]:
        script = _extract_function("lx_annotate_wheel_ensure")
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script + "\n" + commands],
            env=os.environ | self.env | env,
            capture_output=True,
            text=True,
        )

    def expected_pip_calls(self, wheelhouse: Path | None = None) -> list[str]:
        offline = f"--no-index --find-links {wheelhouse} " if wheelhouse else ""
        wheel = self.root / CANONICAL_WHEEL_FILENAME
        application = f"--constraint {self.root / '.wheel-application.constraints'}"
        overrides = f"--constraint {self.root / '.wheel-overrides.constraints'}"
        return [
            f"{PIP_INSTALL_PREFIX} {offline}{wheel} {application}",
            f"pip:install --force-reinstall --no-deps {wheel} {application}",
            f"{PIP_INSTALL_PREFIX} --no-deps {offline}endoreg-db==1.0.1.8 --force-reinstall {overrides}",
        ]

    def prepare_tools(self, directory: Path, *, slow_pip: bool = False) -> None:
        directory.mkdir(parents=True)
        _make_executable(
            directory / "python",
            "#!/usr/bin/env bash\n"
            'if [ "${1:-}" = "-c" ]; then printf \'0.0.3\\n\'; fi\n'
            "exit 0\n",
        )
        delay = "sleep 0.2\n" if slow_pip else ""
        _make_executable(
            directory / "pip",
            f'#!/usr/bin/env bash\nprintf \'pip:%s\\n\' "$*" >> "{self.calls_log}"\n{delay}exit 0\n',
        )

    def prepare_venv_builder(self, *, slow_pip: bool = False) -> None:
        template = self.fake_python.with_name("venv-tools")
        self.prepare_tools(template, slow_pip=slow_pip)
        _make_executable(
            self.fake_python,
            textwrap.dedent(
                f"""\
                #!/usr/bin/env bash
                set -euo pipefail
                printf 'python:%s\\n' "$*" >> "{self.calls_log}"
                [ "$1" = "-m" ] && [ "$2" = "venv" ] || exit 1
                mkdir -p "$3/bin"
                cp "{template}/python" "{template}/pip" "$3/bin/"
                """
            ),
        )


@pytest.fixture
def runtime(tmp_path: Path) -> WheelRuntime:
    return WheelRuntime(tmp_path)


def test_ensure_wheel_runtime_installed_mocks_venv_creation(runtime: WheelRuntime):
    runtime.prepare_venv_builder()
    result = runtime.run(r"""
        lx_annotate_wheel_ensure
        printf 'venv=%s\n' "$LX_ANNOTATE_WHEEL_VENV"
        printf 'app_root=%s\n' "$LX_ANNOTATE_WHEEL_APP_ROOT"
        printf 'hash=%s\n' "$WHEEL_INSTALL_HASH"
    """)

    assert result.returncode == 0, result.stderr
    assert (runtime.venv / "bin/python").exists()
    assert (runtime.venv / "bin/pip").exists()
    assert (runtime.root / "pip-cache").is_dir()
    assert runtime.calls_log.read_text().splitlines() == [
        f"python:-m venv {runtime.venv}",
        *runtime.expected_pip_calls(),
    ]
    assert f"venv={runtime.venv}" in result.stdout
    assert f"app_root={runtime.app}" in result.stdout
    assert "hash=" in result.stdout


def test_application_entrypoint_refuses_to_install_unprepared_runtime(runtime: WheelRuntime):
    _make_executable(
        runtime.fake_python,
        f'#!/usr/bin/env bash\nprintf \'python:%s\\n\' "$*" >> "{runtime.calls_log}"\n',
    )
    result = runtime.run(LX_ANNOTATE_WHEEL_INSTALL_ALLOWED="false")

    assert result.returncode != 0
    assert "wheel runtime is not prepared" in result.stderr
    assert not (runtime.venv / "bin/python").exists()
    assert not runtime.calls_log.exists()


def test_ensure_wheel_runtime_installed_skips_venv_creation_when_python_exists(runtime: WheelRuntime):
    runtime.prepare_tools(runtime.venv / "bin")
    _make_executable(
        runtime.fake_python,
        f'#!/usr/bin/env bash\nprintf \'python:%s\\n\' "$*" >> "{runtime.calls_log}"\nexit 1\n',
    )
    result = runtime.run()

    assert result.returncode == 0, result.stderr
    assert runtime.calls_log.read_text().splitlines() == runtime.expected_pip_calls()


def test_ensure_wheel_runtime_installed_serializes_concurrent_install(runtime: WheelRuntime):
    runtime.prepare_venv_builder(slow_pip=True)
    result = runtime.run("""
        lx_annotate_wheel_ensure &
        pid1=$!
        lx_annotate_wheel_ensure &
        pid2=$!
        wait "$pid1"
        wait "$pid2"
    """)

    assert result.returncode == 0, result.stderr
    calls = runtime.calls_log.read_text().splitlines()
    assert calls.count(f"python:-m venv {runtime.venv}") == 1
    for command in runtime.expected_pip_calls():
        assert calls.count(command) == 1


def test_ensure_wheel_runtime_installed_hashes_and_uses_wheelhouse(runtime: WheelRuntime, tmp_path: Path):
    runtime.prepare_tools(runtime.venv / "bin")
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    (wheelhouse / "dependency-1.0-py3-none-any.whl").write_bytes(b"dependency")
    result = runtime.run(pythonInterpreter=sys.executable, WHEELHOUSE_PATH=str(wheelhouse))

    assert result.returncode == 0, result.stderr
    assert runtime.calls_log.read_text().splitlines() == runtime.expected_pip_calls(wheelhouse)


def test_ensure_wheel_runtime_installed_rejects_metadata_version_mismatch(runtime: WheelRuntime):
    tools = runtime.venv / "bin"
    tools.mkdir(parents=True)
    _make_executable(tools / "python", "#!/usr/bin/env bash\nprintf '0.0.4\\n'\n")
    _make_executable(tools / "pip", "#!/usr/bin/env bash\nexit 0\n")
    result = runtime.run(pythonInterpreter=sys.executable)

    assert result.returncode != 0
    assert (
        "Installed lx-annotate version 0.0.4 does not match configured "
        "runtime.packageVersion 0.0.3."
    ) in result.stderr


@pytest.mark.parametrize("install_allowed", ["true", "false"])
def test_installer_repairs_collected_python_only_in_preparation_unit(tmp_path: Path, install_allowed: str):
    root, python, _ = _installed_venv(tmp_path)
    python.unlink()
    python.symlink_to("/missing/collected-python")
    wheel = tmp_path / CANONICAL_WHEEL_FILENAME
    with ZipFile(wheel, "w") as archive:
        archive.writestr("lx_annotate-0.0.3.dist-info/METADATA", "Name: lx-annotate\nVersion: 0.0.3\n")
    script = _extract_function("lx_annotate_wheel_ensure")
    script = script.replace(
        "/test-wheel-downgrade-guard/guard.py", str(CONFIG_NIX.parent / "scripts/wheel-downgrade-guard.py")
    )
    result = subprocess.run(
        ["bash", "-c", script + "\nlx_annotate_wheel_ensure"],
        env={**os.environ, "runtimeRootPath": str(tmp_path / "runtime"),
             "runtimeWheelRootPath": str(tmp_path / "app"), "runtimeWheelVenvPath": str(root),
             "envConfDir": str(tmp_path / "conf"), "envDataDir": str(tmp_path / "data"),
             "runtimeStaticRootPath": str(tmp_path / "static"), "wheelFilePath": str(wheel),
             "pythonInterpreter": sys.executable, "LX_ANNOTATE_WHEEL_INSTALL_ALLOWED": install_allowed},
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert not (tmp_path / "runtime/.wheel-install.sha256").exists()
    if install_allowed == "true":
        assert python.resolve() == Path(sys.executable).resolve()
        assert "Refusing shared-runtime downgrade: lx-annotate 1.5.5 -> 0.0.3" in result.stderr
    else:
        assert os.readlink(python) == "/missing/collected-python"
        assert "not prepared for this release" in result.stderr


@pytest.mark.parametrize("version", ["1.5.7", "1.5.4"])
def test_release_version_cannot_be_set_independently(version: str) -> None:
    from nix_eval_helpers import eval_result

    result = eval_result('''
      let
        f = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        c = (f.nixosConfigurations.gc-10.extendModules {
          modules = [({ lib, ... }: {
            services.luxnix.lxAnnotateLocal.runtime = {
              wheelPath = lib.mkForce /test/lx_annotate-1.5.7-py3-none-any.whl;
              packageVersion = lib.mkForce "%s";
            };
          })];
        }).config;
      in c.services.luxnix.lxAnnotateLocal.runtime.packageVersion
    ''' % version)
    assert result.returncode != 0
    assert "runtime.packageVersion" in result.stderr
    assert "read-only" in result.stderr


@pytest.mark.parametrize("failure", ["none", "ensure", "static"])
def test_preparation_requires_static_sync(tmp_path: Path, failure: str):
    source = CONFIG_NIX.read_text()
    body = source.split('cat > "$out/bin/lx-annotate-runtime-ensure" <<EOF\n', 1)[1]
    body = body.split("    EOF", 1)[0]
    out = tmp_path / "wrapper"
    (out / "libexec").mkdir(parents=True)
    log = tmp_path / "calls.log"
    (out / "libexec/lx-annotate-wheel-runtime-lib").write_text(
        'lx_annotate_wheel_ensure() { echo ensure >> "$CALLS_LOG"; '
        'test "$FAILURE" != ensure; }\n'
        'lx_annotate_wheel_sync_static() { echo static >> "$CALLS_LOG"; '
        'test "$FAILURE" != static; }\n'
    )
    result = subprocess.run(
        ["bash", "-c", body],
        env=dict(os.environ, out=str(out), CALLS_LOG=str(log), FAILURE=failure),
        capture_output=True, text=True,
    )
    assert (result.returncode == 0) is (failure == "none"), result.stderr
    assert log.read_text().splitlines() == (
        ["ensure"] if failure == "ensure" else ["ensure", "static"]
    )
