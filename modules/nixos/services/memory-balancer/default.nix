{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkIf mkOption types;
  cfg = config.services.luxnix.memoryBalancer;
  daemon = "luxnix-memory-balancer";
  media = cfg.target == "lx-annotate-background";
  slice = if media then cfg.target else "system-luxwork";
  unit = "${slice}.slice";
  parent = if media then "lx.slice/lx-annotate.slice" else "system.slice";
  group = "/sys/fs/cgroup/${parent}/${unit}";
in
{
  options.services.luxnix.memoryBalancer = {
    enable = lib.mkEnableOption "adaptive RAM sharing between background services";
    target = mkOption {
      type = types.enum [
        "services"
        "lx-annotate-background"
      ];
      default = "services";
      description = "Manage selected services or reuse the LX-Annotate background slice in place.";
    };
    services = mkOption {
      type = types.listOf (types.strMatching "[a-zA-Z0-9][a-zA-Z0-9_.@-]*");
      default = lib.optional (!media) "nix-daemon";
      description = "Existing systemd.services names to group under a common soft memory limit.";
    };
    reservePercent = mkOption {
      type = types.ints.between 5 50;
      default = 15;
      description = "Target percentage of usable host RAM to keep available outside the group.";
    };
  };

  # Extend existing services only. Never synthesize a unit for a misspelled name.
  options.systemd.services = mkOption {
    type = types.attrsOf (
      types.submodule (
        { name, ... }:
        {
          config = mkIf (cfg.enable && !media && name != daemon && builtins.elem name cfg.services) {
            serviceConfig.Slice = lib.mkDefault unit;
          };
        }
      )
    );
  };

  config = mkIf cfg.enable {
    assertions = [
      {
        assertion =
          if media then
            cfg.services == [ ]
            && (config.systemd.services.lx-annotate-celery-ffmpeg-worker.serviceConfig.Slice or null) == unit
          else
            cfg.services != [ ];
        message = "memoryBalancer needs selected services or the existing LX-Annotate FFmpeg slice without additional services.";
      }
    ]
    ++ map (
      name:
      let
        service = config.systemd.services.${name} or { };
      in
      {
        assertion =
          name != daemon && (service.enable or false) && (service.serviceConfig.Slice or null) == unit;
        message = "memoryBalancer needs an enabled background service without another Slice assignment, got ${name}.";
      }
    ) cfg.services;

    systemd.slices.${slice} = {
      description = mkIf (!media) "Shared RAM budget for LuxNix background services";
      sliceConfig = {
        MemoryAccounting = true;
        MemoryHigh = "${toString (100 - cfg.reservePercent)}%";
      };
    };
    systemd.services.${daemon} = {
      description = "Adjust the shared background RAM budget to host pressure";
      wantedBy = [ "multi-user.target" ];
      requires = [ unit ];
      after = [ unit ];
      serviceConfig = {
        Type = "exec";
        ExecStart = "${pkgs.python3}/bin/python3 -I ${./balancer.py} ${group} ${toString cfg.reservePercent}";
        # Hand the unprivileged daemon exactly one writable cgroup control.
        OpenFile = "${group}/memory.high";
        Restart = "on-failure";
        RestartSec = "5s";
        DynamicUser = true;
        CapabilityBoundingSet = "";
        NoNewPrivileges = true;
        PrivateDevices = true;
        PrivateNetwork = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ProtectControlGroups = true;
        ProtectKernelTunables = true;
        RestrictAddressFamilies = "none";
      };
    };
  };
}
