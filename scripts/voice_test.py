#!/usr/bin/env python3
"""Does the voice review still judge each sample as the user did?

    voice_test.py                    # every case in skills/voice/cases.json
    voice_test.py --self-test

The review is the voice skill's SKILL.md: a reviewer that did not write the text
reads My voice in the credo and the samples, and quotes each passage that fails. A
sample is a text the user liked or rejected ("liked": false). Each is reviewed held
out: in a fresh headless session that sees every other sample but not itself, three
times; it holds when the majority flagged it exactly when the user rejected it. So the
test shows the rules and the other samples carry the user's taste to a text they have
not seen. A sample judged under a voice section outside My voice names it,
"section": "<path>#<heading>", and the reviewer is handed that section as
voice_section.py hands it in a session; a section the path no longer holds stops the
run.

Exit 0 every case held, 1 a case failed, 75 a run got no answer.
"""
import concurrent.futures
import contextlib
import io
import json
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from tap import Tap  # noqa: E402
from voice_section import block, section  # noqa: E402

ROOT = pathlib.Path.home() / ".claude"
CREDO, REVIEW, CASES = ROOT / "credo.md", ROOT / "skills/voice/SKILL.md", ROOT / "skills/voice/cases.json"
RUNS, WORKERS, SECONDS, NO_ANSWER = 3, 6, 300, 75
SHOWN = 80
SESSION = ["-p", "--tools", "", "--no-session-persistence", "--settings", '{"disableAllHooks":true}']


def voice(credo: str) -> str:
    """The credo's My voice section."""
    return section(credo, "My voice")


def other(case: dict, read=lambda path: pathlib.Path(path).expanduser().read_text()) -> str:
    """The voice section a case's rule lives in, `<path>#<heading>`, or "" for My voice alone."""
    if "section" not in case:
        return ""
    path, heading = case["section"].split("#", 1)
    body = section(read(path), heading)
    if not body:
        raise SystemExit(f"voice_test.py: {path} holds no \"## {heading}\" section, which a sample names")
    return block(heading, body)


def instructions(skill: str) -> str:
    """The skill's body, without its frontmatter or the text it is handed."""
    body = re.sub(r"\A---\n.*?\n---\n", "", skill, flags=re.S)
    return body.split("Text to check:")[0].strip()


def prompt(review: str, credo: str, others: list, text: str, extra: str = "") -> str:
    return (f"{instructions(review)}\n\nThe files are inlined here, so read nothing.\n\n"
            f"My voice:\n{voice(credo)}{extra}\n\nCases:\n{json.dumps(others, indent=1)}\n\n"
            f"Text to review:\n{text}\n")


def flagged(reply: str | None) -> bool | None:
    if reply is None or not reply.strip():
        return None
    return not reply.strip().upper().startswith("NONE")


def ask(text: str) -> str | None:
    try:
        done = subprocess.run(["claude", *SESSION, text], capture_output=True, text=True, timeout=SECONDS)
    except subprocess.TimeoutExpired:
        return None
    return done.stdout if done.returncode == 0 else None


def verdict(case: dict, flags: list) -> bool | None:
    if None in flags:
        return None
    return (sum(flags) * 2 > len(flags)) != case["liked"]


def shown(text: str) -> str:
    """A sample's text on one result line: its first SHOWN characters, newlines as spaces."""
    flat = " ".join(text.split())
    return flat if len(flat) <= SHOWN else flat[:SHOWN] + "…"


def held_out(cases: list, case: dict) -> list:
    """Every sample but the one under review."""
    return [c for c in cases if c is not case]


