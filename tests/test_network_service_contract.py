import json
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

from lx_administration.models.ansible.inventory import AnsibleInventory
from lx_administration.utils.file_operations import atomic_write_file
from lx_administration.yaml import load_unique_yaml_file

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_network_cluster_routing_requires_explicit_membership() -> None:
    expression = r"""
      let
        flake = builtins.getFlake ("git+file://" + builtins.toString ./.);
        lib = flake.inputs.nixpkgs.lib.extend (_: _: { luxnix = {}; });
        evaluate = own: remote: (lib.evalModules {
          modules = [
            ./modules/nixos/luxnix/generic-settings/network/default.nix
            ({ lib, ... }: {
              options.networking = lib.mkOption { type = lib.types.attrs; };
              config.networking.hostName = "client";
              config.luxnix.generic-settings.network.hosts = {
                client = { ip-vpn = "10.0.0.1"; } // own;
                peer = {
                  ip-vpn = "10.0.0.2";
                  ip-local = "192.168.1.2";
                } // remote;
              };
            })
          ];
        }).config.networking.hosts;
      in {
        omitted = evaluate {} {};
        unknown = evaluate { network-cluster = null; } { network-cluster = null; };
        oneKnown = evaluate { network-cluster = "LAN"; } {};
        different = evaluate { network-cluster = "A"; } { network-cluster = "B"; };
        matching = evaluate { network-cluster = "LAN"; } { network-cluster = "LAN"; };
      }
    """
    result = subprocess.run(
        ["nix", "eval", "--json", "--impure", "--expr", expression],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    cases = json.loads(result.stdout)
    for case in ("omitted", "unknown", "oneKnown", "different"):
        assert cases[case]["10.0.0.2"] == ["peer"]
        assert "192.168.1.2" not in cases[case]
    assert cases["matching"]["192.168.1.2"] == ["peer"]
    assert "10.0.0.2" not in cases["matching"]


def test_gc06_is_targetable_by_managed_deployment() -> None:
    inventory = AnsibleInventory.load_from_hosts_ini(
        REPO_ROOT / "ansible/inventory/hosts.ini", subnet="172.16.255."
    )
    host = next(host for host in inventory.all if host.hostname == "gc-06")
    assert "managed" in host.ansible_group_names


def test_keycloak_dependency_uses_the_configured_vpn_service_name() -> None:
    keycloak = (REPO_ROOT / "modules/nixos/roles/keycloak_host/default.nix").read_text(
        encoding="utf-8"
    )
    cheatsheet = (REPO_ROOT / "LxCheatsheet.md").read_text(encoding="utf-8")

    # Follow the active aglnet role: the VPN server (h-01) has the client role disabled.
    assert (
        "if config.roles.aglnet.host.enable then config.roles.aglnet.host "
        "else config.roles.aglnet.client;" in keycloak
    )
    assert 'vpnServiceName = "openvpn-${aglnetRole.networkName}.service";' in keycloak
    assert keycloak.count("= keycloakServiceDependencies;") == 2
    assert "openvpn-aglNet.service" not in keycloak
    assert "openvpn-aglnet.service" in cheatsheet


def test_keycloak_bind_address_uses_the_central_service_host_mapping() -> None:
    keycloak = (REPO_ROOT / "modules/nixos/roles/keycloak_host/default.nix").read_text(
        encoding="utf-8"
    )
    network = (
        REPO_ROOT / "modules/nixos/luxnix/generic-settings/network/default.nix"
    ).read_text(encoding="utf-8")

    assert 'default = getServiceVpnIp "keycloak";' in network
    assert "http-host = conf.vpnIp;" in keycloak
    assert "network.hosts.s-02.ip-vpn" not in keycloak
    assert "vpnIp = config.luxnix.generic-settings.network.hosts." not in keycloak


def test_shared_inventory_enables_wg_lux_mcp() -> None:
    shared = load_unique_yaml_file(
        REPO_ROOT / "ansible/inventory/group_vars/all/30-nix.yml"
    )
    assert shared["group_services"]["wg-lux-mcp.enable"] == "true"


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_active_hosts_resolve_wg_lux_mcp() -> None:
    inventory = AnsibleInventory.load_from_hosts_ini(
        REPO_ROOT / "ansible/inventory/hosts.ini",
        subnet="172.16.255.",
    )
    active_hosts = {
        host.hostname
        for host in inventory.all
        if "active_clients" in host.ansible_group_names
    }
    assert active_hosts

    enabled = subprocess.check_output(
        [
            "nix",
            "eval",
            "--json",
            ".#nixosConfigurations",
            "--apply",
            "builtins.mapAttrs (_: host: host.config.services.wg-lux-mcp.enable)",
        ],
        cwd=REPO_ROOT,
        text=True,
        timeout=240,
    )
    resolved = json.loads(enabled)
    assert {name for name in active_hosts if resolved.get(name) is not True} == set()


def test_wg_lux_mcp_uses_a_machine_local_dns_override() -> None:
    module = (REPO_ROOT / "wg-lux-mcp/nixos/wg-lux-mcp.nix").read_text(encoding="utf-8")

    assert 'default = "wg-lux-mcp.local";' in module
    assert 'networking.hosts."127.0.0.1" = [ cfg.hostname ];' in module
    assert "WG_LUX_MCP_PUBLIC_HOST = cfg.hostname;" in module
    assert 'default = "127.0.0.1";' in module
    assert "services.luxnix.lxSsl" in module
    assert "extraDnsNames = lib.mkAfter [ cfg.hostname ];" in module
    assert "forceSSL = true;" in module
    assert 'proxyPass = "http://${cfg.host}:${toString cfg.port}";' in module
    assert "Require Keycloak OAuth access tokens" in module
    assert 'default = "wg-lux-mcp";' in module
    assert 'default = [ "openid" ];' in module
    assert "WG_LUX_MCP_OAUTH_ENABLED" in module
    assert "WG_LUX_MCP_OAUTH_ISSUER_URL" in module
    assert "wg-lux-features.enable = true;" in module
    assert "WG_LUX_FEATURE_PROVIDER_REGISTRY" in module
    assert "WG_LUX_FEATURE_STATE_ROOT" in module
    assert "config.services.wg-lux-features.registryPath" in module
    assert "config.services.wg-lux-features.stateRoot" in module


def test_lx_annotate_local_advertises_its_https_vhost() -> None:
    options = (
        REPO_ROOT / "modules/nixos/services/lx-annotate-local/options/django.nix"
    ).read_text(encoding="utf-8")

    assert 'hostname = "lx-annotate.local";' in options
    assert 'origin = "https://${cfg.django.hostname}";' in options
    assert "baseUrl = origin;" in options
    assert 'httpProtocol = "https";' in options
    assert "useHttps = true;" in options


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_shared_application_endpoints_follow_network_policy() -> None:
    expression = r"""
      let
        flake = builtins.getFlake ("git+file://" + builtins.toString ./.);
        evaluate = name: changed:
          let
            host = flake.nixosConfigurations.${name};
            c = (host.extendModules {
              modules = flake.inputs.nixpkgs.lib.optional changed ({ lib, ... }: {
                luxnix.generic-settings.network = {
                  hosts.gs-02.ip-vpn = lib.mkForce "10.20.30.22";
                  psqlMain.port = lib.mkForce 5544;
                  redis.port = 6390;
                };
              });
            }).config;
            app = c.services.luxnix.lxAnnotateLocal;
          in {
            database = { inherit (app.database) host port ownership; };
            aiDatabasePort = c.services.luxnix.lxAiLocal.database.port;
            broker = app.runtime.externalServices.redisUrl;
            localBroker = {
              inherit (c.services.redis.servers."lx-annotate") enable port bind;
            };
            postgres = {
              port = c.services.postgresql.settings.port;
              setupPort = c.systemd.services.postgres-endoreg-setup.environment.PGPORT;
            };
            databaseFailures = map (a: a.message) (builtins.filter
              (a: !a.assertion && (
                flake.inputs.nixpkgs.lib.hasPrefix "LX-Annotate database" a.message
                || flake.inputs.nixpkgs.lib.hasPrefix
                  "LX-Annotate managed-local" a.message
                || flake.inputs.nixpkgs.lib.hasPrefix "PostgreSQL shared" a.message
              )) c.assertions);
            sshUnchanged =
              c.services.openssh.settings == host.config.services.openssh.settings
              && c.services.openssh.ports == host.config.services.openssh.ports;
          };
      in builtins.listToAttrs (map (name: {
        inherit name;
        value = { before = evaluate name false; after = evaluate name true; };
      }) [ "gs-01" "gs-02" "gc-10" ])
    """
    result = subprocess.run(
        ["nix", "eval", "--json", "--impure", "--expr", expression],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=True,
    )
    cases = json.loads(result.stdout)
    # gs-01 uses the shared database on gs-02 and a host-local broker, so only
    # the database endpoint follows the network policy.
    assert cases["gs-01"]["before"]["database"] == {
        "host": "172.16.255.22",
        "port": 5432,
        "ownership": "external",
    }
    assert cases["gs-01"]["after"]["database"] == {
        "host": "10.20.30.22",
        "port": 5544,
        "ownership": "external",
    }
    assert cases["gs-01"]["before"]["broker"] is None
    assert cases["gs-01"]["after"]["broker"] is None
    # A null external URL selects the host-local Redis broker; pin its endpoint.
    local_broker = {"enable": True, "port": 6379, "bind": "127.0.0.1"}
    assert cases["gs-01"]["before"]["localBroker"] == local_broker
    assert cases["gs-01"]["after"]["localBroker"] == local_broker
    assert cases["gs-01"]["after"]["sshUnchanged"]
    # The shared owner keeps local ownership/address, but follows its listener.
    assert cases["gs-02"]["after"]["database"] == {
        "host": "127.0.0.1",
        "port": 5544,
        "ownership": "local",
    }
    assert cases["gs-02"]["after"]["postgres"] == {"port": 5544, "setupPort": "5544"}
    assert cases["gs-02"]["after"]["aiDatabasePort"] == 5544
    assert cases["gs-02"]["before"]["broker"] == cases["gs-02"]["after"]["broker"]
    # An unrelated local database must not inherit the shared server's port.
    assert cases["gc-10"]["before"] == cases["gc-10"]["after"]
    for case in cases.values():
        assert (
            case["before"]["databaseFailures"]
            == case["after"]["databaseFailures"]
            == []
        )


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_postgres_listener_overrides_keep_firewall_and_policy_consistent() -> None:
    expression = r"""
      let
        f = builtins.getFlake ("git+file://" + builtins.toString ./.);
        evaluate = name: let
          c = (f.nixosConfigurations.${name}.extendModules {
            modules = [ ({ lib, ... }: {
              roles.postgres.main.enable = true;
              services.postgresql.settings.port = lib.mkForce 5545;
            }) ];
          }).config;
        in {
          firewall = c.networking.firewall.interfaces.${c.services.ssh.network.vpnInterface}.allowedTCPPorts;
          globalFirewall = c.networking.firewall.allowedTCPPorts;
          setupPort = c.systemd.services.postgres-endoreg-setup.environment.PGPORT;
          sharedPortValid = (builtins.filter (a: !a.assertion
            && f.inputs.nixpkgs.lib.hasPrefix "PostgreSQL shared" a.message)
            c.assertions) == [];
        };
      in { shared = evaluate "gs-02"; independent = evaluate "gc-10"; }
    """
    result = subprocess.run(
        ["nix", "eval", "--json", "--impure", "--expr", expression],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=True,
    )
    cases = json.loads(result.stdout)
    for case in cases.values():
        assert 5545 in case["firewall"]
        assert 5432 not in case["firewall"]
        assert 5545 not in case["globalFirewall"]
        assert case["setupPort"] == "5545"
    assert cases["shared"]["sharedPortValid"] is False
    assert cases["independent"]["sharedPortValid"] is True


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_s02_keycloak_and_postgres_ports_are_vpn_only() -> None:
    expression = r"""
      let
        f = builtins.getFlake ("git+file://" + builtins.toString ./.);
        c = f.nixosConfigurations.s-02.config;
      in {
        interface = c.services.ssh.network.vpnInterface;
        vpn = c.networking.firewall.interfaces.${c.services.ssh.network.vpnInterface}.allowedTCPPorts;
        global = c.networking.firewall.allowedTCPPorts;
      }
    """
    result = subprocess.run(
        ["nix", "eval", "--json", "--impure", "--expr", expression],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=True,
    )
    ports = json.loads(result.stdout)
    assert ports["interface"] == "tun0"
    assert {5432, 8443} <= set(ports["vpn"])
    assert {5432, 8443}.isdisjoint(ports["global"])
    assert {80, 443} <= set(ports["global"])


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_network_restart_triggers_and_boot_policy() -> None:
    expression = r"""
      let
        f = builtins.getFlake ("git+file://" + builtins.toString ./.);
        evaluate = overrides: let
          c = (f.nixosConfigurations.gc-02.extendModules {
            modules = [ overrides ];
          }).config;
          vpn = "openvpn-${c.roles.aglnet.client.networkName}";
        in {
          nmBoot = c.systemd.services.NetworkManager.wantedBy;
          vpnBoot = c.systemd.services.${vpn}.wantedBy;
          after = c.systemd.services.${vpn}.after;
          nmTriggers = map toString c.systemd.services.NetworkManager.restartTriggers;
          vpnTriggers = map toString c.systemd.services.${vpn}.restartTriggers;
          activationQueue = c.system.activationScripts ? restartNetworkManager
            || c.system.activationScripts ? restartOpenVpn;
          obsoleteHook = builtins.hasAttr "${vpn}-post-switch" c.systemd.services;
          phantomDefault = vpn != "openvpn-aglnet"
            && builtins.hasAttr "openvpn-aglnet" c.systemd.services;
        };
      in {
        default = evaluate {};
        renamed = evaluate { roles.aglnet.client.networkName = "custom"; };
        manual = evaluate { roles.aglnet.client.autoStart = false; };
        noRestart = evaluate { roles.aglnet.client.restartOnSwitch = false; };
        changedNetworkManager = evaluate {
          networking.networkmanager.settings.main.autoconnect-retries-default = 3;
        };
      }
    """
    result = subprocess.run(
        ["nix", "eval", "--json", "--impure", "--expr", expression],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=180, check=True,
    )
    cases = json.loads(result.stdout)
    for name, case in cases.items():
        assert "multi-user.target" in case["nmBoot"]
        assert "NetworkManager.service" in case["after"]
        assert not case["obsoleteHook"]
        assert not case["phantomDefault"]
        assert ("multi-user.target" in case["vpnBoot"]) == (name != "manual")
        assert not case["activationQueue"]
        assert case["nmTriggers"]
        assert case["vpnTriggers"] == (
            [] if name in ("manual", "noRestart") else case["nmTriggers"]
        )
    assert (
        cases["changedNetworkManager"]["nmTriggers"] != cases["default"]["nmTriggers"]
    )


@pytest.mark.skipif(shutil.which("nix") is None, reason="Nix evaluation required")
def test_lx_ai_manual_gpu_job_submission() -> None:
    expression = r"""
      let
        flake = builtins.getFlake ("git+file://" + builtins.toString ./.);
        pkgs = flake.inputs.nixpkgs.legacyPackages.${builtins.currentSystem};
        lib = pkgs.lib.extend (_: base: { luxnix = import ./lib/module { lib = base; }; });
        evaluate = enable: cluster: (lib.evalModules {
          specialArgs = { inherit pkgs lib; };
          modules = [
            ./modules/nixos/services/lx-ai-local
            {
              options = {
                luxnix.generic-settings.postgres.enable = lib.mkEnableOption "postgres";
                systemd.tmpfiles.rules = lib.mkOption { type = lib.types.listOf lib.types.str; default = []; };
                systemd.sockets = lib.mkOption { type = lib.types.attrsOf lib.types.attrs; default = {}; };
                systemd.services = lib.mkOption { type = lib.types.attrsOf lib.types.attrs; default = {}; };
              };
              config.services.luxnix.lxAiLocal = { inherit enable cluster; };
            }
          ];
        }).config;
        job = {
          apiVersion = "batch/v1";
          kind = "Job";
          metadata = { generateName = "lx-ai-training-"; namespace = "training"; };
          spec = {
            backoffLimit = 0;
            template.spec = {
              restartPolicy = "Never";
              automountServiceAccountToken = false;
              nodeSelector."luxnix.org/compute" = "server";
              nodeSelector."luxnix.org/training" = "dedicated";
              containers = [{
                command = [ "python" "-m" "lx_ai.training.container" ];
                image = "test@sha256:" + builtins.hashString "sha256" "training";
                resources.limits."nvidia.com/gpu" = 1;
              }];
            };
          };
        };
        cluster = { inherit job; kubeconfigFile = "/run/credentials/training"; };
        active = evaluate true cluster;
        api = {
          centerId = 13;
          jobId = "715fab51-d6ee-41c0-b357-ef047cb023aa";
          socketGroup = "trainers";
        };
        bridge = settings: (evaluate true (lib.recursiveUpdate (cluster // { inherit api; }) settings)).systemd;
        apiService = settings: (bridge settings).services."lx-ai-api@".serviceConfig;
        local = evaluate true null;
        rejected = override: !(builtins.tryEval
          (builtins.deepSeq (evaluate true (lib.recursiveUpdate cluster override)).systemd.services.lx-ai-boot true)
        ).success;
      in {
        disabled = (evaluate false null).systemd.services;
        localPostgres = local.luxnix.generic-settings.postgres.enable;
        localAfter = local.systemd.services.lx-ai-boot.after;
        clusterPostgres = active.luxnix.generic-settings.postgres.enable;
        tmpfiles = active.systemd.tmpfiles.rules;
        unit = active.systemd.services.lx-ai-boot;
        noBridge = active.systemd.sockets == {} && !(active.systemd.services ? "lx-ai-api@");
        socket = (bridge {}).sockets.lx-ai-api;
        api = apiService {};
        rejectedApis = map (override: !(builtins.tryEval (builtins.deepSeq (apiService override) true)).success) [
          { api.centerId = 0; }
          { api.jobId = "unapproved"; }
          { job.spec.ttlSecondsAfterFinished = 10; }
        ];
        invalid = map rejected [
          { job.spec.backoffLimit = 1; }
          { job.spec.template.spec.containers = []; }
          { job.spec.template.spec.automountServiceAccountToken = true; }
          { kubeconfigFile = "/nix/store/credentials"; }
          { kubeconfigFile = "/run/../nix/store/credentials"; }
        ];
      }
    """
    result = json.loads(
        subprocess.check_output(
            ["nix", "eval", "--impure", "--json", "--expr", expression],
            cwd=REPO_ROOT,
            text=True,
            timeout=90,
        )
    )
    assert result["disabled"] == {}
    assert result["localPostgres"] and "postgres-endoreg-setup.service" in result["localAfter"]
    assert not result["clusterPostgres"] and not result["tmpfiles"]
    assert all(result["invalid"]) and all(result["rejectedApis"])
    assert result["noBridge"]
    socket = result["socket"]["socketConfig"]
    assert socket["Accept"] and socket["ListenStream"] == "/run/lx-ai-api.sock"
    assert socket["SocketGroup"] == "trainers" and socket["SocketMode"] == "0660"
    api = result["api"]
    assert api["DynamicUser"] and api["StandardInput"] == api["StandardOutput"] == "socket"
    assert api["StandardError"] == "journal"
    assert api["RuntimeMaxSec"] == "22s" and api["ExecStart"].endswith("715fab51-d6ee-41c0-b357-ef047cb023aa 13")
    assert api["LoadCredential"] == result["unit"]["serviceConfig"]["LoadCredential"]
    unit = result["unit"]
    assert unit["wantedBy"] == [] and not unit["restartIfChanged"]
    assert unit["after"] == ["network-online.target"]
    service = unit["serviceConfig"]
    assert service["Type"] == "oneshot" and service["Restart"] == "no"
    assert service["DynamicUser"] and "ExecStartPre" not in service
    assert service["LoadCredential"] == "kubeconfig:/run/credentials/training"
    assert "kubectl --kubeconfig=%d/kubeconfig" in service["ExecStart"]
    assert "--namespace=training" in service["ExecStart"]
    assert " create --filename=" in service["ExecStart"]


def test_lx_ai_approved_job(monkeypatch, tmp_path):
    api = runpy.run_path(str(REPO_ROOT / "modules/nixos/services/lx-ai-local/api.py"))
    job_id = "715fab51-d6ee-41c0-b357-ef047cb023aa"
    source = tmp_path / "job.json"
    manifest = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"generateName": "lx-ai-training-", "namespace": "training"},
        "spec": {},
    }
    atomic_write_file(destination=source, content=[json.dumps(manifest).encode()])
    calls = []
    jobs = []

    def cluster(command, action, *args, payload=b""):
        calls.append(action)
        assert "--namespace=training" in command
        if action == "get":
            assert args == ("job", "lx-ai-training-" + job_id, "--ignore-not-found")
            return json.dumps(jobs[0]).encode() if jobs else b""
        assert action == "create" and args == ("-f", "-")
        jobs.append(json.loads(payload))
        raise subprocess.TimeoutExpired("kubectl", 5)

    monkeypatch.setitem(api["handle"].__globals__, "kubectl", cluster)
    identity = {"job_id": job_id, "center_id": 13}
    args = ("kubectl", "/run/credential", source, job_id, "13")

    def query(action="status", **kwargs):
        line = json.dumps({**identity, "action": action, "actor_id": 7, **kwargs}) + "\n"
        return api["respond"](line.encode(), *args)

    missing = {"error": "not_found"}
    unavailable = {"error": "unavailable"}
    assert query("submit", center_id=1) == query(job_id="other") == missing
    assert query(actor_id=True) == query(actor_id=0) == query(namespace="other") == query("delete") == missing
    assert api["respond"](b'{"x":1,"x":2}\n', *args) == unavailable
    assert not calls
    assert query() == {**identity, "state": "ready"}
    assert query("submit") == {**identity, "state": "pending"}
    assert calls == ["get", "get", "create", "get"]
    meta = jobs[0]["metadata"]
    assert "generateName" not in meta and meta["annotations"][api["ACTOR"]] == "7"
    jobs[0]["status"] = {"active": 1}
    for action in ("status", "submit"):
        assert query(action, actor_id=8) == unavailable
    assert query("submit") == query() == {**identity, "state": "running"}
    conditions = jobs[0]["status"]["conditions"] = [{"type": "Failed", "status": "True"}]
    assert query()["state"] == "failed"
    conditions[0]["type"] = "Complete"
    assert query()["state"] == "succeeded"
    conditions.append({"type": "Failed", "status": "True"})
    assert query() == unavailable
    conditions.clear()
    meta["annotations"][api["APPROVAL"]] = "other"
    assert query("submit") == unavailable and calls.count("create") == 1

    def outage(*args):
        raise subprocess.CalledProcessError(1, "kubectl", stderr=b"cluster diagnostics")

    monkeypatch.setitem(api["handle"].__globals__, "kubectl", outage)
    assert query("submit") == unavailable
