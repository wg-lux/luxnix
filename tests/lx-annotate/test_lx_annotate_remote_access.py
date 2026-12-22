from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from nix_eval_helpers import eval_json as _nix_eval_expr_json

_REMOTE_ACCESS_MODULE = """
  services.luxnix.lxAnnotateLocal.remoteAccess = {
    machines = [
      {
        key = "gs-02";
        displayName = "gs-02 central hub";
        baseUrl = "https://gs-02.intern";
        deploymentRole = "central_hub";
      }
    ];
    restrictToVpn = {
      enable = true;
      allowedClientCidrs = [ "172.16.255.0/24" ];
    };
  };
"""


def _eval_gs_02(module: str, expression: str) -> Any:
    return _nix_eval_expr_json(
        f"""
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          cfg = (flake.nixosConfigurations.gs-02.extendModules {{
            modules = [ ({{ lib, ... }}: {{ {module} }}) ];
          }}).config;
        in {expression}
        """
    )


@lru_cache(maxsize=None)
def _restricted_gs_02() -> dict[str, Any]:
    return _eval_gs_02(
        _REMOTE_ACCESS_MODULE,
        """
        let
          vhost = cfg.services.nginx.virtualHosts.${cfg.services.luxnix.lxAnnotateLocal.django.hostname};
        in {
          vhostConfig = vhost.extraConfig;
          browserLocation = vhost.locations."/".extraConfig;
          transferLocation = vhost.locations."/endoreg-api/media/hub/transfers/".extraConfig;
          probe = vhost.locations."= /endoreg-api/media/hub/transfers/mtls-check/".extraConfig;
          env = cfg.systemd.services.lx-annotate.environment.LX_ANNOTATE_REMOTE_MACHINES or null;
          failedAssertions = map (a: a.message) (builtins.filter (a: !a.assertion) cfg.assertions);
        }
        """,
    )


def test_remote_machines_render_typed_environment() -> None:
    rendered = _restricted_gs_02()["env"]

    assert json.loads(rendered) == [
        {
            "key": "gs-02",
            "display_name": "gs-02 central hub",
            "base_url": "https://gs-02.intern",
            "deployment_role": "central_hub",
        }
    ]


def test_vpn_restriction_limits_browser_vhost_to_allowed_cidrs() -> None:
    contract = _restricted_gs_02()

    assert "allow 172.16.255.0/24;" in contract["vhostConfig"]
    assert "deny all;" in contract["vhostConfig"]
    assert "allow all;" not in contract["browserLocation"]
    assert not [
        message
        for message in contract["failedAssertions"]
        if "remoteAccess" in message
    ]


def test_vpn_restriction_keeps_transfer_api_behind_mtls_only() -> None:
    transfer = _restricted_gs_02()["transferLocation"]

    assert "allow all;" in transfer
    assert "if ($ssl_client_verify != SUCCESS)" in transfer
    assert transfer.index("$ssl_client_verify != SUCCESS") < transfer.index("allow all;")


def test_enrollment_probes_the_same_crl_and_mtls_gate_without_proxying() -> None:
    contract = _restricted_gs_02()
    gate, result = contract["probe"].split("if ($request_method != HEAD)")
    assert contract["transferLocation"].startswith(gate)
    assert "/run/luxnix-hub-crl/ready" in gate and "return 503;" in gate
    assert "$ssl_client_verify != SUCCESS" in gate and "return 403;" in gate
    assert result.strip() == "{ return 405; }\nreturn 204;"


def test_remote_access_is_inactive_by_default() -> None:
    contract = _eval_gs_02(
        "",
        """
        let
          vhost = cfg.services.nginx.virtualHosts.${cfg.services.luxnix.lxAnnotateLocal.django.hostname};
        in {
          hasEnv = cfg.systemd.services.lx-annotate.environment ? LX_ANNOTATE_REMOTE_MACHINES;
          deniesAll = builtins.match ".*deny all;.*" vhost.extraConfig != null;
        }
        """,
    )

    assert contract == {"hasEnv": False, "deniesAll": False}


