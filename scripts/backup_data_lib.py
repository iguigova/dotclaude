#!/usr/bin/env python3
"""backup_data_lib.py — the small files of the machine's backup, as one commit on a private repository's data branch.

stage() copies an item's files into a staging folder under its group and
dest, or writes an output item's command there. publish() lays the staged
parts over the branch's last tree, replacing each part whole, and pushes the
result as a commit with no parent, so the branch never grows a history. A
part not staged this time stays as it was. An unchanged tree is not pushed.

A live SQLite database is copied through SQLite, so the copy is whole. One
its program holds locked is copied with its write-ahead log beside it, which
SQLite replays when the copy is opened. A file over LIMIT, which GitHub
refuses, is left out and named.

Usage:
    backup_data_lib.py --self-test

    from backup_data_lib import publish, pull, require_private, stage
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backup_setup_lib import Failed, Item, chosen, source  # noqa: E402

LIMIT = 100 * 1024 * 1024
MAGIC = b"SQLite format 3\0"
SIDE_FILES = ("*-wal", "*-shm", "*-journal")
BRANCH = "refs/heads/data"
KEPT = "refs/backup/data"
GH_LOGIN = ("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential")


# ----------------------------------------------------------------- staging


def is_sqlite(path: Path) -> bool:
    with path.open("rb") as f:
        return f.read(len(MAGIC)) == MAGIC


def copy_locked(src: Path, dst: Path) -> None:
    shutil.copy2(src, dst)
    log = Path(f"{src}-wal")
    if log.exists():
        shutil.copy2(log, f"{dst}-wal")


def stop_when_locked(status: int, *_: int) -> None:
    """Connection.backup asks a locked database again for ever, unless its progress call raises."""
    if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        raise sqlite3.OperationalError("the database is locked")


def copy_database(src: Path, dst: Path) -> None:
    live = sqlite3.connect(f"{src.as_uri()}?mode=ro", uri=True, timeout=0)  # mutation: equivalent — a SQLite built to read URI names reads one either way
    copy = sqlite3.connect(dst)
    try:
        live.backup(copy, progress=stop_when_locked)
    except sqlite3.Error:
        copy.close()
        dst.unlink()
        copy_locked(src, dst)
    finally:
        copy.close()
        live.close()


def copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        os.symlink(os.readlink(src), dst)
    elif is_sqlite(src):
        copy_database(src, dst)
    else:
        shutil.copy2(src, dst)


def part(item: Item) -> str:
    return f"{item.group}/{item.dest}"


def takeable(path: Path) -> bool:
    """A file or a link; a socket or a pipe holds nothing to keep."""
    return path.is_symlink() or path.is_file()


def sized(parent: Path, found: list[Path], limit: int) -> tuple[list[Path], list[Path]]:
    """The files GitHub takes, and those too large for it."""
    large = [rel for rel in found if (parent / rel).lstat().st_size > limit]
    return [rel for rel in found if rel not in large], large


def stage_files(item: Item, staging: Path, volumes: list[str], limit: int = LIMIT) -> list[str]:
    """Copy the item's files into staging; the names of those too large to take."""
    base = source(item.source, volumes)
    parent = base if base.is_dir() else base.parent
    found = [rel for rel in chosen(base, item.only, (*item.skip, *SIDE_FILES)) if takeable(parent / rel)]
    kept, large = sized(parent, found, limit)
    if not kept:
        raise Failed(f"{item.source} has nothing to back up")
    target = staging / part(item)
    for rel in kept:
        copy_file(parent / rel, target / rel if base.is_dir() else target)
    return [str(rel) for rel in large]


def stage_output(item: Item, staging: Path) -> list[str]:
    """Write what the item's command prints to its dest."""
    run = subprocess.run(["bash", "-o", "pipefail", "-c", item.source], capture_output=True)
    if run.returncode or not run.stdout:
        raise Failed(f"`{item.source}` exited {run.returncode} with {len(run.stdout)} bytes")
    target = staging / part(item)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(run.stdout)
    return []


def stage(item: Item, staging: Path, volumes: list[str]) -> list[str]:
    return stage_output(item, staging) if item.handler == "output" else stage_files(item, staging, volumes)


# -------------------------------------------------------------- publishing


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    run = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env={**os.environ, **(env or {})})
    if run.returncode:
        raise Failed(f"git {' '.join(a for a in args if 'credential' not in a)[:80]}: {run.stderr.strip()[-300:]}")
    return run.stdout.strip()


