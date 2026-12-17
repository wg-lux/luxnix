let
  flake = builtins.getFlake ("git+file://" + toString ../..);
  base = flake.nixosConfigurations.gc-02;
  evaluate =
    disabled:
    (base.extendModules {
      modules = [
        {
          services.luxnix.lxAnnotateLocal.runtime.monitoring.trainingMetrics = true;
          services.prometheus.exporters.node = {
            enable = true;
            disabledCollectors = flake.inputs.nixpkgs.lib.optional disabled "textfile";
          };
        }
      ];
    }).config;
  host = evaluate false;
  collectorRejected =
    config:
    builtins.any (
      item:
      !item.assertion
      &&
        item.message == "Training metrics require an enabled Prometheus node exporter textfile collector."
    ) config.assertions;
  unit = host.systemd.services.lx-annotate-training-metrics;
in
assert collectorRejected (evaluate true);
assert !(collectorRejected host);
assert !(base.config.systemd.timers ? lx-annotate-training-metrics);
assert host.systemd.timers.lx-annotate-training-metrics.timerConfig.OnUnitInactiveSec == "30s";
assert builtins.elem "lx-annotate-migrate.service" unit.requires;
assert unit.serviceConfig.User == host.systemd.services.lx-annotate-migrate.serviceConfig.User;
assert unit.serviceConfig.RuntimeDirectoryPreserve == "yes";
assert builtins.elem "--collector.textfile.directory=/run/lx-annotate-training-metrics"
  host.services.prometheus.exporters.node.extraFlags;
builtins.deepSeq (toString unit.serviceConfig.ExecStart) true
