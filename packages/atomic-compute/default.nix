{ pkgs, lib, ... }:
let
  # Each reviewed source file builds a separate OCI rootfs. No dynamic code lookup.
  sources = builtins.readDir ./tasks;
  build =
    file: kind:
    let
      name = lib.removeSuffix ".rs" file;
    in
    assert kind == "regular" && builtins.match "[a-z][a-z0-9_]{0,62}[.]rs" file != null;
    lib.nameValuePair name (
      pkgs.runCommand "lx-rootfs-${name}"
        {
          nativeBuildInputs = [
            pkgs.rustc
            pkgs.stdenv.cc
          ];
        }
        ''
          cp ${./main.rs} main.rs
          cp ${./tasks + "/${file}"} task.rs
          rustc --edition=2021 --test main.rs -o tests
          ./tests
          mkdir -p "$out"/{dev,proc,sys,etc,run,tmp}
          ln -s /proc/mounts "$out/etc/mtab"
          touch "$out"/{etc/resolv.conf,etc/hostname,etc/hosts,run/.containerenv}
          rustc --edition=2021 -C opt-level=s -C strip=symbols -C target-feature=+crt-static -C relocation-model=static -C link-arg=-static -C link-arg=-no-pie \
            -L native=${pkgs.glibc.static}/lib main.rs -o "$out/process"
        ''
    );
in
pkgs.linkFarm "lx-atomic-compute" (lib.mapAttrs' build sources)
