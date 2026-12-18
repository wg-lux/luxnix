{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.services.luxnix.atomicCompute;
  cluster = config.services.luxnix.lxCluster;
  user = "lx-compute";
  runtimeFile =
    description:
    mkOption {
      type = types.addCheck (types.strMatching "(/[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)+") (
        path: !lib.hasPrefix "/nix/store/" path
      );
      inherit description;
    };
  python = pkgs.python3.withPackages (ps: [
    ps.celery
    ps.redis
  ]);
in
{
  options.services.luxnix.atomicCompute = {
    enable = lib.mkEnableOption "a rootless consumer of the shared lx.atomic.v1 queue";
    catalog = mkOption {
      internal = true;
      readOnly = true;
      type = types.package;
      default = pkgs.callPackage ../../../../packages/atomic-compute { };
      description = "Immutable processor catalog shared by admission and execution.";
    };
    preflightPackage = mkOption {
      type = types.package;
      readOnly = true;
      description = "Run one local processor without enrolling a queue consumer.";
      default = pkgs.writeShellApplication {
        name = "lx-compute-check";
        runtimeInputs = [ pkgs.podman ];
        text = ''
          unset LD_LIBRARY_PATH LD_PRELOAD
          exec ${pkgs.python3}/bin/python -I ${../../../../packages/atomic-compute/worker.py} \
            --check-local ${lib.escapeShellArg config.networking.hostName} ${cfg.catalog}
        '';
      };
    };
    brokerHost = mkOption {
      type = types.strMatching "[a-zA-Z0-9][a-zA-Z0-9.-]*";
      description = "DNS name on the dedicated Redis server certificate.";
    };
    brokerPort = mkOption {
      type = types.ints.between 1 65535;
      default = 6380;
      description = "Dedicated mutual TLS Redis port.";
    };
    caFile = runtimeFile "Trust bundle for the compute broker.";
    certificateFile = runtimeFile "Host-specific compute client certificate.";
    keyFile = runtimeFile "Private compute client key readable by lx-compute.";
    slots = mkOption {
      type = types.ints.between 1 32;
      default = 1;
      description = "Simultaneous one-CPU task containers on this machine.";
    };
  };
  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.virtualisation.podman.enable;
        message = "atomicCompute requires Podman with rootless user namespaces.";
      }
    ];
    users.groups.${user} = { };
    users.users.${user} = {
      isSystemUser = true;
      group = user;
      home = "/var/lib/${user}";
      createHome = true;
      homeMode = "0700";
      autoSubUidGidRange = true;
      linger = true;
    };
    systemd.user.services.lx-atomic-compute = {
      description = "Run isolated named computations from the shared Celery queue";
      unitConfig.ConditionUser = user;
      wantedBy = [ "default.target" ];
      path = [
        pkgs.podman
        "/run/wrappers"
      ];
      serviceConfig = {
        ExecStart = lib.escapeShellArgs (
          cluster.agentCommand
          ++ [
            "${python}/bin/python"
            "${../../../../packages/atomic-compute/worker.py}"
            "--root"
            cfg.catalog
            "--hostname"
            "atomic@${config.networking.hostName}"
            "--host"
            cfg.brokerHost
            "--port"
            (toString cfg.brokerPort)
            "--ca"
            cfg.caFile
            "--cert"
            cfg.certificateFile
            "--key"
            cfg.keyFile
          ]
          ++ lib.optionals (!cluster.agent.enable) [
            "--slots"
            (toString cfg.slots)
          ]
        );
        KillMode = if cluster.agent.enable then "mixed" else "control-group";
        Restart = "on-failure";
        RestartSec = "10s";
        TimeoutStopSec = "100s";
        Nice = 10;
        CPUWeight = 10;
        IOWeight = 10;
      };
    };
  };
}
