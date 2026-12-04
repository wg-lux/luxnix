# Purpose: Apply exact study package pins from LuxNix inventory to the local registry.
# Command: lx-dtypes-kb-registry install-channel (one invocation per unique pin).
{ ctx }:
let
  inherit (ctx)
    cfg
    lib
    pkgs
    effectiveRuntimePackage
    mkLxAnnotateAppService
    ;
  rollout = cfg.hub.studyPackageRollout;
  outbound = cfg.hub.outboundTransfer;
  packages = lib.unique (lib.concatLists (builtins.attrValues rollout.networks));
  isRuntimePath =
    path:
    path != null && lib.hasPrefix "/" (toString path) && !lib.hasPrefix "/nix/store/" (toString path);
  pathHandle = path: if path == null then null else toString path;
  channelSources = pkgs.writeText "lx-study-package-channels.json" (
    builtins.toJSON {
      channels.${rollout.channel} = {
        kind = "https";
        base_url = rollout.baseUrl;
        ca_file = pathHandle outbound.caFile;
        client_cert_file = pathHandle outbound.clientCertificateFile;
        client_key_file = pathHandle outbound.clientKeyFile;
      };
    }
  );
  installPackage =
    { module, version }:
    lib.escapeShellArgs [
      "${effectiveRuntimePackage}/bin/lx-dtypes-kb-registry"
      "install-channel"
      "--registry"
      cfg.runtime.terminology.registryPath
      "--sources"
      channelSources
      "--channel"
      rollout.channel
      "--module"
      module
      "--version"
      version
    ];
  installPlan = pkgs.writeShellScript "lx-annotate-study-package-rollout" ''
    set -euo pipefail
    ${lib.concatMapStringsSep "\n" installPackage packages}
  '';
in
{
  assertions = [
    {
      assertion = !rollout.applyOnSwitch || packages != [ ];
      message = "LX-Annotate study package applyOnSwitch requires at least one package pin.";
    }
    {
      assertion =
        packages == [ ]
        || (
          rollout.baseUrl != null
          && isRuntimePath outbound.clientCertificateFile
          && isRuntimePath outbound.clientKeyFile
        );
      message = "LX-Annotate study package rollout requires an HTTPS channel and outbound hub certificate and key paths outside the Nix store.";
    }
  ];

  systemd.services.lx-annotate-study-package-rollout = lib.mkIf (packages != [ ]) (
    mkLxAnnotateAppService {
      description = "Install the declared LX-Annotate study package versions";
      after = [
        "network-online.target"
        "lx-dtypes-kb-bootstrap.service"
      ];
      wants = [ "network-online.target" ];
      requires = [ "lx-dtypes-kb-bootstrap.service" ];
      wantedBy = lib.optional rollout.applyOnSwitch "multi-user.target";
      restartTriggers = [
        effectiveRuntimePackage
        installPlan
      ];
      stopIfChanged = false;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = installPlan;
        TimeoutStartSec = "15min";
      };
    }
    // {
      restartIfChanged = rollout.applyOnSwitch;
    }
  );
}
