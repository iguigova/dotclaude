#!/usr/bin/env python3
"""ask_rate.py — how often the user takes the option a question dialog marks (Recommended), and whether that is rising.

Reads every AskUserQuestion the user answered in the transcripts under
~/.claude/projects (ASK_RATE_PROJECTS names another folder), each dialog
once by its tool use id and question. A dialog counts when it is a single
choice with an option marked (Recommended); the user took the pick when the
answer starts with that option's label, a note after it included.

Each dialog is an approval or a judgment call:

  approval  consent to one action already shown or specified: the
            recommended label opens with an approval verb (APPROVAL_VERB),
            or the question is a yes/no question (YES_NO) and another
            option declines or defers (DECLINE)
  judgment  every other dialog: a choice between courses

The sort reads only the words of the dialog, so it misfiles some. A
misfiled share that holds steady moves both windows alike, so a rise
between them is read, but no judgment-call rate is quoted as exact.

A rise is the judgment calls of the last RECENT_DAYS days taking the pick
more often than those of the RECENT_DAYS days before them, by a one-sided
two-proportion test at ALPHA with at least MIN_EACH dialogs on each side.
Two windows of equal length let a rate that has settled clear the report,
where a baseline of all history would hold an old climb against it forever.
ALPHA is strict because the test runs every day on overlapping windows.

This rate cannot tell a good pick from anchoring: the pick is meant to be
right, so a high rate fits both. Only dialogs whose pick is withheld at
random, compared with those that show it, give that baseline.

Exit 0 no rise, 1 a rise and the report names it, 2 usage, 75 no
transcripts to read.

Usage:
  ask_rate.py               print the rates now
  ask_rate.py --write FILE  the report into FILE instead, written only on a
                            rise and removed otherwise; prints nothing
  ask_rate.py --self-test

A transcript line that does not parse, such as the last line of a session
still writing, is counted and named in the rates, never read as an answer.
"""

from __future__ import annotations

import glob
import json
import math
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

TAG = "(Recommended)"
PROJECTS = "~/.claude/projects"
RECENT_DAYS = 90
MIN_EACH = 100
ALPHA = 0.01
APPROVAL_VERB = re.compile(
    r"^(post|publish|push|approve|commit|send|go|delete|react|log|rerun|merge|ship|allow|accept|apply)\b", re.I
)
DECLINE = re.compile(
    r"^(don'?t|do not|not yet|hold|change|edit|revise|tell me|stop|skip|no reaction|keep it|keep both"
    r"|leave (it|both|the|this|\w+ as)|cancel|later)\b",
    re.I,
)
YES_NO = re.compile(
    r"^(post|should i|shall i|may i|can i|commit|edit|delete|merge|write|log|send|publish|push|react|swap"
    r"|file|create|open|run|approve|update|make|put|add|is|are|do you want me)\b",
    re.I,
)
ASKED = re.compile(r"[^.?!]*\?")


@dataclass(frozen=True)
class Answer:
    day: str
    kind: str
    took: bool


@dataclass(frozen=True)
class Rate:
    took: int
    of: int

    def share(self) -> float:
        return self.took / self.of if self.of else 0.0


# ---------------------------------------------------------------- reading


def transcripts(root: Path) -> list[str]:
    return glob.glob(str(root / "**" / "*.jsonl"), recursive=True)


def records(path: str, bad: list[str]):
    """Each parsed line that may hold answers; a line that does not parse goes into bad."""
    with open(path, errors="replace") as handle:
        for line in (line for line in handle if '"answers"' in line):
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                bad.append(path)


def tool_use_id(record: dict) -> str | None:
    content = record.get("message", {}).get("content")
    results = [c for c in content if isinstance(c, dict) and c.get("type") == "tool_result"] if isinstance(content, list) else []
    return results[0].get("tool_use_id") if results else None


def dialogs(record: dict):
    """(key, day, question, answer) for each question the record answers."""
    result = record.get("toolUseResult")
    if not isinstance(result, dict) or "questions" not in result:
        return
    for question in result["questions"]:
        answer = result.get("answers", {}).get(question.get("question"))
        if answer is not None:
            key = (tool_use_id(record), question.get("question"))
            yield key, record.get("timestamp", "")[:10], question, answer


# ---------------------------------------------------------------- sorting


def recommended(question: dict) -> str | None:
    labels = [option.get("label", "") for option in question.get("options", [])]
    return None if question.get("multiSelect") else next((label for label in labels if TAG in label), None)


def asked(text: str) -> str:
    """The question's last sentence that asks, the context before it dropped."""
    sentences = ASKED.findall(text)
    return (sentences[-1] if sentences else text).strip()


