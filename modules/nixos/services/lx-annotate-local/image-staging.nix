# Explicitly imported staging target; never selected by a host or by wheel mode.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.services.luxnix.lxAnnotateImageStaging;
  user = config.users.users.${cfg.user};
  group = config.users.groups.${cfg.group};
  image = lib.escapeShellArg cfg.imageId;
  podman = "${pkgs.podman}/bin/podman";
  fixedEnvironment = {
    DJANGO_SETTINGS_MODULE = "lx_annotate.settings.settings_prod";
    DJANGO_HOST = "127.0.0.1";
    DJANGO_PORT = toString cfg.port;
    DJANGO_STATIC_ROOT = cfg.staticDir;
    LX_RUNTIME_ROOT = cfg.dataDir;
    ENDOREG_DEPLOYMENT_ROLE = "standalone";
    ENDOREG_HUB_MODE = "false";
    ENDOREG_ENABLE_INCOMING_HUB_TRANSFERS = "false";
    LX_ANNOTATE_HUB_EXPORT_AUTO_QUEUE = "false";
    ENDOREG_HLS_ENCODING_PROFILE = "clinical_h264_libx264_crf_v1";
    ENFORCE_AUTH = "1";
  };
  # The image's interpreter/library paths must not be replaced by host paths.
  reserved = builtins.attrNames fixedEnvironment ++ [
    "PATH"
    "PYTHONPATH"
    "LD_LIBRARY_PATH"
    "HOME"
    "TESSDATA_PREFIX"
    "CUDA_VISIBLE_DEVICES"
    "NVIDIA_VISIBLE_DEVICES"
  ];
  environmentNames = lib.unique (builtins.attrNames cfg.environment ++ cfg.environmentNames);
  mount = path: writable: [
    "--mount"
    "type=bind,source=${path},destination=${path},${if writable then "rw" else "ro"}"
  ];
  arguments = [
    "run"
    "--rm"
    "--pull=never"
    "--network=host"
  ]
  ++ import ../protected-apps/podman-security.nix
  ++ [
    "--cgroups=disabled"
    "--user=${toString user.uid}:${toString group.gid}"
    "--workdir=${cfg.dataDir}"
    "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=256m"
    "--tmpfs=/var/lib/lx-annotate:rw,nosuid,nodev,uid=${toString user.uid},gid=${toString group.gid},mode=0700,size=64m"
  ]
  ++ lib.concatMap (name: [
    "--group-add=${toString config.users.groups.${name}.gid}"
  ]) cfg.supplementaryGroups
  ++ mount cfg.dataDir true
  ++ mount cfg.staticDir true
  ++ lib.concatMap (path: mount path false) cfg.readOnlyPaths
  ++ lib.concatMap (name: [
    "--env"
    name
  ]) environmentNames
  ++ lib.concatLists (
    lib.mapAttrsToList (name: value: [
      "--env"
      "${name}=${value}"
    ]) fixedEnvironment
  );
  launcher = pkgs.writeShellScript "lx-annotate-image-run" ''
    set -euo pipefail
    # EnvironmentFile is parsed by systemd, never sourced as shell code.
    # Refuse unsupported profiles even if they came from that file.
    test "''${ENDOREG_DEPLOYMENT_ROLE:-standalone}" = standalone
    test "''${ENDOREG_HUB_MODE:-false}" = false
    test "''${ENDOREG_ENABLE_INCOMING_HUB_TRANSFERS:-false}" = false
    test "''${LX_ANNOTATE_HUB_EXPORT_AUTO_QUEUE:-false}" = false
    test "''${ENDOREG_HLS_ENCODING_PROFILE:-clinical_h264_libx264_crf_v1}" = clinical_h264_libx264_crf_v1
    test -z "''${CUDA_VISIBLE_DEVICES:-}''${NVIDIA_VISIBLE_DEVICES:-}"
    test "''${ENFORCE_AUTH:-1}" = 1
    name="$1"
    shift
    exec ${pkgs.coreutils}/bin/env -u LD_LIBRARY_PATH ${podman} ${lib.escapeShellArgs arguments} --name "$name" ${image} "$@"
  '';
  common = {
    after = [ "lx-annotate-image-load.service" ] ++ cfg.after;
    requires = [ "lx-annotate-image-load.service" ] ++ cfg.requires;
    unitConfig.RequiresMountsFor = [
      cfg.dataDir
      cfg.staticDir
    ]
    ++ cfg.readOnlyPaths;
    inherit (cfg) environment;
    serviceConfig = {
      EnvironmentFile = cfg.environmentFile;
      # Only the container supervisor is root. All application commands use the
      # configured existing service UID, GID and supplementary groups.
      User = "root";
      UMask = "0077";
      TimeoutStartSec = "15min";
      TimeoutStopSec = "90s";
      ExecStartPre = cfg.storagePreflight;
    };
  };