def test_vpn_restriction_defaults_to_role_derived_sources() -> None:
    # gs-02 is a leader, so the restriction serves the whole VPN subnet.
    contract = _eval_gs_02(
        "services.luxnix.lxAnnotateLocal.remoteAccess.restrictToVpn.enable = true;",
        """
        {
          cidrs = cfg.services.luxnix.lxAnnotateLocal.remoteAccess.restrictToVpn.allowedClientCidrs;
          failed = map (a: a.message) (builtins.filter (a: !a.assertion) cfg.assertions);
        }
        """,
    )

    assert contract["cidrs"] == ["172.16.255.0/24"]
    assert not any("allowedClientCidrs" in message for message in contract["failed"])


def test_vpn_restriction_still_requires_a_nonempty_list() -> None:
    failed = _eval_gs_02(
        """
        services.luxnix.lxAnnotateLocal.remoteAccess.restrictToVpn = {
          enable = true;
          allowedClientCidrs = lib.mkForce [ ];
        };
        """,
        "map (a: a.message) (builtins.filter (a: !a.assertion) cfg.assertions)",
    )

    assert any("allowedClientCidrs" in message for message in failed)


def test_ssh_tunnel_permits_only_the_own_browser_virtual_host() -> None:
    def forwarding(enabled: str) -> dict[str, Any]:
        return _eval_gs_02(
            "services.luxnix.lxAnnotateLocal.remoteAccess.sshTunnel.enable"
            f" = lib.mkForce {enabled};",
            """
            {
              tcp = cfg.services.openssh.settings.AllowTcpForwarding;
              permitOpen = cfg.services.openssh.settings.PermitOpen or null;
              gatewayPorts = cfg.services.openssh.settings.GatewayPorts;
            }
            """,
        )

    assert forwarding("true") == {
        "tcp": "local",
        "permitOpen": "gs-02.intern:443",
        "gatewayPorts": "no",
    }
    assert forwarding("false") == {
        "tcp": "no",
        "permitOpen": None,
        "gatewayPorts": "no",
    }


def test_gpu_clients_reach_the_advertised_hub_over_vpn() -> None:
    fleet = _nix_eval_expr_json(
        """
        let
          flake = builtins.getFlake "__LUXNIX_FLAKE_URI__";
          inherit (flake.inputs.nixpkgs) lib;
          hosts = flake.nixosConfigurations;
          hub = hosts.gs-02.config;
          name = hub.services.luxnix.lxAnnotateLocal.django.hostname;
          env = hub.systemd.services.lx-annotate.environment;
          clients = lib.filterAttrs (key: _: lib.hasPrefix "gc-" key) hosts;
        in {
          inherit name;
          inherit (env) BASE_URL DJANGO_CSRF_TRUSTED_ORIGINS DJANGO_ALLOWED_HOSTS;
          tls = hub.services.nginx.virtualHosts.${name}.forceSSL
            && builtins.elem 443 hub.networking.firewall.allowedTCPPorts;
          vpn = hub.luxnix.generic-settings.network.hosts.gs-02.ip-vpn;
          clients = lib.mapAttrs (_: host: let c = host.config; in {
            vpnEnabled = c.roles.aglnet.client.enable;
            addresses = builtins.attrNames (lib.filterAttrs
              (_: aliases: builtins.elem name aliases) c.networking.hosts);
            machines = builtins.fromJSON
              c.systemd.services.lx-annotate.environment.LX_ANNOTATE_REMOTE_MACHINES;
          }) clients;
        }
        """
    )
    assert fleet["tls"]
    assert fleet["BASE_URL"] == f"https://{fleet['name']}"
    assert fleet["name"] in fleet["DJANGO_ALLOWED_HOSTS"].split(",")
    assert fleet["BASE_URL"] in fleet["DJANGO_CSRF_TRUSTED_ORIGINS"].split(",")
    assert fleet["clients"]
    for host, client in fleet["clients"].items():
        assert client["vpnEnabled"], host
        assert client["addresses"] == [fleet["vpn"]], host
        assert client["machines"] == [
            {
                "key": "gs-02",
                "display_name": "gs-02 central hub",
                "deployment_role": "central_hub",
                "base_url": fleet["BASE_URL"],
            }
        ], host
