# Purpose: Define only the lx-annotate-hub-transfer-verify.service unit and declare the activation invariant it closes.
# Command: lx-annotate-manage check_hub_export_health --no-fail-on-attention, compared with the pre-activation baseline.
{ ctx }:
with ctx;
{
  systemd.services.lx-annotate-hub-transfer-verify =
    mkIf cfg.hub.outboundTransfer.enable
      (mkLxAnnotateAppService {
        description = "Verify outbound hub transfers survived activation";
        wantedBy = [ ];
        serviceConfig = {
          Type = "oneshot";
          ExecStart = import ../scripts/hub-transfer-guard.nix {
            inherit pkgs;
            manage = "${effectiveRuntimePackage}/bin/lx-annotate-manage";
            mode = "verify";
          };
          # Both units share the baseline; it must outlive each oneshot.
          RuntimeDirectory = "lx-annotate-hub-transfer-guard";
          RuntimeDirectoryMode = "0700";
          RuntimeDirectoryPreserve = true;
          TimeoutStartSec = "2m";
        };
      });

  # The outgoing generation captures; the incoming generation verifies.
  system.boot.activationAcceptance.invariants =
    mkIf (cfg.runtime.activationAcceptance.enable && cfg.hub.outboundTransfer.enable)
      [
        {
          name = "hub-transfer";
          before = "lx-annotate-hub-transfer-baseline.service";
          after = "lx-annotate-hub-transfer-verify.service";
        }
      ];
}