def run(cases: list, review: str, credo: str, asker=ask, runs: int = RUNS) -> int:
    def one(case: dict) -> tuple:
        text = prompt(review, credo, held_out(cases, case), case["text"], other(case))
        flags = [flagged(asker(text)) for _ in range(runs)]
        return verdict(case, flags), flags
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        outcomes = list(pool.map(one, cases))
    for case, (held, flags) in zip(cases, outcomes):
        mark = {True: "ok", False: "FAILED", None: "NO ANSWER"}[held]
        print(f"  {mark:9} {'liked' if case['liked'] else 'rejected':8} {sum(f or 0 for f in flags)}/{len(flags)} flagged  {shown(case['text'])}")
    held = [o[0] for o in outcomes]
    return 1 if False in held else NO_ANSWER if None in held else 0


def main(argv: list) -> int:
    if argv[:1] in (['-h'], ['--help']):
        print(__doc__.strip())
        return 0
    if argv[:1] == ["--self-test"]:
        return self_test()
    if argv:
        print(f"voice_test.py: {argv[0]} is not an argument; it takes none, --help or --self-test",
              file=sys.stderr)
        return 2
    return run(json.loads(CASES.read_text()), REVIEW.read_text(), CREDO.read_text())


def self_test() -> int:
    t = Tap()
    credo = "# C\n## My voice\nTalk, don't write.\n## Next\nx\n"
    t.check(voice(credo) == "Talk, don't write.", "voice() takes only the My voice section")
    doc = "# S\n## Job application voice\nNo small numbers.\n## Formats\ny\n"
    t.check(other({"text": "A", "section": "s.md#Job application voice"}, read=lambda p: doc)
            == block("Job application voice", "No small numbers."),
            "a case naming a section hands the reviewer that section alone, as a session hands it")
    t.check(other({"text": "A"}) == "", "a case naming no section hands only My voice")
    t.check("No small numbers." in prompt("R", credo, [], "A", other({"section": "s#Job application voice"}, read=lambda p: doc)),
            "the named section reaches the prompt")
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            other({"text": "A", "section": "s.md#Gone"}, read=lambda p: doc)
            stopped = False
        except SystemExit:
            stopped = True
    t.check(stopped, "a section the file no longer holds stops the run rather than reviewing without it")
    skill = "---\nname: v\n---\n# V\nRules.\n\nText to check:\n\n$ARGUMENTS\n"
    t.check(instructions(skill) == "# V\nRules.", "the prompt drops the frontmatter and the text placeholder")
    with contextlib.redirect_stderr(io.StringIO()) as err:
        status = main(["--bogus"])
    t.check(status == 2 and "--bogus is not an argument" in err.getvalue(),
            "an unknown argument is a usage error and starts no paid run")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        status = main(["--help"])
    t.check(status == 0 and out.getvalue().startswith("Does the voice review"),
            "--help prints the header and starts no paid run")
    cases = [{"text": "A", "liked": False}, {"text": "B", "liked": True}]
    samples = prompt("R", credo, held_out(cases, cases[0]), "A").split("Text to review")[0]
    t.check('"A"' not in samples and '"B"' in samples, "every other sample is in view, the one under review held out")
    t.check((flagged("NONE"), flagged('"x" — rule'), flagged("")) == (False, True, None),
            "NONE passes, a quoted line flags, an empty reply is no answer")
    t.check(verdict(cases[0], [True, True, False]) and verdict(cases[1], [False, False, True]),
            "the majority of runs decides")
    t.check((shown("a\n\nb"), shown("x" * SHOWN), shown("x" * (SHOWN + 1)))
            == ("a b", "x" * SHOWN, "x" * SHOWN + "…"),
            "a result line shows a sample's text on one line, cut after SHOWN characters")
    t.check(verdict(cases[0], [True, None, True]) is None, "a run with no answer leaves the case unanswered")
    with contextlib.redirect_stdout(io.StringIO()):
        right = run(cases, "R", credo, asker=lambda s: '"A" — r' if "Text to review:\nA" in s else "NONE", runs=1)
        wrong = run(cases, "R", credo, asker=lambda s: "NONE", runs=1)
    t.check((right, wrong) == (0, 1), "run exits 0 when every case holds and 1 when one fails")
    return t.end()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
