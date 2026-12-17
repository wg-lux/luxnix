{ config, lib, ... }:
import ../fresh-layout.nix {
  inherit config lib;
  device = "/dev/disk/by-id/nvme-Lexar_SSD_NM6A1_512GB_NKS108Q006595P111D";
}