def require_private(name: str, env: dict[str, str]) -> None:
    """Refuse a GitHub repository that is anything but private, or that cannot be read."""
    ask = ["gh", "repo", "view", name, "--json", "visibility", "--jq", ".visibility"]
    run = subprocess.run(ask, capture_output=True, text=True, env={**os.environ, **env})
    if run.stdout.strip() != "PRIVATE":
        raise Failed(f"{name} is not proven private, so nothing is pushed: {(run.stdout + run.stderr).strip()[-200:]}")


def pull(repo: Path, url: str, env: dict[str, str]) -> str | None:
    """Fetch the data branch into KEPT; its commit, or None when the remote has none."""
    if not git(repo, *GH_LOGIN, "ls-remote", url, BRANCH, env=env):
        return None
    git(repo, *GH_LOGIN, "fetch", "-q", "--no-tags", url, f"+{BRANCH}:{KEPT}", env=env)
    return git(repo, "rev-parse", KEPT)


def tree_with(repo: Path, staging: Path, parts: list[str], last: str | None) -> str:
    """The last tree with each part replaced by what staging holds."""
    with tempfile.TemporaryDirectory() as d:
        env = {
            "GIT_INDEX_FILE": str(Path(d) / "index"),
            "GIT_DIR": git(repo, "rev-parse", "--absolute-git-dir"),
            "GIT_WORK_TREE": str(staging),
        }
        git(staging, "read-tree", last or "--empty", env=env)
        git(staging, "rm", "-r", "-f", "-q", "--cached", "--ignore-unmatch", "--", *parts, env=env)
        git(staging, "-c", "core.autocrlf=false", "add", "-f", "--", *parts, env=env)
        return git(staging, "write-tree", env=env)


def publish(repo: Path, url: str, env: dict[str, str], staging: Path, parts: list[str]) -> bool:
    """Push staging's parts over the branch's last tree; False when nothing changed."""
    last = pull(repo, url, env)
    tree = tree_with(repo, staging, parts, last)
    if last and git(repo, "rev-parse", f"{last}^{{tree}}") == tree:
        return False
    commit = git(repo, "commit-tree", tree, "-m", "Backup of the small files")
    git(repo, *GH_LOGIN, "push", "-q", url, f"+{commit}:{BRANCH}", env=env)
    git(repo, "update-ref", KEPT, commit)
    return True


# --------------------------------------------------------------- self-test


def self_test() -> int:
    from tap import Tap, scratch

    t = Tap()
    with scratch():
        d = Path(tempfile.mkdtemp())
        self_test_stage(t, d)
        self_test_database(t, d)
        self_test_publish(t, d)
        self_test_private(t, d)
    return t.end()


def self_test_item(src: Path | str, dest: str, handler: str = "data", group: str = "personal") -> Item:
    return Item("s", dest, group, handler, str(src), dest)


def self_test_refusal(call) -> str:
    try:
        call()
    except Failed as stop:
        return str(stop)
    return "no refusal"


def self_test_stage(t, d: Path) -> None:
    src, out = d / "src", d / "out"
    (src / "in").mkdir(parents=True)
    (src / "a").write_text("12345")
    (src / "in" / "b").write_text("1234")
    (src / "x-wal").write_text("log")
    (src / "link").symlink_to("gone")
    os.mkfifo(src / "pipe")
    large = stage_files(self_test_item(src, "cfg"), out, [], limit=4)
    t.check(large == ["a"], "a file over the limit is named", str(large))
    t.check((out / "personal/cfg/in/b").read_text() == "1234" and not (out / "personal/cfg/a").exists(), "one at the limit is taken")
    t.check(os.readlink(out / "personal/cfg/link") == "gone", "a link is kept as a link, even a dead one")
    t.check(sorted(os.listdir(out / "personal/cfg")) == ["in", "link"], "a log and a pipe are left out")
    stage(self_test_item(src / "a", "one/file"), out, [])
    t.check((out / "personal/one/file").read_text() == "12345", "a single file goes to dest itself")
    (d / "bare").mkdir()
    bare = self_test_refusal(lambda: stage(self_test_item(d / "bare", "e"), out, []))
    t.check("nothing to back up" in bare, "an empty source fails", bare)
    for word in ("p", "q"):
        stage(self_test_item(f"printf '{word}\\n'", "lists/list.txt", "output", "work"), out, [])
        t.check((out / "work/lists/list.txt").read_text() == f"{word}\n", f"an output item holds what its command prints: {word}")
    for bad in ("true", "echo x; false", "echo x; false | cat"):
        got = self_test_refusal(lambda: stage(self_test_item(bad, "no", "output"), out, []))
        t.check("exited" in got, f"`{bad}` is a failure", got)


