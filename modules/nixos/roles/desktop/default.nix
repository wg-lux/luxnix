{
  lib,
  config,
  ...
}:
with lib;
with lib.luxnix;
let
  cfg = config.roles.desktop;
in
{
  options.roles.desktop = {
    enable = mkEnableOption "Enable desktop configuration";
  };

  config = mkIf cfg.enable {
    services.logind.settings.Login = {
      HandleLidSwitch = mkDefault "lock";
      HandleLidSwitchExternalPower = mkDefault "lock";
      HandleLidSwitchDocked = mkDefault "lock";
    };

    boot.binfmt.emulatedSystems = [ ];

    roles = {
      common.enable = true;
      desktop.addons.plasma.enable = true;
      custom-packages = {
        baseDevelopment = true;
        kdePlasma = true;
        office = true;
      };
    };

    hardware = {
      audio.enable = true;
      bluetooth.enable = true;
    };
  };
}
