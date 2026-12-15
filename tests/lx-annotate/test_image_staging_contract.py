"""Evaluate the opt-in image target without selecting or activating a fleet host."""

from functools import lru_cache
import json
import os
import re
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]


@lru_cache
def evaluations():
    result = subprocess.run(
        [
            "nix",
            "eval",
            "--impure",
            "--json",
            "--file",
            str(ROOT / "tests/lx-annotate/image-staging.nix"),
            "--apply",
            "f: builtins.listToAttrs (map (variant: {name = variant; value = f {inherit variant;};}) "
            '["valid" "disabled" "coexist" "gpu" "hub" "public-parent" "overlap"])',
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def evaluate(variant):
    return evaluations()[variant]


def test_disabled_module_does_not_enable_container_runtime_or_services():
    value = evaluate("disabled")
    assert value["failures"] == []
    assert value["services"] == {}
    assert value["podman"] is False


def test_preparation_is_required_before_loopback_web_and_has_cleanup():
    value = evaluate("valid")
    assert value["failures"] == []
    units = value["services"]
    web = units["lx-annotate-image-web"]
    prepare = units["lx-annotate-image-prepare"]
    assert "lx-annotate-image-prepare.service" in web["requires"]
    assert "lx-annotate-image-prepare.service" in web["after"]
    assert "lx-annotate-image-load.service" in prepare["requires"]
    assert web["config"]["KillMode"] == "mixed"
    assert "stop --time 60 lx-annotate-image-web" in web["config"]["ExecStop"]
    assert "rm --force --ignore" in web["config"]["ExecStopPost"]
    assert "rm --force --ignore" in prepare["config"]["ExecStopPost"]
    assert prepare["config"]["ExecStartPre"] == web["config"]["ExecStartPre"]
    assert web["config"]["EnvironmentFile"] == "/srv/lx-stage/environment"


@pytest.mark.parametrize(
    "variant", ["coexist", "gpu", "hub", "public-parent", "overlap"]
)
def test_unsupported_or_overlapping_configuration_is_rejected(variant):
    failures = evaluate(variant)["failures"]
    assert failures
    assert all("staging" in message for message in failures)


@pytest.mark.skipif(
    not os.environ.get("LX_NIX_IMAGE"),
    reason="Set LX_NIX_IMAGE to an already loaded reviewed image",
)
def test_container_identity_and_read_only_secret_mount(tmp_path):
    """Kernel boundary probe; rootless container mapping, not NixOS acceptance."""
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", os.environ["LX_NIX_IMAGE"])
    env = {key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"}

    def podman(*args, check=True):
        result = subprocess.run(
            ["podman", *args], env=env, capture_output=True, text=True, timeout=120
        )
        if check:
            assert result.returncode == 0, result.stdout + result.stderr
        return result

    root = tmp_path / "mounts"
    data = root / "data"
    keys = root / "keys"
    data.mkdir(parents=True)
    keys.mkdir()
    private = keys / "private"
    private.write_text("synthetic-private-test-value")
    private.chmod(0o600)
    shared = keys / "group"
    shared.write_text("synthetic-group-test-value")
    shared.chmod(0o640)
    try:
        podman("unshare", "chown", "400:400", str(data), str(private))
        podman("unshare", "chown", "0:401", str(shared))
        podman(
            "run",
            "--rm",
            "--timeout=60",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user=400:400",
            "--group-add=401",
            "--mount",
            f"type=bind,source={data},destination=/probe-data,rw",
            "--mount",
            f"type=bind,source={keys},destination=/probe-keys,ro",
            os.environ["LX_NIX_IMAGE"],
            "python",
            "-c",
            """
import os
import re
from pathlib import Path
assert os.getuid() == 400 and os.getgid() == 400
assert 401 in os.getgroups()
assert Path('/probe-keys/private').read_text() == 'synthetic-private-test-value'
assert Path('/probe-keys/group').read_text() == 'synthetic-group-test-value'
Path('/probe-data/result').write_text('written-as-service-user')
try:
    Path('/probe-keys/private').write_text('forbidden')
except OSError:
    pass
else:
    raise AssertionError('secret mount was writable')
""",
        )
        owner = podman("unshare", "stat", "-c", "%u:%g", str(data / "result"))
        assert owner.stdout.strip() == "400:400"
    finally:
        podman("unshare", "chown", "-R", "0:0", str(root))
