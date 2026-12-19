#!/usr/bin/env python3
"""backup_downloads_lib.py — empty the downloads folder by the filing rules: each file is moved or deleted, never copied.

A rule is a regular expression over the file's path below the folder, and
the first that matches decides. A move's dest is a folder, in which {year}
and {month} are the file's own. A file no rule matches waits for the user and
is named, and so does one whose destination's volume is not mounted. A file
under a day old, or one still downloading, is left alone and not named.

Nothing is overwritten: a file already there with the same content makes the
new one a duplicate, which goes, and one with other content makes it take a
free name. Between disks the original goes only once the copy matches it.
One file's error is reported and the rest go on.

Usage:
    backup_downloads_lib.py --self-test

    from backup_downloads_lib import file_downloads
"""

from __future__ import annotations

import errno
import filecmp
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backup_setup_lib import Rule, chosen, locked  # noqa: E402

DAY = 86400
PARTIAL = (".part", ".crdownload", ".tmp", ".download")


@dataclass
class Filed:
    moved: int = 0
    deleted: int = 0
    waiting: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def settled(path: Path, now: float) -> bool:
    return path.suffix.lower() not in PARTIAL and now - path.stat().st_mtime >= DAY


def rule_for(rel: Path, rules: tuple[Rule, ...]) -> Rule | None:
    return next((r for r in rules if re.search(r.pattern, str(rel), re.IGNORECASE)), None)


def folder_for(rule: Rule, path: Path) -> Path:
    when = time.localtime(path.stat().st_mtime)
    return Path(rule.dest.format(year=time.strftime("%Y", when), month=time.strftime("%Y%m", when))).expanduser()


def same(a: Path, b: Path) -> bool:
    return filecmp.cmp(a, b, shallow=False)


def free(folder: Path, path: Path) -> Path | None:
    """The first name free in folder, or None when a file there already holds the same content."""
    target, n = folder / path.name, 1
    while target.exists():
        if same(path, target):
            return None
        n += 1
        target = folder / f"{path.stem} ({n}){path.suffix}"
    return target


def carry(path: Path, target: Path) -> None:
    """Copy path to another disk and delete it once the copy matches."""
    shutil.copy2(path, target)
    if not same(path, target):
        target.unlink()
        raise OSError(f"the copy of {path.name} differs")
    path.unlink()


def rename(path: Path, target: Path) -> None:
    try:
        path.rename(target)
    except OSError as stop:
        if stop.errno != errno.EXDEV:
            raise
        carry(path, target)


