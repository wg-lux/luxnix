{
  config,
  lib,
  pkgs,
  ...
}:
# Fails the system build when nginx would reject this host's configuration.
#
# nixpkgs' `services.nginx.validateConfigFile` only runs gixy, a security
# linter whose parser accepts configurations that nginx itself rejects (for
# example an unbalanced quote that comments out a `;`). Such a configuration
# then fails in nginx.service's pre-start during activation, after the
# previous nginx has already been stopped.
#
# The check (./check.nix) runs the host's own nginx binary in test mode and is
# registered in `system.checks`, so `system.build.toplevel` fails before
# anything is activated, without adding anything to the system closure.
let
  inherit (lib) mkIf mkOption types;

  cfg = config.services.luxnix.nginxConfigCheck;
  nginxCfg = config.services.nginx;
  mkNginxConfigCheck = import ./check.nix { inherit pkgs; };
in
{
  options.services.luxnix.nginxConfigCheck = {
    enable = mkOption {
      type = types.bool;
      default = true;
      description = ''
        Run the host's nginx binary in test mode (`nginx -t`) against the
        rendered configuration as part of the system build, so configurations
        nginx would reject fail before activation. Only has an effect when
        `services.nginx.enable` is set.
      '';
    };
  };

  config = mkIf (cfg.enable && nginxCfg.enable) {
    system.checks = [
      (mkNginxConfigCheck (
        {
          name = "host-${config.networking.hostName}";
          nginx = "${nginxCfg.package}/bin/nginx";
        }
        # The nginx module keeps its rendered file in a let binding; recover it
        # from where the service reads it, keeping the string context.
        // (
          if nginxCfg.enableReload then
            { configFile = config.environment.etc."nginx/nginx.conf".source; }
          else
            { execStart = config.systemd.services.nginx.serviceConfig.ExecStart; }
        )
      ))
    ];
  };
}
