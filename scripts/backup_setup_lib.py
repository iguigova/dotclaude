#!/usr/bin/env python3
"""backup_setup_lib.py — the setup of the machine's backup, read from its folder: what goes where, what is left out.

The folder holds three tables, tab-separated, `#` lines ignored, `-` for an
empty cell, and is a project of the tooling, so its settings are values:

  manifest.tsv  step, name, group, handler, source, dest, only, skip
  skip.tsv      path, reason
  filing.tsv    pattern, action, dest

only and skip are comma-separated globs over a file's path below source; a
glob matches the whole path, a folder of it or one name in it. A source under
a volume that is not mounted is skipped, and one that is missing is a
failure, since a backup never replaces a copy by nothing.

Usage:
    backup_setup_lib.py --self-test

    from backup_setup_lib import Failed, Item, Skipped, chosen, load, source
"""

from __future__ import annotations

import fnmatch
import os
import sys
from dataclasses import dataclass
from pathlib import Path

GROUPS = ("personal", "work")
HANDLERS = ("repo", "data", "output", "files", "sessions")
ACTIONS = ("move", "delete")
EMPTY = "-"


class Skipped(Exception):
    """A part that cannot run now, such as one on a locked volume."""


class Failed(Exception):
    """A part that ran and did not finish, or a setup that cannot be read."""


@dataclass(frozen=True)
class Item:
    step: str
    name: str
    group: str
    handler: str
    source: str
    dest: str
    only: tuple[str, ...] = ()
    skip: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rule:
    pattern: str
    action: str
    dest: str


@dataclass(frozen=True)
class Setup:
    folder: Path
    items: tuple[Item, ...]
    left_out: tuple[tuple[str, str], ...]
    rules: tuple[Rule, ...]


# ------------------------------------------------------------------ tables


