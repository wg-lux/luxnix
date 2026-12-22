{
  description = "AGL's Nix/NixOS Config";
  nixConfig = {
    extra-substituters = [
      "https://nix-community.cachix.org"
      "https://cache.nixos-cuda.org"
    ];
    extra-trusted-public-keys = [
      "nix-community.cachix.org-1:mB9FSh9qf2dCimDSUo8Zy7bkq5CX+/rkCWyvRCYg3Fs="
      "cache.nixos-cuda.org:74DUi4Ye579gUqzH4ziL9IyiJBlDpMRn9MBN8oNan9M="
    ];
  };

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-26.11";
    nixpkgs-unstable.url = "github:nixos/nixpkgs/nixos-unstable";
    devenv.url = "github:cachix/devenv/latest";
    home-manager = {
      url = "github:nix-community/home-manager/release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nur = {
      url = "github:nix-community/NUR";
    };

    snowfall-lib = {
      url = "github:snowfallorg/lib";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    deploy-rs = {
      url = "github:serokell/deploy-rs";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nixos-hardware = {
      url = "github:nixos/nixos-hardware";
    };

    sops-nix = {
      url = "github:mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    impermanence.url = "github:nix-community/impermanence";
    lanzaboote = {
      url = "github:nix-community/lanzaboote/v1.2.0";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # stylix.url = "github:danth/stylix";
    catppuccin.url = "github:catppuccin/nix";
    nix-index-database.url = "github:nix-community/nix-index-database";

    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # nix-ld.url = "github:Mic92/nix-ld"; #TODO Unpin when naked_asm is stable
    # nix-ld.inputs.nixpkgs.follows = "nixpkgs";
    # # nix-ld.ref = "v2.0.3";

    nixos-anywhere = {
      url = "github:numtide/nixos-anywhere";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.disko.follows = "disko";
    };

    nixtest = {
      url = "gitlab:TECHNOFAB/nixtest?dir=lib";
    };

    lx-annotate = {
      url = "github:wg-lux/lx-annotate";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    winapps = {
      url = "git+https://gitlab.phaidra.org/imgw/winapps.git?ref=main";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nixos-generators = {
      url = "github:nix-community/nixos-generators";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    #Basically it just wraps together nix shell -c and nix-index.
    # You stick a , in front of a command to run it from whatever location it
    # happens to occupy in nixpkgs without really thinking about it.

    comma = {
      # https://github.com/nix-community/comma
      url = "github:nix-community/comma";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # firefox-gnome-theme = {
    #   url = "github:rafaelmardojai/firefox-gnome-theme";
    #   flake = false;
    # };

    catppuccin-obs = {
      url = "github:catppuccin/obs";
      flake = false;
    };

    nix-topology = {
      url = "github:oddlama/nix-topology";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nixvim = {
      # url = "github:nix-community/nixvim";
      # If you are not running an unstable channel of nixpkgs, select the corresponding branch of nixvim.
      url = "github:nix-community/nixvim/nixos-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # gx-nvim = {
    #   url = "github:chrishrb/gx.nvim";
    #   flake = false;
    # };
    # maximize-nvim = {
    #   url = "github:declancm/maximize.nvim";
    #   flake = false;
    # };

    plasma-manager = {
      url = "github:nix-community/plasma-manager";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.home-manager.follows = "home-manager";
    };

    # endoreg-usb-encrypter.url = "github:wg-lux/endoreg-usb-encrypter";
    # endoreg-usb-encrypter.inputs.nixpkgs.follows = "nixpkgs";

  };

  # https://snowfall.org/guides/lib/quickstart/
  # https://snowfall.org/reference/lib/
  outputs =
    inputs:
    let
      # flake-utils' default systems minus x86_64-darwin, which Nixpkgs 26.11
      # dropped; evaluating per-system outputs for it now aborts.
      supportedSystems = [
        "x86_64-linux"
        "aarch64-linux"
        "aarch64-darwin"
      ];

      lib = inputs.snowfall-lib.mkLib {
        inherit inputs;
        src = ./.;

        snowfall = {
          #CHANGEME
          metadata = "luxnix";
          namespace = "luxnix";
          meta = {
            name = "luxnix";
            title = "AG-Lux' Nix Flake";
          };
        };
      };

      base = lib.mkFlake {
        inherit supportedSystems;

        channels-config = {
          allowUnfree = true;
        };

        # Add modules to all homes
        homes.modules = with inputs; [
          plasma-manager.homeModules.plasma-manager
          nixvim.homeModules.nixvim
        ];

        systems.modules.nixos = with inputs; [
          home-manager.nixosModules.home-manager
          disko.nixosModules.disko
          impermanence.nixosModules.impermanence
          sops-nix.nixosModules.sops
          lanzaboote.nixosModules.lanzaboote
          nix-topology.nixosModules.default
          inputs.lx-annotate.nixosModules.default
        ];

        overlays = with inputs; [

          nur.overlays.default
          nix-topology.overlays.default
          (final: _prev: {
            lx-annotate = inputs.lx-annotate.packages.${final.stdenv.hostPlatform.system}.default;
            lx-annotate-feature-specifications = final.runCommand "lx-annotate-feature-specifications" { } ''
              mkdir -p "$out/share/lx-annotate/features"
              cp ${inputs.lx-annotate}/feature-tracking/*.yml \
                "$out/share/lx-annotate/features/"
            '';
          })
        ];

        deploy = lib.mkDeploy { inherit (inputs) self; };

        checks = builtins.mapAttrs (_system: deploy-lib: deploy-lib.deployChecks inputs.self.deploy) (
          inputs.nixpkgs.lib.getAttrs supportedSystems inputs.deploy-rs.lib
        );

        topology = import inputs.nix-topology (
          import ./topology {
            inherit (inputs.self) nixosConfigurations;
          }
        );
      };

      nixtestPackages = builtins.mapAttrs (
        system: _:
        let
          pkgs = import inputs.nixpkgs {
            inherit system;
            config.allowUnfree = true;
          };
          ntlib = inputs.nixtest.lib { inherit pkgs; };
        in
        {
          nixtests = ntlib.mkNixtest {
            modules = ntlib.autodiscover {
              dir = ./tests/nixtest;
              # *_vm_test.nix files are NixOS VM tests imported as flake checks.
              pattern = ".*([^_]..|_[^v].|_v[^m])_test\\.nix";
            };
            args = {
              inherit pkgs ntlib;
              repoRoot = ./.;
            };
          };
        }
      ) base.packages;

      nixtestChecks = builtins.mapAttrs (system: packages: {
        inherit (packages) nixtests;
        go-coordinator-race =
          let
            pkgs = inputs.nixpkgs.legacyPackages.${system};
          in
          pkgs.runCommand "go-coordinator-race"
            {
              nativeBuildInputs = [
                # Same Go as packages/lx-cluster (see the note there).
                pkgs.go_1_26
                pkgs.stdenv.cc
              ];
            }
            ''
              export HOME=$TMPDIR GO111MODULE=off GOPROXY=off CGO_ENABLED=1
              cp ${./packages/lx-cluster}/*.go .
              go vet ./...
              go test -race -count=20 -shuffle=on ./...
              touch "$out"
            '';
        distributed-lease-model =
          let
            pkgs = inputs.nixpkgs.legacyPackages.${system};
          in
          pkgs.runCommand "distributed-lease-model" { nativeBuildInputs = [ pkgs.tlaplus18 ]; } ''
            cp ${./tests/atomic-compute/Lease.tla} Lease.tla
            cp ${./tests/atomic-compute/Lease.cfg} Lease.cfg
            tlc -workers 2 -config Lease.cfg Lease.tla > "$out" || { cat "$out"; exit 1; }
          '';
        hub-backup =
          let
            pkgs = inputs.nixpkgs.legacyPackages.${system};
            tests = import ./tests/nixtest/lx_annotate_hub_backup_vm_test.nix {
              inherit pkgs;
              repoRoot = ./.;
            };
          in
          pkgs.testers.runNixOSTest (
            (builtins.head tests.suites."lx-annotate hub backup".tests).vmConfig
            // {
              name = "coordinated-hub-backup";
            }
          );
        boot-recovery = import ./tests/nixtest/boot_recovery_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          hostConfig = inputs.self.nixosConfigurations.gc-02.config;
        };
        boot-storage = import ./tests/nixtest/boot_storage_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
        };
        boot-storage-fresh = import ./tests/nixtest/fresh_install_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
        };
        boot-storage-fresh-multidisk = import ./tests/nixtest/fresh_install_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
          multidisk = true;
        };
        boot-storage-fresh-array = import ./tests/nixtest/fresh_install_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
          array = true;
        };
        boot-storage-in-place = import ./tests/nixtest/in_place_encryption_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
        };
        boot-storage-in-place-multidisk = import ./tests/nixtest/in_place_encryption_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
          multidisk = true;
        };
        memory-balancer = import ./tests/nixtest/memory_balancer_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
        };
        nginx-config-check = import ./tests/nixtest/nginx_config_check.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          repoRoot = ./.;
        };
        startup-recovery =
          let
            pkgs = inputs.nixpkgs.legacyPackages.${system};
          in
          pkgs.testers.runNixOSTest (import ./tests/nixtest/startup_recovery_vm_test.nix { inherit pkgs; });
        activation-recovery = import ./tests/nixtest/activation_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
        };
        root-guard = import ./tests/nixtest/root_guard_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          repoRoot = ./.;
        };
        boot-default-hold = import ./tests/nixtest/boot_default_hold_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          repoRoot = ./.;
        };
        migration-kexec = import ./tests/nixtest/migration_kexec_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          repoRoot = ./.;
          inherit (inputs.self.lib) migrationEnvironment;
        };
        boot-storage-plaintext = import ./tests/nixtest/boot_storage_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
          plaintextRootTest = true;
        };
        boot-storage-mdraid = import ./tests/nixtest/boot_storage_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
          mdraidTest = true;
        };
        boot-storage-remote = import ./tests/nixtest/boot_storage_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
          remoteUnlockTest = true;
        };
        boot-storage-usb-key = import ./tests/nixtest/boot_storage_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
          usbKeyTest = true;
        };
        boot-storage-deferred = import ./tests/nixtest/boot_storage_vm_test.nix {
          pkgs = inputs.nixpkgs.legacyPackages.${system};
          inherit (inputs) disko;
          repoRoot = ./.;
          deferStartupTest = true;
        };
        operator-storage-migration = inputs.nixpkgs.legacyPackages.${system}.testers.runNixOSTest (
          import ./tests/nixtest/operator_storage_migration_vm_test.nix { repoRoot = ./.; }
        );
        bao-migration = inputs.nixpkgs.legacyPackages.${system}.testers.runNixOSTest (
          import ./tests/nixtest/bao_migration_vm_test.nix { repoRoot = ./.; }
        );
        root-integrity = inputs.nixpkgs.legacyPackages.${system}.testers.runNixOSTest (
          import ./tests/nixtest/root_integrity_vm_test.nix { repoRoot = ./.; }
        );
        openbao-local = inputs.nixpkgs.legacyPackages.${system}.testers.runNixOSTest (
          import ./tests/nixtest/openbao_local_vm_test.nix { repoRoot = ./.; }
        );
        openbao-local-passphrase = inputs.nixpkgs.legacyPackages.${system}.testers.runNixOSTest (
          import ./tests/nixtest/openbao_local_vm_test.nix {
            repoRoot = ./.;
            sealMode = "passphrase";
          }
        );
        storage-login-access = inputs.nixpkgs.legacyPackages.${system}.testers.runNixOSTest (
          import ./tests/nixtest/storage_login_access_vm_test.nix { repoRoot = ./.; }
        );
        openbao-release = inputs.nixpkgs.legacyPackages.${system}.testers.runNixOSTest (
          import ./tests/nixtest/openbao_vm_test.nix { repoRoot = ./.; }
        );
      }) nixtestPackages;

    in
    inputs.nixpkgs.lib.recursiveUpdate base {
      lib.migrationEnvironment = spec: import ./conf/migration-environment.nix { inherit inputs spec; };
      lib.localRecovery =
        { system, ... }@args:
        let
          recovery = import ./lx_administration/storage/recovery-image.nix {
            inherit system;
            inherit (inputs) nixpkgs;
            repoRoot = ./.;
          };
        in
        recovery.console (builtins.removeAttrs args [ "system" ]);
      packages = builtins.mapAttrs (
        system: packages:
        let
          recovery = import ./lx_administration/storage/recovery-image.nix {
            inherit system;
            inherit (inputs) nixpkgs;
            repoRoot = ./.;
          };
        in
        packages
        // {
          luxnix-boot-recover = recovery.recoverTool;
          luxnix-boot-menu = recovery.menuTool;
          luxnix-recovery-iso = recovery.iso;
        }
      ) nixtestPackages;
      devShells.x86_64-linux.coordinator-audit =
        let
          pkgs = inputs.nixpkgs.legacyPackages.x86_64-linux;
        in
        pkgs.mkShell {
          packages = [
            # Same Go as packages/lx-cluster, so govulncheck audits that toolchain.
            pkgs.go_1_26
            pkgs.go-tools
            pkgs.govulncheck
          ];
        };
      checks = nixtestChecks;
      formatter = builtins.mapAttrs (
        system: _: inputs.nixpkgs.legacyPackages.${system}.nixfmt-tree
      ) nixtestPackages;
    };

}
