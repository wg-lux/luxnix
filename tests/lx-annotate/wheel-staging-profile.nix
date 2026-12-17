# Import into a disposable NixOS staging machine using the LX-Annotate service.
{ wheelPath, wheelhousePath }:
{ config, ... }:
let
  cfg = config.services.luxnix.lxAnnotateLocal;
  dataDir = "/var/lib/lx-annotate-wheel-staging/data";
  stageDevice = "lx-annotate-wheel-staging";
in
{
  assertions = [
    {
      assertion = config.networking.hostName == stageDevice && cfg.enable;
      message = "Wheel staging requires an enabled LX-Annotate service on the dedicated lx-annotate-wheel-staging machine.";
    }
    {
      assertion =
        wheelPath != null && wheelhousePath != null && cfg.runtime.wheelDependencyOverrides == [ ];
      message = "Wheel staging requires an explicit candidate wheel and offline dependency wheelhouse without dependency overrides.";
    }
    {
      assertion =
        cfg.database.ownership == "local"
        && builtins.elem cfg.database.host [
          "127.0.0.1"
          "::1"
          "localhost"
        ]
        && cfg.database.name == "lx_annotate_stage"
        && cfg.database.user == cfg.database.name
        && cfg.runtime.externalServices.postgresHost == null
        && cfg.runtime.externalServices.redisUrl == null
        && cfg.runtime.extraEnvironment == { };
      message = "Wheel staging requires a loopback lx_annotate_stage database and the local broker without runtime environment overrides.";
    }
    {
      assertion =
        (config.fileSystems.${dataDir}.device or null) == "/dev/mapper/${stageDevice}"
        && builtins.hasAttr stageDevice config.boot.initrd.luks.devices;
      message = "Wheel staging requires its protected data directory on the dedicated LUKS volume.";
    }
  ];

  services.luxnix.lxAnnotateLocal = {
    runtime = {
      inherit wheelPath wheelhousePath;
      mode = "wheel";
      deploymentRole = "standalone";
      encryptedDataDir = dataDir;
      automaticMediaCleanup = false;
      sopsMasterKey.enable = false;
    };
    dataRecovery.enable = false;
    hub = {
      enable = false;
      transferApi.enable = false;
      outboundTransfer.enable = false;
      nodeProvisioning.enable = false;
      backup.enable = false;
    };
  };

  systemd.services.lx-annotate-runtime-env.unitConfig.RequiresMountsFor = [ dataDir ];
  systemd.services.lx-annotate-wheel-runtime.unitConfig.RequiresMountsFor = [ dataDir ];
}