def rows(path: Path, width: int) -> list[list[str]]:
    """The table's rows, each of width cells; another width is a broken setup."""
    lines = [line for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")]
    cells = [["" if c == EMPTY else c for c in line.split("\t")] for line in lines]
    wrong = [line for line, row in zip(lines, cells) if len(row) != width]
    if wrong:
        raise Failed(f"{path.name}: a row needs {width} cells: {wrong[0]}")
    return cells


def known(path: Path, value: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise Failed(f"{path.name}: {value or 'an empty cell'} is none of {', '.join(allowed)}")
    return value


def globs(cell: str) -> tuple[str, ...]:
    return tuple(g for g in cell.split(",") if g)


def items(path: Path) -> tuple[Item, ...]:
    return tuple(
        Item(step, name, known(path, group, GROUPS), known(path, handler, HANDLERS), src, dest, globs(only), globs(skip))
        for step, name, group, handler, src, dest, only, skip in rows(path, 8)
    )


def rules(path: Path) -> tuple[Rule, ...]:
    return tuple(Rule(p, known(path, action, ACTIONS), dest) for p, action, dest in rows(path, 3))


def load(folder: Path) -> Setup:
    left_out = tuple((p, why) for p, why in rows(folder / "skip.tsv", 2))
    return Setup(folder, items(folder / "manifest.tsv"), left_out, rules(folder / "filing.tsv"))


# ----------------------------------------------------------------- sources


def locked(path: Path, volumes: list[str]) -> str | None:
    """The unmounted volume path lies on, or None."""
    return next((v for v in volumes if path.is_relative_to(v) and not os.path.ismount(v)), None)


def source(text: str, volumes: list[str]) -> Path:
    path = Path(text).expanduser()
    volume = locked(path, volumes)
    if volume:
        raise Skipped(f"{volume} is not mounted")
    if not path.exists():
        raise Failed(f"{text} does not exist")
    return path


def matches(rel: Path, patterns: tuple[str, ...]) -> bool:
    folders = [str(p) for p in rel.parents]
    return any(fnmatch.fnmatchcase(name, g) for name in (str(rel), *folders, *rel.parts) for g in patterns)


def wanted(rel: Path, only: tuple[str, ...], skip: tuple[str, ...]) -> bool:
    return (not only or matches(rel, only)) and not matches(rel, skip)


def chosen(base: Path, only: tuple[str, ...] = (), skip: tuple[str, ...] = ()) -> list[Path]:
    """The files below base the globs keep, or base's own name when it is a file."""
    if not base.is_dir():
        return [Path(base.name)]
    found = (Path(d, f).relative_to(base) for d, _, names in os.walk(base) for f in names)
    return sorted(rel for rel in found if wanted(rel, only, (*skip, ".git")))


# --------------------------------------------------------------- self-test


def self_test() -> int:
    import tempfile

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from tap import Tap, scratch

    t = Tap()
    with scratch():
        d = Path(tempfile.mkdtemp())
        self_test_tables(t, d)
        self_test_sources(t, d)
    return t.end()


def self_test_refusal(call) -> str:
    try:
        call()
    except (Failed, Skipped) as stop:
        return f"{type(stop).__name__}: {stop}"
    return "no refusal"


def self_test_tables(t, d: Path) -> None:
    good = "s\tn\twork\tfiles\t~/x\tX\ta,b\t-\n"
    (d / "manifest.tsv").write_text("# head\n\n" + good)
    (d / "skip.tsv").write_text("~/y\tnot needed\n")
    (d / "filing.tsv").write_text("^a\tdelete\t-\n^b\tmove\tDocs/{year}\n")
    s = load(d)
    t.check(s.items == (Item("s", "n", "work", "files", "~/x", "X", ("a", "b"), ()),), "a row becomes an item", str(s.items))
    t.check(all(c.__dataclass_params__.frozen for c in (Item, Rule, Setup)), "a setup cannot be changed once read")
    t.check(s.left_out == (("~/y", "not needed"),), "a skipped path keeps its reason")
    t.check(s.rules == (Rule("^a", "delete", ""), Rule("^b", "move", "Docs/{year}")), "a rule reads, - as empty")
    (d / "manifest.tsv").write_text("s\tn\n")
    short = self_test_refusal(lambda: load(d))
    t.check(short == "Failed: manifest.tsv: a row needs 8 cells: s\tn", "a short row is refused", short)
    for bad, name in (("other\tfiles", "group"), ("work\tnope", "handler"), ("work\t-", "handler left empty")):
        (d / "manifest.tsv").write_text(good.replace("work\tfiles", bad))
        t.check("is none of" in self_test_refusal(lambda: load(d)), f"an unknown {name} is refused")
    (d / "manifest.tsv").write_text(good)
    (d / "filing.tsv").write_text("^a\tcopy\t-\n")
    t.check("copy is none of move, delete" in self_test_refusal(lambda: load(d)), "an unknown action is refused")


def self_test_sources(t, d: Path) -> None:
    b = d / "base"
    for name in ("a.txt", "deep/b.txt", "deep/.git/config", "cache/c.txt", "deep/cache/d.txt"):
        (b / name).parent.mkdir(parents=True, exist_ok=True)
        (b / name).write_text(name)

    def got(*args):
        return [str(p) for p in chosen(b, *args)]

    t.check(got() == ["a.txt", "cache/c.txt", "deep/b.txt", "deep/cache/d.txt"], "every file but git's own is chosen", str(got()))
    t.check(got((), ("cache",)) == ["a.txt", "deep/b.txt"], "a skipped name is left out at any depth", str(got((), ("cache",))))
    t.check(got(("deep",)) == ["deep/b.txt", "deep/cache/d.txt"], "only keeps a folder")
    t.check(got(("*.txt",), ("deep/cache",)) == ["a.txt", "cache/c.txt", "deep/b.txt"], "skip wins over only")
    t.check(chosen(b / "a.txt") == [Path("a.txt")], "a file is its own choice")
    gone = str(b / "no")
    t.check(self_test_refusal(lambda: source(gone, [])).startswith("Failed:"), "a missing source fails")
    t.check(self_test_refusal(lambda: source(gone, [str(b)])) == f"Skipped: {b} is not mounted", "one on a locked volume is skipped")
    t.check(source("~", ["/"]) == Path.home(), "a source on a mounted volume is found")
    t.check(source(str(b), [str(d / "other")]) == b, "a volume it is not on does not matter")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    print(__doc__.strip())
    sys.exit(0 if sys.argv[1:2] in (["-h"], ["--help"]) else 2)
