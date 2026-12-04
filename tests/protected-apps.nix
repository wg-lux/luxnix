# nix eval --impure --json --file tests/protected-apps.nix
let
  flake = builtins.getFlake ("git+file://" + toString ../.);
  nixpkgs = flake.inputs.nixpkgs;
  inherit (nixpkgs) lib;
  mount = "/srv/records";
  evaluate =
    variant:
    import (nixpkgs + "/nixos/lib/eval-config.nix") {
      system = "x86_64-linux";
      modules = [
        ../modules/nixos/services/protected-apps/default.nix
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
          services.luxnix.protectedApps = lib.optionalAttrs (variant != "empty") {
            records = {
              image = "registry.test/records@sha256:" + builtins.hashString "sha256" "evaluation";
              dataMount = if variant == "missing" then "/srv/absent" else mount;
              uid = 901;
              gid = 902;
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
  evaluation = evaluate "valid";
  valid = evaluation.config;
  container = valid.virtualisation.oci-containers.containers.records;
  service = valid.systemd.services.podman-records;
  empty = (evaluate "empty").config;
in
assert !failed evaluation;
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
