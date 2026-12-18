# Purpose: Define only the lx-annotate-acceptance.service unit.
# Command: Application checks, worker activity checks, and HTTPS static-manifest probe.
{ ctx }:
with ctx;
let
  requiredWorkerUnits =
    if config.luxnix.vault.client.allowOffline then
      lib.remove "lx-annotate-celery-hub-transfer-worker.service" alwaysWorkerServiceUnits
    else
      alwaysWorkerServiceUnits;
in
{
  systemd.services.lx-annotate-acceptance = {
    description = "Run LX-Annotate live web, worker, storage, and static acceptance checks";
    after = [
      "lx-annotate-preflight.service"
      "lx-annotate.service"
      "nginx.service"
    ]
    ++ requiredWorkerUnits;
    wants = [
      "lx-annotate-preflight.service"
      "lx-annotate.service"
      "nginx.service"
    ]
    ++ requiredWorkerUnits;
    requires = [
      "lx-annotate-preflight.service"
      "lx-annotate.service"
      "nginx.service"
    ]
    ++ requiredWorkerUnits;
    unitConfig = encryptedDataMountUnitConfig;
    environment = commonExtraEnv;
    serviceConfig = {
      Type = "oneshot";
      User = endoreg-service-user-name;
      Group = endoreg-service-group-name;
      WorkingDirectory = runtimeDataRootPath;
      EnvironmentFile = envSystemdFilePath;
      ExecStart = pkgs.writeShellScript "lx-annotate-acceptance" ''
        set -euo pipefail
        ${effectiveRuntimePackage}/bin/lx-annotate-manage check --fail-level CRITICAL
        ${effectiveRuntimePackage}/bin/lx-annotate-manage verify_encrypted_storage
        ${pkgs.systemd}/bin/systemctl is-active --quiet lx-annotate.service
        required_workers=( ${lib.concatMapStringsSep " " lib.escapeShellArg requiredWorkerUnits} )
        for worker_unit in "''${required_workers[@]}"; do
          ${pkgs.systemd}/bin/systemctl is-active --quiet "$worker_unit"
        done
        ${import ../scripts/acceptance-static.nix {
          inherit pkgs lib;
          hostname = cfg.django.hostname;
          certificatePath = publicSslCertificatePath;
        }}
      '';
      ReadWritePaths = appReadWritePaths;
    };
  };

  # Opt-in gate for luxnix-safe-activate; see lx_administration/activation.py.
  system.boot.activationAcceptance.units = mkIf cfg.runtime.activationAcceptance.enable [
    "lx-annotate-acceptance.service"
  ];
}
