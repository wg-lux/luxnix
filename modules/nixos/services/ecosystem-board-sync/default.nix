{
  config,
  lib,
  pkgs,
  ...
}:
# Weekday sync of the organization-wide "LX Ecosystem" GitHub Project.
# Runs `lx_eco.py project sync --apply` from a pinned wg-lux/lx-ecosystem
# commit: adds open issues from every component to the board and prefills
# empty fields. It never creates or changes fields or views, and it touches no
# local data. The only secret is a GitHub token read as a systemd credential.
let
  cfg = config.services.luxnix.ecosystemBoardSync;
  unitName = "luxnix-ecosystem-board-sync";

  source = pkgs.fetchFromGitHub {
    owner = "wg-lux";
    repo = "lx-ecosystem";
    inherit (cfg.source) rev hash;
  };

  python = pkgs.python3.withPackages (ps: [ ps.pyyaml ]);

  syncScript = pkgs.writeShellScript unitName ''
    set -euo pipefail
    token_file="$CREDENTIALS_DIRECTORY/github-token"
    if [ ! -s "$token_file" ]; then
      echo '{"event":"github_token_missing","unit":"${unitName}"}' >&2
      exit 1
    fi
    GH_TOKEN="$(< "$token_file")"
    export GH_TOKEN
    exec ${python}/bin/python3 -I -B ${source}/scripts/lx_eco.py project sync ${lib.optionalString cfg.apply "--apply"}
  '';

  absolute = path: lib.hasPrefix "/" path;
in
{
  options.services.luxnix.ecosystemBoardSync = {
    enable = lib.mkEnableOption "the scheduled LX Ecosystem GitHub Project sync";

    source = {
      rev = lib.mkOption {
        type = lib.types.strMatching "[0-9a-f]{40}";
        description = ''
          Full commit of wg-lux/lx-ecosystem whose `lx_eco.py`, `ecosystem.yml`
          and `project.yml` the sync uses. Pin a reviewed commit on the hub's
          default branch; changing it is a reviewed inventory change.
        '';
      };

      hash = lib.mkOption {
        type = lib.types.str;
        description = ''
          SRI hash of that commit's source tree, for example from
          `nix flake prefetch github:wg-lux/lx-ecosystem/<rev>`.
        '';
      };
    };

    tokenFile = lib.mkOption {
      type = lib.types.str;
      description = ''
        Absolute path of a file holding only the GitHub token. It needs the
        organization permission Projects (read and write) and Issues and
        Metadata (read) on the repositories in the hub's project.yml. Keep it
        on encrypted, operator-unlocked storage such as /etc/secrets/vault.
        The unit fails when the file is missing or empty.
      '';
    };

    onCalendar = lib.mkOption {
      type = lib.types.str;
      default = "Mon..Fri *-*-* 06:45:00 Europe/Berlin";
      description = "systemd OnCalendar expression for the sync.";
    };

    apply = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Write to the board. When false the unit only logs what it would add
        or prefill, which is useful for a first run with a new token.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = absolute cfg.tokenFile;
        message = "services.luxnix.ecosystemBoardSync.tokenFile must be an absolute path.";
      }
      {
        assertion = lib.hasPrefix "sha256-" cfg.source.hash;
        message = "services.luxnix.ecosystemBoardSync.source.hash must be an SRI sha256 hash.";
      }
    ];

    systemd.services.${unitName} = {
      description = "Sync the LX Ecosystem GitHub Project with open issues";
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      path = [ pkgs.gh ];
      unitConfig.RequiresMountsFor = [ (dirOf cfg.tokenFile) ];
      environment = {
        GH_CONFIG_DIR = "/run/${unitName}";
        GH_NO_UPDATE_NOTIFIER = "1";
        GH_PROMPT_DISABLED = "1";
        HOME = "/run/${unitName}";
      };
      serviceConfig = {
        Type = "oneshot";
        ExecStart = syncScript;
        LoadCredential = [ "github-token:${cfg.tokenFile}" ];
        TimeoutStartSec = "20min";

        DynamicUser = true;
        RuntimeDirectory = unitName;
        RuntimeDirectoryMode = "0700";
        UMask = "0077";
        CapabilityBoundingSet = "";
        LockPersonality = true;
        NoNewPrivileges = true;
        PrivateDevices = true;
        PrivateTmp = true;
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHome = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectProc = "invisible";
        ProtectSystem = "strict";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        SystemCallArchitectures = "native";
        SystemCallFilter = [ "@system-service" ];
      };
    };

    systemd.timers.${unitName} = {
      description = "Weekday LX Ecosystem GitHub Project sync";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.onCalendar;
        Persistent = true;
        RandomizedDelaySec = "5min";
      };
    };
  };
}
