# Purpose: Define only the lx-annotate-hub-transfer-baseline.service unit.
# Command: lx-annotate-manage check_hub_export_health --no-fail-on-attention, stored as the pre-activation baseline.
{ ctx }:
with ctx;
{
  systemd.services.lx-annotate-hub-transfer-baseline =
    mkIf cfg.hub.outboundTransfer.enable
      (mkLxAnnotateAppService {
        description = "Capture the outbound hub transfer baseline before activation";
        wantedBy = [ ];
        serviceConfig = {
          Type = "oneshot";
          ExecStart = import ../scripts/hub-transfer-guard.nix {
            inherit pkgs;
            manage = "${effectiveRuntimePackage}/bin/lx-annotate-manage";
            mode = "capture";
          };
          # Both units share the baseline; it must outlive each oneshot.
          RuntimeDirectory = "lx-annotate-hub-transfer-guard";
          RuntimeDirectoryMode = "0700";
          RuntimeDirectoryPreserve = true;
          TimeoutStartSec = "2m";
        };
      });
}
