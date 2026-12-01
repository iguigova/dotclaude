#!/usr/bin/env python3
"""Draw a blind sample of a team's chat messages for sentiment labelling.

Usage:
    team_sentiment_sample.py DATA --period month|quarter|<N>d --count K
                             [--end YYYY-MM-DD] [--per N] [--seed S]
                             [--channels a,b] [--groups FILE --exclude g,h]
    team_sentiment_sample.py --self-test     # fixtures only

It reads DATA/slack.jsonl, as team_metrics_fetch.py wrote it, and the
periods as team_metrics.py cuts them. From each period it draws --per
(default 200) messages written by a person, with text, from --channels
(default all), leaving out anyone in an --exclude group of --groups. The
draw is seeded (--seed, default 1), so a rerun draws the same messages.

It writes two files under DATA/sentiment/:

    blind.tsv  <id>\\t<text>, shuffled across periods, mentions made
               @person, links <link>, one line, at most 300 characters:
               all a labeller sees
    key.tsv    <id>\\t<UTC time>\\t<user>\\t<channel>, kept from the
               labeller

A labeller who never sees key.tsv writes DATA/sentiment/labels.tsv,
<id>\\t<pos|neu|neg>\\t<1 if under pressure, else 0>, and team_metrics.py
joins the labels to their periods.
"""

import argparse
import datetime as dt
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.expanduser("~/.claude/scripts"))

from resolve import module  # noqa: E402
from tap import Tap, scratch  # noqa: E402

MENTION = re.compile(r"<@U\w+>")
LINK = re.compile(r"<https?://[^>]+>")
WIDTH = 300


def clean(text: str) -> str:
    text = LINK.sub("<link>", MENTION.sub("@person", text))
    return " ".join(text.split())[:WIDTH]


def eligible(m: dict, channels: set, excluded: set) -> bool:
    tm = module("team_metrics")
    in_channel = not channels or m.get("channel") in channels
    return (
        tm.is_person(m) and bool((m.get("text") or "").strip()) and in_channel and m["user"] not in excluded
    )


def by_period(messages: list, spans: list) -> list:
    tm = module("team_metrics")
    pools, seen = [[] for _ in spans], set()
    for m in messages:
        stamp, key = tm.slack_day(m["ts"]), (m.get("channel"), m["ts"])
        k = tm.index_of(spans, stamp)
        if k is not None and key not in seen:
            seen.add(key)
            pools[k].append({**m, "stamp": stamp})
    return pools


def draw(pools: list, per: int, seed: int) -> list:
    rng = random.Random(seed)
    picked = [m for pool in pools for m in rng.sample(pool, min(per, len(pool)))]
    rng.shuffle(picked)
    return picked


def excluded_ids(groups: dict, names: list) -> set:
    return {who for name in names for who in groups.get(name, {}).get("slack", [])}


def write(folder: str, picked: list) -> None:
    os.makedirs(os.path.join(folder, "sentiment"), exist_ok=True)
    with open(os.path.join(folder, "sentiment", "blind.tsv"), "w") as blind:
        blind.writelines(f"{i}\t{clean(m['text'])}\n" for i, m in enumerate(picked))
    with open(os.path.join(folder, "sentiment", "key.tsv"), "w") as key:
        key.writelines(
            f"{i}\t{m['stamp']}\t{m['user']}\t{m.get('channel', '')}\n" for i, m in enumerate(picked)
        )


