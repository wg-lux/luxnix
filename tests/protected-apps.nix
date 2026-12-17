# nix eval --impure --json --file tests/protected-apps.nix
let
  flake = builtins.getFlake ("git+file://" + toString ../.);
  nixpkgs = flake.inputs.nixpkgs;
  inherit (nixpkgs) lib;
  mount = "/srv/records";
  app = {
    image = "registry.test/records@sha256:" + builtins.hashString "sha256" "evaluation";
    dataMount = mount;
    uid = 901;
    gid = 902;
  };
  http = {
    containerPort = 8080;
    hostPort = 8100;
  };
  evaluate =
    variant:
    import (nixpkgs + "/nixos/lib/eval-config.nix") {
      system = "x86_64-linux";
      modules = [
        ../modules/nixos/services/protected-apps/default.nix
        ../modules/nixos/services/native-apps
        ../modules/nixos/luxnix/operator-unlocked-storage
        {
          system.stateVersion = "25.05";
          fileSystems."/" = {
            device = "/dev/mapper/cryptroot";
            fsType = "ext4";
          };
          fileSystems.${mount} = {
            device = "/dev/mapper/records";
            fsType = "btrfs";
          };
          luxnix.storage.operatorUnlocked.enable = variant != "unguarded";
          services.luxnix.nginxProxies = lib.optionalAttrs (variant == "proxy") {
            "records.test" = {
              port = 8100;
              sslCertificate = "/run/tls/chain.pem";
              sslCertificateKey = "/run/tls/key.pem";
            };
          };
          services.luxnix.protectedApps =
            lib.optionalAttrs (variant != "empty") {
              records =
                app
                // lib.optionalAttrs (variant == "missing") { dataMount = "/srv/absent"; }
                // lib.optionalAttrs (variant == "local") {
                  memoryMax = "2g";
                  cpus = 3;
                }
                // lib.optionalAttrs (builtins.elem variant [
                  "proxy"
                  "local"
                  "duplicate"
                ]) { inherit http; };
            }
            // lib.optionalAttrs (variant == "duplicate") {
              second = app // {
                inherit http;
              };
            };
        }
      ];
    };
  failed =
    evaluation:
    lib.any (a: !a.assertion) (
      lib.concatMap (definition: definition.value) (
        builtins.filter (
          definition: lib.hasSuffix "/services/protected-apps/default.nix" definition.file
        ) evaluation.options.assertions.definitionsWithLocations
      )
    );
  local = (evaluate "local").config;
  proxy = (evaluate "proxy").config;
  site = proxy.services.nginx.virtualHosts."records.test";
  ports = cfg: cfg.virtualisation.oci-containers.containers.records.ports;
  evaluation = evaluate "valid";
  valid = evaluation.config;
  container = valid.virtualisation.oci-containers.containers.records;
  service = valid.systemd.services.podman-records;
  empty = (evaluate "empty").config;
in
assert !failed evaluation;
assert container.ports == [ ];
assert ports local == [ "127.0.0.1:8100:8080" ];
assert lib.all
  (option: builtins.elem option local.virtualisation.oci-containers.containers.records.extraOptions)
  [
    "--memory=2g"
    "--cpus=3"
  ];
assert
  !lib.any (
    option: lib.hasPrefix "--memory=" option || lib.hasPrefix "--cpus=" option
  ) container.extraOptions;
assert !local.services.nginx.enable;
assert ports proxy == ports local;
assert proxy.services.nginx.enable && site.forceSSL;
assert site.locations."/".proxyPass == "http://127.0.0.1:8100";
assert site.locations."/".proxyWebsockets;
assert site.sslCertificateKey == "/run/tls/key.pem";
assert failed (evaluate "duplicate");
assert !(empty.systemd.services ? podman-records);
assert !empty.virtualisation.podman.enable;
assert builtins.elem "luxnix-storage-check-podman-records.service" service.wants;
assert !(builtins.elem "luxnix-storage-check-podman-records.service" service.requires);
assert builtins.elem "srv-records.mount" service.bindsTo;
assert builtins.elem mount service.unitConfig.RequiresMountsFor;
assert container.user == "901:902";
assert builtins.elem "--mount=type=bind,src=/srv/records,dst=/data,bind-nonrecursive"
  container.extraOptions;
assert service.serviceConfig.Restart == "on-failure";
assert failed (evaluate "unguarded");
assert failed (evaluate "missing");
true
