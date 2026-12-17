# The inventory-backed host set is the only source of topology membership.
{ nixosConfigurations }:
let
  firstHost = builtins.head (builtins.attrValues nixosConfigurations);
in
{
  inherit (firstHost) pkgs;
  modules = [ { inherit nixosConfigurations; } ];
}
