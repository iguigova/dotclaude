#!/usr/bin/env python3
"""backup_pc_lib.py — the large folders of the machine's backup: only what changed goes to the PC, sessions compressed, old ones expired.

The PC answers through backup_receive.sh, the one command the backup's key
may run there. What to send is decided against its own list: a file goes when
the PC lacks it or holds another size or time, and the list is read again
after, so a file that did not arrive is a failure. Nothing is deleted on the
PC but an expired session. A name Windows refuses, or one that differs from
another only in case, is left out and named.

A session is its transcript `<id>.jsonl` and its folder `<id>/`, packed as
one `<id>.tar.zst` that carries the time of its newest file. expire() removes
a session from this machine only once the PC's archive has the checksum of
one packed now, and an archive from the PC only when the session is no longer
here.

Usage:
    backup_pc_lib.py --self-test

    from backup_pc_lib import Pc, expire, fetch, send_files, send_sessions, untar
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backup_setup_lib import Failed, Item, Skipped, chosen, matches, source, wanted  # noqa: E402

DAY = 86400
BATCH = 100
NO_ANSWER = 255  # ssh's own status when it cannot connect
REFUSED = re.compile(r'[<>:"|?*\\\x00-\x1f]|[. ](/|$)')
SESSION_ID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
SUFFIX = ".tar.zst"
TAR = ("tar", "--format=pax", "--pax-option=delete=atime,delete=ctime", "--sort=name", "--owner=0", "--group=0", "--numeric-owner")


# ------------------------------------------------------------------ the PC


@dataclass(frozen=True)
class Pc:
    command: tuple[str, ...]

    def ask(self, verb: str, root: str, data: bytes = b"") -> bytes:
        return self.answer(subprocess.run([*self.command, f"{verb} {root}"], input=data, capture_output=True))

    def answer(self, run: subprocess.CompletedProcess) -> bytes:
        why = run.stderr.decode(errors="replace").strip()[-300:]
        if run.returncode == NO_ANSWER:
            raise Skipped(f"the PC does not answer: {why}")
        if run.returncode:
            raise Failed(f"the PC refused: {why}")
        return run.stdout

    def listing(self, root: str) -> dict[str, tuple[int, int]]:
        """Each file the PC holds below root, to its size and time."""
        entries = (e.split(" ", 2) for e in self.ask("list", root).decode().split("\0") if e)
        return {name: (int(size), int(float(when))) for size, when, name in entries}

    def put(self, root: str, base: Path, names: list[str]) -> None:
        with tempfile.TemporaryFile() as listed:
            listed.write(joined(names))
            listed.seek(0)
            tar = subprocess.Popen([*TAR, "-C", str(base), "--null", "-T", "-", "-cf", "-"], stdin=listed, stdout=subprocess.PIPE)
            run = subprocess.run([*self.command, f"put {root}"], stdin=tar.stdout, capture_output=True)
            tar.stdout.close()
            packed = tar.wait()
        self.answer(run)
        if packed:
            raise Failed(f"tar exited {packed} packing {base}")

    def get(self, root: str, names: list[str], folder: Path) -> None:
        """Unpack the named files into folder as they arrive, since together they can be larger than memory."""
        with tempfile.TemporaryFile() as listed, tempfile.TemporaryFile() as said, open(os.devnull, "wb") as sink:
            listed.write(joined(names))
            listed.seek(0)
            asked = subprocess.Popen([*self.command, f"get {root}"], stdin=listed, stdout=subprocess.PIPE, stderr=said)
            try:
                untar(folder, f"what the PC sent of {root}", stdin=asked.stdout)
                # tar stops at the archive's end mark, and the PC still has the padding after it to send.
                shutil.copyfileobj(asked.stdout, sink)
            finally:
                asked.stdout.close()
                status = asked.wait()
                said.seek(0)
                self.answer(subprocess.CompletedProcess(asked.args, status, b"", said.read()))

    def sums(self, root: str, names: list[str]) -> dict[str, str]:
        entries = self.ask("sums", root, joined(names)).decode().split("\0")
        return {e[66:]: e[:64] for e in entries if e}


def joined(names: list[str]) -> bytes:
    return b"".join(os.fsencode(n) + b"\0" for n in names)


# ------------------------------------------------------------------- files


def refused(names: list[str]) -> list[str]:
    """The names the PC cannot hold beside the others."""
    seen: set[str] = set()
    out = []
    for name in names:
        if REFUSED.search(name) or name.lower() in seen:
            out.append(name)
        seen.add(name.lower())
    return out


def changed(base: Path, names: list[str], held: dict[str, tuple[int, int]]) -> list[str]:
    """The names whose size or time differs from the PC's, a second's rounding aside."""

    def differs(name: str) -> bool:
        stat, (size, when) = (base / name).stat(), held.get(name, (-1, 0))
        return size != stat.st_size or abs(when - int(stat.st_mtime)) > 1

    return [n for n in names if differs(n)]


def send_files(item: Item, volumes: list[str], pc: Pc) -> tuple[int, list[str]]:
    """Send the item's changed files; how many went, and the names left out."""
    base, root = source(item.source, volumes), f"{item.group}/{item.dest}"
    names = [str(rel) for rel in chosen(base, item.only, item.skip) if (base / rel).is_file()]
    if not names:
        raise Failed(f"{item.source} has nothing to back up")
    bad = refused(names)
    names = [n for n in names if n not in set(bad)]
    due = changed(base, names, pc.listing(root))
    if due:
        pc.put(root, base, due)
        missing = changed(base, due, pc.listing(root))
        if missing:
            raise Failed(f"{len(missing)} files did not arrive, such as {missing[0]}")
    return len(due), bad