def kind(question: dict, pick: str) -> str:
    others = [option.get("label", "") for option in question.get("options", []) if option.get("label") != pick]
    declines = any(DECLINE.match(label) for label in others)
    yes_no = bool(YES_NO.match(asked(question.get("question", ""))))
    return "approval" if APPROVAL_VERB.match(pick) or (yes_no and declines) else "judgment"


def answer_of(day: str, question: dict, answer: str) -> Answer | None:
    pick = recommended(question)
    return Answer(day, kind(question, pick), answer.startswith(pick)) if pick else None


def answers(paths: list[str], bad: list[str]) -> list[Answer]:
    seen, found = set(), []
    for record in (record for path in paths for record in records(path, bad)):
        for key, day, question, answer in dialogs(record):
            counted = answer_of(day, question, answer) if key not in seen else None
            seen.add(key)
            found += [counted] if counted else []
    return found


# ---------------------------------------------------------------- the test


def windows(found: list[Answer], what: str, today: date) -> tuple[Rate, Rate]:
    """The dialogs of one kind in the RECENT_DAYS days before the last RECENT_DAYS, and in those."""
    start, cutoff = ((today - timedelta(days=n * RECENT_DAYS)).isoformat() for n in (2, 1))
    picked = [a for a in found if a.kind == what]
    earlier = [a for a in picked if start <= a.day < cutoff]
    recent = [a for a in picked if a.day >= cutoff]
    return Rate(sum(a.took for a in earlier), len(earlier)), Rate(sum(a.took for a in recent), len(recent))


def rise_p(earlier: Rate, recent: Rate) -> float:
    """One-sided p that the recent share exceeds the earlier one by chance alone."""
    pooled = (earlier.took + recent.took) / (earlier.of + recent.of)
    spread = math.sqrt(pooled * (1 - pooled) * (1 / earlier.of + 1 / recent.of))
    return 0.5 * math.erfc((recent.share() - earlier.share()) / spread / math.sqrt(2)) if spread else 1.0


def rising(earlier: Rate, recent: Rate) -> bool:
    enough = min(earlier.of, recent.of) >= MIN_EACH
    return enough and rise_p(earlier, recent) < ALPHA  # mutation: equivalent — no p lands exactly on ALPHA


# ---------------------------------------------------------------- output


def rate_line(what: str, earlier: Rate, recent: Rate) -> str:
    p = f"p={rise_p(earlier, recent):.3f}" if earlier.of and recent.of else "p=n/a"
    return (
        f"{what:8} last {RECENT_DAYS} days {recent.share():.0%} of {recent.of},"
        f" before {earlier.share():.0%} of {earlier.of}, {p}"
    )


def rates(found: list[Answer], bad: list[str], today: date) -> str:
    lines = [rate_line(what, *windows(found, what, today)) for what in ("judgment", "approval")]
    lines += [f"unreadable lines: {len(bad)}, in {len(set(bad))} transcripts"] if bad else []
    return "\n".join(lines) + "\n"


def report(found: list[Answer], today: date) -> str:
    """The rise, with what it cannot say; empty when there is none."""
    earlier, recent = windows(found, "judgment", today)
    if not rising(earlier, recent):
        return ""
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    return (
        f"ask_rate {when}: judgment calls take Claude's recommended option more often than before\n"
        f"{rate_line('judgment', earlier, recent)}\n"
        "A high rate fits good picks and anchoring alike; `ask_rate.py --help` says what would tell them apart.\n"
    )


def write(text: str, out: Path) -> None:
    if text:
        out.write_text(text)
    else:
        out.unlink(missing_ok=True)


def parse(argv: list[str]) -> tuple[Path | None] | None:
    """The --write file, or None for a usage error."""
    if not argv:
        return (None,)
    return (Path(argv[1]),) if len(argv) == 2 and argv[0] == "--write" else None


def main(argv: list[str], root: Path, today: date) -> int:
    parsed = parse(argv)
    if parsed is None:
        print(__doc__, file=sys.stderr)
        return 2
    paths = transcripts(root)
    if not paths:
        print(f"ask_rate: no transcripts under {root}; nothing measured", file=sys.stderr)
        return 75
    bad: list[str] = []
    found = answers(paths, bad)
    (out,) = parsed
    if out is None:
        print(rates(found, bad, today), end="")
    else:
        write(report(found, today), out)
    return 1 if report(found, today) else 0


# ---------------------------------------------------------------- self-test


def self_test() -> int:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from tap import Tap, scratch

    t = Tap()
    with scratch() as d:
        self_test_sort(t)
        self_test_reading(t, Path(d))
        self_test_rise(t)
        self_test_output(t, Path(d))
    return t.end()


