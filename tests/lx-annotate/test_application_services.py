"""Evaluate shared fragments independently and check the LX-Annotate role wiring."""

import shlex

from nix_eval_helpers import eval_json


def test_application_services() -> None:
    result = eval_json("""
      let
        lib = (builtins.getFlake "__LUXNIX_FLAKE_URI__").inputs.nixpkgs.lib;
        app = import ./lib/module/application-services.nix { inherit lib; };
        command = [ "/bin/celery" "-A" "reports" ];
        worker = app.celeryWorker {
          command = command ++ [ "worker" ];
          hostname = "reports";
          queues = [ "reports" "default" ];
          always = false;
          taskSoftTimeLimitSeconds = 10;
          taskHardTimeLimitSeconds = 20;
        };
        beat = app.celeryBeat { inherit command; stateDirectory = "reports-beat"; };
        nginx = app.nginxServer {
          hostname = "reports";
          port = 8000;
          sslCertificate = "/run/tls/cert";
          sslCertificateKey = "/run/tls/key";
          locations."/media/".extraConfig = "return 404;";
        };
      in {
        inherit worker beat;
        host = nginx.virtualHosts.reports;
      }
    """)
    worker = result["worker"]
    assert worker["wantedBy"] == []
    assert worker["serviceConfig"]["Restart"] == "no"
    assert (
        shlex.split(worker["serviceConfig"]["ExecStart"])
        == (
            "/bin/celery -A reports worker --hostname=reports@%%h "
            "--queues=reports,default "
            "--concurrency=1 --prefetch-multiplier=1 "
            "--soft-time-limit=10 --time-limit=20"
        ).split()
    )
    assert shlex.split(result["beat"]["serviceConfig"]["ExecStart"])[-3:] == [
        "beat",
        "--loglevel=INFO",
        "--schedule=/var/lib/reports-beat/schedule",
    ]
    assert result["host"]["forceSSL"]
    locations = result["host"]["locations"]
    assert locations["/"]["proxyPass"] == "http://127.0.0.1:8000"
    assert locations["/media/"]["extraConfig"] == "return 404;"


def test_hub_state() -> None:
    result = eval_json("""
      let
        f = builtins.getFlake "__LUXNIX_FLAKE_URI__";
        inspect = hub: let
          c = (f.nixosConfigurations.gc-02.extendModules {
            modules = [{ services.luxnix.lxAnnotateLocal = { inherit hub; }; }];
          }).config;
          a = c.services.luxnix.lxAnnotateLocal;
        in {
          inherit (a.hub) enable;
          inherit (a.runtime) deploymentRole;
          central = a.django.extraSettings.IS_CENTRAL_NODE or false;
          mtls = a.hub.transferApi.requireMtls;
          transfer = a.hub.transferApi.enable;
        };
      in {
        roles = map (state: inspect { inherit state; })
          [ "central_hub" "site_node" "standalone" ];
        conflict = (builtins.tryEval
          (inspect { state = "site_node"; enable = true; }).enable).success;
      }
    """)
    assert not result["conflict"]
    for role, settings in zip(
        ("central_hub", "site_node", "standalone"), result["roles"], strict=True
    ):
        assert settings["deploymentRole"] == role
        assert settings["central"] == settings["enable"] == (role == "central_hub")
        assert not settings["transfer"]
    assert result["roles"][0]["mtls"]
