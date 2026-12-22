{
  lib,
  config,
  pkgs,
  ...
}:
with lib;
with lib.luxnix;
let
  cfg = config.roles.gpu-server;
  app = config.services.luxnix.lxAnnotateLocal;
  ollama = config.services.luxnix.ollama;
  training = cfg.mode == "training";
  pools = config.roles.endoreg-client.lxAnnotate.runtime.workerPools;
  inferenceMode = if training then "manual" else "always";
  llm = app.runtime.llm;
  accounts = map (name: "lxui-${name}") cfg.tunnelUsers;
  certificate =
    if app.django.sslCertificatePath != null then
      app.django.sslCertificatePath
    else
      config.services.luxnix.lxSsl.certPath;
  publicLeaf = "/run/lx-annotate-tunnel/public.crt";
  reader = pkgs.writeShellScriptBin "lx-annotate-public-cert" ''
    exec ${pkgs.coreutils}/bin/cat ${publicLeaf}
  '';
  readLeaf = "${reader}/bin/lx-annotate-public-cert";
in
{
  options.roles.gpu-server = {
    enable = mkBoolOpt false ''
      Enable gpu server configuration.
      Enables roles:
      - base-server
      - aglnet.client
    '';
    mode = mkOpt (types.nullOr (
      types.enum [
        "inference"
        "training"
      ]
    )) null "Select automatic LX-Annotate GPU queues. Null leaves scheduling with the application.";
    inferenceParallelism =
      mkOpt (types.ints.between 1 8) 2
        "Concurrent local Ollama requests in inference mode. Budget VRAM for each context.";
    tunnelUsers = mkOpt (types.listOf (
      types.strMatching "[a-z][a-z0-9-]{0,23}"
    )) [ ] "Personal LX-Annotate tunnel names with separately provisioned SSH public keys.";
  };

  config = mkIf cfg.enable (mkMerge [
    {
      roles = {
        aglnet.client.enable = true;
        base-server.enable = true;
      };
    }
    (mkIf (cfg.mode != null) {
      services = {
        luxnix.lxAnnotateLocal.runtime = {
          trainingWorker.mode = if training then "always" else "manual";
          inferenceWorker.mode = inferenceMode;
          llmInferenceWorker.mode = inferenceMode;
          # A dedicated trainer can use the idle CPU allowance of the existing
          # background slice. Keep its one GPU job and per-job memory limits.
          workerPools = mkIf training (
            pools
            // {
              training = pools.training // {
                cpuQuota = "400%";
                cpuWeight = 400;
                ioWeight = 400;
                nice = 5;
              };
            }
          );
        };
        luxnix.glm52.autoStart = mkIf training false;
        ollama.environmentVariables = {
          OLLAMA_NO_CLOUD = "1";
          OLLAMA_KEEP_ALIVE = if training then "0" else "10m";
          OLLAMA_NUM_PARALLEL = if training then "1" else toString cfg.inferenceParallelism;
        };
      };
      # Only the consumer of the local custom model waits for its creation.
      systemd.services.lx-annotate-celery-llm-inference-worker =
        mkIf
          (
            !training
            && app.enable
            && llm.enable
            && llm.provider == "ollama"
            && llm.baseUrl == "http://127.0.0.1:11434"
            && llm.model == "lx-gemma4-e2b-json"
            && ollama.enableModelBootstrap
            && ollama.customModels ? lx-gemma4-e2b-json
          )
          {
            after = [ "ollama-create-lx-gemma4-e2b-json.service" ];
            requires = [ "ollama-create-lx-gemma4-e2b-json.service" ];
          };
    })
    (mkIf (accounts != [ ]) {
      assertions = [
        {
          assertion =
            config.services.ssh.enable
            && config.services.ssh.hostIdentity.enable
            && config.services.ssh.hostIdentity.expectedEd25519PublicKey != null;
          message = "Personal GPU tunnels require SSH with a pinned host identity.";
        }
        {
          assertion =
            app.enable
            && builtins.match "[A-Za-z0-9][A-Za-z0-9.-]*" app.django.hostname != null
            && unique accounts == accounts;
          message = "Personal GPU tunnels require LX-Annotate, a literal HTTPS hostname and distinct users.";
        }
      ];
      users.groups.lxui = { };
      users.users = genAttrs accounts (_: {
        isSystemUser = true;
        group = "lxui";
        shell = readLeaf;
      });
      services.openssh.settings.AllowUsers = mkAfter accounts;
      services.openssh.extraConfig = mkAfter ''
        Match User ${concatStringsSep "," accounts}
          AuthorizedKeysFile /etc/ssh/lx-annotate/%u
          AuthenticationMethods publickey
          ForceCommand ${readLeaf}
          PermitTTY no
          PermitUserRC no
          X11Forwarding no
          AllowAgentForwarding no
          AllowStreamLocalForwarding no
          AllowTcpForwarding local
          PermitOpen ${app.django.hostname}:443
          PermitListen none
          PermitTunnel no
        Match all
      '';

      systemd = {
        tmpfiles.rules = [ "d /etc/ssh/lx-annotate 0755 root root -" ];
        # The hub's CA-signed leaf lives alongside private material. Export only
        # the active vhost certificate and refresh it when the source rotates.
        paths.lx-annotate-tunnel-cert = {
          wantedBy = [ "nginx.service" ];
          after = [ "nginx.service" ];
          pathConfig.PathChanged = toString certificate;
        };
        services.lx-annotate-tunnel-cert = {
          wantedBy = [ "nginx.service" ];
          after = [ "nginx.service" ];
          serviceConfig = {
            Type = "oneshot";
            RuntimeDirectory = "lx-annotate-tunnel";
            RuntimeDirectoryPreserve = "yes";
            UMask = "0022";
            ExecStart = escapeShellArgs [
              "${pkgs.openssl}/bin/openssl"
              "x509"
              "-in"
              (toString certificate)
              "-out"
              publicLeaf
            ];
          };
        };
      };
    })
  ]);
}