in
{
  options.services.luxnix.lxAnnotateImageStaging = {
    enable = lib.mkEnableOption "isolated CPU-only LX-Annotate image staging";
    archive = mkOption {
      type = types.path;
      description = "Reviewed Nix image archive, retained as a store dependency.";
    };
    archiveSha256 = mkOption {
      type = types.strMatching "[0-9a-f]{64}";
      description = "release.json archive.sha256.";
    };
    imageId = mkOption {
      type = types.strMatching "sha256:[0-9a-f]{64}";
      description = "release.json image.id; mutable tags are rejected.";
    };
    user = mkOption {
      type = types.str;
      default = "endoreg-service-user";
    };
    group = mkOption {
      type = types.str;
      description = "Existing service primary group, with an explicit numeric GID.";
    };
    supplementaryGroups = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = "Existing host groups required to read configured secrets.";
    };
    dataDir = mkOption {
      type = types.strMatching "/.+";
      description = "Existing isolated encrypted staging runtime root; never a production data copy by default.";
    };
    staticDir = mkOption {
      type = types.strMatching "/.+";
      description = "Existing writable staging static directory exposed by host Nginx.";
    };
    readOnlyPaths = mkOption {
      type = types.listOf (types.strMatching "/.+");
      default = [ ];
      description = "Explicit secret, CA and model paths bound at identical paths, read-only.";
    };
    environmentFile = mkOption {
      type = types.strMatching "/.+";
      description = "Host-managed systemd EnvironmentFile containing the staging configuration.";
    };
    environment = mkOption {
      type = types.attrsOf types.str;
      default = { };
      description = "Non-secret application configuration. Use mounted file handles for secrets.";
    };
    environmentNames = mkOption {
      type = types.listOf (types.strMatching "[A-Z][A-Z0-9_]*");
      default = [ ];
      description = "EnvironmentFile variable names to forward, without putting secret values in process arguments.";
    };
    storagePreflight = mkOption {
      type = types.path;
      description = "Host-owned executable that verifies encrypted mount identity and prepared directory/secret permissions; failure blocks every start.";
    };
    port = mkOption {
      type = types.port;
      default = 8118;
    };
    after = mkOption {
      type = types.listOf types.str;
      default = [ ];
    };
    requires = mkOption {
      type = types.listOf types.str;
      default = [ ];
    };
  };
  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = pkgs.stdenv.hostPlatform.system == "x86_64-linux";
        message = "Image staging currently supports the validated x86_64-linux release profile only.";
      }
      {
        assertion =
          !(lib.attrByPath [ "services" "luxnix" "lxAnnotateLocal" "enable" ] false config)
          && !(lib.attrByPath [ "services" "lx-annotate" "enable" ] false config);
        message = "Image staging cannot coexist with the wheel/package application service on this host.";
      }
      {
        assertion =
          user.uid != null
          && user.uid > 0
          && group.gid != null
          && group.gid > 0
          && lib.all (name: config.users.groups.${name}.gid != null) cfg.supplementaryGroups;
        message = "Image staging requires explicit existing non-root service UID/GID and supplementary GIDs.";
      }
      {
        assertion = lib.intersectLists reserved environmentNames == [ ];
        message = "Image staging environment must not override production, CPU/standalone, identity or image interpreter defaults.";
      }
      {
        assertion =
          cfg.dataDir != cfg.staticDir
          && !(lib.hasPrefix "${cfg.dataDir}/" cfg.staticDir)
          && !(lib.hasPrefix "${cfg.staticDir}/" cfg.dataDir);
        message = "Public staging static assets must be outside protected runtime storage.";
      }
      {
        assertion =
          lib.all (path: !(lib.hasInfix "," path) && !(lib.hasInfix "\n" path)) (
            [
              cfg.dataDir
              cfg.staticDir
            ]
            ++ cfg.readOnlyPaths
          )
          && lib.all (
            path:
            lib.all
              (
                writable:
                path != writable && !(lib.hasPrefix "${path}/" writable) && !(lib.hasPrefix "${writable}/" path)
              )
              [
                cfg.dataDir
                cfg.staticDir
              ]
          ) cfg.readOnlyPaths;
        message = "Image staging bind mounts must be disjoint absolute paths without commas or newlines.";
      }
    ];
    virtualisation.podman.enable = true;
    systemd = {
      services = {
        lx-annotate-image-load = {
          description = "Verify and load the reviewed LX-Annotate staging image";
          serviceConfig = {
            User = "root";
            Type = "oneshot";
            RemainAfterExit = true;
            TimeoutStartSec = "15min";
          };
          restartTriggers = [ cfg.archive ];
          script = ''
            set -euo pipefail
            echo '${cfg.archiveSha256}  ${cfg.archive}' | ${pkgs.coreutils}/bin/sha256sum --check --status
            ${podman} load --input ${lib.escapeShellArg (toString cfg.archive)}
            actual="$(${podman} image inspect --format '{{.Id}}' ${image})"
            test "''${actual#sha256:}" = ${lib.escapeShellArg (lib.removePrefix "sha256:" cfg.imageId)}
          '';
        };
        lx-annotate-image-prepare = lib.recursiveUpdate common {
          description = "Migrate and verify the isolated LX-Annotate staging runtime";
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            ExecStart = pkgs.writeShellScript "lx-annotate-image-prepare" ''
              set -euo pipefail
              ${launcher} lx-annotate-image-prepare python -c 'import torch; assert torch.version.cuda is None; from endoreg_db.utils.paths import get_runtime_paths; get_runtime_paths().ensure_directories()'
              ${launcher} lx-annotate-image-prepare lx-annotate-manage check_migration_compatibility
              ${launcher} lx-annotate-image-prepare lx-annotate-migrate
              ${launcher} lx-annotate-image-prepare lx-annotate-manage verify_encrypted_storage
              ${launcher} lx-annotate-image-prepare lx-annotate-manage prepare_web_assets
            '';
            ExecStopPost = "${podman} rm --force --ignore lx-annotate-image-prepare";
          };
          restartTriggers = [
            cfg.archive
            launcher
          ];
        };
        lx-annotate-image-web = lib.recursiveUpdate common {
          description = "LX-Annotate image staging web service (loopback only)";
          wantedBy = [ "multi-user.target" ];
          after = common.after ++ [ "lx-annotate-image-prepare.service" ];
          requires = common.requires ++ [ "lx-annotate-image-prepare.service" ];
          serviceConfig = {
            ExecStart = "${launcher} lx-annotate-image-web lx-annotate-web";
            ExecStop = "${podman} stop --time 60 lx-annotate-image-web";
            ExecStopPost = "${podman} rm --force --ignore lx-annotate-image-web";
            Restart = "on-failure";
            RestartSec = 10;
            KillMode = "mixed";
          };
          restartTriggers = [
            cfg.archive
            launcher
          ];
        };
      };
    };
  };
}
