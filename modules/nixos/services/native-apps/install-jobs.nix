{
  lib,
  services,
  absolutePath,
  unitNames,
  ...
}:
let
  inherit (lib) mkOption types;
in
{
  option = mkOption {
    apply = unitNames;
    default = { };
    description = "Named oneshot installers run under the application account.";
    type = types.attrsOf (
      types.submodule {
        options = {
          executable = mkOption {
            type = absolutePath;
            description = "Absolute path to a packaged, repeatable installation script.";
          };
          applyOnSwitch = lib.mkEnableOption "installation at boot and when the job changes on activation";
          restartTriggers = mkOption {
            type = types.listOf types.package;
            default = [ ];
            description = "Additional immutable inputs whose changes invalidate an automatic install.";
          };
        };
      }
    );
  };
  render =
    name:
    lib.mapAttrs' (
      job: settings:
      lib.nameValuePair "${name}.install.${job}" (
        services.installJob {
          command = settings.executable;
          inherit (settings) applyOnSwitch restartTriggers;
        }
      )
    );
}