# ---------------------------------------------------------------- sessions


def sessions(item: Item, base: Path) -> dict[str, list[Path]]:
    """Each session below base, by its path without a suffix, to the transcript and folder that hold it."""
    found: dict[str, list[Path]] = {}
    for path in sorted([*base.glob("*"), *base.glob("*/*")]):
        rel = path.relative_to(base)
        if SESSION_ID.match(path.name.removesuffix(".jsonl")) and wanted(rel, item.only, item.skip):
            found.setdefault(str(rel).removesuffix(".jsonl"), []).append(rel)
    return found


def newest(base: Path, members: list[Path]) -> int:
    below = (p for m in members for p in [base / m, *(base / m).rglob("*")])
    return max((int(p.lstat().st_mtime) for p in below if not p.is_dir()), default=0)


def pack(base: Path, members: list[Path], out: Path, when: int) -> None:
    """Pack members as out. A session still being written changes under tar, which exits 1 and is sent again next time."""
    out.parent.mkdir(exist_ok=True)
    with out.open("wb") as f:
        tar = subprocess.Popen(
            [*TAR, "--warning=no-file-changed", "-C", str(base), "-cf", "-", "--", *map(str, members)], stdout=subprocess.PIPE
        )
        squeezed = subprocess.run(["zstd", "-q", "-10", "--long=27", "-T2"], stdin=tar.stdout, stdout=f)
        tar.stdout.close()
    if tar.wait() > 1 or squeezed.returncode:
        raise Failed(f"packing {members[0]} failed")
    os.utime(out, (when, when))


def send_packed(base: Path, found: dict[str, list[Path]], times: dict[str, int], pc: Pc, root: str, keys: list[str], box: Path) -> None:
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda k: pack(base, found[k], box / f"{k}{SUFFIX}", times[k]), keys))
    pc.put(root, box, [f"{k}{SUFFIX}" for k in keys])


def send_sessions(item: Item, volumes: list[str], pc: Pc) -> int:
    """Send each session that changed since its archive was made; how many went."""
    base, root = source(item.source, volumes), f"{item.group}/{item.dest}"
    found, held = sessions(item, base), pc.listing(root)
    times = {k: newest(base, members) for k, members in found.items()}
    due = [k for k in found if held.get(f"{k}{SUFFIX}", (0, -1))[1] != times[k]]
    for at in range(0, len(due), BATCH):
        with tempfile.TemporaryDirectory() as box:
            send_packed(base, found, times, pc, root, due[at : at + BATCH], Path(box))
    return len(due)


def remove(base: Path, members: list[Path]) -> None:
    for path in (base / m for m in members):
        shutil.rmtree(path) if path.is_dir() else path.unlink()


def sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def expire_here(item: Item, base: Path, pc: Pc, root: str, before: float) -> tuple[int, int]:
    """Remove the sessions last touched before then whose fresh archive the PC proves it holds; removed, kept."""
    found = sessions(item, base)
    times = {k: newest(base, members) for k, members in found.items()}
    old = [k for k in found if times[k] < before]
    if not old:
        return 0, 0
    with tempfile.TemporaryDirectory() as box:
        send_packed(base, found, times, pc, root, old, Path(box))
        held = pc.sums(root, [f"{k}{SUFFIX}" for k in old])
        proven = [k for k in old if held.get(f"{k}{SUFFIX}") == sha(Path(box) / f"{k}{SUFFIX}")]
    for k in proven:
        remove(base, found[k])
    return len(proven), len(old) - len(proven)


