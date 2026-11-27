{
  config,
  lib,
  ...
}:
with lib;
with lib.luxnix;
let
  cfg = config.hardware.networking;
in
{
  options.hardware.networking = with types; {
    enable = mkBoolOpt false "Enable networkmanager";
  };

  config = mkIf cfg.enable {
    networking = {
      firewall = {
        enable = true;
        allowedTCPPortRanges = [
          # {
          #   from = 1714;
          #   to = 1764;
          # }
        ];
        allowedUDPPortRanges = [
          # {
          #   from = 1714;
          #   to = 1764;
          # }
        ];
      };
      networkmanager.enable = true;
      # Retry Wi-Fi/Ethernet profiles forever. The default (4 attempts, then a
      # 5 minute block) leaves remote hosts offline after a longer outage.
      networkmanager.settings.main.autoconnect-retries-default = mkDefault 0;
    };
    system.activationScripts.restartNetworkManager = {
      supportsDryActivation = true;
      text = ''
        case "$NIXOS_ACTION" in
          switch|test) echo NetworkManager.service >> /run/nixos/activation-restart-list ;;
          dry-activate) echo NetworkManager.service >> /run/nixos/dry-activation-restart-list ;;
        esac
      '';
    };
    # environment.persistence."/persist".directories = [
    #   "/etc/NetworkManager"
    # ];
  };
}
