# Hetzner cloud VM: a single virtio-scsi disk.
#
# This describes the disk as installed in April 2026 (server-migration branch):
# ESP, plain swap partition and a Btrfs root on the partition labelled
# nixos_root. The shared policy wraps the payload in LUKS2 for a fresh install;
# the running root is still plaintext and boots through plaintextRootBridge
# (host_vars/h-01.yml) until it is encrypted (wg-lux/luxnix#239). Partition
# labels must match the physical disk: the root-storage preflight resolves
# /dev/disk/by-partlabel/nixos_root.
{ config, lib, ... }:
(import ../encrypted-layout.nix { inherit config lib; }) {
  disko.devices = {
    disk = {
      main = {
        type = "disk";
        device = "/dev/sda";
        content = {
          type = "gpt";
          partitions = {
            ESP = {
              label = "boot";
              name = "ESP";
              size = "2G";
              type = "EF00";
              content = {
                type = "filesystem";
                format = "vfat";
                mountpoint = "/boot";
              };
            };
            swap = {
              label = "swap";
              name = "swap";
              size = "2G";
              type = "8200";
              content = {
                type = "swap";
              };
            };
            root_os = {
              label = "nixos_root";
              name = "root_os";
              size = "100%";
              content = {
                type = "btrfs";
                extraArgs = [
                  "-f"
                  "-L"
                  "nixos"
                ];
                subvolumes = {
                  "root" = {
                    mountpoint = "/";
                    mountOptions = [
                      "subvol=root"
                      "compress=zstd"
                      "noatime"
                    ];
                  };
                  "home" = {
                    mountpoint = "/home";
                    mountOptions = [
                      "subvol=home"
                      "compress=zstd"
                      "noatime"
                    ];
                  };
                  "nix" = {
                    mountpoint = "/nix";
                    mountOptions = [
                      "subvol=nix"
                      "compress=zstd"
                      "noatime"
                    ];
                  };
                  "persist" = {
                    mountpoint = "/persist";
                    mountOptions = [
                      "subvol=persist"
                      "compress=zstd"
                      "noatime"
                    ];
                  };
                  "log" = {
                    mountpoint = "/var/log";
                    mountOptions = [
                      "subvol=log"
                      "compress=zstd"
                      "noatime"
                    ];
                  };
                };
              };
            };
          };
        };
      };
    };
  };

  fileSystems."/persist".neededForBoot = true;
  fileSystems."/var/log".neededForBoot = true;

  # RAM-only compressed swap: h-01 has 3.7 GiB and Keycloak's JVM; the disk
  # swap partition stays unused while it is plaintext (#239).
  zramSwap = {
    enable = true;
    memoryPercent = 50;
    priority = 100;
  };
}
