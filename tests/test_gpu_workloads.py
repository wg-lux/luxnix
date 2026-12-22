"""Verify generated GPU profiles and the boundaries between systemd workloads."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

pytestmark = pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")


def evaluate(host, fields, override=""):
    expr = """
      let flake = builtins.getFlake ("git+file://" + toString ./.);
          lib = flake.inputs.nixpkgs.lib;
          c = (flake.nixosConfigurations.%s.extendModules { modules = [{ %s }]; }).config;
          s = c.systemd.services;
          app = c.services.luxnix.lxAnnotateLocal;
          llm = s.lx-annotate-celery-llm-inference-worker;
          trainer = s.lx-annotate-celery-training-worker;
      in {
        failures = map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
        %s
      }
    """ % (host, override, fields)
    result = subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", expr],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("training", [False, True])
def test_gpu_server_queues_and_local_model(training):
    profile = evaluate(
        "gs-02",
        """
        inherit (c.services.ollama) loadModels environmentVariables;
        inherit (app.runtime.llm) provider baseUrl model;
        inherit (c.services.openssh.settings) AllowUsers;
        automatic = map (worker: worker.wantedBy != [])
          [ trainer s.lx-annotate-celery-inference-worker llm ];
        glm = c.services.luxnix.glm52.autoStart;
        inherit (trainer.serviceConfig) CPUQuota CPUWeight IOWeight Nice MemoryHigh MemoryMax;
        dependencies = lib.intersectLists llm.requires llm.after;
        loader = s.ollama-create-lx-gemma4-e2b-json.requires or [];
    """,
        'roles.gpu-server.mode = lib.mkForce "training";' if training else "",
    )
    assert profile["failures"] == []
    assert profile["automatic"] == [training, not training, not training]
    assert profile["AllowUsers"] == ["admin"]
    assert profile["glm"] is not training
    assert profile["MemoryHigh"] == "24G" and profile["MemoryMax"] == "32G"
    assert [profile[k] for k in ("CPUQuota", "CPUWeight", "IOWeight", "Nice")] == (
        ["400%", 400, 400, 5] if training else ["100%", 5, 5, 19]
    )
    assert profile["provider"] == "ollama" and profile["baseUrl"] == "http://127.0.0.1:11434"
    assert profile["model"] == "lx-gemma4-e2b-json"
    assert profile["loadModels"] == ([] if training else ["gemma4:e2b"])
    assert ("ollama-create-lx-gemma4-e2b-json.service" in profile["dependencies"]) is not training
    assert ("ollama-model-loader.service" in profile["loader"]) is not training
    env = profile["environmentVariables"]
    assert env["OLLAMA_NO_CLOUD"] == env["OLLAMA_MAX_LOADED_MODELS"] == "1"
    assert env["OLLAMA_KEEP_ALIVE"] == ("0" if training else "10m")
    assert env["OLLAMA_NUM_PARALLEL"] == ("1" if training else "2")


def test_personal_forwarding_is_scoped_to_the_pinned_https_host():
    profile = evaluate(
        "gs-02",
        """
        inherit (c.services.openssh.settings) AllowUsers AllowTcpForwarding;
        inherit (c.services.openssh) extraConfig;
        inherit (c.users.users.lxui-alice) isSystemUser extraGroups shell;
        activates = builtins.stringLength c.system.activationScripts.users.text > 0;
        cert = s.lx-annotate-tunnel-cert.serviceConfig.ExecStart;
        watch = c.systemd.paths.lx-annotate-tunnel-cert.pathConfig.PathChanged;
    """,
        'roles.gpu-server.tunnelUsers = [ "alice" "bob" ];',
    )
    assert profile["failures"] == []
    assert profile["AllowUsers"] == ["admin", "lxui-alice", "lxui-bob"]
    assert profile["AllowTcpForwarding"] == "no"
    assert profile["activates"] and profile["isSystemUser"] and not profile["extraGroups"]
    match = profile["extraConfig"].split("Match User lxui-alice,lxui-bob\n")[1].split("Match all")[0]
    assert set(map(str.strip, match.splitlines())) == {
        "AuthorizedKeysFile /etc/ssh/lx-annotate/%u",
        "AuthenticationMethods publickey",
        f"ForceCommand {profile['shell']}",
        "PermitTTY no",
        "PermitUserRC no",
        "X11Forwarding no",
        "AllowAgentForwarding no",
        "AllowStreamLocalForwarding no",
        "AllowTcpForwarding local",
        "PermitOpen gs-02.intern:443",
        "PermitListen none",
        "PermitTunnel no",
    }
    assert profile["watch"] == "/var/lib/luxnix-vault-pki/server.crt"
    assert profile["cert"].endswith(f" x509 -in {profile['watch']} -out /run/lx-annotate-tunnel/public.crt")


def test_missing_host_pin_blocks_personal_users():
    result = evaluate(
        "gs-02",
        "",
        """
        roles.gpu-server.tunnelUsers = [ "alice" ];
        services.ssh.hostIdentity.expectedEd25519PublicKey = lib.mkForce null;
    """,
    )
    assert any("pinned host identity" in message for message in result["failures"])


def test_local_transcoding_keeps_child_limits_and_frontend_throttling():
    profile = evaluate(
        "gc-10",
        """
        inherit (s.luxnix-memory-balancer.serviceConfig) OpenFile;
        inherit (s.lx-annotate-celery-ffmpeg-worker.serviceConfig) Slice MemoryHigh MemoryMax;
        parent = c.systemd.slices.lx-annotate-background.sliceConfig;
        unrelated = s.nix-daemon.serviceConfig ? Slice || c.systemd.slices ? system-luxwork;
    """,
    )
    assert profile["failures"] == [] and not profile["unrelated"]
    assert profile["Slice"] == "lx-annotate-background.slice"
    assert profile["OpenFile"] == f"/sys/fs/cgroup/lx.slice/lx-annotate.slice/{profile['Slice']}/memory.high"
    assert profile["MemoryHigh"] == "10G" and profile["MemoryMax"] == "12G"
    parent = profile["parent"]
    assert parent["MemoryHigh"] == "85%" and parent["CPUQuota"] == "50%" and parent["IOWeight"] == 10
