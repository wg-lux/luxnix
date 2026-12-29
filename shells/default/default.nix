{
  pkgs,
  inputs,
  ...
}:
pkgs.mkShell {
  NIX_CONFIG = "extra-experimental-features = nix-command flakes";

  packages = with pkgs; [
    nh
    inputs.nixos-anywhere.packages.${pkgs.stdenv.hostPlatform.system}.nixos-anywhere
    # An environment, not the bare package: that one exports PYTHONPATH and makes
    # nixpkgs' older Python libraries win over the versions locked in uv.lock.
    (python312.withPackages (ps: [ ps.mkdocs-material ]))
    deploy-rs

    statix
    deadnix
    alejandra
    nixfmt
    flake-checker
    home-manager
    # CI must not depend on a runner-global Python dependency manager.
    uv
    jq
    openssl
    git
    sops
    ssh-to-age
    gnupg
    age
  ];
}
