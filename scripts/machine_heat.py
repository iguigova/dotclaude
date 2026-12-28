#!/usr/bin/env python3
"""machine_heat.py — this machine's heat, CPU and memory, and which processes use them.

Watches the machine for a few seconds, then prints the CPU in use by the
kernel's own count, how much of it no process alive at the end accounts for,
the CPU package's temperature, the fans, the throttling, the memory and the
swap. Then the busiest processes, each with its share of a core during the
watch, its share over its whole life, its age and what started it, and the
processes that hold the most memory. Under those, one line per finding:

  spin      a process that held SPIN_SHARE% of a core or more during the watch
            and over a life of SPIN_AGE seconds or more: stuck, or a long job
  hot       the package reached HOT_C
  throttle  the CPU slowed itself to cool down during the watch
  fan       a fan read 0 rpm in FAN_SAMPLES or more samples, one a second,
            taken with the package at FAN_HOT_C or above; a shorter reading
            is a fan still starting
  memory    less than LOW_MEMORY% of memory is available

It changes nothing and kills nothing. A process that ends during the watch is
not named. Its CPU is in the total and in the "unnamed" line, which also holds
the kernel's interrupts and this script's own use. Memory that processes share
counts in full for each, so their figures add up to more than is used. A sensor this machine does not
have reads "no reading", and no finding is drawn from it.

Exit 0 no finding, 1 at least one, 2 usage.

Usage:
  machine_heat.py [--seconds N]     watch for N seconds, default 10
  machine_heat.py --self-test
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stray_sweep import COMMAND_WIDTH, Proc, read_procs  # noqa: E402

SPIN_SHARE = 80
SPIN_AGE = 600
HOT_C = 90
FAN_HOT_C = 80
FAN_SAMPLES = 5
LOW_MEMORY = 10
LISTED = 5
GIB = 1024**3
CPU_CHIPS = ("coretemp", "k10temp")
THROTTLES = "devices/system/cpu/cpu0/thermal_throttle/package_throttle_count"
NO_READING = "no reading"


class Sample(NamedTuple):
    temp: float | None
    fans: tuple[int, ...]


class Busy(NamedTuple):
    proc: Proc
    share: float
    parent: str


class Holder(NamedTuple):
    proc: Proc
    gib: float


class Memory(NamedTuple):
    """The machine's memory, in GiB."""

    total: float
    available: float
    swap_total: float
    swap_free: float


class Watch(NamedTuple):
    samples: list[Sample]
    throttles: tuple[int | None, int | None]
    busy: list[Busy]
    holders: list[Holder]
    memory: Memory
    cores: float


# ---------------------------------------------------------------- sensors


def number(path: Path) -> int | None:
    try:
        return int(path.read_text())
    except (OSError, ValueError):
        return None


def chips(sys_root: Path) -> list[tuple[str, Path]]:
    """Each sensor chip's name and folder, by name."""
    folders = sys_root.glob("class/hwmon/hwmon*")
    return sorted(((d / "name").read_text().strip(), d) for d in folders)


def package_temp(sys_root: Path) -> float | None:
    for name, folder in chips(sys_root):
        if name in CPU_CHIPS and (milli := number(folder / "temp1_input")) is not None:
            return milli / 1000
    return None


def fan_speeds(sys_root: Path) -> tuple[int, ...]:
    """The fans of the first chip that reads any: two drivers can report the same fans."""
    for _, folder in chips(sys_root):
        speeds = [number(f) for f in sorted(folder.glob("fan*_input"))]
        if read := tuple(s for s in speeds if s is not None):
            return read
    return ()