def self_test_database(t, d: Path) -> None:
    db = d / "live ?.db"
    live = sqlite3.connect(db, isolation_level=None)
    live.execute("pragma journal_mode=wal")
    live.execute("create table t(x)")
    live.execute("insert into t values (7)")

    def read(path):
        return sqlite3.connect(path).execute("select x from t").fetchall()

    copy_file(db, d / "c1" / "copy.db")
    names = os.listdir(d / "c1")
    t.check(read(d / "c1/copy.db") == [(7,)] and names == ["copy.db"], "a live database is copied whole", str(names))
    live.execute("pragma locking_mode=exclusive")
    live.execute("insert into t values (8)")
    copy_file(db, d / "c2" / "copy.db")
    names = os.listdir(d / "c2")
    t.check("copy.db-wal" in names and read(d / "c2/copy.db") == [(7,), (8,)], "a locked one is copied with its log", str(names))
    live.close()
    (d / "c3").mkdir()
    copy_locked(db, d / "c3" / "copy.db")
    t.check(os.listdir(d / "c3") == ["copy.db"], "one with no log is copied alone")


def self_test_publish(t, d: Path) -> None:
    repo, far, out = d / "repo", d / "far.git", d / "staged"
    for args in (["init", "-q", str(repo)], ["init", "-q", "--bare", str(far)]):
        subprocess.run(["git", *args], check=True)
    for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
        git(repo, "config", key, value)

    def files():
        return git(far, "ls-tree", "-r", "--name-only", "data").split("\n")

    (out / "personal/a").mkdir(parents=True)
    (out / "work/w").mkdir(parents=True)
    for name in ("personal/a/.env", "personal/a/old", "work/w/k"):
        (out / name).write_text("1")
    (repo / ".gitignore").write_text(".env\n")
    git(repo, "commit", "-q", "--allow-empty", "-m", "the setup's own history")
    both = ["personal/a", "work/w"]
    t.check(pull(repo, str(far), {}) is None, "a remote with no data branch has no last commit")
    t.check(publish(repo, str(far), {}, out, both), "the first run pushes")
    t.check(files() == ["personal/a/.env", "personal/a/old", "work/w/k"], "an ignored name is backed up too", str(files()))
    t.check(not publish(repo, str(far), {}, out, both), "an unchanged run pushes nothing")
    (out / "personal/a/.env").write_text("2")
    (out / "personal/a/old").unlink()
    (out / "work/w/k").unlink()
    t.check(publish(repo, str(far), {}, out, ["personal/a"]), "a changed part pushes")
    t.check(files() == ["personal/a/.env", "work/w/k"], "a file gone from its part goes, and a part not staged stays", str(files()))
    t.check(git(far, "show", "data:personal/a/.env") == "2", "a changed file is replaced")
    t.check(git(far, "rev-list", "--count", "data") == "1", "the branch is one commit")
    t.check(len(git(repo, "for-each-ref", "refs/heads").splitlines()) == 1, "no local data branch is left behind")
    refused = self_test_refusal(lambda: git(repo, *GH_LOGIN, "push", str(d / "none"), "x"))
    t.check(refused.startswith("git -c -c push"), "a refused push names itself", refused)


def self_test_private(t, d: Path) -> None:
    (d / "bin").mkdir()
    fake, saved = d / "bin/gh", os.environ["PATH"]
    os.environ["PATH"] = f"{d / 'bin'}:{saved}"
    for says, holds in (("PRIVATE", True), ("PUBLIC", False), ("", False)):
        fake.write_text(f"#!/bin/sh\necho '{says}'\necho \"$3 $WHO\" > '{d}/asked'\n")
        fake.chmod(0o755)
        got = self_test_refusal(lambda: require_private("me/b", {"WHO": "x"}))
        name = f"a repository that reads {says or 'nothing'} is {'taken' if holds else 'refused'}"
        t.check((got == "no refusal") == holds, name, got)
    os.environ["PATH"] = saved
    t.check((d / "asked").read_text() == "me/b x\n", "the repository asked about is the one named, as the given account")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    print(__doc__.strip())
    sys.exit(0 if sys.argv[1:2] in (["-h"], ["--help"]) else 2)
