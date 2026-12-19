# nix eval --offline --impure --json --file tests/native-apps.nix
let
  lock = builtins.fromJSON (builtins.readFile ../flake.lock);
  nixpkgs = (builtins.fetchTree lock.nodes.${lock.nodes.root.inputs.nixpkgs}.locked).outPath;
  lib = import (nixpkgs + "/lib");
  module = ../modules/nixos/services/native-apps;
  evaluate =
    settings:
    (import (nixpkgs + "/nixos/lib/eval-config.nix") {
      system = "x86_64-linux";
      modules = [
        module
        {
          system.stateVersion = "26.05";
          services.luxnix = settings;
        }
      ];
    }).config;
  celery = {
    executable = "/srv/reports/bin/celery";
    application = "reports:app";
    beat.enable = true;
    workers = {
      ingest = {
        queues = [
          "incoming"
          "retry"
        ];
        concurrency = 2;
        maxTasksPerChild = 5;
        taskSoftTimeLimitSeconds = 15;
        taskHardTimeLimitSeconds = 30;
        resources = {
          memoryMax = "75%";
          cpuQuota = "150%";
        };
      };
      archive = {
        queues = [ "archive" ];
        startAtBoot = false;
      };
    };
  };
  installer.executable = "/srv/tools/bin/install-data";
  proxy = {
    port = 8100;
    sslCertificate = "/run/tls/chain.pem";
    sslCertificateKey = "/run/tls/key.pem";
  };
  cfg = evaluate {
    nativeApps = {
      reports = {
        user = "reports";
        inherit celery;
        workingDirectory = "/srv/reports";
        environmentFile = "/run/keys/reports";
        requires = [ "redis-reports.service" ];
        installJobs.index = installer;
        resources = {
          memoryMax = "2G";
          cpuWeight = 50;
        };
      };
      tools = {
        user = "tools";
        installJobs.index = installer // {
          applyOnSwitch = true;
        };
      };
    };
    nginxProxies = {
      "reports.test" = proxy;
      "tools.test" = proxy // {
        port = 8200;
      };
    };
  };
  inherit (cfg.systemd) services;
  worker = services."reports.celery-worker.ingest";
  manual = services."reports.celery-worker.archive";
  beat = services."reports.celery-beat";
  index = services."reports.install.index";
  auto = services."tools.install.index";
  hosts = cfg.services.nginx.virtualHosts;
  empty = evaluate { };
  # Negative cases only force the fragments this module owns.
  rejects =
    settings:
    !(builtins.tryEval (
      builtins.deepSeq
        (lib.evalModules {
          modules = [
            module
            {
              options.systemd.services = lib.mkOption { type = lib.types.attrs; };
              options.services.nginx = lib.mkOption {
                type = lib.types.attrs;
                default = { };
              };
              config.services.luxnix = settings;
            }
          ];
        }).config
        true
    )).success;
  invalidApp =
    overrides:
    rejects {
      nativeApps.reports = {
        user = "reports";
        inherit celery;
      }
      // overrides;
    };
  invalidWorker =
    settings:
    invalidApp {
      celery = celery // {
        workers.ingest = settings;
      };
    };
in
assert !empty.services.nginx.enable;
assert !(empty.systemd.services ? "reports.celery-beat");
assert cfg.services.nginx.enable && hosts."reports.test".forceSSL;
assert hosts."reports.test".locations."/".proxyPass == "http://127.0.0.1:8100";
assert hosts."tools.test".locations."/".proxyPass == "http://127.0.0.1:8200";
assert hosts."tools.test".sslCertificateKey == proxy.sslCertificateKey;
assert lib.all
  (
    unit:
    unit.serviceConfig.User == "reports"
    && unit.serviceConfig.NoNewPrivileges
    && unit.serviceConfig.PrivateTmp
    && unit.serviceConfig.EnvironmentFile == "/run/keys/reports"
    && unit.serviceConfig.WorkingDirectory == "/srv/reports"
    && builtins.elem "redis-reports.service" unit.requires
    && builtins.elem "redis-reports.service" unit.after
  )
  [
    worker
    manual
    beat
    index
  ];
assert lib.all (arg: lib.hasInfix arg worker.serviceConfig.ExecStart) [
  "/srv/reports/bin/celery -A reports:app worker"
  "--queues=incoming,retry"
  "--concurrency=2"
  "--max-tasks-per-child=5"
  "--soft-time-limit=15"
  "--time-limit=30"
];
assert worker.wantedBy == [ "multi-user.target" ] && worker.serviceConfig.Restart == "on-failure";
assert worker.serviceConfig.MemoryMax == "75%" && worker.serviceConfig.CPUQuota == "150%";
assert worker.serviceConfig.CPUWeight == 50;
assert manual.serviceConfig.MemoryMax == "2G" && !(manual.serviceConfig ? CPUQuota);
assert lib.all (key: !(auto.serviceConfig ? ${key})) [
  "MemoryHigh"
  "MemoryMax"
  "CPUQuota"
  "CPUWeight"
  "IOWeight"
];
assert manual.wantedBy == [ ] && manual.serviceConfig.Restart == "no";
assert beat.serviceConfig.StateDirectory == "reports.celery-beat";
assert lib.hasInfix "/var/lib/reports.celery-beat/schedule" beat.serviceConfig.ExecStart;
assert index.wantedBy == [ ] && !index.restartIfChanged;
assert auto.wantedBy == [ "multi-user.target" ] && auto.restartIfChanged;
assert auto.serviceConfig.Type == "oneshot" && auto.serviceConfig.User == "tools";
assert !(auto.serviceConfig ? EnvironmentFile) && !(services ? "tools.celery-beat");
assert !invalidApp { };
assert !rejects { nginxProxies."reports.test" = proxy; };
assert rejects {
  nginxProxies."reports.test" = proxy // {
    port = 0;
  };
};
assert rejects {
  nginxProxies."reports.test" = proxy // {
    sslCertificateKey = "/nix/store/public";
  };
};
assert rejects { nginxProxies."bad/name" = proxy; };
assert invalidApp { user = "root"; };
assert invalidApp { environmentFile = "/nix/store/public"; };
assert invalidApp { workingDirectory = "/srv/../etc"; };
assert invalidApp { resources.memoryMax = "lots"; };
assert invalidApp { resources.cpuWeight = 0; };
assert invalidWorker { queues = [ ]; };
assert invalidWorker {
  queues = [
    "x"
    "x"
  ];
};
assert invalidWorker {
  queues = [ "x" ];
  concurrency = 0;
};
assert invalidWorker {
  queues = [ "x" ];
  taskSoftTimeLimitSeconds = 2;
  taskHardTimeLimitSeconds = 1;
};
assert rejects {
  nativeApps."bad.name" = {
    user = "reports";
    installJobs.index = installer;
  };
};
assert invalidApp { installJobs."bad.name" = installer; };
assert invalidApp {
  celery = celery // {
    workers."bad.name".queues = [ "x" ];
  };
};
true
