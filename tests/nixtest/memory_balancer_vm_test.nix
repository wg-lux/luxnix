{ pkgs }:
pkgs.testers.runNixOSTest {
  name = "memory-balancer";
  nodes.machine = {
    imports = [ ../../modules/nixos/services/memory-balancer ];
    virtualisation.memorySize = 1024;
    services.luxnix.memoryBalancer = {
      enable = true;
      services = [ "batch" ];
    };
    systemd.services.batch = {
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        ExecStart = "${pkgs.coreutils}/bin/sleep infinity";
        MemoryHigh = "128M";
        MemoryMax = "192M";
      };
    };
  };
  testScript = ''
    daemon = "luxnix-memory-balancer.service"
    group = "/sys/fs/cgroup/system.slice/system-luxwork.slice"
    high = f"{group}/memory.high"
    machine.wait_for_unit(daemon)
    machine.wait_for_unit("batch.service")
    machine.succeed(f"test $(cat {group}/batch.service/memory.high) = {128 << 20}")
    machine.succeed(f"test $(cat {group}/batch.service/memory.max) = {192 << 20}")
    machine.succeed(f"test $(cat {group}/memory.max) = max")
    machine.wait_until_succeeds(f"journalctl -u {daemon} | grep 'memory.high='", timeout=30)
    before = int(machine.succeed(f"cat {high}"))

    # Allocate outside the slice, without exhausting the guest or host.
    machine.succeed("systemd-run --unit=ram-probe ${pkgs.python3}/bin/python3 -c "
                    "'import time; block = bytearray(160 << 20); time.sleep(90)'")
    machine.wait_until_succeeds(f"test $(cat {high}) -lt {before - (64 << 20)}", timeout=30)
    low = int(machine.succeed(f"cat {high}"))
    machine.succeed("systemctl stop ram-probe.service")
    machine.wait_until_succeeds(f"test $(cat {high}) -gt {low + (64 << 20)}", timeout=30)
    machine.succeed(f"test $(systemctl show {daemon} -P NRestarts) = 0")
    machine.succeed(f"systemctl stop {daemon}")
    machine.succeed(f"test $(cat {high}) -gt {before}")
    machine.succeed("systemctl is-active batch.service")
  '';
}
