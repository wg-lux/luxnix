# Evaluation harness; no host is selected and no services are activated.
let
  flake = builtins.getFlake ("git+file://" + toString ../..);
  pkgs = import flake.inputs.nixpkgs { system = "x86_64-linux"; };
  inherit (pkgs) lib;
in
{
  variant ? "valid",
}:
let
  evaluated = import (flake.inputs.nixpkgs + "/nixos/lib/eval-config.nix") {
    system = "x86_64-linux";
    modules = [
      ../../modules/nixos/services/lx-annotate-local/image-staging.nix
      (_: {
        options.services.lx-annotate.enable = lib.mkEnableOption "test existing service";
        config = {
          system.stateVersion = "25.05";
          boot.loader.grub.enable = false;
          fileSystems."/" = {
            device = "/dev/disk/by-label/test-root";
            fsType = "ext4";
          };
          users = {
            users.endoreg-service-user = {
              isSystemUser = true;
              uid = 400;
              group = "endoreg";
            };
            groups.endoreg.gid = 400;
            groups.sensitive.gid = 401;
          };
          services.lx-annotate.enable = variant == "coexist";
          services.luxnix.lxAnnotateImageStaging = {
            enable = variant != "disabled";
            archive = pkgs.writeText "evaluation-only-archive" "evaluation fixture";
            archiveSha256 = builtins.hashString "sha256" "evaluation fixture";
            imageId = "sha256:" + builtins.hashString "sha256" "evaluation identity";
            group = "endoreg";
            supplementaryGroups = [ "sensitive" ];
            dataDir = "/srv/lx-stage/data";
            staticDir = if variant == "public-parent" then "/srv/lx-stage" else "/srv/lx-stage/static";
            readOnlyPaths = [
              (if variant == "overlap" then "/srv/lx-stage/data/key" else "/srv/lx-stage/secrets")
            ];
            environmentFile = "/srv/lx-stage/environment";
            environmentNames = [ "DJANGO_SECRET_KEY_FILE" ];
            storagePreflight = pkgs.writeShellScript "evaluation-storage-check" "exit 1";
            environment =
              lib.optionalAttrs (variant == "gpu") { CUDA_VISIBLE_DEVICES = "0"; }
              // lib.optionalAttrs (variant == "hub") { ENDOREG_DEPLOYMENT_ROLE = "central_hub"; };
          };
        };
      })
    ];
  };
  cfg = evaluated.config;
  units = lib.filterAttrs (name: _: lib.hasPrefix "lx-annotate-image-" name) cfg.systemd.services;
in
{
  failures = map (a: a.message) (builtins.filter (a: !a.assertion) cfg.assertions);
  services = lib.mapAttrs (_: unit: {
    inherit (unit)
      after
      requires
      wantedBy
      restartTriggers
      ;
    inherit (unit.serviceConfig) User;
    config = unit.serviceConfig;
  }) units;
  podman = cfg.virtualisation.podman.enable;
}
