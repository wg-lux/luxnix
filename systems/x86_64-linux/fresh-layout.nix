# Fresh UEFI machines only. The shared policy wraps root and declared arrays.
{
  config,
  lib,
  device,
}:
(import ./encrypted-layout.nix { inherit config lib; }) {
  disko.devices.disk.system = {
    type = "disk";
    inherit device;
    content = {
      type = "gpt";
      partitions = {
        ESP = {
          priority = 1;
          size = "1G";
          type = "EF00";
          content = {
            type = "filesystem";
            format = "vfat";
            mountpoint = "/boot";
            mountOptions = [ "umask=0077" ];
          };
        };
        root = {
          size = "100%";
          content = {
            type = "btrfs";
            subvolumes =
              lib.mapAttrs
                (name: mountpoint: {
                  inherit mountpoint;
                  mountOptions = [
                    "subvol=${name}"
                    "compress=zstd"
                    "noatime"
                  ];
                })
                {
                  root = "/";
                  home = "/home";
                  nix = "/nix";
                  persist = "/persist";
                  log = "/var/log";
                };
          };
        };
      };
    };
  };
  fileSystems."/persist".neededForBoot = true;
  fileSystems."/var/log".neededForBoot = true;

  # This layout has no disk swap and no "nixos" label: compressed RAM swap only,
  # and no hibernation resume device (a stale one blocks boot waiting for it).
  zramSwap = {
    enable = true;
    memoryPercent = 20;
    priority = 100;
  };
  luxnix.generic-settings.linux.resumeDevice = lib.mkForce "";
}
