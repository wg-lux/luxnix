# Synthetic generations and loopback SSH only. No application or hardware claims.
{
  pkgs,
  release ? null,
}:
assert release == null || builtins.match "[0-9a-f]{64}" release.sha256 != null;
let
  verify = pkgs.lib.optionalString (release != null) "machine.succeed(verify_wheel)";
  startup = import ./startup_recovery_vm_test.nix {
    inherit pkgs;
    deferStart = true;
  };
  activate = ../../lx_administration/activation.py;
  capacity = pkgs.writeText "capacity.py" ''
    import runpy
    import sys

    switch = runpy.run_path("${../../lx_administration/safe_switch.py}")
    try:
        switch["check_capacity"](["-o", "StrictHostKeyChecking=yes", "127.0.0.1"], sys.argv[1])
    except switch["SafeSwitchError"] as error:
        sys.exit(str(error))
  '';
in
pkgs.testers.runNixOSTest {
  name = "lx-activation-recovery";
  nodes.machine = {
    imports = [ startup.nodes.machine ];
    virtualisation = {
      diskSize = 6144;
      useBootLoader = true;
      useEFIBoot = true;
      writableStore = true;
      writableStoreUseTmpfs = false;
    };
    # Grow the auto-sized UEFI image to the disposable disk size above.
    boot.growPartition = true;
    boot.loader.systemd-boot.enable = true;
    boot.loader.efi.canTouchEfiVariables = true;
    environment.systemPackages = [ pkgs.python3 ];
    environment.etc."activation.py".source = activate;
    environment.etc."capacity.py".source = capacity;
    nix.enable = true;
    nix.settings.experimental-features = [ "nix-command" ];
    system.switch.enable = true;
    services.openssh = {
      enable = true;
      listenAddresses = [
        {
          addr = "127.0.0.1";
          port = 22;
        }
      ];
      settings.PasswordAuthentication = false;
    };
    specialisation = pkgs.lib.genAttrs [ "upgrade" "replacement" ] (name: {
      configuration.environment.etc = {
        "upgrade-marker".text = name;
      }
      // pkgs.lib.optionalAttrs (release != null && name == "replacement") {
        "lx-candidate.whl".source = release.wheel;
        "wheel-static-check.py".source =
          ../../modules/nixos/services/lx-annotate-local/scripts/wheel-static-check.py;
      };
    });
  };

  testScript = ''
    machine.wait_for_unit("multi-user.target")
    machine.wait_for_unit("growpart.service")
    machine.succeed("resize2fs $(findmnt -n -o SOURCE /)")
    machine.wait_for_unit("sshd.service")
    machine.succeed("mkdir -p -m700 /root/.ssh; ssh-keygen -q -t ed25519 -N \"\" -f /root/.ssh/id_ed25519")
    machine.succeed("cp /root/.ssh/id_ed25519.pub /root/.ssh/authorized_keys; "
                    "echo 127.0.0.1 $(cat /etc/ssh/ssh_host_ed25519_key.pub) > /root/.ssh/known_hosts")
    login = "timeout 20 ssh -n -o BatchMode=yes -o StrictHostKeyChecking=yes 127.0.0.1"
    old = machine.succeed("readlink -e /run/current-system").strip()
    new = machine.succeed(f"readlink -e {old}/specialisation/upgrade").strip()
    probe = f"${pkgs.python3}/bin/python ${capacity} {new}"
    helper = "${pkgs.python3}/bin/python ${activate}"
    profile = "/nix/var/nix/profiles/system"

    with subtest("refuse staging before capacity runs out and retain fresh access"):
        machine.succeed(probe, timeout=60)
        machine.succeed("fallocate -l $(($(df -B1 --output=avail / | tail -1) - 268435456)) /pressure")
        machine.succeed("install -o nobody -m600 /dev/null /unprivileged")
        assert "No space left" in machine.fail("LC_ALL=C runuser -u nobody -- fallocate -l 512M /unprivileged 2>&1")
        assert "recovery margin" in machine.fail(probe + " 2>&1", timeout=60)
        assert machine.succeed(login + " id -u").strip() == "0"
        machine.succeed("rm /pressure /unprivileged")
        machine.succeed(probe, timeout=60)

    def start(candidate):
        assert machine.succeed(f"nix build --offline --no-link --print-out-paths {candidate}").strip() == candidate
        ident = machine.succeed(f"{helper} start --system {candidate} --action switch --accept-data-rollback").strip()
        status = f"{helper} status --id {ident}"
        machine.wait_until_succeeds(f"{status} | grep awaiting-ack", timeout=120)
        for link in (profile, "/run/current-system"):
            machine.succeed(f"test $(readlink -e {link}) = {candidate}")
        machine.succeed(f"systemctl is-active luxnix-rollback-{ident}.timer")
        return ident, status

    with subtest("withhold acknowledgement and invoke the armed recovery service"):
        ident, status = start(new)
        machine.succeed("grep -x upgrade /etc/upgrade-marker")
        machine.succeed(f"systemctl start luxnix-rollback-{ident}.service")
        machine.succeed(f"{status} | grep rolled-back")
        machine.succeed(f"test ! -e /etc/upgrade-marker && test $(readlink -e {profile}) = {old}")
        machine.succeed(f"test $(readlink -e /run/current-system) = {old}")
        machine.shutdown()
        machine.start()
        machine.wait_for_unit("sshd.service")
        machine.succeed(f"test $(readlink -e /run/booted-system) = {old}")
        assert machine.succeed(login + " id -u").strip() == "0"

    ${pkgs.lib.optionalString (release != null) ''
      verify_wheel = (
          "echo '${release.sha256}  /etc/lx-candidate.whl' | sha256sum -c - && "
          "python3 /etc/wheel-static-check.py --wheel /etc/lx-candidate.whl --require-central-paths "
          "--require-runtime-commands load-base-data watch export-frames import-sap"
      )
      machine.succeed("test ! -e /etc/lx-candidate.whl")
    ''}
    with subtest("acknowledge a replacement release through a fresh login"):
        machine.fail(f"{helper} start --system {new} --action switch --accept-data-rollback")
        replacement = machine.succeed(f"readlink -e {old}/specialisation/replacement").strip()
        ident, status = start(replacement)
        ${verify}
        machine.succeed(f"{login} {helper} ack --id {ident}")
        machine.succeed(f"{status} | grep accepted")
        machine.fail(f"systemctl is-active luxnix-rollback-{ident}.timer")
        machine.shutdown()
        machine.start()
        machine.wait_for_unit("sshd.service")
        machine.succeed(f"test $(readlink -e /run/booted-system) = {replacement}")
        machine.succeed(login + " grep -x replacement /etc/upgrade-marker")
        ${verify}

    machine.succeed("systemctl start lx-annotate-start-retry.timer")
    ${startup.testScript}
  '';
}