def self_test_question(text: str, *labels: str, multi: bool = False) -> dict:
    return {"question": text, "multiSelect": multi, "options": [{"label": label} for label in labels]}


def self_test_sort(t) -> None:
    q = self_test_question
    t.check(
        kind(q("How should this go?", "Post it (Recommended)", "Post as comment"), "Post it (Recommended)") == "approval",
        "a recommended label opening with an approval verb is an approval, whatever the question",
    )
    t.check(
        kind(q("Context first. Should I make it?", "Make it (Recommended)", "Don't"), "Make it (Recommended)")
        == "approval",
        "a yes/no question, read from its last asking sentence, with an option that declines is an approval",
    )
    t.check(
        kind(q("Which name?", "Short (Recommended)", "Leave it as is"), "Short (Recommended)") == "judgment",
        "a question that is not yes/no is a judgment call, though an option declines",
    )
    t.check(
        kind(q("Should the limit be a formula?", "Yes (Recommended)", "A constant"), "Yes (Recommended)") == "judgment",
        "a yes/no question with no option that declines is a judgment call",
    )
    t.check(asked("no question mark here") == "no question mark here", "a question with no ? is read whole")
    t.check(
        recommended(q("Which?", "A", "B")) is None and recommended(q("Which?", "A (Recommended)", "B", multi=True)) is None,
        "a dialog with no recommended option, or a multiple choice, is not counted",
    )
    picked = q("Which?", "A (Recommended)", "B")
    t.check(
        [answer_of("d", picked, a).took for a in ("A (Recommended)", "A (Recommended), and soon", "B", "my own")]
        == [True, True, False, False],
        "the pick is taken when the answer starts with its label, a note after it included",
    )


def self_test_line(tool_id: str, day: str, text: str, answer: str, *labels: str) -> str:
    return json.dumps({
        "timestamp": f"{day}T10:00:00.000Z",
        "message": {"content": [{"type": "tool_result", "tool_use_id": tool_id}]},
        "toolUseResult": {"questions": [self_test_question(text, *labels)], "answers": {text: answer}},
    }) + "\n"


def self_test_reading(t, d: Path) -> None:
    root = d / "projects"
    (root / "p" / "sub").mkdir(parents=True)
    one = self_test_line("t1", "2026-12-01", "Which?", "A (Recommended)", "A (Recommended)", "B")
    (root / "p" / "s.jsonl").write_text(one + one + self_test_line("t2", "2026-12-02", "Which?", "B", "A (Recommended)", "B"))
    (root / "p" / "sub" / "agent.jsonl").write_text(one + '{"answers": broken\n' + '{"answers": 1, "message": {}}\n')
    bad: list[str] = []
    found = answers(transcripts(root), bad)
    t.check(
        [(a.day, a.took) for a in sorted(found, key=lambda a: a.day)] == [("2026-12-01", True), ("2026-12-02", False)],
        "each dialog counts once by tool use id and question, in nested transcripts too; the same question asked again counts again",
        repr(found),
    )
    t.check(len(bad) == 1 and bad[0].endswith("agent.jsonl"), "a line that does not parse is counted against its transcript", repr(bad))
    t.check(tool_use_id({"message": {"content": "text"}}) is None, "a record whose content is text carries no tool use id")
    mixed = {"message": {"content": [{"type": "text"}, {"type": "tool_result", "tool_use_id": "t9"}]}}
    t.check(tool_use_id(mixed) == "t9", "the tool use id comes from the tool result, past other content")


def self_test_answers(day: str, took: int, of: int) -> list[Answer]:
    return [Answer(day, "judgment", n < took) for n in range(of)]


def self_test_rise(t) -> None:
    today = date(2026, 12, 14)
    start, cutoff = ((today - timedelta(days=n * RECENT_DAYS)).isoformat() for n in (2, 1))
    found = self_test_answers(start, 60, 100) + self_test_answers(cutoff, 80, 100) + [Answer(cutoff, "approval", True)]
    older = self_test_answers((today - timedelta(days=2 * RECENT_DAYS + 1)).isoformat(), 0, 50)
    earlier, recent = windows(found + older, "judgment", today)
    t.check(
        (earlier, recent) == (Rate(60, 100), Rate(80, 100)),
        "a dialog on the start day is earlier and one on the cutoff day recent; older ones and other kinds do not count",
    )
    t.check(rising(earlier, recent), "60% then 80% of 100 each is a rise", f"p={rise_p(earlier, recent)}")
    t.check(abs(rise_p(Rate(60, 100), Rate(80, 100)) - 0.0010141) < 1e-6, "the one-sided p matches the two-proportion z test, z = 3.086")
    t.check(not rising(Rate(60, 100), Rate(80, 99)), "fewer than MIN_EACH on a side is no rise")
    t.check(not rising(Rate(60, 99), Rate(80, 100)), "on either side")
    t.check(not rising(Rate(70, 100), Rate(70, 100)), "the same share is no rise")
    t.check(not rising(Rate(80, 100), Rate(60, 100)), "a fall is no rise")
    t.check(rise_p(Rate(100, 100), Rate(100, 100)) == 1.0, "when every dialog took the pick there is no spread and no rise")