def move(path: Path, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    target = free(folder, path)
    if target is None:
        path.unlink()
    else:
        rename(path, target)


def file_one(rel: Path, path: Path, rule: Rule | None, volumes: list[str], filed: Filed) -> None:
    if rule is None:
        filed.waiting.append(str(rel))
    elif rule.action == "delete":
        path.unlink()
        filed.deleted += 1
    elif locked(folder_for(rule, path), volumes):
        filed.waiting.append(str(rel))
    else:
        move(path, folder_for(rule, path))
        filed.moved += 1


def prune(base: Path) -> None:
    """Remove the folders below base that filing left empty."""
    for d, _, _ in os.walk(base, topdown=False):
        if Path(d) != base and not os.listdir(d):
            os.rmdir(d)


def file_downloads(base: Path, rules: tuple[Rule, ...], volumes: list[str], now: float) -> Filed:
    filed = Filed()
    for rel in chosen(base):
        path = base / rel
        if path.is_symlink() or not settled(path, now):
            continue
        try:
            file_one(rel, path, rule_for(rel, rules), volumes, filed)
        except (OSError, re.error, KeyError) as stop:
            filed.errors.append(f"{rel}: {stop}")
    prune(base)
    return filed


# --------------------------------------------------------------- self-test


def self_test() -> int:
    import tempfile

    from tap import Tap, scratch

    t = Tap()
    with scratch():
        d = Path(tempfile.mkdtemp())
        self_test_filing(t, d)
        self_test_names(t, d)
    return t.end()


def self_test_file(path: Path, text: str, when: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.utime(path, (when, when))
    return path


def self_test_filing(t, d: Path) -> None:
    base, now = d / "Downloads", time.mktime((2026, 12, 18, 12, 0, 0, 0, 0, -1))
    then = time.mktime((2025, 3, 4, 12, 0, 0, 0, 0, -1))
    rules = (
        Rule(r"\.dmg$", "delete", ""),
        Rule(r"^tax", "move", f"{d}/Docs/{{year}}"),
        Rule(r"\.mp4$", "move", f"{d}/Pics/{{month}}__"),
        Rule(r"^work", "move", f"{d}/vault/docs"),
        Rule(r"^oops", "move", f"{d}/{{nope}}"),
    )
    for name in ("App.DMG", "tax.pdf", "sub/deep/v.mp4", "odd.txt", "work.pdf", "oops.txt", "tax.pdf.part"):
        self_test_file(base / name, name, then)
    self_test_file(base / "tax_new.pdf", "new", now - DAY + 1)
    self_test_file(base / "tax_day.pdf", "day", now - DAY)
    (base / "link").symlink_to("odd.txt")
    filed = file_downloads(base, rules, [str(d / "vault")], now)
    t.check((filed.moved, filed.deleted) == (3, 1), "each rule moves or deletes", str(filed))
    t.check((d / "Docs/2025/tax.pdf").read_text() == "tax.pdf", "{year} is the file's own")
    t.check((d / "Pics/202503__/v.mp4").exists() and not (base / "sub").exists(), "{month} too, and an emptied folder goes")
    t.check((d / "Docs/2026/tax_day.pdf").exists() and (base / "tax_new.pdf").exists(), "a file is left alone until it is a day old")
    t.check((base / "tax.pdf.part").exists() and (base / "link").is_symlink(), "so are a partial download and a link")
    t.check(filed.waiting == ["odd.txt", "work.pdf"], "one with no rule, or bound for a locked volume, waits", str(filed.waiting))
    t.check(len(filed.errors) == 1 and filed.errors[0].startswith("oops.txt"), "one file's error does not stop the rest", str(filed.errors))
    t.check(file_downloads(base, rules, [], now).moved == 1, "once the volume is open, the waiting one moves")
    (d / "none").mkdir()
    t.check(file_downloads(d / "none", rules, [], now) == Filed() and (d / "none").exists(), "an empty folder stays")


def self_test_names(t, d: Path) -> None:
    there = d / "there"
    self_test_file(there / "a.b.txt", "one", 1)
    move(self_test_file(d / "in/a.b.txt", "two", 1), there)
    move(self_test_file(d / "in/a.b.txt", "three", 1), there)
    got = {p.name: p.read_text() for p in there.iterdir()}
    t.check(got == {"a.b.txt": "one", "a.b (2).txt": "two", "a.b (3).txt": "three"}, "nothing is overwritten", str(got))
    again = self_test_file(d / "in/a.b.txt", "two", 1)
    move(again, there)
    t.check(not again.exists() and len(list(there.iterdir())) == 3, "the same content is a duplicate, and goes")
    carried = self_test_file(d / "in/c", "c", 5)
    carry(carried, there / "c")
    t.check((there / "c").read_text() == "c" and not carried.exists(), "a file carried to another disk leaves the first")
    self_test_disks(t, d)
    real, shutil.copy2 = shutil.copy2, lambda a, b: Path(b).write_text("broken")
    kept = self_test_file(d / "in/e", "e", 5)
    try:
        carry(kept, there / "e")
        said = "no refusal"
    except OSError as stop:
        said = str(stop)
    shutil.copy2 = real
    t.check(said == "the copy of e differs" and kept.exists() and not (there / "e").exists(), "unless the copy differs", said)


def self_test_disks(t, d: Path) -> None:
    def refuse(code):
        def call(*_):
            raise OSError(code, "refused")

        return call

    real = Path.rename
    path, target = self_test_file(d / "in/x", "x", 5), d / "there/x"
    Path.rename = refuse(errno.EACCES)
    try:
        rename(path, target)
        said = "no refusal"
    except OSError as stop:
        said = str(stop.errno)
    Path.rename = refuse(errno.EXDEV)
    t.check(said == str(errno.EACCES) and path.exists(), "a refused move is an error, and the file stays", said)
    rename(path, target)
    Path.rename = real
    t.check(target.read_text() == "x" and not path.exists(), "a target on another disk gets a checked copy")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    print(__doc__.strip())
    sys.exit(0 if sys.argv[1:2] in (["-h"], ["--help"]) else 2)
