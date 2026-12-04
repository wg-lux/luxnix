{
  nixpkgs,
  system,
  recoverTool,
}:
{
  publicKey,
  keymap ? "us",
  serialConsole ? false,
}:
let
  terminal = if serialConsole then "ttyS0" else "tty1";
  # Comments supplied with the public key never become allowed-signers fields.
  key = builtins.match "ssh-ed25519 ([A-Za-z0-9+/=]+)( [^\n\r]*)?\n?" publicKey;
  os = nixpkgs.lib.nixosSystem {
    inherit system;
    modules = [
      "${nixpkgs}/nixos/modules/installer/netboot/netboot.nix"
      "${nixpkgs}/nixos/modules/profiles/minimal.nix"
      (
        { pkgs, ... }:
        let
          signers = pkgs.writeText "recovery-signers" "recovery ssh-ed25519 ${builtins.elemAt key 0}\n";
        in
        {
          system.stateVersion = "26.05";
          networking = {
            hostName = "luxnix-recovery";
            useDHCP = false;
            useNetworkd = false;
          };
          services.openssh.enable = false;
          users = {
            mutableUsers = false;
            # Suppress the normal login-path assertion. The locked root account
            # can only be reached through the dedicated challenge service.
            allowNoPasswordLogin = true;
            users.root.hashedPassword = "!";
          };
          services.getty.autologinUser = null;
          console.keyMap = keymap;
          boot = {
            initrd.systemd = {
              enable = true;
              emergencyAccess = false;
            };
            initrd.availableKernelModules = [
              "nvme"
              "vmd"
              "ahci"
              "xhci_pci"
              "usb_storage"
              "uas"
              "usbhid"
              "virtio_blk"
            ];
            kernelParams = [ "nomodeset" ] ++ nixpkgs.lib.optional serialConsole "console=ttyS0,115200";
          };
          environment.systemPackages = [
            (recoverTool pkgs)
            pkgs.cryptsetup
            pkgs.btrfs-progs
          ];
          systemd.services = {
            "getty@tty1".enable = false;
            "serial-getty@ttyS0".enable = false;
            luxnix-recovery-console = {
              description = "Authenticated LuxNix recovery console";
              wantedBy = [ "multi-user.target" ];
              after = [ "systemd-vconsole-setup.service" ];
              path = [
                pkgs.coreutils
                pkgs.openssh
              ];
              serviceConfig = {
                TTYPath = "/dev/${terminal}";
                TTYReset = true;
                StandardInput = "tty";
                StandardOutput = "tty";
                StandardError = "tty";
                Restart = "always";
                RestartSec = 2;
              };
              script = ''
                set -eu
                umask 077
                challenge="luxnix-recovery-$(cat /proc/sys/kernel/random/uuid)"
                printf 'Sign this challenge with the dedicated recovery key:\n%s\n' "$challenge"
                printf 'Paste the base64 signature and press Enter: '
                IFS= read -r signature
                file=$(mktemp /run/luxnix-recovery-signature.XXXXXXXX)
                trap 'rm -f -- "$file"' EXIT
                printf '%s' "$signature" | base64 --decode > "$file" || exit 1
                printf '%s' "$challenge" | ssh-keygen -Y verify \
                  -f ${signers} -I recovery -n luxnix-recovery -s "$file" || exit 1
                rm -f -- "$file"
                export PATH="/run/current-system/sw/bin:$PATH"
                exec ${pkgs.bashInteractive}/bin/bash --noprofile --norc -i
              '';
            };
          };
        }
      )
    ];
  };
  inherit (os) pkgs config;
  options = "init=${config.system.build.toplevel}/init ${toString config.boot.kernelParams}";
in
assert nixpkgs.lib.assertMsg (
  key != null
) "Supply one dedicated Ed25519 public key for local recovery.";
pkgs.runCommand "luxnix-local-recovery" { } ''
  mkdir "$out"
  ln -s ${config.system.build.kernel}/${config.system.boot.loader.kernelFile} "$out/kernel"
  ln -s ${config.system.build.netbootRamdisk}/initrd "$out/initrd"
  printf '%s\n' ${nixpkgs.lib.escapeShellArg options} > "$out/kernel-params"
''
