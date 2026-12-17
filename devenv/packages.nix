{ pkgs, uvPackage, ... }:
with pkgs;
[
  # Build tools required by Python packages with native extensions.
  stdenv.cc.cc
  cmake
  pkg-config
  protobuf

  # Commands used by repository workflows and Devenv tasks.
  uvPackage
  jq
  git
  secretspec
  nixd
  nixfmt
  deadnix
  statix
  flake-checker
  openssh
  openssl
  sops
  tesseract
  # Hard-reloads the lx-annotate tunnel browser window (scripts/lx-annotate-tunnel.py).
  xdotool
  # Encrypted host backup on the recovery drive (lx_administration/storage/host_backup.py).
  rsync
  e2fsprogs
  util-linux
  # Controller-held fleet Secure Boot keys (lx_administration/secure_boot.py).
  age
  sbctl
  sbsigntool

  # Shared libraries required by Python and media tooling at runtime.
  libglvnd
  glib
  libxcb
  zlib
]
