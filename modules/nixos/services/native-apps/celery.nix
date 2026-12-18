{
  lib,
  services,
  absolutePath,
  unitNames,
  ...
}:
let
  inherit (lib) mkOption types;
  limit =
    description:
    mkOption {
      type = types.nullOr types.ints.positive;
      default = null;
      inherit description;
    };
  worker = types.submodule {
    options = {
      queues = mkOption {
        type = types.listOf (types.strMatching "[a-zA-Z0-9_-]+");
        description = "Distinct queue names consumed by this worker, in command-line order.";
      };
      concurrency = mkOption {
        type = types.ints.positive;
        default = 1;
        description = "Number of child processes.";
      };
      startAtBoot = mkOption {
        type = types.bool;
        default = true;
        description = "Start at boot and restart on failure. Disable for manual runs.";
      };
      maxTasksPerChild = limit "Recycle each child after this many tasks.";
      taskSoftTimeLimitSeconds = limit "Soft per-task timeout in seconds.";
      taskHardTimeLimitSeconds = limit "Hard per-task timeout in seconds, greater than the soft timeout.";
      resources = mkOption {
        type = types.submodule { inherit (services.resourceLimits) options; };
        default = { };
        description = "Resource limits for this worker. Each set value replaces the application value.";
      };
    };
  };
in
{
  option = mkOption {
    default = { };
    description = "Celery application with independently selected worker pools and scheduler.";
    type = types.submodule {
      options = {
        executable = mkOption {
          type = absolutePath;
          description = "Absolute path to the application's Celery CLI.";
        };
        application = mkOption {
          type = types.strMatching "[a-zA-Z_][a-zA-Z0-9_.]*(:[a-zA-Z_][a-zA-Z0-9_]*)?";
          description = "Celery -A module or module:attribute.";
        };
        workers = mkOption {
          apply = unitNames;
          type = types.attrsOf worker;
          default = { };
          description = "One independently managed service per worker name.";
        };
        beat.enable = lib.mkEnableOption "one persistent Celery Beat scheduler for this application";
      };
    };
  };
  render =
    name: cfg:
    let
      command = [
        cfg.executable
        "-A"
        cfg.application
      ];
      beatName = "${name}.celery-beat";
      renderWorker =
        pool: settings:
        let
          unit = services.celeryWorker (
            removeAttrs settings [
              "startAtBoot"
              "resources"
            ]
            // {
              command = command ++ [ "worker" ];
              hostname = "${name}.${pool}";
              always = settings.startAtBoot;
            }
          );
        in
        lib.nameValuePair "${name}.celery-worker.${pool}" (
          unit
          // {
            serviceConfig = unit.serviceConfig // services.resourceLimits.render settings.resources;
          }
        );
    in
    lib.mapAttrs' renderWorker cfg.workers
    // lib.optionalAttrs cfg.beat.enable {
      ${beatName} = services.celeryBeat {
        inherit command;
        stateDirectory = beatName;
      };
    };
}
