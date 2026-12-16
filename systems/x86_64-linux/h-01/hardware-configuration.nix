# Hetzner cloud VM (QEMU/KVM). Imported through host_imports in
# ansible/inventory/host_vars/h-01.yml.
{ lib, modulesPath, ... }:
{
  imports = [
    (modulesPath + "/profiles/qemu-guest.nix")
  ];

  networking.useDHCP = lib.mkDefault true;
}
