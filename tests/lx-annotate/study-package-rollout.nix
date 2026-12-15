{
  lib ?
    let
      lock = builtins.fromJSON (builtins.readFile ../../flake.lock);
      nixpkgs = builtins.fetchTree lock.nodes.${lock.nodes.root.inputs.nixpkgs}.locked;
    in
    import (nixpkgs.outPath + "/lib"),
}:
let
  root = ../../modules/nixos/services/lx-annotate-local;
  terms = {
    module = "terms";
    version = "1.0.0";
  };
  preset = {
    module = "preset";
    version = "2.0.0";
  };
  rollout = {
    baseUrl = "https://packages.example.test:9444";
    networks = {
      first-study = [
        terms
        preset
      ];
      second-study = [ terms ];
    };
  };
  evaluate =
    hub:
    let
      resolved =
        (lib.evalModules {
          modules = [
            (import (root + "/options/hub.nix") {
              inherit lib;
              config = { };
              lxAnnotateRuntime.paths = { };
            })
            { services.luxnix.lxAnnotateLocal.hub = hub; }
          ];
        }).config.services.luxnix.lxAnnotateLocal.hub;
    in
    (lib.evalModules {
      modules = [
        {
          options.assertions = lib.mkOption {
            type = lib.types.listOf lib.types.attrs;
            default = [ ];
          };
          options.systemd.services = lib.mkOption {
            type = lib.types.attrsOf lib.types.attrs;
            default = { };
          };
        }
        (import (root + "/subservices/lx-annotate-study-package-rollout.nix") {
          ctx = {
            inherit lib;
            cfg = {
              hub = resolved;
              runtime.terminology.registryPath = "/data/terminology/registry.json";
            };
            effectiveRuntimePackage = "/application";
            mkLxAnnotateAppService = spec: spec;
            pkgs = {
              writeText =
                _: text:
                let
                  source = (builtins.fromJSON text).channels.gs-02;
                in
                assert source.kind == "https";
                assert source.client_key_file == "/run/keys/client-key.pem";
                "/package-channel.json";
              writeShellScript = _: script: script;
            };
          };
        })
      ];
    }).config;
  credentials = {
    clientCertificateFile = "/run/keys/client.pem";
    clientKeyFile = "/run/keys/client-key.pem";
  };
  manual = evaluate {
    studyPackageRollout = rollout;
    outboundTransfer = credentials;
  };
  automatic = evaluate {
    studyPackageRollout = rollout // {
      applyOnSwitch = true;
    };
    outboundTransfer = credentials;
  };
  withFeatures =
    features:
    evaluate {
      studyPackageRollout = {
        inherit (rollout) baseUrl;
        inherit features;
      };
      outboundTransfer = credentials;
    };
  disabled = {
    packages = [ preset ];
  };
  selected = withFeatures {
    base = {
      enable = true;
      packages = [ terms ];
    };
    extra = {
      enable = true;
      packages = [
        terms
        preset
      ];
    };
    unused = disabled;
  };
  missingCredentials = evaluate { studyPackageRollout = rollout; };
  empty = evaluate { };
  unit = manual.systemd.services.lx-annotate-study-package-rollout;
  commands = lib.filter (lib.hasInfix "install-channel") (
    lib.splitString "\n" unit.serviceConfig.ExecStart
  );
  withImports =
    importPresets:
    evaluate {
      studyPackageRollout = rollout // {
        inherit importPresets;
      };
      outboundTransfer = credentials;
    };
  importing = withImports [
    preset
    terms
  ];
  importUnit = importing.systemd.services.lx-annotate-study-package-rollout;
  importSteps = lib.filter (
    line: lib.hasInfix "install-channel" line || lib.hasInfix "import_study_preset" line
  ) (lib.splitString "\n" importUnit.serviceConfig.ExecStart);
  unpinned = withImports [
    {
      module = "unpinned";
      version = "1.0.0";
    }
  ];
  examinations = {
    module = "lx_examinations";
    version = "0.1.0";
  };
  reports = {
    module = "report_templates";
    version = "0.2.0";
  };
  projecting = evaluate {
    studyPackageRollout = rollout // {
      clinicalReferences = [
        examinations
        reports
      ];
      importPresets = [ preset ];
    };
    outboundTransfer = credentials;
  };
  projectUnit = projecting.systemd.services.lx-annotate-study-package-rollout;
  projectSteps = lib.filter (
    line:
    lib.hasInfix "install-channel" line
    || lib.hasInfix "import_clinical_reference_data" line
    || lib.hasInfix "import_study_preset" line
  ) (lib.splitString "\n" projectUnit.serviceConfig.ExecStart);
  clinicalOnly = evaluate {
    studyPackageRollout = rollout // {
      clinicalReferences = [ examinations ];
    };
    outboundTransfer = credentials;
  };
  clinicalOnlyUnit = clinicalOnly.systemd.services.lx-annotate-study-package-rollout;
  clinicalWithoutPins = evaluate {
    studyPackageRollout = {
      clinicalReferences = [ examinations ];
    };
  };
in
assert empty.systemd.services == { };
assert (withFeatures { inherit disabled; }).systemd.services == { };
assert selected.systemd.services == manual.systemd.services;
assert lib.all (item: item.assertion) selected.assertions;
assert
  !(builtins.tryEval (
    builtins.deepSeq (withFeatures {
      broken = {
        enable = true;
        packages = [ ];
      };
    }) true
  )).success;
