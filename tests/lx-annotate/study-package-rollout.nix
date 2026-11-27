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
  missingCredentials = evaluate { studyPackageRollout = rollout; };
  empty = evaluate { };
  unit = manual.systemd.services.lx-annotate-study-package-rollout;
  commands = lib.filter (lib.hasInfix "install-channel") (
    lib.splitString "\n" unit.serviceConfig.ExecStart
  );
in
assert empty.systemd.services == { };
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
true
