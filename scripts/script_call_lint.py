#!/usr/bin/env python3
"""script_call_lint.py — a skill or command calls each script through
project_file.sh --script, never by its bare name.

    script_call_lint.py [ROOT ...]   # a folder holding a .claude, else the
                                     # folder holding skills/ and commands/;
                                     # default: ~/.claude
    script_call_lint.py --self-test
    script_call_lint.py --help

A bare name resolves on no PATH, so a step that runs one fails as written.
A call is a code span, or a line of a fenced block, whose first word is a
script and whose words after it include one that is not a flag: an
argument, a placeholder or a subcommand. A span that names a script alone,
with `--help`, or with a flag it cites, such as `journal.sh -n`, points
at the script's contract and runs nothing. The frontmatter describes and
is not read.

The scripts are the files in the root's `scripts/` and in
`~/.claude/scripts/`, the two layers `project_file.sh --script` resolves,
and the verbs `project_verbs.txt` lists, which only projects hold.

Each row prints as path:line<TAB>bare call<TAB>the span.
Exit 0 nothing found, 1 rows printed, 2 usage.
"""
import contextlib
import io
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from skill_inventory import commands_in, skills_in   # noqa: E402
from tap import Tap, scratch   # noqa: E402

GLOBAL = pathlib.Path(__file__).resolve().parent
VERBS = GLOBAL / "project_verbs.txt"
FENCE = re.compile(r"^\s*```")
SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")


# ── Reading a file ───────────────────────────────────────────────────

def body(text: str) -> list[tuple[int, str]]:
    """The numbered lines after the frontmatter."""
    lines = text.split("\n")
    start = _body_start(lines)
    return list(enumerate(lines, 1))[start:]


def _body_start(lines: list[str]) -> int:
    if lines[0].strip() != "---":
        return 0
    closing = [i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"]
    return closing[0] + 1 if closing else 0


def commands(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Each fenced line and each code span outside a fence, numbered."""
    out, fenced = [], False
    for n, line in lines:
        if FENCE.match(line):
            fenced = not fenced
        elif fenced:
            out.append((n, line.strip()))
        else:
            out += [(n, m.group(1).strip()) for m in SPAN.finditer(line)]
    return out


# ── Judging a command ────────────────────────────────────────────────

def bare_call(scripts: set[str], cmd: str) -> bool:
    words = cmd.split()
    return bool(words) and words[0] in scripts and _has_argument(words[1:])


def _has_argument(words: list[str]) -> bool:
    return any(not w.startswith("-") for w in words)


# ── A root ───────────────────────────────────────────────────────────

def base(root: str) -> pathlib.Path:
    """The root's .claude folder when it holds one, else the root itself."""
    p = pathlib.Path(root).expanduser()
    return p / ".claude" if (p / ".claude").is_dir() else p


def scripts_of(claude: pathlib.Path) -> set[str]:
    folders = (claude / "scripts", GLOBAL)
    files = {f.name for d in folders if d.is_dir() for f in d.iterdir()}
    return files | verbs(VERBS.read_text())


def verbs(listing: str) -> set[str]:
    """The verb names of project_verbs.txt: each line's first field."""
    rows = [ln for ln in listing.splitlines() if ln and not ln.startswith("#")]
    return {ln.split("\t")[0] for ln in rows}


def lint_file(scripts: set[str], path: pathlib.Path) -> list[str]:
    found = commands(body(path.read_text()))
    return [f"{path}:{n}\tbare call\t{c}"
            for n, c in found if bare_call(scripts, c)]


def lint(root: str) -> list[str]:
    claude = base(root)
    scripts = scripts_of(claude)
    items = skills_in(claude, "") + commands_in(claude, "")
    return [r for i in items for r in lint_file(scripts, pathlib.Path(i["path"]))]


# ── Self-test ────────────────────────────────────────────────────────

def self_test() -> int:
    t = Tap()
    with scratch() as d:
        claude = pathlib.Path(d) / ".claude"
        (claude / "scripts").mkdir(parents=True)
        (claude / "scripts/run.sh").write_text("#!/bin/sh\n")
        skill = claude / "skills/s/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            "---\nname: s\ndescription: writes with `run.sh <x>`\n---\n"
            "Run `run.sh <KEY> --all`, then `run.sh --help` states it.\n"
            "Open one with `run.sh -n`; `run.sh` alone is a name.\n"
            "```bash\n"
            "run.sh go\n"
            "\"$(~/.claude/scripts/project_file.sh --script run.sh)\" go\n"
            "```\n"
            "After the fence, `run.sh post c f` again.\n")
        rows = [r.replace(str(claude) + "/", "") for r in lint(d)]
        by_name = lint(str(claude))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            exits = main([d]), main([str(claude / "scripts")])
    want = ["skills/s/SKILL.md:5\tbare call\trun.sh <KEY> --all",
            "skills/s/SKILL.md:8\tbare call\trun.sh go",
            "skills/s/SKILL.md:11\tbare call\trun.sh post c f"]
    t.check(rows == want,
            "a span or fenced line running a script with an argument is"
            " flagged; --help, a cited flag, a bare name, the resolver and"
            " the frontmatter are not", *rows)
    t.check(len(by_name) == len(want),
            "a .claude folder is read the same as the folder holding it")
    t.check(exits == (1, 0) and printed.getvalue().count("\n") == len(want),
            "the root given is the one read: its rows print and exit 1, a"
            " root with no skills exits 0", str(exits), printed.getvalue())
    t.check(body("text\n---\nmore") == [(1, "text"), (2, "---"), (3, "more")],
            "a rule line below the first is no frontmatter")
    t.check("tap.py" in scripts_of(pathlib.Path("/nonexistent")),
            "the global scripts count when the root has none")
    t.check(verbs("# head\n\nv.sh\tcontract\nw.py\tc\n") == {"v.sh", "w.py"},
            "a project verb counts, by its listed name")
    t.check(body("no frontmatter") == [(1, "no frontmatter")],
            "a file with no frontmatter is all body")
    t.check(body("---\nname: x\n") == [(1, "---"), (2, "name: x"), (3, "")],
            "an unclosed frontmatter is read as body")
    t.check(not bare_call({"run.sh"}, ""), "an empty span is no call")
    t.check(not bare_call({"run.sh"}, "other.sh go"),
            "a word that is no script is no call")
    return t.end()


def main(args: list[str]) -> int:
    if args[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if args[:1] == ["--self-test"]:
        return self_test()
    if any(a.startswith("-") for a in args):
        print(f"script_call_lint.py: unknown option: {args}", file=sys.stderr)
        return 2
    rows = [r for root in args or ["~/.claude"] for r in lint(root)]
    if not rows:
        return 0
    print("\n".join(rows))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
