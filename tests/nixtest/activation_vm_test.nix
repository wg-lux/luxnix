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
    boot = {
      growPartition = true;
      loader.systemd-boot.enable = true;
      loader.efi.canTouchEfiVariables = true;
    };
    environment = {
      systemPackages = [ pkgs.python3 ];
      etc = {
        "activation.py".source = activate;
        "capacity.py".source = capacity;
        "luxnix/wheel-recovery".source = pkgs.writeShellScript "guest-wheel-recovery" ''
          exec ${pkgs.util-linux}/bin/runuser -u nobody -- ${pkgs.bash}/bin/bash \
            ${../../modules/nixos/services/lx-annotate-local/scripts/wheel-recovery.sh} \
            /srv/lx /srv/lx/.venv "$@"
        '';
      };
    };
    systemd.services = {
      lx-annotate-wheel-runtime.script = "test -x /srv/lx/.venv/bin/python";
      lx-annotate.script = pkgs.lib.mkAfter ''
        if test -x /srv/lx/.venv/bin/python; then
          /srv/lx/.venv/bin/python
        fi
      '';
      # Inject errors only in the disposable guest, after the candidate switch.
      lx-annotate-acceptance = {
        serviceConfig.Type = "oneshot";
        script = ''
          if ! grep -qsx replacement /etc/upgrade-marker; then
            echo candidate > /srv/lx/.wheel-install.sha256
            if test ! -e /etc/upgrade-marker; then
              cp ${pkgs.coreutils}/bin/false /srv/lx/.venv/bin/python
            fi
          fi
          systemctl restart lx-annotate.service
          systemctl is-active --quiet lx-annotate.service
          grep -qx replacement /etc/upgrade-marker
          grep -Eq '^[a-f0-9]{64}$' /srv/lx/.wheel-install.sha256
        '';
        path = [ pkgs.systemd ];
      };
    };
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

    machine.succeed("systemctl stop " + timer)
    machine.succeed("mkdir -p /srv/lx/.venv/bin; cp ${pkgs.coreutils}/bin/true /srv/lx/.venv/bin/python; "
                    "printf '%064d\\n' 0 > /srv/lx/.wheel-install.sha256; chown -R nobody /srv/lx")
    for candidate, failure in [(new, "validation"), (old, "startup")]:
        with subtest(f"restore wheel and service after {failure} failure"):
            ident = machine.succeed(f"{helper} start --system {candidate} --action switch --accept-data-rollback --annotate").strip()
            machine.wait_until_succeeds(f"{helper} status --id {ident} | grep rolled-back", timeout=180)
            record = machine.succeed(f"cat /var/lib/luxnix-activation/{ident}.json")
            assert '"wheel_recovery": "restored"' in record and '"rollback_units": "started"' in record
            failed = f"/srv/lx/.venv.rollback-{ident}/failed/bin/python"
            (machine.fail if failure == "startup" else machine.succeed)(failed)
            machine.succeed("systemctl is-active lx-annotate.service", "/srv/lx/.venv/bin/python")
            for link in (profile, "/run/current-system"):
                machine.succeed(f"test $(readlink -e {link}) = {replacement}")
            machine.succeed(login + " grep -x replacement /etc/upgrade-marker")
  '';
}
