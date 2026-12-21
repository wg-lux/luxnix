# Public release artifacts only; credentials are supplied from encrypted media at runtime.
{
  pkgs,
  source,
  plan,
  diskoScript,
  closure,
  isoNixpkgs ? null,
  disk ? null,
  disks ? {
    system = disk;
  },
  arrays ? { },
}:
let
  partitions = pkgs.lib.concatMap (d: builtins.attrValues d.content.partitions) (
    builtins.attrValues disks
  );
  # Array members stay raw; the one LUKS2 mapping covers the assembled array.
  isMember = p: p.content.type == "mdraid" && arrays ? ${p.content.name};
  isData =
    p:
    p.content.type == "luks"
    && !p.content.initrdUnlock
    &&
      p.content.extraFormatArgs == [
        "--type"
        "luks2"
      ]
    && builtins.elem p.content.content.type [
      "btrfs"
      "swap"
    ]
    && p.content.askPassword
    && p.content.passwordFile == null
    && p.content.keyFile == null
    && !(p.content.settings ? keyFile);
  isESP =
    p:
    p.type == "EF00"
    && p.content.type == "filesystem"
    && p.content.format == "vfat"
    && p.content.mountpoint == "/boot";
  isRoot =
    p:
    p.content.type == "luks"
    && p.content.name == "cryptroot"
    && p.content.initrdUnlock
    &&
      p.content.extraFormatArgs == [
        "--type"
        "luks2"
      ]
    && p.content.askPassword
    && p.content.passwordFile == null
    && p.content.keyFile == null
    && !(p.content.settings ? keyFile)
    && p.content.content.type == "btrfs";
  python = pkgs.python312.withPackages (p: [
    p.pyyaml
    p.cryptography
  ]);
  manifest = pkgs.writeText "fresh-install-plan.json" (
    builtins.toJSON (
      plan
      // {
        disko_script = diskoScript;
        partition_devices =
          map (p: p.device) partitions ++ map (name: "/dev/md/${name}") (builtins.attrNames arrays);
        config = plan.config // {
          closure = toString closure;
        };
      }
    )
  );
  bundle = pkgs.writeShellApplication {
    name = "luxnix-install";
    runtimeInputs = [
      python
      pkgs.nixos-install-tools
      pkgs.util-linux
      pkgs.cryptsetup
      pkgs.btrfs-progs
    ];
    text = ''
      export PYTHONPATH=${source}
      # The live store is writable; bytecode written next to store sources
      # corrupts those paths and fails later closure verification.
      export PYTHONDONTWRITEBYTECODE=1
      exec python -m lx_administration.storage.fresh_install --plan ${manifest} "$@"
    '';
  };
  revision = builtins.substring 0 12 plan.source.revision;
  label = "LuxNix ${plan.spec.host} ${revision}";
  live = isoNixpkgs.lib.nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      "${isoNixpkgs}/nixos/modules/installer/cd-dvd/installation-cd-minimal.nix"
      ({ lib, ... }: {
        boot.zfs.forceImportRoot = false;
        services.openssh.enable = false;
        environment.systemPackages = [ bundle ];
        isoImage.appendToMenuLabel = " ${label}";
        isoImage.squashfsCompression = "zstd -Xcompression-level 6";
        image.baseName = lib.mkForce "luxnix-${plan.spec.host}-${revision}";
        services.getty.helpLine = lib.mkForce ''
          ${label} | Local installation console. SSH disabled.
          Check UEFI boot and the physical disk serials. Keep /mnt empty.
          Start or resume at this console: sudo luxnix-install --guide
          Keep the original journal and encrypted credential media connected.
          No disks are erased without typed approval.
        '';
      })
    ];
  };
in
assert
  pkgs.lib.all (d: d.content.type == "gpt") (builtins.attrValues disks)
  && pkgs.lib.all (p: isESP p || isRoot p || isMember p || isData p) partitions
  && pkgs.lib.all isData (builtins.attrValues arrays)
  && builtins.length (builtins.filter isESP partitions) == 1
  && builtins.length (builtins.filter isRoot partitions) == 1;
if isoNixpkgs == null then bundle else live.config.system.build.isoImage
