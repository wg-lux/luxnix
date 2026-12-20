{
  config,
  lib,
  pkgs,
  # Snowfall does not forward lazily supplied module arguments.
  utils ? config._module.args.utils,
  ...
}:
let
  cfg = config.luxnix.storage.operatorUnlocked;
  containerLayout = cfg.layout == "legacy-containers";
  # Only an unmigrated legacy host may leave live paths on its existing root.
  unmigrated =
    if cfg.enable && containerLayout && !cfg.migration.enable then cfg.unmigratedRootPaths else [ ];
  inherit (utils) escapeSystemdPath;
  cleanParts =
    path:
    lib.all (
      part:
      !builtins.elem part [
        ""
        "."
        ".."
      ]
    ) (lib.splitString "/" path);
  absolutePath = lib.types.addCheck (lib.types.strMatching "/[A-Za-z0-9._+@/-]+") (
    path: cleanParts (lib.removePrefix "/" path)
  );
  relativePath = lib.types.addCheck (lib.types.strMatching "[A-Za-z0-9._+@/-]+") cleanParts;
  mountPaths =
    map (v: v.mountPoint) (builtins.attrValues cfg.volumes) ++ builtins.attrNames cfg.bindMounts;
  knownVolumes = lib.all (bind: builtins.hasAttr bind.volume cfg.volumes) (
    builtins.attrValues cfg.bindMounts
  );
  parents = target: builtins.filter (path: lib.hasPrefix "${path}/" target) mountPaths;
  services = lib.mapAttrs (
    _: paths:
    lib.unique (
      paths ++ builtins.filter (path: lib.any (parent: lib.hasPrefix "${parent}/" path) paths) mountPaths
    )
  ) cfg.guardedServices;
  # Bind targets below another configured mount; a live switch can mount the
  # parent over an already mounted child and hide it (see restack_binds).
  nestedBinds = builtins.filter (target: parents target != [ ]) (builtins.attrNames cfg.bindMounts);
  restackName = "luxnix-storage-restack";
  guard = paths: {
    bindsTo = map (path: "${escapeSystemdPath path}.mount") paths;
    unitConfig.RequiresMountsFor = paths;
    unitConfig.AssertPathIsMountPoint = paths;
  };
  migrationConfig = pkgs.writeText "operator-storage-migration.json" (
    builtins.toJSON {
      inherit (cfg) volumes unlockMethod;
      machine = config.networking.hostName;
      localOpenbaoEnabled = lib.attrByPath [ "luxnix" "openbao" "local" "enable" ] false config;
      openbaoClient = ../../../../lx_administration/storage/openbao_local.py;
      openbaoEnroll = ../../../../lx_administration/storage/openbao_enroll.py;
      tpm2PluginPath = "${pkgs.systemd}/lib/cryptsetup";
      binds = cfg.bindMounts;
      bindUnits = map (path: "${escapeSystemdPath path}.mount") (builtins.attrNames cfg.bindMounts);
      writers = builtins.attrNames cfg.guardedServices;
      guarded = services;
      inherit (cfg) startupServices;
      accounts = cfg.migration.accountHashes;
      verifier = ../../../../lx_administration/secret_storage.py;
    }
  );
  migrationPackage = pkgs.runCommand "operator-storage-migration" { } ''
    mkdir -p "$out"
    cp ${../../../../lx_administration/storage/operator_migration.py} "$out/operator_migration.py"
    cp ${../../../../lx_administration/storage/cutover.py} "$out/cutover.py"
  '';
  migrationCommand = "${pkgs.python3}/bin/python ${migrationPackage}/operator_migration.py ${migrationConfig}";
  migrationPath = [
    pkgs.coreutils
    pkgs.cryptsetup
    pkgs.e2fsprogs
    pkgs.rsync
    pkgs.systemd
    pkgs.util-linux
  ];
  unlockName = name: "luxnix-storage-unlock-${name}";
  containerVolumes = lib.filterAttrs (_: v: v.container != null) cfg.volumes;
  # Containers whose enrolled key sops-nix installs once the prompted volumes are open.
  keyFileVolumes = lib.filterAttrs (_: v: v.keyFile != null) containerVolumes;
  promptVolumes = lib.filterAttrs (_: v: v.keyFile == null) containerVolumes;
  passphraseBoot = cfg.unlockMethod == "passphrase";
  checkName = name: "luxnix-storage-check-${name}";
  volumeMounts = lib.mapAttrs' (
    name: volume:
    lib.nameValuePair volume.mountPoint {
      inherit (volume) device fsType;
      depends = lib.unique (volume.depends ++ parents volume.mountPoint);
      # nofail: without it even noauto mounts are ordered before local-fs.target,
      # while their unlock runs after it, which closes a boot ordering cycle.
      # Consumers still bind to these mounts and fail closed individually.
      options = [
        "noauto"
        "nofail"
        "nodev"
        "nosuid"
        "x-systemd.device-timeout=${if volume.container == null then "10s" else "90s"}"
      ]
      ++ lib.optional volume.noexec "noexec"
      ++ lib.optionals (volume.container != null) [
        "x-systemd.requires=${unlockName name}.service"
        "x-systemd.after=${unlockName name}.service"
      ];
    }
  ) cfg.volumes;
  bindMounts = lib.mapAttrs (
    target: bind:
    let
      volume =
        cfg.volumes.${bind.volume} or (throw "Unknown operator-unlocked storage volume: ${bind.volume}");
    in
    {
      device = "${volume.mountPoint}/${bind.directory}";
      fsType = "none";
      options = [
        "bind"
        "noauto"
        "nofail"
        "nodev"
        "nosuid"
      ]
      ++ lib.optional volume.noexec "noexec"
      ++ lib.optionals cfg.migration.enable [
        "x-systemd.requires=luxnix-storage-migrate.service"
        "x-systemd.after=luxnix-storage-migrate.service"
      ];
      depends = lib.unique ([ volume.mountPoint ] ++ parents target);
    }
  ) cfg.bindMounts;
  # A missing or degraded backing disk must never stop boot before networking
  # and SSH: only the unlock unit pulls it in (RequiresMountsFor), not local-fs.
  backingPaths = lib.unique (
    lib.concatMap (volume: volume.depends) (builtins.attrValues cfg.volumes)
  );
  bootCriticalPaths = [
    "/"
    "/nix"
    "/nix/store"
    "/boot"
  ];
  backingMounts = lib.genAttrs backingPaths (_: {
    options = [ "nofail" ];
  });
