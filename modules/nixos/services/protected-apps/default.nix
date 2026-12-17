{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  apps = config.services.luxnix.protectedApps;
  storage = config.luxnix.storage.operatorUnlocked;
  containers = config.virtualisation.oci-containers.containers;
  unit = name: containers.${name}.serviceName;
  listeners = lib.mapAttrsToList (_: app: app.http.hostPort) (
    lib.filterAttrs (_: app: app.http != null) apps
  );
  appType = types.submodule {
    options = {
      image = mkOption {
        type = types.strMatching "[^[:space:]@]+@sha256:[0-9a-f]{64}";
        description = "Reviewed OCI registry image pinned by manifest digest.";
      };
      dataMount = mkOption {
        type = types.strMatching "(/[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)+";
        description = "Dedicated host filesystem or bind mount exposed writable at /data.";
      };
      http = mkOption {
        default = null;
        description = "Optional HTTP listener published only on the host's IPv4 loopback interface.";
        type = types.nullOr (
          types.submodule {
            options = {
              containerPort = mkOption {
                type = types.ints.between 1 65535;
                description = "Port the application listens on inside the container.";
              };
              hostPort = mkOption {
                type = types.ints.between 1 65535;
                description = "Local port for Nginx or another host-side proxy.";
              };
            };
          }
        );
      };
      memoryMax = mkOption {
        type = types.nullOr (types.strMatching "[1-9][0-9]*[kmg]");
        default = null;
        description = "Optional Podman memory limit suited to this host, such as 2g.";
      };
      cpus = mkOption {
        type = types.nullOr types.ints.positive;
        default = null;
        description = "Optional number of CPU cores the container may use.";
      };
      uid = mkOption {
        type = types.ints.positive;
        description = "Stable numeric application UID with access to the mounted data.";
      };
      gid = mkOption {
        type = types.ints.positive;
        description = "Stable numeric application GID with access to the mounted data.";
      };
    };
  };
in
{
  options.services.luxnix.protectedApps = mkOption {
    type = types.attrsOf appType;
    default = { };
    description = "Named long-running Podman applications on host-managed encrypted mounts.";
  };

  config = lib.mkIf (apps != { }) {
    assertions = [
      {
        assertion = lib.length listeners == lib.length (lib.unique listeners);
        message = "Each protectedApps HTTP listener needs a unique loopback hostPort.";
      }
      {
        assertion = storage.enable;
        message = "protectedApps requires luxnix.storage.operatorUnlocked.enable on the host.";
      }
    ]
    ++ lib.mapAttrsToList (name: app: {
      assertion =
        builtins.match "[a-z0-9][a-z0-9-]*" name != null
        && config.fileSystems ? ${app.dataMount}
        && config.fileSystems.${app.dataMount}.fsType != "tmpfs"
        && builtins.elem app.dataMount (storage.guardedServices.${unit name} or [ ]);
      message = "protectedApps.${name} requires a lowercase container name and a declared persistent, guarded dataMount.";
    }) apps;

    virtualisation.oci-containers = {
      backend = "podman";
      containers = lib.mapAttrs (_: app: {
        inherit (app) image;
        ports = lib.optional (
          app.http != null
        ) "127.0.0.1:${toString app.http.hostPort}:${toString app.http.containerPort}";
        user = "${toString app.uid}:${toString app.gid}";
        extraOptions =
          import ./podman-security.nix
          ++ [
            "--image-volume=ignore"
            "--mount=type=bind,src=${app.dataMount},dst=/data,bind-nonrecursive"
          ]
          ++ lib.optional (app.memoryMax != null) "--memory=${app.memoryMax}"
          ++ lib.optional (app.cpus != null) "--cpus=${toString app.cpus}";
      }) apps;
    };
    luxnix.storage.operatorUnlocked.guardedServices = lib.mapAttrs' (
      name: app: lib.nameValuePair (unit name) [ app.dataMount ]
    ) apps;
  };
}