def expire(item: Item, volumes: list[str], pc: Pc, now: float, here_days: int, pc_days: int) -> str:
    """Expire the item's sessions on both sides, and say what went."""
    base, root = source(item.source, volumes), f"{item.group}/{item.dest}"
    gone, kept = expire_here(item, base, pc, root, now - here_days * DAY)
    live = {f"{k}{SUFFIX}" for k in sessions(item, base)}
    old = [n for n, (_, when) in pc.listing(root).items() if when < now - pc_days * DAY and n not in live]
    if old:
        pc.ask("drop", root, joined(old))
    if kept:
        raise Failed(f"{kept} old sessions stay, since the PC's copy does not match")
    return f"{gone} removed here, {len(old)} on the PC"


# ----------------------------------------------------------------- restore


def untar(folder: Path, what: str, *flags: str, **given) -> None:
    """Unpack a tar, given as subprocess.run's stdin, into folder, readable by the user alone."""
    if subprocess.run(["tar", "-C", str(folder), *flags, "-xf", "-"], umask=0o077, **given).returncode:
        raise Failed(f"{what} does not unpack")


def unpack(archive: Path) -> None:
    opened = subprocess.Popen(["zstd", "-q", "-d", "--long=27", "-c", str(archive)], stdout=subprocess.PIPE)
    untar(archive.parent, archive.name, stdin=opened.stdout)
    opened.stdout.close()
    if opened.wait():
        raise Failed(f"{archive.name} is broken")
    archive.unlink()


def unpack_all(folder: Path, names: list[str]) -> None:
    """Unpack each archive where its project's folder was: an archive's members carry that folder themselves."""
    for name in names:
        top = folder / Path(name).name
        (folder / name).rename(top)
        unpack(top)


def fetch(item: Item, pc: Pc, folder: Path, only: tuple[str, ...] = ()) -> int:
    """Bring the item back from the PC into folder, sessions unpacked; how many files came."""
    root = f"{item.group}/{item.dest}"
    names = [n for n in pc.listing(root) if not only or matches(Path(n), only)]
    if not names:
        raise Failed(f"the PC holds nothing of {item.name} to restore")
    pc.get(root, names, folder)
    if item.handler == "sessions":
        unpack_all(folder, names)
    return len(names)


# --------------------------------------------------------------- self-test


def self_test() -> int:
    from tap import Tap, scratch

    t = Tap()
    with scratch():
        d = Path(tempfile.mkdtemp())
        pc = self_test_pc(d / "pc")
        self_test_answers(t)
        self_test_names(t)
        self_test_files(t, d, pc)
        self_test_sessions(t, d, pc)
        self_test_expiry(t, d, pc)
    return t.end()


def self_test_pc(box: Path) -> Pc:
    """A PC in a folder: the real receiver, asked as sshd asks it."""
    box.mkdir()
    shutil.copy(Path(__file__).with_name("backup_receive.sh"), box / "r.sh")
    return Pc(("bash", "-c", f'SSH_ORIGINAL_COMMAND=$0 bash "{box}/r.sh"'))


def self_test_refusal(call) -> str:
    try:
        call()
    except (Failed, Skipped) as stop:
        return f"{type(stop).__name__}: {stop}"
    return "no refusal"


def self_test_answers(t) -> None:
    for status, kind in ((255, "Skipped"), (1, "Failed")):
        got = self_test_refusal(lambda: Pc(("bash", "-c", f"echo why >&2; exit {status}")).ask("list", "x"))
        t.check(got.startswith(kind) and got.endswith("why"), f"an answer of {status} is {kind}, with its reason", got)


def self_test_names(t) -> None:
    bad = ["a:b", "q?.txt", "dot./x", "end ", "end.", 'say "x"', "tab\t"]
    good = ["a b", "é“x”.pdf", ".hidden/x", "v1.2/y", "Z"]
    t.check(refused(bad + good) == bad, "the names Windows refuses are found, and no others", str(refused(bad + good)))
    t.check(refused(["A/x", "a/X", "a/y"]) == ["a/X"], "of two names that differ in case, the second is left out")


