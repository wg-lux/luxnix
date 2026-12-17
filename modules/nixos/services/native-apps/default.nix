{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  services = import ../../../../lib/module/application-services.nix { inherit lib; };
  absolutePath = types.strMatching "(/[a-zA-Z0-9_+-][a-zA-Z0-9_.+-]*)+";
  runtimeFile = types.addCheck absolutePath (path: !lib.hasPrefix "/nix/store/" path);
  validateNames =
    kind: pattern: entries:
    lib.foldl' (
      checked: name:
      if builtins.match pattern name == null then
        throw "Invalid ${kind} name '${name}' (expected ${pattern})"
      else
        checked
    ) entries (builtins.attrNames entries);
  unitNames = validateNames "application or unit" "[a-z0-9][a-z0-9_-]*";
  component =
    importPath:
    import importPath {
      inherit
        lib
        services
        absolutePath
        runtimeFile
        unitNames
        validateNames
        ;
    };
  celery = component ./celery.nix;
  installJobs = component ./install-jobs.nix;
  nginxProxies = component ./nginx-proxies.nix;
  apps = config.services.luxnix.nativeApps;
  renderApp =
    name: app:
    let
      units = celery.render name app.celery // installJobs.render name app.installJobs;
    in
    lib.mapAttrs (
      _: unit:
      unit
      // {
        after = (unit.after or [ ]) ++ app.requires;
        inherit (app) requires;
        serviceConfig =
          services.resourceLimits.render app.resources
          // unit.serviceConfig
          // {
            User = app.user;
            NoNewPrivileges = true;
            PrivateTmp = true;
          }
          // lib.optionalAttrs (app.environmentFile != null) { EnvironmentFile = app.environmentFile; }
          // lib.optionalAttrs (app.workingDirectory != null) { WorkingDirectory = app.workingDirectory; };
      }
    ) units;
in
{
  options.services.luxnix = {
    nativeApps = mkOption {
      apply = unitNames;
      default = { };
      description = "Named application runtimes sharing a service identity across Celery and installation units.";
      type = types.attrsOf (
        types.submodule {
          options = {
            user = mkOption {
              type = types.addCheck (types.strMatching "[a-z_][a-z0-9_-]*") (user: user != "root");
              description = "Existing non-root system account. Its primary group is used.";
            };
            environmentFile = mkOption {
              type = types.nullOr runtimeFile;
              default = null;
              description = "Required systemd environment file outside the store when configured.";
            };
            workingDirectory = mkOption {
              type = types.nullOr absolutePath;
              default = null;
              description = "Existing working directory shared by the application units.";
            };
            requires = mkOption {
              type = types.listOf types.nonEmptyStr;
              default = [ ];
              description = "External systemd units to require and start before each application unit.";
            };
            resources = mkOption {
              type = types.submodule { inherit (services.resourceLimits) options; };
              default = { };
              description = "Resource limits applied separately to each unit of this application.";
            };
            celery = celery.option;
            installJobs = installJobs.option;
          };
        }
      );
    };
    nginxProxies = nginxProxies.option;
  };

  config = {
    systemd.services = lib.concatMapAttrs renderApp apps;
    services.nginx = nginxProxies.render config.services.luxnix.nginxProxies;
  };
}
