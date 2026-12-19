# Exercise the shipped retry sweep. Counting consumers stand in for the clinical processes.
{
  pkgs,
  deferStart ? false,
}:
let
  inherit (pkgs) lib;
  worker = "lx-annotate-celery-pipeline-worker";
  consumers = [
    "lx-annotate"
    "lx-annotate-celery-beat"
    worker
  ];
  retry =
    import ../../modules/nixos/services/lx-annotate-local/subservices/lx-annotate-start-retry.nix
      {
        ctx = {
          inherit pkgs lib;
          cfg.hub.transferApi.enable = false;
          alwaysWorkerServiceUnits = [ "${worker}.service" ];
        };
      };
in
{
  name = "lx-startup-recovery";
  nodes.machine = {
    imports = [ retry ];
    virtualisation.emptyDiskImages = [ 256 ];
    environment.systemPackages = [
      pkgs.cryptsetup
      pkgs.e2fsprogs
    ];
    # The activation guest exercises these dependencies only after the final boot.
    systemd = {
      timers.lx-annotate-start-retry = {
        wantedBy = lib.mkIf deferStart (lib.mkForce [ ]);
        timerConfig = {
          OnBootSec = lib.mkForce "2s";
          OnUnitActiveSec = lib.mkForce "3s";
          RandomizedDelaySec = lib.mkForce "0";
          AccuracySec = "100ms";
        };
      };
      services = {
        lx-annotate-start-retry.postStart = "echo tick >> /run/ticks";
        lx-prerequisites = {
          # Accelerated sweeps can queue one job per consumer.
          startLimitIntervalSec = 0;
          serviceConfig = {
            Type = "oneshot";
            LoadCredential = "token:/run/delivery";
          };
          script = ''
            test "$(stat -c %s "$CREDENTIALS_DIRECTORY/token")" = 32
            echo checked >> /run/credentials-checked
            ${pkgs.util-linux}/bin/findmnt -rn --mountpoint /srv/lx --source /dev/mapper/lx
            ${pkgs.cryptsetup}/bin/cryptsetup status lx | grep -q LUKS2
          '';
        };
      }
      // lib.genAttrs consumers (name: {
        wantedBy = lib.optionals (!deferStart) [ "multi-user.target" ];
        requires = [ "lx-prerequisites.service" ];
        after = [ "lx-prerequisites.service" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
        };
        script = "echo started >> /run/${name}.starts";
      });
    };
  };

  testScript = ''
    machine.wait_for_unit("multi-user.target")
    timer = "lx-annotate-start-retry.timer"
    machine.wait_for_unit(timer)
    units = ${builtins.toJSON consumers}
    deliver = "umask 077; head -c 32 /dev/urandom > /run/token && mv /run/token /run/delivery"

    def check_starts(count, state):
        for unit in units:
            machine.succeed(f"test $(systemctl show -p ActiveState --value {unit}.service) = {state}")
            if count:
                machine.succeed(f"test $(wc -l < /run/{unit}.starts) = {count}")
            else:
                machine.succeed(f"test ! -e /run/{unit}.starts")

    def ticks():
        current = int(machine.succeed("wc -l < /run/ticks"))
        machine.wait_until_succeeds(f"test $(wc -l < /run/ticks) -ge {current + 3}", timeout=30)

    with subtest("credential alone cannot start consumers"):
        machine.succeed(deliver)
        machine.wait_until_succeeds("test -s /run/credentials-checked", timeout=30)
        ticks()
        check_starts(0, "inactive")

    with subtest("encrypted mount alone cannot start consumers"):
        machine.succeed("rm /run/delivery; mkdir /srv/lx; umask 077; head -c 32 /dev/urandom > /run/disk-key")
        machine.succeed("test $(blockdev --getsize64 /dev/vdb) = $((256 * 1024 * 1024))")
        machine.succeed("cryptsetup luksFormat --type luks2 --batch-mode --pbkdf pbkdf2 --key-file /run/disk-key /dev/vdb")
        machine.succeed("cryptsetup open --key-file /run/disk-key /dev/vdb lx")
        machine.succeed("mkfs.ext4 /dev/mapper/lx && mount /dev/mapper/lx /srv/lx")
        ticks()
        check_starts(0, "inactive")

    with subtest("late credential, deliberate maintenance and explicit recovery"):
        machine.succeed(deliver)
        ticks()
        check_starts(1, "active")
        machine.succeed("systemctl stop " + timer)
        machine.succeed("systemctl stop " + " ".join(units))
        machine.sleep(7)
        check_starts(1, "inactive")
        machine.succeed("systemctl start " + timer)
        ticks()
        check_starts(2, "active")
  '';
}
