# Purpose: Schedule the application's storage pressure sweep.
# Command: lx-annotate-manage reclaim_media_storage.
{ ctx }:
with ctx;
let
  threshold = cfg.runtime.mediaCleanupFreePercent;
  enabled = threshold > 0 && lib.versionAtLeast cfg.runtime.packageVersion "1.9.4";
in
{
  systemd.services.lx-annotate-media-cleanup = mkIf enabled (mkLxAnnotateAppService {
    description = "Check LX-Annotate storage pressure and sweep eligible upload sources";
    background = true;
    wantedBy = [ ];
    after = [
      "lx-annotate.service"
      "lx-annotate-master-key-check.service"
    ];
    requires = [ "lx-annotate-master-key-check.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = lib.escapeShellArgs (
        [
          "${effectiveRuntimePackage}/bin/lx-annotate-manage"
          "reclaim_media_storage"
          "--below-free-percent"
          (toString threshold)
        ]
        ++ lib.optional cfg.runtime.automaticMediaCleanup "--apply"
      );
      Nice = 15;
      IOSchedulingClass = "idle";
      TimeoutStartSec = "2h";
    };
  });

  systemd.timers.lx-annotate-media-cleanup = mkIf enabled {
    description = "Check LX-Annotate media capacity between periodic worker sweeps";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "7m";
      OnUnitInactiveSec = "30m";
      RandomizedDelaySec = "90s";
    };
  };
}