def self_test_files(t, d: Path, pc: Pc) -> None:
    src = d / "docs"
    (src / "sub").mkdir(parents=True)
    for name in ("-a.txt", "sub/b c.txt", "bad:name"):
        (src / name).write_text(name)
    (src / "dead").symlink_to("gone")
    item = Item("s", "docs", "personal", "files", str(src), "Docs")
    t.check(send_files(item, [], pc) == (2, ["bad:name"]), "the first run sends every file the PC can hold")
    t.check(send_files(item, [], pc) == (0, ["bad:name"]), "the second sends nothing")
    (src / "-a.txt").write_text("longer than it was")
    t.check(send_files(item, [], pc)[0] == 1, "a changed file goes, alone")
    stat = (src / "-a.txt").stat()
    held = {"-a.txt": (stat.st_size, int(stat.st_mtime) + 1)}
    t.check(changed(src, ["-a.txt"], held) == [], "a second's rounding is no change")
    t.check(changed(src, ["-a.txt"], {"-a.txt": (stat.st_size, int(stat.st_mtime) + 2)}) == ["-a.txt"], "two seconds are")
    (src / "-a.txt").unlink()
    (src / "sub/b c.txt").unlink()
    (src / "new").write_text("n")
    send_files(item, [], pc)
    t.check(set(pc.listing("personal/Docs")) == {"-a.txt", "sub/b c.txt", "new"}, "a file deleted here stays on the PC")
    (d / "back").mkdir()
    t.check(fetch(item, pc, d / "back", ("sub",)) == 1 and (d / "back/sub/b c.txt").read_text() == "sub/b c.txt", "a part is restored")
    t.check("holds nothing" in self_test_refusal(lambda: fetch(item, pc, d / "back", ("none",))), "nothing to restore is a failure")
    self_test_streams(t, d, item, pc)
    (d / "bare").mkdir()
    bare = Item("s", "b", "personal", "files", str(d / "bare"), "Docs")
    t.check("nothing to back up" in self_test_refusal(lambda: send_files(bare, [], pc)), "an empty folder is a failure")
    deaf = Pc(("bash", "-c", 'case "$0" in put*) cat >/dev/null ;; esac'))
    t.check("1 files did not arrive" in self_test_refusal(lambda: send_files(item, [], deaf)), "a file that did not arrive is a failure")
    t.check("tar exited" in self_test_refusal(lambda: pc.put("personal/Docs", src, ["vanished"])), "a file tar cannot read is a failure")


def self_test_streams(t, d: Path, item: Item, pc: Pc) -> None:
    """A PC that sends the end of its answer only once the start of it is on this disk."""
    back, real = d / "streamed", pc.command[2]
    back.mkdir()
    wait = f'for _ in $(seq 100); do [ -e "{back}/-a.txt" ] && exec cat; sleep 0.05; done; exit 1'
    slow = Pc(("bash", "-c", f'case "$0" in get*) {real} | {{ head -c 10240; {wait}; }} ;; *) {real} ;; esac'))
    got = self_test_refusal(lambda: fetch(item, slow, back))
    t.check(got == "no refusal" and len(list(back.rglob("*.*"))) == 2, "a restore is written as it arrives, never held whole", got)
    cut = Pc(("bash", "-c", f'case "$0" in get*) echo why >&2; exit 255 ;; *) {real} ;; esac'))
    t.check(self_test_refusal(lambda: fetch(item, cut, back)).endswith("answer: why"), "a PC lost during a restore is named as the cause")


def self_test_id(n: int) -> str:
    return f"{n:08d}-0000-4000-8000-000000000000"


def self_test_base(d: Path) -> Path:
    base = d / "projects"
    for key in (f"p/{self_test_id(1)}", f"p/{self_test_id(2)}", f"w/{self_test_id(3)}"):
        (base / key).parent.mkdir(parents=True, exist_ok=True)
        (base / f"{key}.jsonl").write_text(f"{key}\n" * 50)
    (base / f"p/{self_test_id(1)}/subagents").mkdir(parents=True)
    (base / f"p/{self_test_id(1)}/subagents/agent-a.jsonl").write_text("sub\n")
    (base / "p/memory").mkdir()
    (base / "p/memory/fact.md").write_text("in its repo\n")
    return base


