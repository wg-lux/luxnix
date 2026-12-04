# Synthetic configuration values for evaluating the staging overlay.
let
  machine = "lx-annotate-wheel-staging";
  dataDir = "/var/lib/lx-annotate-wheel-staging/data";
  artifacts = {
    wheelPath = "/staging/artifacts/lx_annotate-0.0.1-py3-none-any.whl";
    wheelhousePath = "/staging/artifacts/wheelhouse";
  };
  localDatabase = {
    name = "lx_annotate_stage";
    user = "lx_annotate_stage";
    ownership = "local";
    host = "127.0.0.1";
  };
  evaluate =
    {
      hostName ? machine,
      selectedArtifacts ? artifacts,
      extraEnvironment ? { },
      wheelDependencyOverrides ? [ ],
      database ? localDatabase,
      postgresHost ? null,
      redisUrl ? null,
      device ? "/dev/mapper/${machine}",
      luksDevices ? {
        ${machine}.device = "/dev/vdb";
      },
    }:
    (import ./wheel-staging-profile.nix selectedArtifacts) {
      config = {
        networking.hostName = hostName;
        fileSystems.${dataDir}.device = device;
        boot.initrd.luks.devices = luksDevices;
        services.luxnix.lxAnnotateLocal = {
          enable = true;
          inherit database;
          runtime = {
            inherit extraEnvironment wheelDependencyOverrides;
            externalServices = { inherit postgresHost redisUrl; };
          };
        };
      };
    };
  accepted = result: builtins.all (check: check.assertion) result.assertions;
  baseline = evaluate { };
  runtime = baseline.services.luxnix.lxAnnotateLocal.runtime;
in
assert accepted baseline;
assert runtime.mode == "wheel";
assert runtime.wheelPath == artifacts.wheelPath;
assert runtime.wheelhousePath == artifacts.wheelhousePath;
assert runtime.deploymentRole == "standalone";
assert runtime.encryptedDataDir == dataDir;
assert !runtime.automaticMediaCleanup;
assert !baseline.services.luxnix.lxAnnotateLocal.dataRecovery.enable;
assert !baseline.services.luxnix.lxAnnotateLocal.hub.enable;
assert !baseline.services.luxnix.lxAnnotateLocal.hub.transferApi.enable;
assert !baseline.services.luxnix.lxAnnotateLocal.hub.outboundTransfer.enable;
assert
  baseline.systemd.services.lx-annotate-runtime-env.unitConfig.RequiresMountsFor == [ dataDir ];
assert
  baseline.systemd.services.lx-annotate-wheel-runtime.unitConfig.RequiresMountsFor == [ dataDir ];
assert
  !accepted (evaluate {
    hostName = "gc-10";
  });
assert
  !accepted (evaluate {
    selectedArtifacts = artifacts // {
      wheelPath = null;
    };
  });
assert
  !accepted (evaluate {
    selectedArtifacts = artifacts // {
      wheelhousePath = null;
    };
  });
assert
  !accepted (evaluate {
    extraEnvironment.DJANGO_DB_HOST = "db.example.invalid";
  });
assert
  !accepted (evaluate {
    wheelDependencyOverrides = [ "endoreg-db==1.0" ];
  });
assert
  !accepted (evaluate {
    database = localDatabase // {
      ownership = "external";
    };
  });
assert
  !accepted (evaluate {
    database = localDatabase // {
      name = "endoregDbLocal";
    };
  });
assert
  !accepted (evaluate {
    database = localDatabase // {
      user = "endoregDbLocal";
    };
  });
assert
  !accepted (evaluate {
    database = localDatabase // {
      host = "db.example.invalid";
    };
  });
assert
  !accepted (evaluate {
    postgresHost = "db.example.invalid";
  });
assert
  !accepted (evaluate {
    redisUrl = "redis://broker.example.invalid";
  });
assert
  !accepted (evaluate {
    device = "/dev/vdb";
  });
assert
  !accepted (evaluate {
    luksDevices = { };
  });
true