def arguments(argv: list) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data")
    parser.add_argument("--period", required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--end", default=(dt.date.today() - dt.timedelta(days=1)).isoformat())
    parser.add_argument("--per", type=int, default=200)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--channels", default="")
    parser.add_argument("--groups")
    parser.add_argument("--exclude", default="")
    args = parser.parse_args(argv)
    if not module("team_metrics").PERIOD.match(args.period) or args.count < 1 or args.per < 1:
        parser.error("--period is month, quarter or <N>d, and --count and --per at least 1")
    if args.exclude and not args.groups:
        parser.error("--exclude names groups, so it needs --groups")
    return args


def main(argv: list) -> int:
    args = arguments(argv)
    tm = module("team_metrics")
    groups = {}
    if args.groups:
        with open(args.groups) as f:
            groups = json.load(f)
    spans = tm.periods(args.period, args.count, dt.date.fromisoformat(args.end))
    channels = {c for c in args.channels.split(",") if c}
    excluded = excluded_ids(groups, [g for g in args.exclude.split(",") if g])
    with open(os.path.join(args.data, "slack.jsonl")) as f:
        messages = [m for m in map(json.loads, f) if eligible(m, channels, excluded)]
    picked = draw(by_period(messages, spans), args.per, args.seed)
    write(args.data, picked)
    print(f"{len(picked)} messages in {os.path.join(args.data, 'sentiment', 'blind.tsv')}")
    return 0


# ── Self-test ────────────────────────────────────────────────────────


SELF_TEST_OK = {"user": "U1", "ts": "1798243200.1", "text": "hi", "channel": "eng"}


def self_test() -> int:
    t = Tap()
    self_test_pure(t)
    with scratch() as d:
        self_test_main(t, d)
    return t.end()


def self_test_pure(t: Tap) -> None:
    ok = SELF_TEST_OK
    t.check(
        clean("hi <@U12AB>\nsee <https://x.y/z|z>  now") == "hi @person see <link> now",
        "mentions and links are hidden, and the text is one line",
    )
    t.check(len(clean("x" * 400)) == WIDTH, "a long message is cut")
    cases = [ok, {**ok, "text": " "}, {**ok, "bot_id": "B"}, {**ok, "channel": "other"}, {**ok, "user": "U9"}]
    t.check(
        [eligible(m, {"eng"}, {"U9"}) for m in cases] == [True, False, False, False, False],
        "a person's message with text, in a chosen channel, by no one excluded",
    )
    t.check(
        eligible({**ok, "channel": "other"}, set(), set()), "with no channels chosen, every channel counts"
    )
    t.check(
        excluded_ids({"m": {"slack": ["U9"]}, "x": {"slack": ["U8"]}}, ["m", "y"]) == {"U9"},
        "only the excluded groups' ids are left out",
    )
    spans = module("team_metrics").periods("1d", 2, dt.date(2026, 12, 27))
    pools = by_period([ok, ok, {**ok, "ts": "1798329600.2"}, {**ok, "ts": "1798156800.3"}], spans)
    t.check(
        [len(p) for p in pools] == [1, 1] and pools[1][0]["stamp"] == "2026-12-27T00:00:00",
        "each message lands once in its period, with its UTC time",
        str(pools),
    )
    pools = [list(range(10)), list(range(10, 13))]
    picked = draw(pools, 4, 7)
    t.check(
        len(picked) == 7 and len([p for p in picked if p >= 10]) == 3 and picked == draw(pools, 4, 7),
        "each period gives up to --per, the same draw each time",
    )
    t.check(draw([list(range(50))], 50, 1) != list(range(50)), "the sample is shuffled")


def self_test_main(t: Tap, d: str) -> None:
    import contextlib
    import io

    ok = SELF_TEST_OK
    messages = [ok, {**ok, "ts": "1798329600.2"}, {**ok, "user": "U9", "ts": "1798329600.9"}]
    with open(os.path.join(d, "slack.jsonl"), "w") as f:
        f.writelines(json.dumps(m) + "\n" for m in messages)
    groups = os.path.join(d, "g.json")
    with open(groups, "w") as f:
        json.dump({"m": {"slack": ["U9"]}}, f)
    flags = [
        "--period",
        "1d",
        "--end",
        "2026-12-27",
        "--groups",
        groups,
        "--exclude",
        "m",
        "--channels",
        "eng",
    ]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        status = main([d, *flags, "--count", "2"])
        again = main([d, *flags, "--count", "1", "--per", "1"])
    with open(os.path.join(d, "sentiment", "key.tsv")) as f:
        key = f.read().splitlines()
    t.check(
        status == again == 0 and key == ["0\t2026-12-27T00:00:00\tU1\teng"],
        "a rerun replaces the sample; one period of one message is allowed",
        str(key),
    )
    t.check(out.getvalue().startswith("2 messages in "), "it says how many it drew and where")
    with open(os.path.join(d, "sentiment", "blind.tsv")) as f:
        t.check(f.read() == "0\thi\n", "the blind file holds the text alone")
    self_test_usage(t, d)


def self_test_usage(t: Tap, d: str) -> None:
    import subprocess

    usage = [
        subprocess.run([sys.executable, __file__, d, *flags], capture_output=True).returncode
        for flags in (
            ["--period", "week", "--count", "1"],
            ["--period", "1d", "--count", "0"],
            ["--period", "1d", "--count", "1", "--per", "0"],
            ["--period", "1d", "--count", "1", "--exclude", "m"],
            ["--count", "1"],
            ["--period", "1d"],
        )
    ]
    t.check(
        usage == [2] * 6,
        "a bad period, count, per, an --exclude with no groups, or a missing flag is refused",
        str(usage),
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    sys.exit(main(sys.argv[1:]))
