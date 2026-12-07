#!/usr/bin/env python3
"""Does the voice review still judge each sample as the user did?

    voice_test.py                    # every sample this folder's session reads
    voice_test.py --self-test

The review is the voice skill's SKILL.md: a reviewer that did not write the text
reads My voice in the credo, every voice and the samples, and quotes each
passage that fails. A sample is a text the user liked or rejected ("liked": false),
in voices/samples.json of the project this runs in and of ~/.claude, as
voice_context.py reads them. Each is reviewed held out: in a fresh headless session
that sees every other sample but not itself, three times; it holds when the majority
flagged it exactly when the user rejected it. So the test shows the rules and the
other samples carry the user's taste to a text they have not seen. A sample judged
under a writer's voice names it, "voice": "<name>", and its brief names that voice
as a writing skill's does; a voice no layer holds stops the run. The prompt is
voice_context.py's context and the effort is the one the skill's frontmatter sets,
so the test reviews as a session does.

Exit 0 every case held, 1 a case failed, 75 a run got no answer.
"""
import concurrent.futures
import contextlib
import functools
import io
import os
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from tap import Tap  # noqa: E402
from voice_context import HOME, context, my_voice, roots, samples, voices  # noqa: E402

REVIEW = HOME / "skills/voice/SKILL.md"
RUNS, WORKERS, SECONDS, NO_ANSWER = 3, 6, 300, 75
SHOWN = 80
SESSION = ["-p", "--tools", "", "--no-session-persistence", "--settings", '{"disableAllHooks":true}']


def brief(case: dict, held: dict) -> str:
    """What a writing skill hands the reviewer for this case: the voice it names, then the text."""
    if "voice" not in case:
        return case["text"]
    if case["voice"] not in held:
        raise SystemExit(f"voice_test.py: no layer holds voices/{case['voice']}.md, which a sample names")
    return f"Voice: {case['voice']}\n\n{case['text']}"


def instructions(skill: str) -> str:
    """The skill's body, without its frontmatter, its context line or the text it is handed."""
    body = re.sub(r"\A---\n.*?\n---\n", "", skill, flags=re.S)
    return body.split("!`")[0].strip()


def prompt(review: str, mine: str, held: dict, others: list, text: str) -> str:
    return f"{instructions(review)}\n\n{context(mine, held, others)}\n\nText to check:\n\n{text}\n"


def flagged(reply: str | None) -> bool | None:
    if reply is None or not reply.strip():
        return None
    return not reply.strip().upper().startswith("NONE")


def effort(skill: str) -> str:
    """The effort level the skill's frontmatter sets for its reviewer."""
    level = re.search(r"\A---\n(?:(?!---\n).*\n)*?effort: (\w+)\n", skill)
    if level is None:
        raise SystemExit("voice_test.py: the voice skill's frontmatter sets no effort")
    return level[1]


def ask(level: str, text: str) -> str | None:
    command = ["claude", *SESSION, "--effort", level, text]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=SECONDS)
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


def run(cases: list, review: str, mine: str, held: dict, asker, runs: int = RUNS) -> int:
    def one(case: dict) -> tuple:
        text = prompt(review, mine, held, held_out(cases, case), brief(case, held))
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
    places = roots(os.getcwd())
    review = REVIEW.read_text()
    asker = functools.partial(ask, effort(review))
    return run(samples(places), review, my_voice(), voices(places), asker)


def self_test() -> int:
    t = Tap()
    held = {"job-application": "# Job application voice\nNo small numbers.\n"}
    t.check(brief({"text": "A", "voice": "job-application"}, held) == "Voice: job-application\n\nA",
            "a case naming a voice opens its brief with that voice, as a writing skill's does")
    t.check(brief({"text": "A"}, held) == "A", "a case naming no voice is its text alone")
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            brief({"text": "A", "voice": "gone"}, held)
            stopped = False
        except SystemExit:
            stopped = True
    t.check(stopped, "a voice no layer holds stops the run rather than reviewing without it")
    skill = "---\nname: v\n---\n# V\nRules.\n\n!`voice_context.py`\n\nText to check:\n\n$ARGUMENTS\n"
    t.check(instructions(skill) == "# V\nRules.", "the prompt drops the frontmatter, the context line and the text placeholder")
    t.check(effort("---\nname: v\neffort: high\n---\n# V\n") == "high", "the reviewer's effort is the skill's own")
    try:
        effort("---\nname: v\n---\n# V\neffort: low\n")
        stopped = False
    except SystemExit:
        stopped = True
    t.check(stopped, "a skill whose frontmatter sets no effort stops the run, whatever its body says")
    full = prompt(skill, "Talk.", held, [], "A")
    t.check(full == f"# V\nRules.\n\n{context('Talk.', held, [])}\n\nText to check:\n\nA\n",
            "the prompt is the skill's rules, the session's context, then the text")
    with contextlib.redirect_stderr(io.StringIO()) as err:
        status = main(["--bogus"])
    t.check(status == 2 and "--bogus is not an argument" in err.getvalue(),
            "an unknown argument is a usage error and starts no paid run")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        status = main(["--help"])
    t.check(status == 0 and out.getvalue().startswith("Does the voice review"),
            "--help prints the header and starts no paid run")
    cases = [{"text": "A", "liked": False}, {"text": "B", "liked": True}]
    seen = prompt("R", "M", {}, held_out(cases, cases[0]), "A").split("Text to check")[0]
    t.check('"A"' not in seen and '"B"' in seen, "every other sample is in view, the one under review held out")
    t.check((flagged("NONE"), flagged('"x" — rule'), flagged("")) == (False, True, None),
            "NONE passes, a quoted line flags, an empty reply is no answer")
    t.check(verdict(cases[0], [True, True, False]) and verdict(cases[1], [False, False, True]),
            "the majority of runs decides")
    t.check((shown("a\n\nb"), shown("x" * SHOWN), shown("x" * (SHOWN + 1)))
            == ("a b", "x" * SHOWN, "x" * SHOWN + "…"),
            "a result line shows a sample's text on one line, cut after SHOWN characters")
    t.check(verdict(cases[0], [True, None, True]) is None, "a run with no answer leaves the case unanswered")
    with contextlib.redirect_stdout(io.StringIO()):
        right = run(cases, "R", "M", {}, asker=lambda s: '"A" — r' if s.endswith("Text to check:\n\nA\n") else "NONE", runs=1)
        wrong = run(cases, "R", "M", {}, asker=lambda s: "NONE", runs=1)
    t.check((right, wrong) == (0, 1), "run exits 0 when every case holds and 1 when one fails")
    return t.end()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
