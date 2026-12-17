# Declared Linux MD arrays. systems/x86_64-linux/encrypted-layout.nix turns each
# declaration into member partitions, one array and one LUKS2 mapping; this module
# owns the options, their validation and the running host's monitoring.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.luxnix.storage.arrays;
  operator = config.luxnix.storage.operatorUnlocked;
  minimumMembers = {
    "1" = 2;
    "10" = 4;
  };
  diskDevices = lib.mapAttrsToList (_: d: d.device) (
    lib.attrByPath [ "disko" "devices" "disk" ] { } config
  );
  mountPoints = lib.concatMap (a: builtins.attrValues a.subvolumes) (builtins.attrValues cfg);
  reportEvent = pkgs.writeShellScript "luxnix-array-event" ''
    case "$1" in
      Fail | FailSpare | DegradedArray | DeviceDisappeared) priority=crit ;;
      *) priority=notice ;;
    esac
    exec ${pkgs.util-linux}/bin/logger --tag luxnix-array --priority "daemon.$priority" \
      "event=$1 array=$2 member=''${3:-none}"
  '';
  scrub = name: {
    description = "Compare all members of storage array ${name}";
    serviceConfig = {
      Type = "oneshot";
      IOSchedulingClass = "idle";
      Nice = 19;
    };
    path = [
      pkgs.coreutils
      pkgs.mdadm
    ];
    script = ''
      md=/sys/block/$(basename "$(readlink -e /dev/md/${name})")/md
      if [ "$(cat "$md/degraded")" != 0 ]; then
        echo "Array ${name} is degraded; replace the failed member before scrubbing" >&2
        exit 1
      fi
      if [ "$(cat "$md/sync_action")" != idle ]; then
        echo "Array ${name} is already synchronizing; scrub again later" >&2
        exit 1
      fi
      echo check > "$md/sync_action"
      # mdadm returns 1 if the check finished before it started waiting.
      mdadm --wait /dev/md/${name} || [ "$(cat "$md/sync_action")" = idle ]
      mismatches=$(cat "$md/mismatch_cnt")
      if [ "$mismatches" != 0 ]; then
        echo "Array ${name} members differ in $mismatches sectors; check the disks and the Btrfs scrub" >&2
        exit 1
      fi
    '';
  };
in
{
  options.luxnix.storage.arrays = lib.mkOption {
    default = { };
    description = ''
      Redundant data arrays, created by the fresh installer. Each array is one Linux MD
      device under one LUKS2 mapping with a Btrfs filesystem. Requires the boot-luks layout.
    '';
    example = {
      archive = {
        level = 1;
        members = [
          "/dev/disk/by-id/ata-first-disk"
          "/dev/disk/by-id/ata-second-disk"
        ];
        subvolumes.storage = "/archive";
      };
    };
    type = lib.types.attrsOf (
      lib.types.submodule {
        options = {
          level = lib.mkOption {
            type = lib.types.enum [
              1
              10
            ];
            default = 1;
            description = "RAID level: 1 mirrors every member, 10 stripes over mirrors.";
          };
          members = lib.mkOption {
            type = lib.types.listOf (lib.types.strMatching "/dev/disk/by-id/[A-Za-z0-9._:+@-]+");
            description = ''
              Whole disks by their stable by-id path. The list position names the member
              partition, so replace a failed disk at its own position.
            '';
          };
          subvolumes = lib.mkOption {
            type = lib.types.attrsOf (lib.types.strMatching "/[A-Za-z0-9._+@/-]+");
            description = "Btrfs subvolume names and their absolute mountpoints.";
          };
        };
      }
    );
  };

  config = lib.mkIf (cfg != { }) {
    assertions = [
      {
        assertion = operator.enable && operator.layout == "boot-luks";
        message = "luxnix.storage.arrays requires luxnix.storage.operatorUnlocked with the boot-luks layout.";
      }
      {
        assertion = lib.all (name: builtins.match "[a-z][a-z0-9-]{0,15}" name != null) (
          builtins.attrNames cfg
        );
        message = "Storage array names need 1 to 16 lowercase letters, digits or hyphens, starting with a letter.";
      }
      {
        assertion = lib.all (a: builtins.length a.members >= minimumMembers.${toString a.level}) (
          builtins.attrValues cfg
        );
        message = "A level 1 storage array needs at least two members, level 10 at least four.";
      }
      {
        assertion = lib.allUnique diskDevices;
        message = "Every disk may belong to only one storage array or host disk layout.";
      }
      {
        assertion = lib.all (a: a.subvolumes != { }) (builtins.attrValues cfg) && lib.allUnique mountPoints;
        message = "Every storage array needs at least one subvolume, and mountpoints must be unique.";
      }
      {
        assertion = lib.all (a: lib.all (member: builtins.elem member diskDevices) a.members) (
          builtins.attrValues cfg
        );
        message = "The host's disks.nix must apply ../encrypted-layout.nix to create declared storage arrays.";
      }
    ];

    # sgdisk prepares a replacement member; see docs/storage-arrays.md.
    environment.systemPackages = [ pkgs.gptfdisk ];

    # Events reach the journal; forwarding them to a person is the host's alerting concern.
    boot.swraid.mdadmConf = "PROGRAM ${reportEvent}";

    # With one Btrfs device a scrub detects corrupted data, but cannot repair it.
    services.btrfs.autoScrub = {
      enable = true;
      fileSystems = map (a: builtins.head (builtins.attrValues a.subvolumes)) (builtins.attrValues cfg);
    };

    systemd.services = lib.mapAttrs' (
      name: _: lib.nameValuePair "luxnix-array-scrub-${name}" (scrub name)
    ) cfg;
    systemd.timers = lib.mapAttrs' (
      name: _:
      lib.nameValuePair "luxnix-array-scrub-${name}" {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "monthly";
          RandomizedDelaySec = "6h";
          Persistent = true;
        };
      }
    ) cfg;
  };
}