def self_test_output(t, d: Path) -> None:
    import subprocess

    today = date(2026, 12, 14)
    calm = self_test_answers("2026-08-01", 70, 100) + self_test_answers("2026-12-01", 70, 100)
    risen = self_test_answers("2026-08-01", 60, 100) + self_test_answers("2026-12-01", 80, 100)
    t.check(report(calm, today) == "", "no rise reports nothing")
    text = report(risen, today)
    t.check(
        "judgment last 90 days 80% of 100, before 60% of 100, p=0.001" in text and "--help" in text,
        "a rise names both shares and points at what it cannot say",
        text,
    )
    t.check(
        rates([], ["x", "x"], today)
        == f"judgment last {RECENT_DAYS} days 0% of 0, before 0% of 0, p=n/a\napproval last {RECENT_DAYS} days 0% of 0, before 0% of 0, p=n/a\nunreadable lines: 2, in 1 transcripts\n",
        "the rates name both kinds, and the unreadable lines only when there are some",
    )
    t.check(rates([], [], today).count("\n") == 2, "with none unreadable, two lines")
    t.check(
        rate_line("judgment", Rate(0, 0), Rate(1, 2)).endswith("p=n/a")
        and rate_line("judgment", Rate(1, 2), Rate(0, 0)).endswith("p=n/a"),
        "a window with no dialogs has no p, on either side",
    )
    for made in (Answer("d", "judgment", True), Rate(1, 2)):
        try:
            setattr(made, "took", 0)
            t.check(False, f"a {type(made).__name__} is never changed once made")
        except AttributeError:
            t.check(True, f"a {type(made).__name__} is never changed once made")
    out = d / "report"
    write(text, out)
    t.check(out.read_text() == text, "--write writes the report on a rise")
    write("", out)
    t.check(not out.exists(), "and removes it once there is none")
    write("", out)
    t.check(not out.exists(), "removing a report that is not there is no error")
    t.check(parse([]) == (None,) and parse(["--write", "f"]) == (Path("f"),), "the options parse")
    import contextlib
    import io

    for bad in (["--nope"], ["--write"], ["--write", "a", "b"], ["x", "f"]):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            code = main(bad, d, today)
        t.check(code == 2 and "Usage:" in said.getvalue(), f"{' '.join(bad)} is a usage error")
    said = io.StringIO()
    with contextlib.redirect_stderr(said):
        code = main([], d / "none", today)
    t.check(code == 75 and "no transcripts under" in said.getvalue(), "a folder with no transcripts is no answer, said on stderr")
    self_test_main(t, d, today)
    run = subprocess.run([sys.executable, os.path.abspath(__file__), "--help"], capture_output=True, text=True)
    t.check(run.returncode == 0 and run.stdout.startswith("ask_rate.py — "), "--help prints the contract")


def self_test_main(t, d: Path, today: date) -> None:
    import contextlib
    import io

    root = d / "live"
    root.mkdir()
    lines = [self_test_line(f"r{n}", "2026-08-01", "Which?", "B", "A (Recommended)", "B") for n in range(MIN_EACH)]
    lines += [self_test_line(f"s{n}", "2026-12-01", "Which?", "A (Recommended)", "A (Recommended)", "B") for n in range(MIN_EACH)]
    (root / "s.jsonl").write_text("".join(lines))
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        code = main([], root, today)
    t.check(code == 1 and printed.getvalue().startswith("judgment last 90 days 100% of 100, before 0% of 100"), "a run prints the rates and exits 1 on a rise", printed.getvalue())
    out = d / "live.last"
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        code = main(["--write", str(out)], root, today)
    t.check(code == 1 and out.exists() and printed.getvalue() == "", "--write writes the report on a rise and prints nothing")
    (root / "s.jsonl").write_text("".join(lines[:MIN_EACH]))
    t.check(main(["--write", str(out)], root, today) == 0 and not out.exists(), "with no rise it exits 0 and removes the report")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    if sys.argv[1:2] in (["-h"], ["--help"]):
        print(__doc__.strip())
        sys.exit(0)
    sys.exit(main(sys.argv[1:], Path(os.environ.get("ASK_RATE_PROJECTS", os.path.expanduser(PROJECTS))), date.today()))
