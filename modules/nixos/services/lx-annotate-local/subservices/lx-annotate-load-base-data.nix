# Purpose: Define only the lx-annotate-load-base-data.service unit.
# Command: lx-annotate-load-base-data.
{ ctx }:
with ctx;
{
  systemd.services.lx-annotate-load-base-data = mkLxAnnotateAppService {
    description = "Reconcile the LX-Annotate reference catalogue on demand";
    wantedBy = [ ];
    after = [ "lx-annotate-migrate.service" ];
    wants = [ "lx-annotate-migrate.service" ];
    requires = [ "lx-annotate-migrate.service" ];
    stopIfChanged = false;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = loadBaseDataServiceScript;
      TimeoutStartSec = "10min";
    };
  };
}
