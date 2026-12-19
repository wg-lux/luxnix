# Desktop launcher for the operator lx-annotate tunnel (scripts/lx-annotate-tunnel.py).
# It only picks a host and runs `devenv shell lx-annotate-tunnel` in a terminal;
# every SSH, pinning, certificate and browser check stays in the wrapper.
{
  config,
  lib,
  pkgs,
  ...
}:
with lib;
let
  cfg = config.programs.lx-annotate-tunnel;
  entryName = "lx-annotate-tunnel";

  launcher = pkgs.writeShellApplication {
    name = "lx-annotate-tunnel-launcher";
    runtimeInputs = [ pkgs.coreutils ];
    text = ''
      repo=${escapeShellArg cfg.repositoryPath}
      hosts=(${escapeShellArgs cfg.hosts})

      pause() {
        printf '\nPress Enter to close this window.'
        read -r _ || true
      }
      fail() {
        printf 'ERROR: %s\n' "$*" >&2
        pause
        exit 1
      }

      # --hub-export comes from the desktop action; further arguments
      # (for example --check) are passed to the wrapper unchanged.
      wrapper_args=()
      if [ "''${1:-}" = "--hub-export" ]; then
        wrapper_args+=(--hub-export)
        shift
      fi
      wrapper_args+=("$@")

      if [ ! -f "$repo/scripts/lx-annotate-tunnel.py" ]; then
        fail "No LuxNix checkout at $repo. Set programs.lx-annotate-tunnel.repositoryPath."
      fi
      if ! command -v devenv >/dev/null; then
        fail "devenv is not on the desktop session's PATH."
      fi

      if [ "''${#hosts[@]}" -eq 1 ]; then
        host="''${hosts[0]}"
      else
        echo "Open lx-annotate on which machine?"
        for index in "''${!hosts[@]}"; do
          printf '  %d) %s\n' "$((index + 1))" "''${hosts[$index]}"
        done
        if ! read -r -p "Number (Enter cancels): " choice || [ -z "$choice" ]; then
          exit 0
        fi
        if ! [[ "$choice" =~ ^[0-9]+$ ]] || [ "$choice" -lt 1 ] || [ "$choice" -gt "''${#hosts[@]}" ]; then
          fail "'$choice' is not a number from the list."
        fi
        host="''${hosts[$((choice - 1))]}"
      fi

      cd "$repo"
      status=0
      devenv shell lx-annotate-tunnel "$host" "''${wrapper_args[@]}" || status=$?
      # 130 is Ctrl-C; any other failure stays readable until acknowledged.
      if [ "$status" -ne 0 ] && [ "$status" -ne 130 ]; then
        printf '\nThe tunnel to %s ended with status %d.\n' "$host" "$status"
        pause
      fi
      exit "$status"
    '';
  };

  desktopItem = pkgs.makeDesktopItem {
    name = entryName;
    desktopName = "LX-Annotate Tunnel";
    genericName = "Remote lx-annotate";
    comment = "Open lx-annotate on another LuxNix machine through the SSH tunnel";
    exec = "${launcher}/bin/lx-annotate-tunnel-launcher";
    # The terminal shows the certificate fingerprint to compare on first use.
    terminal = true;
    icon = "network-vpn";
    categories = [ "Network" ];
    actions.hubExport = {
      name = "Open on Hub Export";
      exec = "${launcher}/bin/lx-annotate-tunnel-launcher --hub-export";
    };
  };
in
{
  options.programs.lx-annotate-tunnel = {
    enable = mkEnableOption "a desktop launcher for `devenv shell lx-annotate-tunnel`";

    hosts = mkOption {
      type = types.listOf (types.strMatching "[a-z0-9][a-z0-9-]*");
      default = [ ];
      example = [
        "gc-05"
        "gc-06"
      ];
      description = ''
        Inventory hosts offered by the launcher. Each must run with
        services.luxnix.lxAnnotateLocal.remoteAccess.sshTunnel.enable; with a
        single host the launcher connects without asking.
      '';
    };

    repositoryPath = mkOption {
      type = types.strMatching "/.+";
      default = "${config.home.homeDirectory}/${config.luxnix.generic-settings.configurationPath}";
      defaultText = literalExpression ''"''${config.home.homeDirectory}/''${config.luxnix.generic-settings.configurationPath}"'';
      description = "LuxNix checkout whose inventory, SSH host pins and Devenv the launcher uses.";
    };

    desktopShortcut = mkOption {
      type = types.bool;
      default = true;
      description = "Also place the launcher on the desktop, next to the application-menu entry.";
    };

    desktopDirectory = mkOption {
      type = types.strMatching "[^/].*";
      default = "Desktop";
      description = "Desktop folder relative to the home directory (XDG_DESKTOP_DIR).";
    };
  };

  config = mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.hosts != [ ];
        message = "programs.lx-annotate-tunnel.hosts must name at least one inventory host.";
      }
      {
        assertion = length cfg.hosts == length (unique cfg.hosts);
        message = "programs.lx-annotate-tunnel.hosts must not repeat a host.";
      }
    ];

    home.packages = [
      launcher
      desktopItem
    ];

    # Plasma only runs desktop-folder launchers that are executable.
    home.file.lxAnnotateTunnelDesktopShortcut = mkIf cfg.desktopShortcut {
      target = "${cfg.desktopDirectory}/${entryName}.desktop";
      source = "${desktopItem}/share/applications/${entryName}.desktop";
      executable = true;
    };
  };
}