in
{
  imports = [
    ./boot.nix
    ./root-guard.nix
  ];

  options.luxnix.storage.operatorUnlocked = {
    layout = lib.mkOption {
      type = lib.types.enum [
        "boot-luks"
        "legacy-containers"
      ];
      default = "boot-luks";
      description = "Boot LUKS is the default layout; legacy-containers preserves existing encrypted containers on any host without repartitioning.";
    };
    enable = lib.mkEnableOption "encrypted storage and guarded consumers";
    autoStartProtectedServices = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Start guarded consumers automatically after their existing encrypted storage is verified.";
    };
    unlockMethod = lib.mkOption {
      type = lib.types.enum [
        "passphrase"
        "tpm2"
        "local-openbao"
      ];
      default = "passphrase";
      description = "local-openbao reads UUID-bound keys from local OpenBao; tpm2 and passphrase retain legacy behavior until migration acceptance.";
    };
    openbaoUnlockCredential = lib.mkOption {
      type = absolutePath;
      default = "/var/lib/openbao-bootstrap/volume-unlock.cred";
      description = "Encrypted read-only AppRole credential named volume.unlock, written by enrollment (TPM-bound under the TPM seal); never a provisioning credential.";
    };
    migration = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Copy and verify existing data before startup and expose explicit pre-copy/cutover units. Container creation is a separate escrowed deploy operation; never performed at boot.";
      };
      accountHashes = lib.mkOption {
        type = lib.types.attrsOf absolutePath;
        default = { };
        description = "Boot-available account hash destination mapped to its existing hash source; provisioned once before account validation.";
      };
    };
    volumes = lib.mkOption {
      default = { };
      description = "Encrypted mappings; explicit deployment provisions missing containers, startup only unlocks and migrates existing storage.";
      type = lib.types.attrsOf (
        lib.types.submodule (
          { name, ... }: {
            options = {
              container = lib.mkOption {
                type = lib.types.nullOr absolutePath;
                default = null;
                description = "Operator-passphrase LUKS container file; null uses an externally unlocked mapping.";
              };
              luksUUID = lib.mkOption {
                type = lib.types.nullOr (
                  lib.types.strMatching "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
                );
                default = null;
                description = "Expected native LUKS UUID, recorded when adopting an existing volume or after explicit provisioning.";
              };
              keyFile = lib.mkOption {
                type = lib.types.nullOr absolutePath;
                default = null;
                description = ''
                  sops-nix secret path holding an enrolled LUKS key for this container.
                  The volume then opens automatically after sops-install-secrets instead
                  of prompting; its recovery passphrase keyslot must be retained.
                '';
              };
              minimumSizeMiB = lib.mkOption {
                type = lib.types.ints.positive;
                default = 8192;
                description = "Minimum size of a new container; existing source size adds headroom. Existing containers are never resized or reformatted.";
              };
              device = lib.mkOption {
                type = lib.types.strMatching "/dev/mapper/[A-Za-z0-9._+-]+";
                default = "/dev/mapper/${name}";
                description = "Existing dm-crypt mapping, verified before guarded consumers start.";
              };
              mountPoint = lib.mkOption {
                type = absolutePath;
                description = "Private volume mount point.";
              };
              rootGroup = lib.mkOption {
                type = lib.types.strMatching "[A-Za-z_][A-Za-z0-9_-]*";
                default = "root";
                description = ''
                  Group of the volume root. "root" keeps it 0700 root:root; any other
                  group makes it 0750 root:<group>, for consumers that must read the
                  mounted root directly (managed Vault TLS state read by nginx).
                '';
              };
              fsType = lib.mkOption {
                type = lib.types.enum [
                  "ext4"
                  "btrfs"
                  "xfs"
                ];
                default = "ext4";
                description = "Existing filesystem type.";
              };
              noexec = lib.mkOption {
                type = lib.types.bool;
                default = false;
                description = "Forbid execution on the volume and its binds.";
              };
              depends = lib.mkOption {
                type = lib.types.listOf absolutePath;
                default = [ ];
                description = "Mounts containing the manually opened backing container.";
              };
            };
          }
        )
      );
    };
    unmigratedRootPaths = lib.mkOption {
      type = lib.types.listOf absolutePath;
      default = [ ];
      description = "Bind targets that stay on the existing root of an unmigrated legacy-containers host until a console-attended migration; they are removed from bindMounts and guardedServices. Only valid with migration disabled.";
    };
    bindMounts = lib.mkOption {
      default = { };
      apply = binds: builtins.removeAttrs binds unmigrated;
      description = "Destination paths mapped to preserved directories inside a volume; nested targets are ordered automatically.";
      type = lib.types.attrsOf (
        lib.types.submodule {
          options = {
            volume = lib.mkOption {
              type = lib.types.str;
              description = "Name in volumes.";
            };
            directory = lib.mkOption {
              type = relativePath;
              description = "Existing relative directory, without traversal or symlinks.";
            };
          };
        }
      );
    };
    startupServices = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Guarded service basenames started by luxnix-operator-storage start after unlocking.";
    };
    guardedServices = lib.mkOption {
      type = lib.types.attrsOf (lib.types.listOf absolutePath);
      default = { };
      apply =
        declared:
        lib.filterAttrs (name: paths: paths != [ ] || declared.${name} == [ ]) (
          builtins.mapAttrs (_: builtins.filter (path: !builtins.elem path unmigrated)) declared
        );
      description = "Service names without .service mapped to required mount points; configured nested mounts are included.";
    };
  };

  config = lib.mkMerge [
    {
      assertions = [
        {
          assertion =
            cfg.unmigratedRootPaths == [ ] || (cfg.enable && containerLayout && !cfg.migration.enable);
          message = "unmigratedRootPaths is limited to legacy-containers hosts with migration disabled; boot-luks and migrating hosts protect every path.";
        }
        {
          assertion = lib.all (
            path:
            !(builtins.elem path [
              "/etc/secrets/vault"
              "/var/lib/lx-annotate-identity-salts"
              "/var/lib/lx-annotate/data/.identity-salt-recovery"
            ])
          ) cfg.unmigratedRootPaths;
          message = "Managed secrets and identity salt copies must stay on encrypted storage; they cannot be unmigrated root paths.";
        }
      ];
    }
    (lib.mkIf cfg.enable {
      systemd.sleep.settings.Sleep = {
        AllowHibernation = false;
        AllowHybridSleep = false;
        AllowSuspendThenHibernate = false;
      };
      system.activationScripts = lib.mkIf (cfg.migration.accountHashes != { }) {
        luxnixPrepareBootAccountHashes = {
          deps = [ "specialfs" ];
          text = "${migrationCommand} accounts || exit 1";
        };
      };
    })
    (lib.mkIf (cfg.enable && containerLayout) {
      environment.systemPackages = [
        (pkgs.writeShellApplication {
          name = "luxnix-normalize-storage";
          runtimeInputs = migrationPath;
          text = ''
            exec ${migrationCommand} normalize "$@"
          '';
        })
        (pkgs.writeShellApplication {
          name = "luxnix-storage-provision";
          runtimeInputs = migrationPath;
          text = ''
            [ "$#" -eq 1 ] || { echo "Usage: luxnix-storage-provision <volume> (escrowed request on stdin)" >&2; exit 2; }
            exec ${migrationCommand} provision "$1"
          '';
        })
      ];
      security.tpm2.enable = lib.mkIf (cfg.unlockMethod == "tpm2") true;
      # Boot-time container passphrases are answered on the splash; no prompt, no splash.
      boot.plymouth.enable = lib.mkIf (passphraseBoot && promptVolumes != { }) true;
      assertions = [
        {
          assertion =
            cfg.unlockMethod != "local-openbao"
            || (
              config.luxnix.openbao.local.enable
              && lib.all (v: v.container != null && v.luksUUID != null) (builtins.attrValues cfg.volumes)
              && lib.hasPrefix "/var/lib/openbao-bootstrap/" cfg.openbaoUnlockCredential
            );
          message = "Local OpenBao unlock requires local service, UUID-bound containers and a pre-mount unlock credential.";
        }
        {
          assertion =
            !cfg.migration.enable
            || lib.all (v: v.container == null || v.fsType == "ext4") (builtins.attrValues cfg.volumes);
          message = "Automatic container provisioning supports ext4; use externally prepared mappings for other filesystems.";
        }
        {
          assertion =
            !cfg.migration.enable
            || lib.all (
              v:
              lib.all (target: !(lib.hasPrefix "${target}/" v.mountPoint) && !(builtins.elem target v.depends)) (
                builtins.attrNames cfg.bindMounts
              )
            ) (builtins.attrValues cfg.volumes);
          message = "Migration volume mounts must not depend on destination bind mounts.";
        }
        {
          assertion = lib.all (
            name:
            config.systemd.services.${name}.enable
            && (
              (config.systemd.services.${name}.serviceConfig.ExecStart or "") != ""
              || (config.systemd.services.${name}.script or "") != ""
            )
          ) (builtins.attrNames cfg.guardedServices);
          message = "Every operator-unlocked guarded service must define an executable (check for typos or disabled services).";
        }
        {
          assertion = lib.all (name: builtins.hasAttr name cfg.guardedServices) cfg.startupServices;
          message = "Operator-unlocked startupServices must name guarded services.";
        }
        {
          assertion = cfg.volumes != { };
          message = "Operator-unlocked storage requires at least one volume.";
        }
        {
          assertion = builtins.length mountPaths == builtins.length (lib.unique mountPaths);
          message = "Operator-unlocked storage mount points must be unique.";
        }
        {
          assertion = lib.all (path: absolutePath.check path) (builtins.attrNames cfg.bindMounts);
          message = "Operator-unlocked bind targets must be normalized absolute paths.";
        }
        {
          assertion = knownVolumes;
          message = "Operator-unlocked binds must reference configured volumes.";
        }
        {
          assertion =
            !knownVolumes
            || (lib.toposort (
              before: after: builtins.elem before ((volumeMounts // bindMounts).${after}.depends ++ parents after)
            ) mountPaths)
              ? result;
          message = "Operator-unlocked storage mount dependencies must not contain cycles.";
        }
        {
          assertion = lib.all (name: builtins.match "[A-Za-z0-9@_:-]+" name != null) (
            builtins.attrNames cfg.guardedServices
          );
          message = "Guarded service names must be unit basenames without .service.";
        }
        {
          assertion = lib.all (paths: paths != [ ] && lib.all (path: builtins.elem path mountPaths) paths) (
            builtins.attrValues cfg.guardedServices
          );
          message = "Guarded services require nonempty lists of configured storage mount points.";
        }
        {
          assertion = keyFileVolumes == { } || cfg.unlockMethod == "passphrase";
          message = "Operator storage key files require unlockMethod = \"passphrase\" for the first volume.";
        }
        {
          assertion = lib.all (
            volume: lib.any (secret: secret.path == volume.keyFile) (builtins.attrValues config.sops.secrets)
          ) (builtins.attrValues keyFileVolumes);
          message = "Each operator storage keyFile must be the path of a declared sops-nix secret.";
        }
        {
          assertion =
            keyFileVolumes == { }
            || (
              config.security.sops.operatorStorageKey.enable
              && promptVolumes ? ${config.security.sops.operatorStorageKey.volume}
            );
          message = "Operator storage key files require security.sops.operatorStorageKey on a passphrase-prompted volume; a key-file volume cannot hold its own sops key.";
        }
        {
          assertion = !lib.any (path: builtins.elem path bootCriticalPaths) backingPaths;
          message = "Operator storage volume depends must be dedicated data mounts, not /, /nix or /boot.";
        }
      ];
      fileSystems = lib.mkMerge [
        (volumeMounts // bindMounts)
        backingMounts
      ];
      # Remote sites have no verified console: a failed mount must not stop boot
      # in a sulogin shell before networking and SSH. Guarded consumers still
      # require their encrypted mounts and fail closed individually.
      systemd.enableEmergencyMode = lib.mkDefault false;
      # Preserve configured encrypted swap. The runtime verifier rejects plaintext
      # partitions/files and zram writeback before any guarded consumer starts.
      systemd = {
        services =
          lib.mapAttrs (
            name: paths:
            (guard paths)
            // lib.optionalAttrs (!cfg.autoStartProtectedServices) {
              wantedBy = lib.mkForce [ ];
            }
            // {
              # Fail closed: a guarded consumer never starts on unverified or
              # wrong storage, such as a plaintext mount in place of the
              # encrypted one (issue #174).
              requires = [ "${checkName name}.service" ];
              after = [ "${checkName name}.service" ];
            }
          ) services
          // lib.mapAttrs' (
            name: paths:
            lib.nameValuePair (checkName name) (
              (guard paths)
              // lib.optionalAttrs (nestedBinds != [ ]) {
                # Wants, not Requires: a rejected restack of an unrelated bind must
                # not block healthy consumers. Affected consumers are gated below.
                wants = [ "${restackName}.service" ];
                after = [ "${restackName}.service" ];
              }
              // {
                description = "Verify encrypted storage before ${name}";
                # A separate root check also works for consumers with PrivateDevices or User=.
                # RemainAfterExit is deliberately false so a later start checks again.
                path = [ pkgs.util-linux ];
                serviceConfig = {
                  Type = "oneshot";
                  User = "root";
                  UMask = "0077";
                  ExecStartPost = "${pkgs.systemd}/bin/systemd-tmpfiles --create ${
                    lib.escapeShellArgs (map (path: "--prefix=${path}") paths)
                  }";
                  ExecStart = "${pkgs.python3}/bin/python ${../../../../lx_administration/secret_storage.py} ${lib.escapeShellArgs paths}";
                }
                // lib.optionalAttrs (lib.any (path: builtins.elem path nestedBinds) paths) {
                  # Mandatory for consumers of a nested bind: a mount that restack
                  # rejected stays present, and encrypted ancestry alone would
                  # accept a different encrypted filesystem or subdirectory.
                  ExecStartPre = "${migrationCommand} verify ${
                    lib.escapeShellArgs (builtins.filter (path: builtins.elem path mountPaths) paths)
                  }";
                };
              }
            )
          ) services
          // lib.optionalAttrs (nestedBinds != [ ]) {
            ${restackName} = {
              description = "Remount nested encrypted binds hidden by a later parent mount";
              # Ordering only: never pulls in, unlocks or migrates storage itself.
              # Invalid targets are reported by the bind-target assertion, not by escaping.
              after = map (path: "${escapeSystemdPath path}.mount") (
                builtins.filter absolutePath.check mountPaths
              );
              path = migrationPath;
              serviceConfig = {
                Type = "oneshot";
                UMask = "0077";
                LimitCORE = 0;
                ExecStart = "${migrationCommand} restack";
              };
            };
          }
          // lib.optionalAttrs cfg.migration.enable {
            luxnix-storage-precopy = {
              description = "Pre-copy live sources into private encrypted staging";
              path = migrationPath;
              requires = map (v: "${escapeSystemdPath v.mountPoint}.mount") (builtins.attrValues cfg.volumes);
              after = map (v: "${escapeSystemdPath v.mountPoint}.mount") (builtins.attrValues cfg.volumes);
              serviceConfig = {
                Type = "oneshot";
                UMask = "0077";
                LimitCORE = 0;
                TimeoutStartSec = "infinity";
                ExecStart = "${migrationCommand} precopy";
              };
            };
            luxnix-storage-cutover = {
              description = "Stop writers, verify final copies and activate encrypted binds";
              path = migrationPath;
              requires = [ "luxnix-storage-precopy.service" ];
              after = [ "luxnix-storage-precopy.service" ];
              serviceConfig = {
                Type = "oneshot";
                UMask = "0077";
                LimitCORE = 0;
                TimeoutStartSec = "infinity";
                ExecStart = "${migrationCommand} cutover";
              };
            };
            luxnix-storage-migrate = {
              description = "Migrate and verify data before encrypted bind mounts";
              path = migrationPath;
              unitConfig.DefaultDependencies = false;
              bindsTo = map (v: "${escapeSystemdPath v.mountPoint}.mount") (builtins.attrValues cfg.volumes);
              requires = map (v: "${escapeSystemdPath v.mountPoint}.mount") (builtins.attrValues cfg.volumes);
              after = map (v: "${escapeSystemdPath v.mountPoint}.mount") (builtins.attrValues cfg.volumes);
              serviceConfig = {
                Type = "oneshot";
                RemainAfterExit = true;
                UMask = "0077";
                TimeoutStartSec = "infinity";
                ExecStart = "${migrationCommand} prepare";
              };
            };
          }
          // lib.mapAttrs' (
            name: volume:
            let
              prompted = passphraseBoot && volume.keyFile == null;
            in
            lib.nameValuePair (unlockName name) {
              description = "Unlock operator storage ${name}";
              requires =
                lib.optional (cfg.unlockMethod == "local-openbao") "openbao-local.service"
                ++ lib.optional (volume.keyFile != null) "sops-install-secrets.service";
              # Passphrase mode prompts during boot, before the login screen, one
              # container at a time so a shared passphrase is entered once. Key-file
              # volumes open afterwards without holding back the login screen.
              # Unanswered prompts must release the splash/login ordering on timeout.
              wantedBy = lib.optional (passphraseBoot && cfg.autoStartProtectedServices) "multi-user.target";
              wants = lib.optional (prompted && config.boot.plymouth.enable) "systemd-ask-password-plymouth.path";
              before = lib.optionals prompted [
                "display-manager.service"
                "plymouth-quit.service"
                "plymouth-quit-wait.service"
                # Its ExecStartPre stops the Plymouth agent, even while prompts wait.
                "systemd-ask-password-wall.service"
              ];
              after =
                lib.optional (cfg.unlockMethod == "local-openbao") "openbao-local.service"
                ++ lib.optional (prompted && config.boot.plymouth.enable) "systemd-ask-password-plymouth.path"
                ++ lib.optionals passphraseBoot [
                  "local-fs.target"
                  "swap.target"
                ]
                ++ lib.optionals passphraseBoot (
                  map (other: "${unlockName other}.service") (
                    if prompted then
                      builtins.filter (other: other < name) (builtins.attrNames promptVolumes)
                    else
                      builtins.attrNames promptVolumes
                  )
                )
                ++ lib.optional (volume.keyFile != null) "sops-install-secrets.service";
              path = migrationPath;
              unitConfig = {
                DefaultDependencies = false;
                RequiresMountsFor = volume.depends;
                # Include time queued behind another prompt or an unavailable disk.
                JobTimeoutSec = "120s";
              };
              serviceConfig = {
                Type = "oneshot";
                RemainAfterExit = false;
                UMask = "0077";
                TimeoutStartSec = "90s";
                TimeoutStopSec = "10s";
                LimitCORE = 0;
                LoadCredentialEncrypted = lib.optional (
                  cfg.unlockMethod == "local-openbao"
                ) "volume.unlock:${cfg.openbaoUnlockCredential}";
                ExecStartPre = lib.optionals (cfg.unlockMethod == "local-openbao") [
                  "${pkgs.python3}/bin/python ${../../../../lx_administration/secret_storage.py} --allow-runtime /run"
                  "${pkgs.python3}/bin/python ${../../../../lx_administration/storage/openbao_local.py} --seal ${
                    lib.attrByPath [ "luxnix" "openbao" "local" "seal" ] "tpm" config
                  } ${cfg.openbaoUnlockCredential}"
                ];
                ExecStart = "${migrationCommand} unlock ${lib.escapeShellArg name}";
              };
            }
          ) containerVolumes;

      };
    })
  ];
}
