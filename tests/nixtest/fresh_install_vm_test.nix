# Exercise the shipped CLI on disposable disks through UEFI boot and PAM login.
{
  pkgs,
  disko,
  repoRoot,
  multidisk ? false,
  isoNixpkgs ? null,
  # Two mirrored data disks declared through luxnix.storage.arrays.
  array ? false,
}:
let
  inherit (pkgs) lib;
  uuid = "12345678-1234-1234-1234-123456789012";
  device = "/dev/disk/by-id/virtio-fresh-target";
  python = pkgs.python312.withPackages (p: [
    p.pexpect
    p.pyyaml
    p.cryptography
  ]);
  hash = pkgs.runCommand "fresh-test-hash" { nativeBuildInputs = [ pkgs.openssl ]; } ''
    printf 'vm-password' | openssl passwd -6 -stdin > "$out"
  '';
  # Serials of every data disk; the array variant mirrors two of them.
  dataSerials = lib.optional (multidisk || array) "fresh-data" ++ lib.optional array "fresh-data-2";
  diskPath = serial: "/dev/disk/by-id/virtio-${serial}";
  secondary = dataSerials != [ ];
  eraseSuffix = lib.concatMapStrings (serial: " ${serial}") dataSerials;
  secondaryDevice = if array then "/dev/md/data" else "/dev/disk/by-partlabel/disk-data-payload";
  arrays = lib.optionalAttrs array {
    data = {
      level = 1;
      members = map diskPath dataSerials;
      subvolumes.application = "/var/lib/lx-annotate";
    };
  };
  layout =
    (import ../../systems/x86_64-linux/encrypted-layout.nix {
      inherit lib;
      config.luxnix.storage = {
        inherit arrays;
        operatorUnlocked = {
          enable = true;
          layout = "boot-luks";
        };
      };
    })
      {
        disko.devices.disk =
          (lib.optionalAttrs multidisk {
            data = {
              type = "disk";
              device = "/dev/disk/by-id/virtio-fresh-data";
              content = {
                type = "gpt";
                partitions.payload = {
                  size = "100%";
                  content = {
                    type = "btrfs";
                    subvolumes.application.mountpoint = "/var/lib/lx-annotate";
                  };
                };
              };
            };
          })
          // {
            system = {
              type = "disk";
              inherit device;
              content = {
                type = "gpt";
                partitions = {
                  ESP = {
                    size = "256M";
                    type = "EF00";
                    content = {
                      type = "filesystem";
                      format = "vfat";
                      mountpoint = "/boot";
                    };
                  };
                  root = {
                    size = "100%";
                    content = {
                      type = "btrfs";
                      subvolumes.root.mountpoint = "/";
                    };
                  };
                };
              };
            };
          };
      };
  target = import (pkgs.path + "/nixos/lib/eval-config.nix") {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      disko.nixosModules.disko
      layout
      ../../modules/nixos/luxnix/storage-arrays
      {
        options.luxnix.storage.operatorUnlocked = lib.mkOption { type = lib.types.attrs; };
      }
      ({ modulesPath, ... }: {
        luxnix.storage = {
          inherit arrays;
          operatorUnlocked = {
            enable = true;
            layout = "boot-luks";
          };
        };
        imports = [
          (modulesPath + "/testing/test-instrumentation.nix")
          (modulesPath + "/profiles/qemu-guest.nix")
        ];
        documentation.enable = false;
        networking.hostName = "fresh-test";
        services.openssh = {
          enable = true;
          openFirewall = false;
          settings.PasswordAuthentication = false;
        };
        system.stateVersion = "26.05";
        boot = {
          loader.systemd-boot.enable = true;
          loader.efi.canTouchEfiVariables = false;
          initrd.systemd.enable = true;
          kernelParams = [ "console=ttyS0" ];
        };
        environment.etc = lib.mkIf secondary {
          crypttab.text = "luxnix-app-storage ${secondaryDevice} /etc/luks-keys/luxnix-app-storage.key luks\n";
        };
        users.mutableUsers = false;
        users.users.admin = {
          isNormalUser = true;
          extraGroups = [ "wheel" ];
          hashedPasswordFile = "/etc/credentials/admin";
          openssh.authorizedKeys.keys = [
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGVwaGVtZXJhbC12bS10ZXN0LWtleS1ub3QtcmVhbCE= vm-test"
          ];
        };
        environment.systemPackages = [
          pkgs.pamtester
          pkgs.cryptsetup
          python
        ];
      })
    ];
  };
  c = target.config;
  plan = {
    spec = {
      schema_version = 1;
      host = "fresh-test";
      checkout = "/reviewed-release";
      hardware_uuid = uuid;
      installation = "fresh";
      source_retention = "new-disks";
      disks = [
        {
          path = device;
          serial = "fresh-target";
          size_bytes = 8589934592;
        }
      ]
      ++ map (serial: {
        path = diskPath serial;
        inherit serial;
        size_bytes = 2147483648;
      }) dataSerials;
    };
    source = {
      revision = "disposable-vm-fixture";
      lock_sha256 = "vm-fixture";
    };
    config = {
      disks = builtins.mapAttrs (_: d: d.device) c.disko.devices.disk;
      closure = toString c.system.build.toplevel;
      mounts = builtins.mapAttrs (_: m: { inherit (m) device fsType options; }) c.fileSystems;
      crypttab = c.environment.etc.crypttab.text or "";
      secure_boot = false;
      remote_unlock.enable = false;
      in_place = {
        root_fs_type = "btrfs";
        arrays = builtins.attrNames arrays;
        array_members = builtins.mapAttrs (_: a: { inherit (a) level members; }) arrays;
        other_encrypted = lib.optional secondary "luxnix-app-storage";
        secondary = lib.optionals secondary [
          {
            name = "luxnix-app-storage";
            device = secondaryDevice;
            fs_type = "btrfs";
          }
        ];
      };
      admin = {
        name = "admin";
        normal = true;
        wheel = true;
        hash_file = "/etc/credentials/admin";
        source = null;
        keys = c.users.users.admin.openssh.authorizedKeys.keys;
      };
      secret_contract = {
        vault_server = false;
        openbao = false;
        items = [
          { path = "/etc/credentials/admin"; }
          { path = "/etc/provisioning"; }
        ];
      };
    };
  };
  bundle = import ../../lx_administration/storage/fresh-installer.nix {
    inherit pkgs plan isoNixpkgs;
    source = repoRoot;
    inherit (c.system.build) diskoScript;
    closure = c.system.build.toplevel;
    disks = c.disko.devices.disk;
    arrays = c.disko.devices.mdadm;
  };
  interact = pkgs.writeText "fresh-install-interact.py" ''
    import json, os, signal, time
    from pathlib import Path
    import pexpect
    command = "${bundle}/bin/luxnix-install --state /custody/state --credentials /custody/credentials --apply"
    journal = Path("/custody/state/fresh-install.json")
    def record():
        return json.loads(journal.read_text()) if journal.exists() else {}
    def wait_stage(child, stage):
        until = time.monotonic() + 600
        while time.monotonic() < until:
            if record().get("status") == stage:
                return
            try:
                child.read_nonblocking(65536, timeout=.01)
            except pexpect.TIMEOUT:
                pass
        raise AssertionError("did not reach " + stage)
    child = pexpect.spawn(command, encoding="utf-8", timeout=600)
    child.expect("Admin password for this host")
    child.sendline("vm-password")
    child.expect("to authorize this installation:")
    child.sendline("ERASE fresh-test fresh-target${eraseSuffix}")
    for _ in range(${if secondary then "2" else "1"}):
        child.expect("Enter password for .*:")
        child.sendline("vm-disk-password")
        child.expect("again to be safe:")
        child.sendline("vm-disk-password")
    wait_stage(child, "storage-ready")
    original_mounts = record()["mounts"]
    child.kill(signal.SIGKILL)
    child.close()
    # The actual resume CLI preserves any credentials already published.
    # Keep the installer child alive when its controlling process is killed.
    child = pexpect.spawn(command + " --resume", encoding="utf-8", timeout=600, ignore_sighup=True)
    child.expect("Admin password for this host")
    child.sendline("vm-password")
    child.expect("to authorize this installation:")
    child.sendline("RESUME fresh-test fresh-target${eraseSuffix}")
    ${lib.optionalString secondary ''
      child.expect("Existing disk passphrase for luxnix-app-storage:")
      child.sendline("vm-disk-password")
    ''}
    wait_stage(child, "installing")
    until = time.monotonic() + 10
    installer = None
    while time.monotonic() < until:
        children = Path(f"/proc/{child.pid}/task/{child.pid}/children").read_text().split()
        if children:
            installer = int(children[0])
            break
        time.sleep(.005)
    assert installer, "nixos-install child was not observed"
    os.kill(installer, signal.SIGSTOP)
    child.kill(signal.SIGKILL)
    child.close()
    # Orphaning a stopped process group can continue it; stop it again now
    # that the controller is gone, while ignoring the terminal hangup.
    os.kill(installer, signal.SIGSTOP)
    import subprocess
    refused = subprocess.run(command.split() + ["--resume"], capture_output=True, text=True)
    assert refused.returncode != 0
    assert "Another installer operation is active" in refused.stderr, refused.stderr
    os.kill(installer, signal.SIGCONT)
    subprocess.run(["timeout", "180", "flock", "/run/lock/luxnix-boot-install.lock", "true"], check=True)
    before = Path("/mnt/etc/credentials/admin").stat()
    child = pexpect.spawn(command + " --resume", encoding="utf-8", timeout=600)
    child.expect("Admin password for this host")
    child.sendline("vm-password")
    child.expect("to authorize this installation:")
    child.sendline("RESUME fresh-test fresh-target${eraseSuffix}")
    child.expect("cold-boot acceptance is still pending")
    child.expect(pexpect.EOF)
    child.close()
    assert child.exitstatus == 0
    after = Path("/mnt/etc/credentials/admin").stat()
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)
    assert record()["mounts"] == original_mounts
  '';
  # Allow a standalone image build with the same disposable device identities.
  finish = if isoNixpkgs == null then pkgs.testers.runNixOSTest else _: bundle;
