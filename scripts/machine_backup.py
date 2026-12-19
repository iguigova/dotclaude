#!/usr/bin/env python3
"""machine_backup.py — back up what this machine alone holds, step by step, by the setup in one folder, and restore it.

Small files go to private GitHub repositories and large folders to another
PC; backup_setup_lib.py states the tables that say what goes where. A run
first files the downloads folder, then runs each step of the manifest in its
order, then expires old sessions. A step ends ok, skipped or failed and the
next one runs whatever happened: a locked volume or a PC that does not answer
skips the steps that need it, and a skipped or failed part keeps the copy it
had.

  repo      push the repository's branch to its own private GitHub repository
  data      copy the files to the data branch (backup_data_lib.py)
  output    the same, for what a command prints
  files     send the changed files to the PC (backup_pc_lib.py)
  sessions  send the changed sessions there, compressed

The setup folder is the one install was given, and is a project of the
tooling. Its values: github_account, data_repo (owner/name), pc_host, pc_key,
volumes, downloads, repo_roots, laptop_days, pc_days and run_at.

A run leaves REPORT, which session_start_reports.sh shows, while a step is
not ok or a download waits for the user, and removes it otherwise.

Usage:
  machine_backup.py run [<step>…]       every step, or only those named
  machine_backup.py show                the whole setup, and every repository it does not cover
  machine_backup.py restore <item> <folder> [<glob>…]
                                        bring an item back into folder, or the parts the globs name
  machine_backup.py install <setup>     use the setup folder, and run every day at run_at
  machine_backup.py --self-test

Exit 0 every step is ok, 1 one is not or a request failed, 2 usage, 75
another run is going.
"""

from __future__ import annotations

import fcntl
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resolve  # noqa: E402
from backup_data_lib import GH_LOGIN, git, part, publish, pull, require_private, stage  # noqa: E402
from backup_downloads_lib import file_downloads  # noqa: E402
from backup_pc_lib import Pc, expire, fetch, send_files, send_sessions, untar  # noqa: E402
from backup_setup_lib import EMPTY, Failed, Item, Setup, Skipped, load, source  # noqa: E402

HOME = Path.home()
POINTER = HOME / ".config/machine_backup/setup"
REPORT = HOME / ".claude/machine_backup.last"
STAMP = HOME / ".claude/state/machine_backup.ran"
UNITS = HOME / ".config/systemd/user"
UNIT = "machine-backup"
DOWNLOADS, EXPIRE = "downloads", "expire"
OK, SKIPPED, FAILED = "ok", "skipped", "failed"
SETTINGS = ("github_account", "data_repo", "pc_host", "pc_key", "volumes", "downloads", "repo_roots", "laptop_days", "pc_days", "run_at")
BUSY = 75


@dataclass(frozen=True)
class Outcome:
    state: str
    detail: str


@dataclass(frozen=True)
class Job:
    """A setup with what its steps need to reach the two destinations."""

    setup: Setup
    values: dict[str, str]
    env: dict[str, str]
    pc: Pc
    url: str

    @property
    def volumes(self) -> list[str]:
        return self.values["volumes"].split()


# ----------------------------------------------------------------- the job


def setup_folder() -> Path:
    if not POINTER.exists():
        raise Failed("no setup is installed: machine_backup.py install <setup>")
    return Path(POINTER.read_text().strip())


def settings(folder: Path) -> dict[str, str]:
    """The setup's values, resolved in its own project."""
    os.chdir(folder)
    return {name: resolve.value(name) for name in SETTINGS}


def token(account: str) -> dict[str, str]:
    """The environment that makes gh and git act as account, whichever one is active."""
    run = subprocess.run(["gh", "auth", "token", "-u", account], capture_output=True, text=True)
    return {"GH_TOKEN": run.stdout.strip()}


def pc_of(values: dict[str, str]) -> Pc:
    options = ("BatchMode=yes", "ConnectTimeout=10", "ServerAliveInterval=15", "IdentitiesOnly=yes", "IdentityAgent=none")
    flags = [f for o in options for f in ("-o", o)]
    return Pc(("ssh", *flags, "-i", str(Path(values["pc_key"]).expanduser()), values["pc_host"]))


