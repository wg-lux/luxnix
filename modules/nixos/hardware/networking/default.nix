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
    networking.firewall = {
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
    networking.networkmanager.enable = true;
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