assert lib.all (item: item.assertion) manual.assertions;
assert lib.any (item: !item.assertion) missingCredentials.assertions;
assert unit.wantedBy == [ ];
assert !unit.restartIfChanged;
assert
  automatic.systemd.services.lx-annotate-study-package-rollout.wantedBy == [ "multi-user.target" ];
assert automatic.systemd.services.lx-annotate-study-package-rollout.restartIfChanged;
assert builtins.elem "lx-dtypes-kb-bootstrap.service" unit.requires;
assert builtins.length commands == 2;
assert lib.hasInfix "--module terms --version 1.0.0" (builtins.elemAt commands 0);
assert lib.hasInfix "--module preset --version 2.0.0" (builtins.elemAt commands 1);
assert lib.all (lib.hasInfix "--registry /data/terminology/registry.json") commands;
# Preset projection is opt-in: no imports and no database ordering by default.
assert !lib.hasInfix "import_study_preset" unit.serviceConfig.ExecStart;
assert !builtins.elem "lx-annotate-migrate.service" unit.requires;
assert lib.all (item: item.assertion) importing.assertions;
assert builtins.elem "lx-annotate-migrate.service" importUnit.after;
assert builtins.elem "lx-annotate-migrate.service" importUnit.requires;
assert lib.hasPrefix "set -euo pipefail" importUnit.serviceConfig.ExecStart;
assert
  importSteps == [
    "/application/bin/lx-dtypes-kb-registry install-channel --registry /data/terminology/registry.json --sources /package-channel.json --channel gs-02 --module terms --version 1.0.0"
    "/application/bin/lx-dtypes-kb-registry install-channel --registry /data/terminology/registry.json --sources /package-channel.json --channel gs-02 --module preset --version 2.0.0"
    "/application/bin/lx-annotate-manage import_study_preset --module preset --module-version 2.0.0"
    "/application/bin/lx-annotate-manage import_study_preset --module terms --module-version 1.0.0"
  ];
assert lib.any (
  item: !item.assertion && lib.hasInfix "unpinned==1.0.0" item.message
) unpinned.assertions;
# A pin of a disabled feature does not satisfy an import.
assert lib.any (item: !item.assertion)
  (evaluate {
    studyPackageRollout = {
      inherit (rollout) baseUrl;
      features = { inherit disabled; };
      importPresets = [ preset ];
    };
    outboundTransfer = credentials;
  }).assertions;
# Clinical projection is opt-in: neither command nor base-data ordering by default.
assert !lib.hasInfix "import_clinical_reference_data" unit.serviceConfig.ExecStart;
assert !builtins.elem "lx-annotate-load-base-data.service" unit.after;
assert !builtins.elem "lx-annotate-load-base-data.service" unit.requires;
assert lib.all (item: item.assertion) projecting.assertions;
assert lib.hasPrefix "set -euo pipefail" projectUnit.serviceConfig.ExecStart;
assert
  projectSteps == [
    "/application/bin/lx-dtypes-kb-registry install-channel --registry /data/terminology/registry.json --sources /package-channel.json --channel gs-02 --module terms --version 1.0.0"
    "/application/bin/lx-dtypes-kb-registry install-channel --registry /data/terminology/registry.json --sources /package-channel.json --channel gs-02 --module preset --version 2.0.0"
    "/application/bin/lx-annotate-manage import_clinical_reference_data --module lx_examinations --module-version 0.1.0"
    "/application/bin/lx-annotate-manage import_clinical_reference_data --module report_templates --module-version 0.2.0"
    "/application/bin/lx-annotate-manage import_study_preset --module preset --module-version 2.0.0"
  ];
# Legacy adoption and dry runs are never automated.
assert lib.all (u: !lib.hasInfix "--adopt-existing" u.serviceConfig.ExecStart) [
  unit
  importUnit
  projectUnit
  clinicalOnlyUnit
];
assert !lib.hasInfix "--dry-run" projectUnit.serviceConfig.ExecStart;
assert lib.all (u: builtins.elem u projectUnit.after) [
  "lx-dtypes-kb-bootstrap.service"
  "lx-annotate-migrate.service"
  "lx-annotate-load-base-data.service"
];
assert lib.all (u: builtins.elem u projectUnit.requires) [
  "lx-dtypes-kb-bootstrap.service"
  "lx-annotate-migrate.service"
];
# load-base-data is a manual oneshot: ordered after, never pulled in.
assert !builtins.elem "lx-annotate-load-base-data.service" projectUnit.requires;
assert !builtins.elem "lx-annotate-load-base-data.service" projectUnit.wants;
assert builtins.elem "lx-annotate-migrate.service" clinicalOnlyUnit.requires;
assert builtins.elem "lx-annotate-load-base-data.service" clinicalOnlyUnit.after;
assert !lib.hasInfix "import_study_preset" clinicalOnlyUnit.serviceConfig.ExecStart;
assert clinicalWithoutPins.systemd.services == { };
assert lib.any (
  item: !item.assertion && lib.hasInfix "clinicalReferences require" item.message
) clinicalWithoutPins.assertions;
true