def job(folder: Path) -> Job:
    values = settings(folder)
    url = f"https://github.com/{values['data_repo']}.git"
    return Job(load(folder), values, token(values["github_account"]), pc_of(values), url)


# ------------------------------------------------------------------- steps


def push_repo(j: Job, item: Item) -> str:
    """Push the repository's checked-out branch to item.dest, owner/name, never by force."""
    repo = source(item.source, j.volumes)
    require_private(item.dest, j.env)
    branch, head = git(repo, "symbolic-ref", "--short", "HEAD"), git(repo, "rev-parse", "HEAD")
    git(repo, *GH_LOGIN, "push", "-q", f"https://github.com/{item.dest}.git", f"HEAD:refs/heads/{branch}", env=j.env)
    git(repo, "update-ref", f"refs/remotes/origin/{branch}", head)
    loose = len(git(repo, "status", "--porcelain").splitlines())
    return f"{item.name} at {head[:7]}" + (f", {loose} files not committed" if loose else "")


def files_to_pc(j: Job, item: Item) -> str:
    sent, bad = send_files(item, j.volumes, j.pc)
    return f"{item.name}: {sent} files sent" + (f", left out {', '.join(bad)}" if bad else "")


def sessions_to_pc(j: Job, item: Item) -> str:
    return f"{item.name}: {send_sessions(item, j.volumes, j.pc)} sessions sent"


SENDERS = {"repo": push_repo, "files": files_to_pc, "sessions": sessions_to_pc}


def stopped(why: Exception) -> Outcome:
    if isinstance(why, Skipped):
        return Outcome(SKIPPED, str(why))
    return Outcome(FAILED, str(why) if isinstance(why, Failed) else f"{type(why).__name__}: {why}")


def attempt(call, *args) -> Outcome:
    """What one part came to. No part's error, expected or not, stops the next."""
    try:
        return Outcome(OK, call(*args))
    except Exception as why:
        return stopped(why)


def combined(parts: list[Outcome]) -> Outcome:
    """The worst state, and each part's own words once."""
    state = next((s for s in (FAILED, SKIPPED) if any(p.state == s for p in parts)), OK)
    return Outcome(state, "; ".join(dict.fromkeys(p.detail for p in parts if p.detail)))


def stage_one(j: Job, item: Item, staging: Path) -> str:
    large = stage(item, staging, j.volumes)
    return f"{item.name} leaves out {', '.join(large)}, over GitHub's limit" if large else ""


def publish_parts(j: Job, staging: Path, parts: list[str]) -> str:
    require_private(j.values["data_repo"], j.env)
    changed = publish(j.setup.folder, j.url, j.env, staging, parts)
    return f"{len(parts)} parts, {'pushed' if changed else 'unchanged'}"


def data_step(j: Job, items: list[Item]) -> Outcome:
    """Stage every item, then publish those that could be staged."""
    with tempfile.TemporaryDirectory() as d:
        staged = [(i, attempt(stage_one, j, i, Path(d))) for i in items]
        parts = [part(i) for i, outcome in staged if outcome.state == OK]
        pushed = [attempt(publish_parts, j, Path(d), parts)] if parts else []
    return combined([*pushed, *(outcome for _, outcome in staged)])


def downloads_step(j: Job) -> Outcome:
    folder = Path(j.values["downloads"]).expanduser()
    filed = file_downloads(folder, j.setup.rules, j.volumes, time.time())
    said = f"{filed.moved} moved, {filed.deleted} deleted"
    waiting = f"; {len(filed.waiting)} wait for a rule: {', '.join(filed.waiting)}" if filed.waiting else ""
    errors = f"; {'; '.join(filed.errors)}" if filed.errors else ""
    return Outcome(FAILED if filed.errors else OK, said + waiting + errors)


