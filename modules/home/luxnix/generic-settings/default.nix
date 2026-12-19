{
  config,
  lib,
  osConfig ? null,
  ...
}:
with lib;
let
  cfg = config.luxnix.generic-settings;
  homePath = "/home/${config.luxnix.user.admin.name}/${cfg.configurationPath}";
  # Inside a NixOS configuration the system option is the single source of
  # truth; standalone home configurations fall back to configurationPath.
  systemPath =
    if osConfig != null then toString osConfig.luxnix.generic-settings.configurationPath else null;
  isSystemAdmin = osConfig != null && config.home.username == osConfig.user.admin.name;
in
{
  options.luxnix.generic-settings = {
    enable = mkEnableOption "Enable generic luxnix home settings";

    language = mkOption {
      type = types.enum [
        "english"
        "german"
      ];
      default = "german";
      description = ''
        Choose system language (e.g. "english", "german").
      '';
    };

    hostPlatform = mkOption {
      type = types.str;
      default = "x86_64-linux";
      description = ''
        The platform of the host system, e.g. "x86_64-linux".
      '';
    };

    configurationPath = mkOption {
      type = types.str;
      default = "luxnix";
      description = ''
        The admin's LuxNix checkout, relative to the admin home directory. Used
        by standalone home configurations; inside NixOS it must match the
        system option luxnix.generic-settings.configurationPath.
      '';
    };

    flakePath = mkOption {
      type = types.str;
      readOnly = true;
      default = if systemPath != null then systemPath else homePath;
      defaultText = literalExpression "osConfig.luxnix.generic-settings.configurationPath, or /home/<admin>/<configurationPath> without NixOS";
      description = "Absolute path of the admin's LuxNix checkout (FLAKE, LUXNIX_FLAKE).";
    };
  };

  config = mkIf cfg.enable {
    assertions = [
      {
        assertion = !isSystemAdmin || homePath == systemPath;
        message = ''
          luxnix.generic-settings.configurationPath disagrees between NixOS
          (${toString systemPath}) and Home Manager (${homePath}). Set both
          host_luxnix generic_settings.configurationPath and host_home_luxnix
          luxnix.generic-settings.configurationPath to the same checkout.
        '';
      }
    ];
    home.sessionVariables = {
      FLAKE = cfg.flakePath;
      LUXNIX_FLAKE = cfg.flakePath;
    };
  };
}