def self_test_sessions(t, d: Path, pc: Pc) -> None:
    base = self_test_base(d)
    item = Item("s", "mine", "personal", "sessions", str(base), "sessions", (), ("w",))
    t.check(send_sessions(item, [], pc) == 2, "each session goes as one archive, a skipped project's does not")
    names = sorted(pc.listing("personal/sessions"))
    t.check(names == [f"p/{self_test_id(n)}.tar.zst" for n in (1, 2)], "an archive is named by its project and id", str(names))
    t.check(send_sessions(item, [], pc) == 0, "an unchanged session is not sent again")
    agent = base / f"p/{self_test_id(1)}/subagents/agent-a.jsonl"
    os.utime(agent, (agent.stat().st_mtime + 60,) * 2)
    t.check(send_sessions(item, [], pc) == 1, "a change in a session's folder sends it again")
    back = d / "sessions_back"
    back.mkdir()
    t.check(fetch(item, pc, back) == 2, "sessions are restored")
    same = [(base / f).read_bytes() == (back / f).read_bytes() for f in (f"p/{self_test_id(2)}.jsonl", str(agent.relative_to(base)))]
    t.check(same == [True, True] and not list(back.rglob("*.zst")), "each as it was, unpacked", str(list(back.rglob("*"))))
    self_test_broken(t, d, base)
    gone = self_test_refusal(lambda: pack(base, [Path("no")], d / "x.zst", 0))
    t.check("failed" in gone, "a session tar cannot read is a failure", gone)


def self_test_broken(t, d: Path, base: Path) -> None:
    global TAR
    whole, cut = d / "whole.tar.zst", d / "cut.tar.zst"
    pack(base, [Path(f"p/{self_test_id(2)}.jsonl")], whole, 5)
    t.check(int(whole.stat().st_mtime) == 5, "an archive carries the time it is given")
    cut.write_bytes(whole.read_bytes()[:-4])
    t.check("cut.tar.zst is broken" in self_test_refusal(lambda: unpack(cut)) and cut.exists(), "an archive cut short is a failure, and stays")
    t.check("x does not unpack" in self_test_refusal(lambda: untar(d, "x", input=b"no tar" * 200)), "so is what is no tar")
    real, TAR = TAR, ("bash", "-c", "echo packed; exit 1")
    changed_under_tar = self_test_refusal(lambda: pack(base, [Path("p")], d / "live.zst", 5))
    TAR = ("bash", "-c", "exit 2")
    unread = self_test_refusal(lambda: pack(base, [Path("p")], d / "dead.zst", 5))
    TAR = real
    t.check(changed_under_tar == "no refusal", "a session written while it is packed is packed", changed_under_tar)
    t.check("packing p failed" in unread, "one tar cannot read is a failure", unread)
    t.check(Pc.__dataclass_params__.frozen, "a PC's command cannot be changed")


def self_test_expiry(t, d: Path, pc: Pc) -> None:
    base, now = d / "projects", 2_000_000_000.0
    item = Item("s", "mine", "personal", "sessions", str(base), "sessions", (), ("w",))
    ages = {1: 10, 2: 11}
    for n, days in ages.items():
        for path in [base / f"p/{self_test_id(n)}.jsonl", *(base / f"p/{self_test_id(n)}").rglob("*.jsonl")]:
            os.utime(path, (now - days * DAY,) * 2)
    liar = Pc(("bash", "-c", f'case "$0" in sums*) printf "%064d *p/{self_test_id(2)}.tar.zst\\0" 0 ;; *) {pc.command[2]} ;; esac'))
    got = self_test_refusal(lambda: expire(item, [], liar, now, 10, 400))
    here = (base / f"p/{self_test_id(2)}.jsonl").exists()
    t.check("1 old sessions stay" in got and here, "a session whose copy does not match stays", got)
    t.check(expire(item, [], pc, now, 10, 400) == "1 removed here, 0 on the PC", "past its days, a proven one goes; at them, it stays")
    left = sorted(p.name for p in (base / "p").iterdir())
    t.check(left == [self_test_id(1), f"{self_test_id(1)}.jsonl", "memory"], "only the old session went", str(left))
    t.check(expire(item, [], pc, now, 10, 11) == "0 removed here, 0 on the PC", "an archive at its days stays on the PC")
    t.check(expire(item, [], pc, now, 10, 9) == "0 removed here, 1 on the PC", "past them it goes, and a session still here keeps its own")
    t.check(list(pc.listing("personal/sessions")) == [f"p/{self_test_id(1)}.tar.zst"], "the other archive is left")
    t.check(expire(item, [], pc, now, 9, 400) == "1 removed here, 0 on the PC", "a session's folder goes with it")
    t.check([p.name for p in (base / "p").iterdir()] == ["memory"], "and what is no session is never touched")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    print(__doc__.strip())
    sys.exit(0 if sys.argv[1:2] in (["-h"], ["--help"]) else 2)