def expire_one(j: Job, item: Item) -> str:
    days = int(j.values["laptop_days"]), int(j.values["pc_days"])
    return f"{item.name}: {expire(item, j.volumes, j.pc, time.time(), *days)}"


def expire_step(j: Job) -> Outcome:
    return combined([attempt(expire_one, j, i) for i in j.setup.items if i.handler == "sessions"])


def items_step(j: Job, items: list[Item]) -> Outcome:
    data = [i for i in items if i.handler not in SENDERS]
    sent = [attempt(SENDERS[i.handler], j, i) for i in items if i.handler in SENDERS]
    return combined([*sent, *([data_step(j, data)] if data else [])])


def run_step(j: Job, step: str) -> Outcome:
    own = {DOWNLOADS: downloads_step, EXPIRE: expire_step}
    return own[step](j) if step in own else items_step(j, [i for i in j.setup.items if i.step == step])


def steps_of(setup: Setup) -> list[str]:
    return [DOWNLOADS, *dict.fromkeys(i.step for i in setup.items), EXPIRE]


# --------------------------------------------------------------------- run


def line(step: str, outcome: Outcome) -> str:
    return f"{outcome.state:8}{step:20}{outcome.detail}"


def report(results: dict[str, Outcome], when: str) -> str:
    """What the next session is told: each step not ok, and the downloads that wait; empty when there is nothing."""
    told = [line(s, o) for s, o in results.items() if o.state != OK or " wait for a rule" in o.detail]
    return "\n".join([f"machine_backup {when}; /backup takes these up", *told, ""]) if told else ""


def write_report(text: str) -> None:
    if text:
        REPORT.write_text(text)
    else:
        REPORT.unlink(missing_ok=True)


def run(j: Job, named: list[str]) -> int:
    steps = steps_of(j.setup)
    unknown = [s for s in named if s not in steps]
    if unknown:
        raise Failed(f"no step {', '.join(unknown)}; the steps are {', '.join(steps)}")
    results = {}
    for step in (s for s in steps if not named or s in named):
        results[step] = attempted(j, step)
        print(line(step, results[step]))
    write_report(report(results, time.strftime("%Y-%m-%d %H:%M")))
    if not named:
        STAMP.touch()
    return int(any(o.state != OK for o in results.values()))


def attempted(j: Job, step: str) -> Outcome:
    """A step's outcome, its own code's errors included."""
    try:
        return run_step(j, step)
    except Exception as why:
        return stopped(why)


