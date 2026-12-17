# Purpose: Publish aggregate counts from the application without exposing Django.
# Command: Run EndoReg's textfile exporter in the configured Django runtime.
{ ctx }:
let
  inherit (ctx)
    cfg
    config
    lib
    pkgs
    effectiveRuntimePackage
    mkLxAnnotateAppService
    ;
  node = config.services.prometheus.exporters.node;
  directory = "lx-annotate-training-metrics";
  migration = "lx-annotate-migrate.service";
  command = pkgs.writeShellScript directory ''
    exec ${effectiveRuntimePackage}/bin/lx-annotate-manage shell --command ${lib.escapeShellArg ''
      from pathlib import Path
      from endoreg_db.services.jobs.training_metrics import export
      export(Path("/run/${directory}/endoreg.prom"))
    ''}
  '';
in
lib.mkIf cfg.runtime.monitoring.trainingMetrics {
  assertions = [
    {
      assertion =
        node.enable
        && !(builtins.elem "textfile" node.disabledCollectors)
        && !(builtins.elem "--no-collector.textfile" node.extraFlags)
        && (
          !(builtins.elem "--collector.disable-defaults" node.extraFlags)
          || builtins.elem "textfile" node.enabledCollectors
        );
      message = "Training metrics require an enabled Prometheus node exporter textfile collector.";
    }
  ];
  services.prometheus.exporters.node.extraFlags = [
    "--collector.textfile.directory=/run/${directory}"
  ];
  systemd.timers.lx-annotate-training-metrics = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "1min";
      OnUnitInactiveSec = "30s";
      AccuracySec = "5s";
    };
  };
  systemd.services.lx-annotate-training-metrics = mkLxAnnotateAppService {
    description = "Export EndoReg training metrics";
    wantedBy = [ ];
    after = [ migration ];
    requires = [ migration ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = command;
      TimeoutStartSec = "30s";
      RuntimeDirectory = directory;
      RuntimeDirectoryMode = "0755";
      RuntimeDirectoryPreserve = "yes";
    };
  };
}
