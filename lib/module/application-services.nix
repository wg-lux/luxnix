# Composable NixOS fragments. The caller supplies the service identity and runtime.
{ lib }:
let
  daemon = command: {
    ExecStart = lib.escapeShellArgs command;
    Restart = "on-failure";
    RestartSec = "5s";
  };
in
{
  celeryWorker =
    {
      command,
      queues,
      hostname,
      concurrency ? 1,
      maxTasksPerChild ? null,
      taskSoftTimeLimitSeconds ? null,
      taskHardTimeLimitSeconds ? null,
      always ? true,
      timeoutStopSec ? "45min",
      runtimeMaxSec ? null,
    }:
    assert lib.assertMsg (
      queues != [ ] && lib.unique queues == queues
    ) "Celery worker ${hostname} requires at least one queue and no duplicate names";
    assert lib.assertMsg (
      taskSoftTimeLimitSeconds == null
      || taskHardTimeLimitSeconds == null
      || taskSoftTimeLimitSeconds < taskHardTimeLimitSeconds
    ) "Celery worker ${hostname} requires a soft time limit below its hard limit";
    assert lib.all (q: builtins.match "[a-zA-Z0-9_-]+" q != null) queues;
    assert lib.types.ints.positive.check concurrency;
    {
      wantedBy = lib.optional always "multi-user.target";
      serviceConfig =
        daemon (
          command
          ++ [
            "--hostname=${hostname}@%%h"
            "--queues=${lib.concatStringsSep "," queues}"
            "--concurrency=${toString concurrency}"
            "--prefetch-multiplier=1"
          ]
          ++ lib.optional (maxTasksPerChild != null) "--max-tasks-per-child=${toString maxTasksPerChild}"
          ++ lib.optional (
            taskSoftTimeLimitSeconds != null
          ) "--soft-time-limit=${toString taskSoftTimeLimitSeconds}"
          ++ lib.optional (
            taskHardTimeLimitSeconds != null
          ) "--time-limit=${toString taskHardTimeLimitSeconds}"
        )
        // {
          Restart = if always then "on-failure" else "no";
          TimeoutStopSec = timeoutStopSec;
        }
        // lib.optionalAttrs (runtimeMaxSec != null) { RuntimeMaxSec = runtimeMaxSec; };
    };

  celeryBeat = { command, stateDirectory }: {
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    serviceConfig =
      daemon (
        command
        ++ [
          "beat"
          "--loglevel=INFO"
          "--schedule=/var/lib/${stateDirectory}/schedule"
        ]
      )
      // {
        StateDirectory = stateDirectory;
      };
  };

  installJob =
    {
      command,
      applyOnSwitch ? false,
      restartTriggers ? [ ],
    }:
    {
      wantedBy = lib.optional applyOnSwitch "multi-user.target";
      restartIfChanged = applyOnSwitch;
      stopIfChanged = false;
      inherit restartTriggers;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = command;
        TimeoutStartSec = "15min";
      };
    };

  nginxServer =
    {
      hostname,
      port,
      sslCertificate,
      sslCertificateKey,
      extraConfig ? "",
      proxyConfig ? "",
      locations ? { },
    }:
    assert !(locations ? "/");
    {
      enable = true;
      recommendedProxySettings = true;
      recommendedTlsSettings = true;
      virtualHosts.${hostname} = {
        inherit sslCertificate sslCertificateKey extraConfig;
        forceSSL = true;
        locations = locations // {
          "/" = {
            proxyPass =
              assert lib.types.port.check port;
              "http://127.0.0.1:${toString port}";
            proxyWebsockets = true;
            extraConfig = proxyConfig;
          };
        };
      };
    };
}