def memory_in(meminfo: str) -> Memory:
    sizes = {line.split(":")[0]: int(line.split()[1]) * 1024 / GIB for line in meminfo.splitlines()}
    return Memory(*(sizes[key] for key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")))


def available_share(m: Memory) -> float:
    """The percentage of memory a new process could still take."""
    return 100 * m.available / m.total


def cpu_seconds(stat: str, tick: int) -> float:
    """The CPU time every core has spent working since boot, from /proc/stat."""
    user, nice, system, _idle, _iowait, irq, softirq = map(int, stat.split()[1:8])
    return (user + nice + system + irq + softirq) / tick


def cpu_now() -> float:
    return cpu_seconds(Path("/proc/stat").read_text(), os.sysconf("SC_CLK_TCK"))


# ---------------------------------------------------------------- processes


def life_share(p: Proc) -> float:
    return 100 * p.cpu / max(p.age, 1)


def busiest(before: dict[int, Proc], after: dict[int, Proc], elapsed: float) -> list[Busy]:
    """Every process alive at the end, the one that used most of a core first."""

    def busy(p: Proc) -> Busy:
        used = p.cpu - (before[p.pid].cpu if p.pid in before else 0)
        return Busy(p, 100 * used / elapsed, getattr(after.get(p.ppid), "cmd", "?"))

    return sorted(map(busy, after.values()), key=lambda b: -b.share)


def resident(pid: int) -> int:
    """The bytes of memory a process holds; OSError when it has ended."""
    return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")


def largest(procs: dict[int, Proc], size=resident) -> list[Holder]:
    """Every process still alive, the one that holds the most memory first."""
    held = []
    for p in procs.values():
        try:
            held.append(Holder(p, size(p.pid) / GIB))
        except OSError:
            continue
    return sorted(held, key=lambda h: -h.gib)


# ---------------------------------------------------------------- watch


def sample(sys_root: Path, seconds: int, pause: float = 1) -> list[Sample]:
    samples = []
    for _ in range(seconds):
        time.sleep(pause)
        samples.append(Sample(package_temp(sys_root), fan_speeds(sys_root)))
    return samples


def watch(sys_root: Path, seconds: int) -> Watch:
    begun, worked = time.monotonic(), cpu_now()
    before, throttled = read_procs(), number(sys_root / THROTTLES)
    samples = sample(sys_root, seconds)
    after, elapsed, used = read_procs(), time.monotonic() - begun, cpu_now() - worked
    after.pop(os.getpid())
    return Watch(
        samples=samples,
        throttles=(throttled, number(sys_root / THROTTLES)),
        busy=busiest(before, after, elapsed),
        holders=largest(after),
        memory=memory_in(Path("/proc/meminfo").read_text()),
        cores=used / elapsed,
    )


# ---------------------------------------------------------------- findings


def temps(w: Watch) -> list[float]:
    return [s.temp for s in w.samples if s.temp is not None]


def new_throttles(w: Watch) -> int:
    return 0 if None in w.throttles else w.throttles[1] - w.throttles[0]


def spinning(b: Busy) -> bool:
    return min(b.share, life_share(b.proc)) >= SPIN_SHARE and b.proc.age >= SPIN_AGE


def fan_stopped(s: Sample) -> bool:
    return s.temp is not None and s.temp >= FAN_HOT_C and 0 in s.fans


def findings(w: Watch) -> list[str]:
    stopped = sum(map(fan_stopped, w.samples))
    found = [f"spin      {b.proc.pid} has held a core for {age(b.proc.age)}" for b in w.busy if spinning(b)]
    if max(temps(w), default=0) >= HOT_C:
        found.append(f"hot       the CPU reached {max(temps(w)):.0f} °C")
    if new_throttles(w) > 0:
        found.append(f"throttle  the CPU slowed itself to cool down {new_throttles(w)} times during the watch")
    if stopped >= FAN_SAMPLES:
        found.append(f"fan       a fan read 0 rpm in {stopped} samples at {FAN_HOT_C} °C or above")
    if available_share(w.memory) < LOW_MEMORY:
        found.append(f"memory    {available_share(w.memory):.0f}% is available")
    return found


# ---------------------------------------------------------------- report


def age(seconds: float) -> str:
    return f"{seconds / 3600:.1f}h" if seconds >= 3600 else f"{seconds / 60:.0f}m"


def span(values: list[float], unit: str) -> str:
    if not values:
        return NO_READING
    return f"{min(values):.0f} to {max(values):.0f} {unit}, {values[-1]:.0f} at the end"


def fan_lines(w: Watch) -> list[str]:
    """One line per fan, or one saying none was read."""
    by_fan = list(zip(*(s.fans for s in w.samples if s.fans)))
    return [f"fan {n}     {span(speeds, 'rpm')}" for n, speeds in enumerate(by_fan, 1)] or [f"fans      {NO_READING}"]


def throttle_line(w: Watch) -> str:
    if None in w.throttles:
        return f"throttle  {NO_READING}"
    return f"throttle  {new_throttles(w)} during the watch, {w.throttles[1]} since boot"


def busy_line(b: Busy) -> str:
    return (
        f"  {b.proc.pid:>7}  {b.share:4.0f}% now  {life_share(b.proc):4.0f}% over {age(b.proc.age):>6}"
        f"  {b.proc.cmd[:COMMAND_WIDTH]}  (started by {b.proc.ppid}: {b.parent[:COMMAND_WIDTH]})"
    )


def memory_line(m: Memory) -> str:
    return (
        f"memory    {m.total - m.available:.1f} of {m.total:.1f} GiB used, {available_share(m):.0f}% available;"
        f" swap {m.swap_total - m.swap_free:.1f} of {m.swap_total:.1f} GiB"
    )


def holder_line(h: Holder) -> str:
    return f"  {h.proc.pid:>7}  {h.gib:4.1f} GiB  {h.proc.cmd[:COMMAND_WIDTH]}"


def unnamed(w: Watch) -> float:
    """The cores in use that no process alive at the end accounts for."""
    return max(0.0, w.cores - sum(b.share for b in w.busy) / 100)


def report(w: Watch, cores: int) -> str:
    lines = [
        f"cpu       {100 * w.cores / cores:.0f}% in use, {w.cores:.1f} of {cores} cores",
        f"unnamed   {unnamed(w):.1f} cores, by processes that ended during the watch or by the kernel",
        f"heat      {span(temps(w), '°C')}",
        *fan_lines(w),
        throttle_line(w),
        memory_line(w.memory),
        "busiest, as a share of one core",
        *map(busy_line, w.busy[:LISTED]),
        "holding the most memory",
        *map(holder_line, w.holders[:LISTED]),
        "findings",
        *(f"  {line}" for line in findings(w) or ["none"]),
    ]
    return "\n".join(lines)


def seconds_of(argv: list[str]) -> int:
    """The length of the watch; argparse exits 2 on anything else."""
    parser = argparse.ArgumentParser(prog="machine_heat.py", usage="machine_heat.py [--seconds N]")
    parser.add_argument("--seconds", type=int, default=10)
    seconds = parser.parse_args(argv).seconds
    if seconds < 1:
        parser.error("--seconds is 1 or more")
    return seconds


def main(argv: list[str]) -> int:
    w = watch(Path("/sys"), seconds_of(argv))
    print(report(w, os.cpu_count()))
    return 1 if findings(w) else 0


# ---------------------------------------------------------------- self-test


def self_test() -> int:
    from tap import Tap, scratch

    t = Tap()
    with scratch() as d:
        self_test_sensors(t, Path(d))
    self_test_busiest(t)
    self_test_largest(t)
    self_test_findings(t)
    self_test_report(t)
    self_test_cli(t)
    return t.end()


def self_test_proc(pid=7, cpu=600.0, age=600.0, cmd="loop", ppid=1) -> Proc:
    return Proc(pid, ppid, pid, 1000, "R", "/s", cpu, age, cmd)


def self_test_watch(temp=50.0, fans=(1800,), samples=1, throttles=(5, 5), busy=(), available=50.0) -> Watch:
    return Watch([Sample(temp, fans)] * samples, throttles, list(busy), [], Memory(100, available, 8, 8), 1.0)


def self_test_sensors(t, root: Path) -> None:
    t.check(package_temp(root) is None and fan_speeds(root) == (), "a machine with no sensors has no reading")
    files = {
        "hwmon0/name": "nvme", "hwmon0/temp1_input": "28000",
        "hwmon1/name": "dell_smm", "hwmon1/fan1_input": "9",
        "hwmon2/name": "coretemp", "hwmon2/temp1_input": "77500",
        "hwmon3/name": "dell_ddv", "hwmon3/fan1_input": "0", "hwmon3/fan2_input": "1825", "hwmon3/fan3_input": "",
    }
    for name, text in files.items():
        path = root / "class/hwmon" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")
    t.check(package_temp(root) == 77.5, "the temperature is the CPU chip's, in degrees", str(package_temp(root)))
    t.check(fan_speeds(root) == (0, 1825), "one chip's fans are read, a stopped one too and a failed read left out", str(fan_speeds(root)))
    t.check(sample(root, 3, 0) == [Sample(77.5, (0, 1825))] * 3, "a watch takes one sample a second")
    (root / "class/hwmon/hwmon2/temp1_input").unlink()
    t.check(package_temp(root) is None, "a CPU chip that cannot be read is no reading, never zero")
    kib = {"MemTotal": 32, "MemFree": 1, "MemAvailable": 8, "SwapTotal": 4, "SwapFree": 3}
    meminfo = "".join(f"{key}: {gib * 1024**2} kB\n" for key, gib in kib.items())
    t.check(memory_in(meminfo) == Memory(32, 8, 4, 3), "memory reads in GiB, what is available and not what is free", repr(memory_in(meminfo)))
    stat = "cpu  100 200 300 9000 8000 40 60 7 5 3\ncpu0 1 1 1 1 1 1 1 1 1 1\n"
    t.check(cpu_seconds(stat, 100) == 7, "the CPU's work is every core's, without idle, waiting or a guest's", str(cpu_seconds(stat, 100)))


def self_test_busiest(t) -> None:
    before = {1: self_test_proc(1, 10, 900, "init", 0), 7: self_test_proc(7, 100)}
    after = {1: self_test_proc(1, 11, 910, "init", 0), 7: self_test_proc(7, 109), 8: self_test_proc(8, 5, 5, "new", 99)}
    got = [(b.proc.pid, b.share, b.parent) for b in busiest(before, after, 10)]
    t.check(
        got == [(7, 90, "init"), (8, 50, "?"), (1, 10, "?")],
        "a share is of the watch alone, the busiest first, a process new in it counted from zero",
        repr(got),
    )


def self_test_largest(t) -> None:
    sizes = {1: GIB, 7: 3 * GIB}

    def size(pid: int) -> int:
        if pid not in sizes:
            raise ProcessLookupError
        return sizes[pid]

    got = [(h.proc.pid, h.gib) for h in largest({pid: self_test_proc(pid) for pid in (1, 7, 8)}, size)]
    t.check(got == [(7, 3), (1, 1)], "the largest holder comes first, and one that has ended is left out", repr(got))
    block = bytearray(64 * 1024**2)
    t.check(len(block) < resident(os.getpid()) < GIB, "a process's memory is read in bytes", str(resident(os.getpid())))


def self_test_kinds(w: Watch) -> list[str]:
    return [line.split()[0] for line in findings(w)]


def self_test_findings(t) -> None:
    def spins(share, cpu, age) -> bool:
        return self_test_kinds(self_test_watch(busy=[Busy(self_test_proc(cpu=cpu, age=age), share, "x")])) == ["spin"]

    t.check(spins(80, 480, 600), "a core held for the watch and for ten minutes is spinning")
    t.check(not spins(79, 600, 600), "one that let go during the watch is not")
    t.check(not spins(100, 479, 600), "one busy only now is not")
    t.check(not spins(100, 599, 599), "one younger than ten minutes is not")
    cases = (
        ("90 °C is hot", {"temp": 90.0}, ["hot"]),
        ("89 °C is not", {"temp": 89.0}, []),
        ("one throttle in the watch is a finding", {"throttles": (5, 6)}, ["throttle"]),
        ("throttling before the watch is not", {"throttles": (5, 5)}, []),
        ("an unread throttle count is no finding", {"throttles": (None, 6)}, []),
        ("a fan at 0 rpm for five samples at 80 °C is a finding", {"temp": 80.0, "fans": (0, 9), "samples": 5}, ["fan"]),
        ("a fan at 0 rpm for four is still starting", {"temp": 80.0, "fans": (0, 9), "samples": 4}, []),
        ("a fan at 0 rpm on a cool CPU is at rest", {"temp": 79.0, "fans": (0, 9), "samples": 5}, []),
        ("a turning fan is no finding", {"temp": 80.0, "fans": (1, 9), "samples": 5}, []),
        ("with no temperature a stopped fan is no finding", {"temp": None, "fans": (0,), "samples": 5}, []),
        ("9% of memory is low", {"available": 9.0}, ["memory"]),
        ("10% is not", {"available": 10.0}, []),
    )
    for name, given, want in cases:
        got = self_test_kinds(self_test_watch(**given))
        t.check(got == want, name, repr(got))


def self_test_report(t) -> None:
    busy = [Busy(self_test_proc(pid, 9000, 10000), 97, "agent") for pid in range(1, 7)]
    held = [Holder(b.proc, 2.5) for b in busy]
    samples = [Sample(83, (0, 1800)), Sample(None, ()), Sample(51, (9, 1700))]
    w = Watch(samples, (5, 8), busy, held, Memory(32, 8, 4, 3), 10.0)
    lines = report(w, 16).splitlines()
    want = [
        "cpu       62% in use, 10.0 of 16 cores",
        "unnamed   4.2 cores, by processes that ended during the watch or by the kernel",
        "heat      51 to 83 °C, 51 at the end",
        "fan 1     0 to 9 rpm, 9 at the end",
        "fan 2     1700 to 1800 rpm, 1700 at the end",
        "throttle  3 during the watch, 8 since boot",
        "memory    24.0 of 32.0 GiB used, 25% available; swap 1.0 of 4.0 GiB",
        "busiest, as a share of one core",
        "        1    97% now    90% over   2.8h  loop  (started by 1: agent)",
    ]
    t.check(lines[:9] == want, "the report names the CPU, the heat, the fans, the memory and who is busy", *lines)
    t.check(
        lines[13:15] == ["holding the most memory", "        1   2.5 GiB  loop"] and lines.index("findings") == 19,
        "and lists the five busiest and the five that hold the most",
        *lines,
    )
    t.check("  spin      6 has held a core for 2.8h" in lines, "a spinning process past the five is still a finding", *lines)
    calm = report(Watch([Sample(None, ())], (None, None), [], [], Memory(32, 8, 4, 3), 0.0), 16).splitlines()
    t.check(
        calm[2:5] == [f"heat      {NO_READING}", f"fans      {NO_READING}", f"throttle  {NO_READING}"] and calm[-1] == "  none",
        "what cannot be read says so",
        *calm,
    )
    t.check(unnamed(w._replace(cores=5.0)) == 0, "a total read a moment before its processes leaves nothing unnamed, never less")
    t.check((age(3599), age(3600)) == ("60m", "1.0h"), "an age reads in hours from one hour up")


def self_test_cli(t) -> None:
    import subprocess

    def run(*args):
        return subprocess.run([sys.executable, os.path.abspath(__file__), *args], capture_output=True, text=True)

    t.check((seconds_of([]), seconds_of(["--seconds", "1"])) == (10, 1), "the watch is ten seconds unless told")
    for bad in (["--seconds", "0"], ["--seconds", "x"], ["--nope"]):
        t.check(run(*bad).returncode == 2, f"{' '.join(bad)} is a usage error")
    live = run("--seconds", "1")
    found = live.stdout.splitlines()[-1:] != ["  none"]
    t.check(
        live.returncode == int(found) and live.stdout.startswith("cpu ") and "machine_heat.py --seconds" not in live.stdout,
        "a live watch exits 1 only with a finding, and leaves itself out",
        live.stdout, live.stderr,
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    if sys.argv[1:2] in (["-h"], ["--help"]):
        print(__doc__.strip())
        sys.exit(0)
    sys.exit(main(sys.argv[1:]))
