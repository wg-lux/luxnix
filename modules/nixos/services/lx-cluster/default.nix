{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.services.luxnix.lxCluster;
  compute = config.services.luxnix.atomicCompute;
  server = cfg.coordinator;
  inherit (cfg) agent;
  package = pkgs.callPackage ../../../../packages/lx-cluster { };
  identity = types.strMatching "[a-z0-9][a-z0-9.-]*";
  file =
    description:
    mkOption {
      type = types.addCheck (types.strMatching "(/[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)+") (
        path: !lib.hasPrefix "/nix/store/" path
      );
      inherit description;
    };
  credentials = {
    caFile = file "Dedicated cluster trust bundle.";
    certificateFile = file "Role-specific TLS certificate. Agent certificates need exactly one enrolled DNS SAN.";
    keyFile = file "Private key file outside the Nix store.";
  };
  shared = {
    cluster = cfg.clusterId;
    site = cfg.siteId;
    catalog = builtins.baseNameOf (toString compute.catalog);
    lease = cfg.leaseSeconds;
  };
  writeConfig =
    name: values: pkgs.writeText "lx-cluster-${name}.json" (builtins.toJSON (shared // values));
  serverConfig = writeConfig "coordinator" {
    inherit (server) address members metricsClient;
  };
  agentConfig = writeConfig "agent" {
    inherit (agent) address;
    node = agent.nodeId;
    interval = agent.heartbeatSeconds;
    ca = agent.caFile;
    cert = agent.certificateFile;
    key = agent.keyFile;
    inherit (compute) slots;
  };
in
{
  options.services.luxnix.lxCluster = {
    clusterId = mkOption {
      type = identity;
      description = "One isolated stateless compute pool.";
    };
    siteId = mkOption {
      type = identity;
      description = "Site allowed to participate in this pool.";
    };
    leaseSeconds = mkOption {
      type = types.ints.between 3 3600;
      default = 30;
      description = "Maximum validity of an admission grant after the last successful heartbeat.";
    };
    coordinator = credentials // {
      enable = lib.mkEnableOption "the site-local atomic compute admission service";
      address = mkOption {
        type = types.strMatching ".+:[0-9]+";
        description = "Explicit private listen address and port. Firewall rules are separate.";
      };
      metricsClient = mkOption {
        type = types.nullOr identity;
        default = null;
        description = "Single DNS SAN of a dedicated mTLS Prometheus client. Null disables /metrics.";
      };
      members = mkOption {
        type = types.attrsOf (types.ints.between 1 32);
        default = { };
        description = "Enrolled agent DNS identities mapped to maximum stateless slots.";
      };
    };
    agent = credentials // {
      enable = lib.mkEnableOption "lease-based admission for the existing atomicCompute worker";
      address = mkOption {
        type = types.strMatching "[a-zA-Z0-9.-]+:[0-9]+";
        description = "Coordinator certificate hostname and port.";
      };
      nodeId = mkOption {
        type = identity;
        default = config.networking.hostName;
        description = "Exact DNS SAN on the enrolled client certificate.";
      };
      heartbeatSeconds = mkOption {
        type = types.ints.between 1 1200;
        default = 10;
        description = "Report interval, at most one third of the lease duration.";
      };
    };
    agentCommand = mkOption {
      internal = true;
      readOnly = true;
      type = types.listOf types.str;
      default = lib.optionals agent.enable [
        "${package}/bin/lx-cluster"
        "agent"
        (toString agentConfig)
      ];
    };
  };
  config = lib.mkMerge [
    (lib.mkIf agent.enable {
      assertions = [
        {
          assertion = compute.enable;
          message = "lxCluster.agent requires atomicCompute.enable.";
        }
        {
          assertion = !compute.enable || agent.keyFile != compute.keyFile;
          message = "Use separate agent and Redis client keys for lxCluster.";
        }
        {
          assertion = !server.enable || agent.keyFile != server.keyFile;
          message = "Use separate agent and coordinator keys for lxCluster.";
        }
        {
          assertion = 3 * agent.heartbeatSeconds <= cfg.leaseSeconds;
          message = "lxCluster needs at least three heartbeat intervals per lease.";
        }
      ];
    })
    (lib.mkIf server.enable {
      assertions = [
        {
          assertion = server.metricsClient == null || !(builtins.hasAttr server.metricsClient server.members);
          message = "Use a separate lxCluster metrics certificate identity outside worker enrollment.";
        }
        {
          assertion = server.members != { } && lib.all identity.check (builtins.attrNames server.members);
          message = "lxCluster needs explicitly enrolled lowercase DNS identities.";
        }
      ];
      environment.systemPackages = [ package ];
      systemd.services.lx-cluster = {
        description = "Admit and drain enrolled stateless compute consumers";
        wantedBy = [ "multi-user.target" ];
        after = [ "network-online.target" ];
        wants = [ "network-online.target" ];
        serviceConfig = {
          ExecStart = "${package}/bin/lx-cluster server ${serverConfig}";
          LoadCredential = [
            "ca:${server.caFile}"
            "cert:${server.certificateFile}"
            "key:${server.keyFile}"
          ];
          DynamicUser = true;
          RuntimeDirectory = "lx-cluster";
          StateDirectory = "lx-cluster";
          RuntimeDirectoryMode = "0700";
          StateDirectoryMode = "0700";
          UMask = "0077";
          Restart = "on-failure";
          RestartSec = "5s";
          NoNewPrivileges = true;
          PrivateTmp = true;
          PrivateDevices = true;
          ProtectSystem = "strict";
          ProtectHome = true;
          ProtectKernelTunables = true;
          ProtectControlGroups = true;
          RestrictAddressFamilies = [
            "AF_UNIX"
            "AF_INET"
            "AF_INET6"
          ];
        };
      };
    })
  ];
}