def alone(call) -> int:
    """Run call unless another run holds the lock."""
    STAMP.parent.mkdir(parents=True, exist_ok=True)
    with STAMP.with_suffix(".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("machine_backup: another run is going", file=sys.stderr)
            return BUSY
        return call()


# -------------------------------------------------------------------- show


def table(head: tuple[str, ...], body: list[tuple[str, ...]]) -> list[str]:
    cells = [head, *body]
    widths = [max(len(row[i]) for row in cells) for i in range(len(head))]
    return ["  " + "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in cells]


def repositories(roots: list[str]) -> list[Path]:
    """Every repository below the roots, those inside another one included."""
    found = []
    for root in roots:
        for d, names, _ in os.walk(Path(root).expanduser()):
            if ".git" in names:
                found.append(Path(d))
            names[:] = [n for n in names if n not in (".git", "node_modules", ".venv", "venv", "vendor", "build")]
    return sorted(found)


def unpushed(repo: Path) -> str | None:
    """Why the repository's work is on this machine alone, or None when it is not."""
    if not git(repo, "remote"):
        return "has no remote"
    ahead = git(repo, "log", "--branches", "--not", "--remotes", "--oneline").splitlines()
    return f"has {len(ahead)} commits not pushed" if ahead else None


def uncovered(setup: Setup, roots: list[str]) -> list[tuple[str, str]]:
    """Each repository whose work is here alone and that no row backs up or leaves out by name."""
    backed = [Path(i.source).expanduser() for i in setup.items if i.handler == "repo"]
    left = [Path(p).expanduser() for p, _ in setup.left_out]
    bare = [r for r in repositories(roots) if r not in backed and not any(r.is_relative_to(p) for p in left)]
    return [(str(r), why) for r in bare if (why := unpushed(r))]


def show(j: Job) -> str:
    items = [(i.step, i.name, i.group, i.handler, i.source, destination(j, i), ",".join(i.only) or EMPTY, ",".join(i.skip) or EMPTY)
             for i in j.setup.items]
    alone_here = uncovered(j.setup, j.values["repo_roots"].split())
    return "\n".join([
        f"Setup: {j.setup.folder}", "", "What is backed up",
        *table(("step", "item", "group", "how", "from", "to", "only", "without"), items), "", "What is left out",
        *table(("path", "why"), list(j.setup.left_out)), "", "How downloads are filed, first match first",
        *table(("pattern", "action", "to"), [(r.pattern, r.action, r.dest or EMPTY) for r in j.setup.rules]), "", "Settings",
        *table(("name", "value"), list(j.values.items())), "", "Repositories on this machine alone, in neither list",
        *(table(("path", "why"), alone_here) if alone_here else ["  none"]),
    ])


def destination(j: Job, item: Item) -> str:
    if item.handler == "repo":
        return f"github {item.dest}"
    return f"{'github ' + j.values['data_repo'] + ' data:' if item.handler in ('data', 'output') else 'pc '}{part(item)}"


# ----------------------------------------------------------------- restore


def restore(j: Job, name: str, folder: Path, only: tuple[str, ...]) -> str:
    item = next((i for i in j.setup.items if i.name == name), None)
    if item is None:
        raise Failed(f"no item {name}; the items are {', '.join(i.name for i in j.setup.items)}")
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise Failed(f"{folder} is not empty, and a restore never writes over anything")
    if item.handler in ("files", "sessions"):
        return f"{fetch(item, j.pc, folder, only)} restored to {folder}"
    return restore_git(j, item, folder, only)


def restore_git(j: Job, item: Item, folder: Path, only: tuple[str, ...]) -> str:
    if item.handler == "repo":
        git(folder, *GH_LOGIN, "clone", "-q", f"https://github.com/{item.dest}.git", ".", env=j.env)
        return f"{item.dest} cloned to {folder}"
    last = pull(j.setup.folder, j.url, j.env)
    if last is None:
        raise Failed("the data branch does not exist yet")
    where = [f"{part(item)}/{g}" for g in only] or [part(item)]
    with tempfile.TemporaryFile() as packed:
        tar = ["git", "-C", str(j.setup.folder), "archive", last, "--", *where]
        if subprocess.run(tar, stdout=packed).returncode:
            raise Failed(f"the data branch holds no {' or '.join(where)}")
        packed.seek(0)
        strip = len(Path(part(item)).parts) - 1
        untar(folder, item.name, f"--strip-components={strip}", stdin=packed)
    return f"{item.name} restored to {folder}"


# ----------------------------------------------------------------- install


def service_text() -> str:
    return (
        "[Unit]\nDescription=Back up this machine (machine_backup.py run)\n\n"
        "[Service]\nType=oneshot\nNice=10\nExecStart=%h/.claude/scripts/machine_backup.py run\n"
        "StandardOutput=append:%h/.claude/machine_backup.log\nStandardError=append:%h/.claude/machine_backup.log\n"
        "Environment=PYTHONUNBUFFERED=1 PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin\n"
    )


def timer_text(at: str) -> str:
    return (
        "[Unit]\nDescription=Daily machine_backup.py run, caught up after a missed day\n\n"
        f"[Timer]\nOnCalendar=*-*-* {at}\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n"
    )


def install(folder: Path) -> str:
    load(folder)
    at = settings(folder)["run_at"]
    for path, text in ((POINTER, f"{folder}\n"), (UNITS / f"{UNIT}.service", service_text()), (UNITS / f"{UNIT}.timer", timer_text(at))):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    for command in (["daemon-reload"], ["enable", "--now", f"{UNIT}.timer"]):
        if subprocess.run(["systemctl", "--user", *command]).returncode:
            raise Failed(f"systemctl --user {' '.join(command)} failed")
    return f"{folder} is the setup, and runs every day at {at}"


# -------------------------------------------------------------------- main


def dispatch(args: list[str]) -> int:
    match args:
        case ["run", *named]:
            return alone(lambda: run(job(setup_folder()), named))
        case ["show"]:
            print(show(job(setup_folder())))
        case ["restore", name, folder, *only]:
            target = Path(folder).expanduser().absolute()
            print(restore(job(setup_folder()), name, target, tuple(only)))
        case ["install", folder]:
            print(install(Path(folder).expanduser().resolve()))
        case _:
            print(__doc__.strip(), file=sys.stderr)
            return 2
    return 0


def main(args: list[str]) -> int:
    try:
        return dispatch(args)
    except (Failed, Skipped) as stop:
        print(f"machine_backup: {stop}", file=sys.stderr)
        return 1


# --------------------------------------------------------------- self-test


def self_test() -> int:
    from tap import Tap, scratch

    t = Tap()
    with scratch():
        d = Path(tempfile.mkdtemp()).resolve()
        far = self_test_world(d)
        j = self_test_run(t, d)
        self_test_isolation(t, d, j)
        self_test_restore(t, d, j, far)
        self_test_show(t, d, j)
        self_test_commands(t, d)
    return t.end()


def self_test_world(d: Path) -> Path:
    """A home, a setup, a PC and a GitHub in folders: gh and systemctl are stand-ins, ssh runs the real receiver."""
    far, setup, bin_ = d / "github", d / "setup", d / "bin"
    for folder in (bin_, d / "pc", d / "vault", d / "Downloads", d / "docs", d / "cfg", setup / ".claude", far / "me"):
        folder.mkdir(parents=True)
    (d / "pc/r.sh").write_bytes(Path(__file__).with_name("backup_receive.sh").read_bytes())
    stubs = {
        "gh": f'if [ "$1" = auth ]; then echo "token-of-$4"; else cat "{d}/visibility"; fi',
        "ssh": f'[ -e "{d}/asleep" ] && {{ echo no route >&2; exit 255; }}; for a; do :; done; SSH_ORIGINAL_COMMAND="$a" exec bash "{d}/pc/r.sh"',
        "systemctl": f'echo "$*" >> "{d}/systemctl"; ! grep -q "OnCalendar=.* 99$" "{d}/units/systemd/user/{UNIT}.timer" || [ "$2" = daemon-reload ]',
    }
    for name, body in stubs.items():
        (bin_ / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
        (bin_ / name).chmod(0o755)
    (d / "visibility").write_text("PRIVATE\n")
    (d / "gitconfig").write_text(f'[user]\nname = t\nemail = t@example.com\n[url "{far}/"]\ninsteadOf = https://github.com/\n')
    os.environ.update(PATH=f"{bin_}:{os.environ['PATH']}", GIT_CONFIG_GLOBAL=str(d / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
    for name in ("tool", "backup"):
        subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(far / f"me/{name}.git")], check=True)
    for repo in (d / "src/tool", setup):
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        git(repo, "commit", "-q", "--allow-empty", "-m", "one")
    self_test_setup(d, setup)
    return far


def self_test_setup(d: Path, setup: Path) -> None:
    rows = (
        f"repos\ttool\tpersonal\trepo\t{d}/src/tool\tme/tool\t-\t-",
        f"small\tcfg\tpersonal\tdata\t{d}/cfg\tcfg\t-\t-",
        "small\tlist\tpersonal\toutput\techo listed\tlist.txt\t-\t-",
        f"small\tvault\twork\tdata\t{d}/vault/in\tvault\t-\t-",
        f"docs\tdocs\tpersonal\tfiles\t{d}/docs\tDocs\t*\t*.bak",
        f"talks\ttalks\tpersonal\tsessions\t{d}/projects\tsessions\t-\t-",
    )
    (setup / "manifest.tsv").write_text("\n".join(rows) + "\n")
    (setup / "skip.tsv").write_text(f"{d}/src/left\tnot needed\n")
    (setup / "filing.tsv").write_text(f"^junk\tdelete\t-\n^keep\tmove\t{d}/docs\n^bad\tmove\t{d}/{{nope}}\n")
    values = {
        "github_account": "me", "data_repo": "me/backup", "pc_host": "u@pc", "pc_key": "~/k", "volumes": f"{d}/vault",
        "downloads": f"{d}/Downloads", "repo_roots": f"{d}/src", "laptop_days": "180", "pc_days": "365", "run_at": "12:30:00",
    }
    for name, value in {**values, "project": "setup"}.items():
        (setup / ".claude" / name).write_text(f"{value}\n")
    (d / "cfg/.env").write_text("secret")
    (d / "docs/a").write_text("a")
    session = d / "projects/p/00000001-0000-4000-8000-000000000000.jsonl"
    session.parent.mkdir(parents=True)
    session.write_text("talk\n")
    for name in ("keep.txt", "odd.txt"):
        (d / "Downloads" / name).write_text(name)
        os.utime(d / "Downloads" / name, (1_700_000_000,) * 2)


def self_test_quiet(call, *args):
    """What call returns, and what it printed."""
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        result = call(*args)
    return result, out.getvalue()


def self_test_states(text: str) -> dict[str, str]:
    return {words[1]: words[0] for words in (entry.split() for entry in text.splitlines()) if len(words) > 1}


def self_test_run(t, d: Path) -> Job:
    global POINTER, REPORT, STAMP, UNITS
    POINTER, REPORT, STAMP, UNITS = d / "h/setup", d / "h/report", d / "h/state/ran", d / "units/systemd/user"
    status, said = self_test_quiet(main, ["run"])
    t.check(status == 1 and "no setup is installed" in said, "with no setup, a run says how to install one", said)
    status, said = self_test_quiet(main, ["install", str(d / "setup")])
    t.check(status == 0 and setup_folder() == d / "setup", "install keeps the setup's folder", said)
    t.check("OnCalendar=*-*-* 12:30:00\nPersistent=true" in (UNITS / f"{UNIT}.timer").read_text(), "the timer runs at run_at, missed days included")
    t.check("machine_backup.py run\n" in (UNITS / f"{UNIT}.service").read_text(), "the service runs every step")
    t.check((d / "systemctl").read_text() == f"--user daemon-reload\n--user enable --now {UNIT}.timer\n", "the timer is started")
    (d / "setup/.claude/run_at").write_text("99\n")
    resolve.value.cache_clear()
    status, said = self_test_quiet(main, ["install", str(d / "setup")])
    t.check(status == 1 and "enable --now machine-backup.timer failed" in said, "a timer that does not start is a failure", said)
    (d / "setup/.claude/run_at").write_text("12:30:00\n")
    resolve.value.cache_clear()
    status, said = self_test_quiet(main, ["run"])
    want = {"downloads": OK, "repos": OK, "small": SKIPPED, "docs": OK, "talks": OK, "expire": OK}
    t.check(status == 1 and self_test_states(said) == want, "a locked volume skips its part, and every step runs", said)
    t.check("1 moved, 0 deleted; 1 wait for a rule: odd.txt" in said, "downloads are filed, and one with no rule is named")
    told = REPORT.read_text()
    t.check("skipped small" in told.replace("  ", " ") and "odd.txt" in told and "repos" not in told, "the report holds only what needs someone", told)
    t.check(STAMP.exists(), "a full run leaves its stamp")
    return job(d / "setup")


def self_test_isolation(t, d: Path, j: Job) -> None:
    t.check(j.env == {"GH_TOKEN": "token-of-me"}, "git and gh act as the named account")
    (d / "asleep").touch()
    _, said = self_test_quiet(run, j, [])
    got = self_test_states(said)
    t.check((got["docs"], got["talks"], got["repos"]) == (SKIPPED, SKIPPED, OK), "a PC that is asleep skips its own steps alone", said)
    (d / "asleep").unlink()
    (d / "visibility").write_text("PUBLIC\n")
    (d / "cfg/.env").write_text("secret 2")
    _, said = self_test_quiet(run, j, ["repos", "small"])
    t.check(self_test_states(said) == {"repos": FAILED, "small": FAILED}, "nothing goes to a repository that is not private", said)
    held = git(d / "github/me/backup.git", "show", "data:personal/cfg/.env")
    t.check(held == "secret", "and the copy there stays as it was", held)
    (d / "visibility").write_text("PRIVATE\n")
    (d / "Downloads/bad").write_text("x")
    os.utime(d / "Downloads/bad", (1_700_000_000,) * 2)
    status, said = self_test_quiet(run, j, ["downloads", "docs"])
    t.check(status == 1 and self_test_states(said) == {"downloads": FAILED, "docs": OK}, "a failed move stops nothing", said)
    (d / "Downloads/bad").unlink()
    (d / "Downloads/odd.txt").unlink()
    STAMP.unlink()
    status, said = self_test_quiet(run, j, ["docs"])
    t.check(status == 0 and not REPORT.exists() and not STAMP.exists(), "a step run alone and well clears the report and leaves no stamp", said)
    status, said = self_test_quiet(run, j, ["docs"])
    t.check(status == 0, "a second clean run has no report to clear, and is no error", said)
    broken = Job(j.setup, {}, j.env, j.pc, j.url)
    t.check(attempted(broken, DOWNLOADS).state == FAILED and attempted(broken, DOWNLOADS).detail.startswith("KeyError"), "an error nobody foresaw is a failed step")
    t.check("no step nope; the steps are downloads, repos" in self_test_quiet(main, ["run", "nope"])[1], "an unknown step is refused")
    with STAMP.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        status, said = self_test_quiet(main, ["run"])
    t.check(status == BUSY and "another run is going" in said, "two runs never overlap", said)
    both = combined([Outcome(OK, "a"), Outcome(SKIPPED, "b"), Outcome(FAILED, "c"), Outcome(SKIPPED, "b")])
    t.check(both == Outcome(FAILED, "a; b; c"), "a step is as bad as its worst part, each said once", str(both))
    self_test_notes(t, d, j)


def self_test_notes(t, d: Path, j: Job) -> None:
    (d / "docs/no:good").write_text("x")
    t.check("left out no:good" in run_step(j, "docs").detail, "a name the PC refuses is named")
    (d / "docs/no:good").unlink()
    (d / "src/tool/loose").write_text("x")
    detail = run_step(j, "repos").detail
    t.check(detail.endswith(", 1 files not committed"), "work not committed is named", detail)
    (d / "src/tool/loose").unlink()
    t.check("not committed" not in run_step(j, "repos").detail, "and a clean repository says nothing of it")
    t.check(git(d / "src/tool", "rev-parse", "origin/main") == git(d / "src/tool", "rev-parse", "HEAD"), "a pushed branch reads as pushed")
    global stage
    real, stage = stage, lambda *_: ["big"]
    said = stage_one(j, j.setup.items[1], d)
    stage = real
    t.check(said == "cfg leaves out big, over GitHub's limit", "a file too large is named", said)


def self_test_restore(t, d: Path, j: Job, far: Path) -> None:
    (d / "cfg/.env").write_text("secret 3")
    _, ran = self_test_quiet(run, j, ["small"])
    for name, path, text in (("cfg", "cfg/.env", "secret 3"), ("list", "list.txt", "listed\n"), ("docs", "a", "a")):
        status, said = self_test_quiet(main, ["restore", name, str(d / "r" / name)])
        t.check(status == 0 and (d / "r" / name / path).read_text() == text, f"{name} comes back as it was", ran, said, (d / "r" / name / path).read_text())
    t.check((d / "r/cfg/cfg/.env").stat().st_mode & 0o077 == 0, "what comes back from GitHub is the user's alone")
    self_test_quiet(main, ["restore", "talks", str(d / "r/talks")])
    t.check((d / "r/talks/p/00000001-0000-4000-8000-000000000000.jsonl").read_text() == "talk\n", "a session comes back unpacked")
    self_test_quiet(main, ["restore", "tool", str(d / "r/tool")])
    t.check(git(d / "r/tool", "log", "--format=%s") == "one", "a repository is cloned")
    t.check(self_test_quiet(main, ["restore", "cfg", str(d / "r/part"), ".env"])[0] == 0, "a part is named by its path")
    for args, why in ((["cfg", str(d / "r/cfg")], "is not empty"), (["nope", str(d / "r/x")], "no item nope"), (["cfg", str(d / "r/y"), "none"], "holds no")):
        status, said = self_test_quiet(main, ["restore", *args])
        t.check(status == 1 and why in said, f"a restore is refused when it {why}", said)
    git(far / "me/backup.git", "update-ref", "-d", "refs/heads/data")
    t.check("does not exist yet" in self_test_quiet(main, ["restore", "cfg", str(d / "r/z")])[1], "so is one from a branch that is not there")


def self_test_show(t, d: Path, j: Job) -> None:
    t.check(show(j).endswith("in neither list\n  none"), "with every repository covered, none is listed")
    for name in ("src/bare", "src/left", "src/ahead", "src/deep/pushed", "src/node_modules/x"):
        (d / name).mkdir(parents=True)
        git(d / name, "init", "-q", "-b", "main")
        git(d / name, "commit", "-q", "--allow-empty", "-m", "one")
    for name in ("ahead", "deep/pushed"):
        git(d / "src" / name, "remote", "add", "origin", "x")
    git(d / "src/deep/pushed", "update-ref", "refs/remotes/origin/main", "HEAD")
    self_test_shown(t, d, *self_test_quiet(main, ["show"]))


def self_test_shown(t, d: Path, status: int, said: str) -> None:
    flat = [" ".join(entry.split()) for entry in said.splitlines()]
    t.check(f"docs docs personal files {d}/docs pc personal/Docs * *.bak" in flat, "an item shows its globs", said)
    t.check(f"small cfg personal data {d}/cfg github me/backup data:personal/cfg - -" in flat, "and a dash where it has none")
    t.check("^junk delete -" in flat and f"^keep move {d}/docs" in flat, "a rule shows where it files, or a dash")
    t.check(all(c.__dataclass_params__.frozen for c in (Outcome, Job)), "a job and an outcome cannot be changed")
    t.check("github me/tool" in said, "a repository shows the one it goes to")
    t.check(f"{d}/vault" in said and "12:30:00" in said and "not needed" in said, "the settings and the left-out paths are shown")
    self_test_listed(t, status, said.split("in neither list")[1])


def self_test_listed(t, status: int, tail: str) -> None:
    t.check(status == 0 and "src/bare" in tail and "has no remote" in tail, "a repository with no remote is listed", tail)
    t.check("src/ahead" in tail and "has 1 commits not pushed" in tail, "and one not pushed")
    t.check(not any(n in tail for n in ("src/left", "src/deep", "node_modules")), "one left out by name, pushed or installed is not", tail)


def self_test_commands(t, d: Path) -> None:
    for args in ([], ["nope"], ["restore", "cfg"]):
        status, said = self_test_quiet(main, args)
        t.check(status == 2 and "Usage:" in said, f"`{' '.join(args)}` is a usage error")
    pc = pc_of({"pc_key": "~/k", "pc_host": "u@pc"}).command
    t.check(pc[-3:] == ("-i", str(Path.home() / "k"), "u@pc") and "IdentityAgent=none" in pc, "only the backup's own key is offered", str(pc))


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    if sys.argv[1:2] in (["-h"], ["--help"]):
        print(__doc__.strip())
        sys.exit(0)
    sys.exit(main(sys.argv[1:]))
