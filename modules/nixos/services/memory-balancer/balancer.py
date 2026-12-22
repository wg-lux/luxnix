"""Adapt one systemd slice's memory.high without touching individual jobs."""

import os
from pathlib import Path
import signal
import sys
import time
from typing import NamedTuple


class Sample(NamedTuple):
    total: int
    available: int
    swap_tight: bool
    full: float | None


def sample(proc: Path) -> Sample:
    fields = {}
    for line in (proc / "meminfo").read_text().splitlines():
        name, _, value = line.partition(":")
        if name in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
            amount, unit = value.split()
            if unit != "kB" or name in fields or not amount.isdecimal():
                raise ValueError(f"invalid {name} reading")
            fields[name] = int(amount) * 1024
    total, available = fields["MemTotal"], fields["MemAvailable"]
    swap, free = fields["SwapTotal"], fields["SwapFree"]
    if not total or available > total or free > swap:
        raise ValueError("inconsistent /proc/meminfo")

    try:
        pressure = (proc / "pressure/memory").read_text()
    except FileNotFoundError:  # Kernel without PSI support
        full = None
    else:
        line = next(line for line in pressure.splitlines() if line.startswith("full "))
        full = float(dict(pair.split("=") for pair in line.split()[1:])["avg10"])
        if not 0 <= full <= 100:
            raise ValueError("invalid memory PSI")
    return Sample(total, available, free * 10 < swap, full)


def working_set(group: Path) -> int:
    # MemAvailable already credits reclaimable cache. Approximate the slice's
    # working set without counting its cold file pages a second time.
    current = int((group / "memory.current").read_text())
    stats = dict(line.split() for line in (group / "memory.stat").read_text().splitlines())
    inactive = int(stats["inactive_file"])
    if min(current, inactive) < 0:
        raise ValueError("negative slice counter")
    return max(0, current - inactive)  # Counters are sampled separately.


def budget(host: Sample, used: int, reserve: int, previous: int, rising: int) -> tuple[int, int]:
    """Return a byte limit and the number of consecutive samples permitting growth."""
    step = host.total // 20
    floor = min(256 << 20, host.total // 4)
    if host.swap_tight or (host.full is not None and host.full >= 2):
        reserve += step
    target = max(floor, min(host.total, used + host.available) - reserve)
    if target <= previous:
        return target, 0
    # Exceeding memory.high is possible. Don't reward overshoot during pressure.
    if host.available <= reserve or target - previous < min(64 << 20, host.total // 100):
        return previous, 0
    rising += 1
    if rising < 3:
        return previous, rising
    return min(target, previous + step), rising


def set_high(fd: int, limit: int) -> None:
    value = str(limit).encode()
    if os.pwrite(fd, value, 0) != len(value):
        raise OSError("short write to memory.high")


def run(group: Path, percent: int) -> None:
    if os.getenv("LISTEN_FDS") != "1" or os.getenv("LISTEN_FDNAMES") != "memory.high":
        raise RuntimeError("expected only the systemd memory.high descriptor")
    fd = 3
    os.set_blocking(fd, False)  # Charge reclaim work to the allocating workload.
    rising = 0
    baseline = None
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while True:
            host = sample(Path("/proc"))
            reserve = host.total * percent // 100
            baseline = host.total - reserve
            used = working_set(group)
            high = os.pread(fd, 64, 0).strip()
            previous = host.total if high == b"max" else int(high)
            limit, rising = budget(host, used, reserve, previous, rising)
            limit -= limit % os.sysconf("SC_PAGE_SIZE")
            if limit != previous:
                set_high(fd, limit)
                print(f"{host} used={used} memory.high={limit}", flush=True)
            time.sleep(2)
    except SystemExit:
        if baseline is not None:
            set_high(fd, baseline)
        raise


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]))