in
finish {
  name = "fresh-encrypted-install${lib.optionalString multidisk "-multidisk"}${lib.optionalString array "-array"}";
  nodes.machine = {
    documentation.enable = false;
    virtualisation = {
      diskImage = null;
      memorySize = 1536;
      qemu.options = [ "-uuid ${uuid}" ];
      emptyDiskImages = [
        {
          size = 8192;
          driveConfig.deviceExtraOpts.serial = "fresh-target";
        }
        {
          size = 128;
          driveConfig.deviceExtraOpts.serial = "fresh-custody";
        }
      ]
      ++ map (serial: {
        size = 2048;
        driveConfig.deviceExtraOpts.serial = serial;
      }) dataSerials;
    };
    boot.swraid = lib.mkIf array {
      enable = true;
      mdadmConf = "PROGRAM ${pkgs.coreutils}/bin/true";
    };
    environment.systemPackages = [
      bundle
      python
      pkgs.cryptsetup
      pkgs.e2fsprogs
    ];
  };
  testScript = ''
    import shlex
    machine.start()
    machine.wait_for_unit("multi-user.target")
    machine.succeed("printf custody | cryptsetup luksFormat --batch-mode --key-file - /dev/disk/by-id/virtio-fresh-custody")
    machine.succeed("printf custody | cryptsetup open --key-file - /dev/disk/by-id/virtio-fresh-custody custody")
    machine.succeed("mkfs.ext4 /dev/mapper/custody; mkdir -p /custody; mount /dev/mapper/custody /custody; chmod 700 /custody")
    machine.succeed("mkdir -p /custody/credentials/etc/credentials; chmod -R 700 /custody/credentials")
    machine.succeed("install -m 600 ${hash} /custody/credentials/etc/credentials/admin")
    machine.succeed("mkdir -m 700 /custody/credentials/etc/provisioning")
    machine.succeed("python -c \"from pathlib import Path; p=Path('/custody/credentials/etc/provisioning'); [(p/str(i)).write_bytes(b'fixture-key') for i in range(64)]; [f.chmod(0o600) for f in p.iterdir()]\"")
    machine.succeed("${python}/bin/python ${interact}", timeout=900)
    machine.succeed("cryptsetup status cryptroot | grep LUKS2")
    machine.succeed("test -s /mnt/etc/credentials/admin")
    machine.fail("${bundle}/bin/luxnix-install --state /custody/state --credentials /custody/credentials --apply")
    machine.succeed("sync")
    machine.shutdown()
    original = machine
    base = shlex.split("${pkgs.qemu_test}/bin/qemu-system-x86_64 -enable-kvm -nic none -m 1024") + [
      "-drive", f"file={original.state_dir}/empty0.qcow2,if=none,id=root",
      "-device", "virtio-blk-pci,drive=root,serial=fresh-target",
      "-drive", "if=pflash,format=raw,unit=0,readonly=on,file=${pkgs.OVMF.firmware}",
      "-drive", "if=pflash,format=raw,unit=1,readonly=on,file=${pkgs.OVMF.variables}",
    ]
    def boot_installed(name, disks):
        command = list(base)
        for index, (image, serial) in enumerate(disks):
            command += ["-drive", f"file={image},if=none,id=data{index}",
                        "-device", f"virtio-blk-pci,drive=data{index},serial={serial}"]
        vm = create_machine(start_command=shlex.join(command), name=name)
        driver.machines_qemu.append(vm)
        vm.start()
        vm.wait_for_console_text("[Pp]assphrase")
        vm.send_chars("vm-disk-password\n")
        vm.wait_for_unit("multi-user.target")
        return vm

    serials = ${builtins.toJSON dataSerials}
    data = [(f"{original.state_dir}/empty{index + 2}.qcow2", serial) for index, serial in enumerate(serials)]
    booted = boot_installed("installed", data)
    booted.succeed("cryptsetup status cryptroot | grep LUKS2")
    booted.succeed("test $(hostname) = fresh-test")
    booted.succeed("grep -Eq '^[0-9a-f]{32}$' /etc/machine-id")
    booted.succeed("nix-store --check-validity $(readlink -f /run/current-system)")
    booted.wait_for_unit("sshd.service")
    booted.succeed("ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub >/dev/null")
    ${lib.optionalString secondary ''
      booted.succeed("cryptsetup status luxnix-app-storage | grep LUKS2")
      booted.succeed("findmnt -no SOURCE /var/lib/lx-annotate | grep luxnix-app-storage")
    ''}
    booted.succeed("printf 'vm-password\\n' | pamtester login admin authenticate")
    ${lib.optionalString array ''
      import subprocess
      md = "/sys/block/$(basename $(readlink -e /dev/md/data))/md"
      booted.succeed(f"grep -x raid1 {md}/level; grep -x 2 {md}/raid_disks")
      booted.succeed("cryptsetup isLuks --type luks2 /dev/md/data")
      booted.succeed("mdadm --wait /dev/md/data || true")
      booted.succeed(f"grep -x 0 {md}/degraded")
      booted.succeed("systemctl start luxnix-array-scrub-data.service")
      booted.succeed("echo preserved > /var/lib/lx-annotate/marker; sync")
      booted.shutdown()

      # One disk disappears: the host still boots, serves the data and reports it.
      degraded = boot_installed("degraded", data[:1])
      degraded.wait_until_succeeds("grep -x preserved /var/lib/lx-annotate/marker", timeout=180)
      degraded.succeed(f"grep -x 1 {md}/degraded")
      degraded.wait_until_succeeds("journalctl -t luxnix-array -p crit | grep 'event=DegradedArray array=/dev/md'", timeout=120)
      degraded.fail("systemctl start luxnix-array-scrub-data.service")
      degraded.shutdown()

      # Replace it with a blank disk, using the commands from docs/storage-arrays.md.
      spare = f"{original.state_dir}/spare.qcow2"
      subprocess.run(["${pkgs.qemu_test}/bin/qemu-img", "create", "-f", "qcow2", spare, "2048M"], check=True)
      repaired = boot_installed("repaired", [data[0], (spare, "fresh-spare")])
      repaired.wait_until_succeeds("grep -x preserved /var/lib/lx-annotate/marker", timeout=180)
      repaired.succeed("sgdisk --new=1:0:0 --typecode=1:FD00 --change-name=1:array-data-2 /dev/disk/by-id/virtio-fresh-spare")
      repaired.succeed("udevadm settle; mdadm --manage /dev/md/data --add /dev/disk/by-partlabel/array-data-2")
      repaired.succeed("mdadm --wait /dev/md/data || true")
      repaired.succeed(f"grep -x 0 {md}/degraded")
      repaired.succeed("systemctl start luxnix-array-scrub-data.service")
    ''}
  '';
}
