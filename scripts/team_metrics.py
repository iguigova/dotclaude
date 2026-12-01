#!/usr/bin/env python3
"""Measure how a team's work flows, period by period, from a collected folder.

Usage:
    team_metrics.py DATA --period month|quarter|<N>d --count K
                    [--end YYYY-MM-DD] [--groups FILE] [--out FILE]
    team_metrics.py --self-test     # fixtures only, no network

DATA is a folder team_metrics_fetch.py wrote. The periods are consecutive:
calendar months or quarters, the last being the last one complete on
--end, or K windows of N days whose last ends on --end. --end defaults to
yesterday, UTC.

--groups names who is in which group, per system, as JSON:
    {"<group>": {"jira": [...], "github": [...], "slack": [...],
                 "confluence": [...]}}
Jira and Confluence take account ids, Jira also display names, GitHub
logins and Slack user ids. Everyone in no group is "others", and bots are
left out. The file names people, so keep it outside any repository.

Two project values shape the Jira measures: team_work_statuses lists the
statuses that mean work has started, one a line, and team_issue_kinds maps
issue types to kinds, one `<type>=<kind>` a line; an unmapped type is
"other".

Output is JSON, on stdout or in --out:
    {"periods": [{"label", "start", "end"}, ...],
     "rows": [{"section", "metric", "group", "values": [...]}, ...]}
one value per period, null where a period has nothing to measure.

Delivered means resolved Done after entering a work status, more than an
hour after it, so tickets closed in bulk without work do not count. A bulk
sweep is BULK or more tickets of one type filed by one person on one day.
A reopen is a resolution cleared. A PR is unreviewed when no person but its
author reviewed it before it merged; a bot's review is no review, and the
time to first review is to the first person's. If DATA holds sentiment/key.tsv and
sentiment/labels.tsv, from team_sentiment_sample.py and a blind labeller,
the labels are counted per period.
"""

import argparse
import collections
import datetime as dt
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.expanduser("~/.claude/scripts"))

from resolve import value  # noqa: E402
from tap import Tap, scratch  # noqa: E402

BULK = 10
HOUR = 3600.0
DONE = "Done"
OTHERS = "others"
REVERT = re.compile(r"\s*revert\b", re.I)
PERIOD = re.compile(r"^(month|quarter|[1-9][0-9]*d)$")


# ── Periods ──────────────────────────────────────────────────────────


def month_start(day: dt.date, back: int) -> dt.date:
    """The first day of the month `back` months before day's month."""
    index = day.year * 12 + day.month - 1 - back
    return dt.date(index // 12, index % 12 + 1, 1)


def calendar_periods(months: int, count: int, end: dt.date) -> list:
    """The `count` whole spans of `months` months that end on or before end."""
    last = month_start(end + dt.timedelta(days=1), 0)
    last = month_start(last, (last.month - 1) % months)
    starts = [month_start(last, months * k) for k in range(count, 0, -1)]
    return [(s, month_start(s, -months) - dt.timedelta(days=1)) for s in starts]


def day_periods(days: int, count: int, end: dt.date) -> list:
    """`count` windows of `days` days, the last ending on end."""
    first = end - dt.timedelta(days=days * count - 1)
    starts = [first + dt.timedelta(days=days * k) for k in range(count)]
    return [(s, s + dt.timedelta(days=days - 1)) for s in starts]


def periods(kind: str, count: int, end: dt.date) -> list:
    """Each period as {label, start, end}, oldest first."""
    if kind == "month":
        spans = calendar_periods(1, count, end)
    elif kind == "quarter":
        spans = calendar_periods(3, count, end)
    else:
        spans = day_periods(int(kind[:-1]), count, end)
    return [
        {"label": f"{s:%d %b}–{e:%d %b %Y}", "start": s.isoformat(), "end": e.isoformat()} for s, e in spans
    ]


def index_of(spans: list, stamp) -> int | None:
    """The index of the period holding an ISO time, or None."""
    day = stamp[:10] if stamp else ""
    hits = [k for k, p in enumerate(spans) if p["start"] <= day <= p["end"]]
    return hits[0] if hits else None


# ── Time and numbers ─────────────────────────────────────────────────


def parse(stamp: str) -> dt.datetime:
    return dt.datetime.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")


def hours(start: str, end: str) -> float:
    return (parse(end) - parse(start)).total_seconds() / HOUR


def slack_day(ts: str) -> str:
    stamp = dt.datetime.fromtimestamp(float(ts), dt.timezone.utc)
    return stamp.strftime("%Y-%m-%dT%H:%M:%S")


def median(xs: list) -> float | None:
    return round(statistics.median(xs), 1) if xs else None


def p85(xs: list) -> float | None:
    return round(sorted(xs)[int(0.85 * len(xs))], 1) if xs else None


def share(part: int, whole: int) -> float | None:
    return round(100.0 * part / whole, 1) if whole else None


# ── Groups ───────────────────────────────────────────────────────────


def group_index(groups: dict, system: str) -> dict:
    """Each person's id in one system, mapped to their group."""
    return {who: name for name, ids in groups.items() for who in ids.get(system, [])}


def group_of(index: dict, *ids) -> str:
    named = [index[i] for i in ids if i in index]
    return named[0] if named else OTHERS


def group_names(groups: dict) -> list:
    return [*groups, OTHERS]


# ── Rows ─────────────────────────────────────────────────────────────


class Rows:
    """Counters per (section, metric, group), one slot per period."""

    def __init__(self, n: int):
        self.n = n
        self.values = {}

    def slot(self, key: tuple) -> list:
        return self.values.setdefault(key, [0] * self.n)

    def add(self, key: tuple, k, amount=1) -> None:
        counts = self.slot(key)
        if k is not None:
            counts[k] += amount

    def put(self, key: tuple, values: list) -> None:
        self.values[key] = values

    def out(self) -> list:
        return [{"section": s, "metric": m, "group": g, "values": v} for (s, m, g), v in self.values.items()]


# ── GitHub ───────────────────────────────────────────────────────────


def is_bot(login) -> bool:
    return not login or login.endswith("[bot]")


def first_reviews(reviews: list) -> dict:
    """Each PR's earliest review by a person other than its author: a bot's review is no review."""
    first = {}
    for r in reviews:
        key = (r["org"], r["repo"], r["n"])
        if not is_bot(r["user"]) and r["user"] != r.get("author") and r.get("submitted"):
            first[key] = min(first.get(key, r["submitted"]), r["submitted"])
    return first


def unreviewed(pr: dict, first: str | None) -> bool:
    return first is None or first > pr["merged"]


def open_at(pr: dict, day: str) -> bool:
    return pr["created"][:10] <= day and not (pr["closed"] and pr["closed"][:10] <= day)


def pr_rows(rows: Rows, spans: list, prs: list, reviews: list, index: dict) -> None:
    first = first_reviews(reviews)
    for pr in (p for p in prs if not is_bot(p["user"])):
        pr_one(rows, spans, pr, first.get((pr["org"], pr["repo"], pr["n"])), group_of(index, pr["user"]))


def pr_one(rows: Rows, spans: list, pr: dict, first, group: str) -> None:
    opened, merged = index_of(spans, pr["created"]), index_of(spans, pr["merged"])
    rows.add(("prs", "opened", group), opened)
    rows.add(("prs", "merged", group), merged)
    for k, p in enumerate(spans):
        rows.add(("prs", "open at period end", group), k if open_at(pr, p["end"]) else None)
    if merged is not None:
        rows.values.setdefault(("_ttm", group, merged), []).append(hours(pr["created"], pr["merged"]))
    pr_review(rows, pr, first, group, opened)


def pr_review(rows: Rows, pr: dict, first, group: str, opened) -> None:
    if opened is None:
        return
    if first:
        rows.values.setdefault(("_ttr", group, opened), []).append(hours(pr["created"], first))
    if pr["merged"]:
        rows.add(("prs", "merged, opened in period", group), opened)
        rows.add(("prs", "merged with no review", group), opened if unreviewed(pr, first) else None)
        rows.add(("prs", "reverts", group), opened if REVERT.match(pr["title"]) else None)


def pr_medians(rows: Rows, groups: list) -> None:
    for g in groups:
        for tag, metric in (("_ttm", "median hours to merge"), ("_ttr", "median hours to first review")):
            rows.put(("prs", metric, g), [median(rows.values.pop((tag, g, k), [])) for k in range(rows.n)])
        merged = rows.values.get(("prs", "merged, opened in period", g), [0] * rows.n)
        bare = rows.values.get(("prs", "merged with no review", g), [0] * rows.n)
        rows.put(("prs", "% merged with no review", g), [share(b, m) for b, m in zip(bare, merged)])


def review_rows(rows: Rows, spans: list, reviews: list) -> None:
    for r in (r for r in reviews if not is_bot(r["user"]) and r["user"] != r.get("author")):
        k = index_of(spans, r.get("submitted"))
        rows.add(("reviews", "reviews given", "all"), k)
        rows.add(("reviewers", r["user"], "all"), k)


# ── Jira ─────────────────────────────────────────────────────────────


def changes(issue: dict):
    """(author name, author id, created, item) for every changelog item."""
    for h in sorted(issue["changelog"]["histories"], key=lambda h: h["created"]):
        who = h.get("author") or {}
        for item in h["items"]:
            yield who.get("displayName"), who.get("accountId"), h["created"], item


def first_work(issue: dict, work: set):
    starts = [at for _, _, at, it in changes(issue) if it["field"] == "status" and it.get("toString") in work]
    return starts[0] if starts else None


def delivered(issue: dict, work: set) -> bool:
    f, started = issue["fields"], first_work(issue, work)
    done = (f.get("resolution") or {}).get("name") == DONE
    return bool(done and started and hours(started, f["resolutiondate"]) > 1)


def kind_of(issue: dict, kinds: dict) -> str:
    return kinds.get(issue["fields"]["issuetype"]["name"], "other")


def person(field) -> tuple:
    field = field or {}
    return field.get("displayName"), field.get("accountId")


def batches(issues: list) -> collections.Counter:
    return collections.Counter(batch_key(i) for i in issues)


def batch_key(issue: dict) -> tuple:
    f = issue["fields"]
    return person(f.get("reporter")), f["created"][:10], f["issuetype"]["name"]


def jira_rows(rows: Rows, spans: list, issues: list, work: set, kinds: dict, index: dict) -> None:
    sizes = batches(issues)
    for issue in issues:
        jira_created(rows, spans, issue, kinds, sizes[batch_key(issue)] >= BULK)
        jira_resolved(rows, spans, issue, work, kinds)
        jira_changes(rows, spans, issue, index)


def jira_created(rows: Rows, spans: list, issue: dict, kinds: dict, bulk: bool) -> None:
    f, kind = issue["fields"], kind_of(issue, kinds)
    k = index_of(spans, f["created"])
    rows.add(("jira", f"created: {kind}", "all"), k)
    rows.add(("jira", f"filed in bulk sweeps: {kind}", "all"), k if bulk else None)
    if not bulk:
        priority = (f.get("priority") or {}).get("name", "none")
        rows.add(("jira", f"reported one by one: {kind} {priority}", "all"), k)


def jira_resolved(rows: Rows, spans: list, issue: dict, work: set, kinds: dict) -> None:
    f = issue["fields"]
    k = index_of(spans, f.get("resolutiondate"))
    if k is None:
        return
    if not delivered(issue, work):
        rows.add(("jira", "closed without work", "all"), k)
        return
    rows.add(("jira", "delivered", "all"), k)
    rows.add(("jira", f"delivered: {kind_of(issue, kinds)}", "all"), k)
    days = hours(first_work(issue, work), f["resolutiondate"]) / 24
    rows.values.setdefault(("_cycle", k), []).append(days)


def jira_changes(rows: Rows, spans: list, issue: dict, index: dict) -> None:
    for name, account, at, item in changes(issue):
        k, group = index_of(spans, at), group_of(index, name, account)
        rows.add(("jira", "edits", group), k)
        field = item["field"]
        if field in ("assignee", "priority", "Sprint"):
            rows.add(("jira", f"{field.lower()} changes", group), k)
        if field == "resolution" and item.get("fromString") and not item.get("toString"):
            rows.add(("jira", "reopens", "all"), k)


def jira_summary(rows: Rows) -> None:
    cycles = [rows.values.pop(("_cycle", k), []) for k in range(rows.n)]
    rows.put(("jira", "median cycle days", "all"), [median(c) for c in cycles])
    rows.put(("jira", "85th percentile cycle days", "all"), [p85(c) for c in cycles])
    done = rows.values.get(("jira", "delivered", "all"), [0] * rows.n)
    reopens = rows.values.get(("jira", "reopens", "all"), [0] * rows.n)
    rows.put(
        ("jira", "reopens per 100 delivered", "all"),
        [share(r, d) for r, d in zip(reopens, done)],
    )


# ── Slack and Confluence ─────────────────────────────────────────────


def is_person(message: dict) -> bool:
    return not (message.get("bot_id") or message.get("subtype")) and bool(message.get("user"))


def slack_rows(rows: Rows, spans: list, messages: list, index: dict) -> None:
    seen = set()
    for m in (m for m in messages if is_person(m)):
        key = (m["channel"], m["ts"])
        if key not in seen:
            seen.add(key)
            slack_one(rows, spans, m, group_of(index, m["user"]))


def slack_one(rows: Rows, spans: list, m: dict, group: str) -> None:
    stamp = slack_day(m["ts"])
    k = index_of(spans, stamp)
    rows.add(("slack", "messages", group), k)
    rows.add(("slack", "weekend messages", group), k if parse(stamp).weekday() >= 5 else None)
    rows.add(("slack", "reactions", group), k, sum(r["count"] for r in m.get("reactions", [])))


def confluence_rows(rows: Rows, spans: list, pages: list, index: dict) -> None:
    for page in pages:
        history = page.get("history") or {}
        author = (history.get("createdBy") or {}).get("accountId")
        rows.add(
            ("confluence", "pages created", group_of(index, author)),
            index_of(spans, history.get("createdDate")),
        )


# ── Sentiment ────────────────────────────────────────────────────────


def read_tsv(path: str) -> list:
    with open(path) as f:
        return [line.rstrip("\n").split("\t") for line in f if line.strip()]


def sentiment_rows(rows: Rows, spans: list, folder: str) -> None:
    key_path, label_path = (os.path.join(folder, "sentiment", n) for n in ("key.tsv", "labels.tsv"))
    if not (os.path.exists(key_path) and os.path.exists(label_path)):
        return
    labels = {r[0]: r[1:] for r in read_tsv(label_path)}
    labels = {k: v + ["0"] for k, v in labels.items()}
    for sample_id, stamp, *_ in read_tsv(key_path):
        label, press = labels[sample_id][:2]
        k = index_of(spans, stamp)
        rows.add(("sentiment", "sampled", "all"), k)
        rows.add(("sentiment", label, "all"), k)
        rows.add(("sentiment", "under pressure", "all"), k if press == "1" else None)


# ── Entry ────────────────────────────────────────────────────────────


def load(folder: str, name: str):
    path = os.path.join(folder, name)
    with open(path) as f:
        return [json.loads(line) for line in f] if name.endswith(".jsonl") else json.load(f)


def measure(folder: str, spans: list, groups: dict, work: set, kinds: dict) -> dict:
    rows = Rows(len(spans))
    pr_rows(
        rows, spans, load(folder, "prs.jsonl"), load(folder, "reviews.jsonl"), group_index(groups, "github")
    )
    pr_medians(rows, group_names(groups))
    review_rows(rows, spans, load(folder, "reviews.jsonl"))
    jira_rows(rows, spans, load(folder, "jira.json"), work, kinds, group_index(groups, "jira"))
    jira_summary(rows)
    slack_rows(rows, spans, load(folder, "slack.jsonl"), group_index(groups, "slack"))
    confluence_rows(rows, spans, load(folder, "confluence.json"), group_index(groups, "confluence"))
    sentiment_rows(rows, spans, folder)
    return {
        "periods": spans,
        "rows": sorted(rows.out(), key=lambda r: (r["section"], r["metric"], r["group"])),
    }


def kinds_from(text: str) -> dict:
    pairs = [line.split("=", 1) for line in text.splitlines() if "=" in line]
    return {t.strip(): k.strip() for t, k in pairs}


def statuses_from(text: str) -> set:
    return {line.strip() for line in text.splitlines() if line.strip()}


def arguments(argv: list) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data")
    parser.add_argument("--period", required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--end", default=(dt.date.today() - dt.timedelta(days=1)).isoformat())
    parser.add_argument("--groups")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    if not PERIOD.match(args.period) or args.count < 1:
        parser.error("--period is month, quarter or <N>d, and --count at least 1")
    return args


def main(argv: list) -> int:
    args = arguments(argv)
    groups = {}
    if args.groups:
        with open(args.groups) as f:
            groups = json.load(f)
    spans = periods(args.period, args.count, dt.date.fromisoformat(args.end))
    result = measure(
        args.data,
        spans,
        groups,
        statuses_from(value("team_work_statuses")),
        kinds_from(value("team_issue_kinds")),
    )
    text = json.dumps(result, indent=1)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")
    else:
        print(text)
    return 0


# ── Self-test ────────────────────────────────────────────────────────


def self_test() -> int:
    t = Tap()
    self_test_periods(t)
    self_test_numbers(t)
    self_test_prs(t)
    self_test_jira(t)
    self_test_edges(t)
    self_test_slack(t)
    with scratch() as d:
        self_test_folder(t, d)
    return t.end()


def self_test_periods(t: Tap) -> None:
    end = dt.date(2026, 11, 29)
    months = periods("month", 2, end)
    t.check(
        [(p["start"], p["end"]) for p in months]
        == [("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-10-31")],
        "months are whole, the last one complete on the end day",
        str(months),
    )
    t.check(
        periods("month", 1, dt.date(2026, 11, 30))[0]["start"] == "2026-11-01",
        "a month ending on the end day counts",
    )
    quarters = periods("quarter", 2, end)
    t.check(
        [(p["start"], p["end"]) for p in quarters]
        == [("2026-04-01", "2026-06-30"), ("2026-07-01", "2026-09-30")],
        "quarters are calendar quarters",
        str(quarters),
    )
    t.check(
        periods("quarter", 1, dt.date(2026, 12, 31))[0]["start"] == "2026-10-01",
        "a quarter ending on the end day counts",
    )
    t.check(
        periods("quarter", 1, dt.date(2027, 1, 15))[0]["end"] == "2026-12-31", "a quarter crosses the year"
    )
    days = periods("38d", 2, end)
    t.check(
        [(p["start"], p["end"]) for p in days]
        == [("2026-09-15", "2026-10-22"), ("2026-10-23", "2026-11-29")],
        "day windows end on the end day",
        str(days),
    )
    t.check(
        days[-1] == {"label": "23 Oct–29 Nov 2026", "start": "2026-10-23", "end": "2026-11-29"},
        "a period is labelled by its first and last day",
        str(days[-1]),
    )
    t.check(
        [
            index_of(days, s)
            for s in ("2026-09-15T00:00:00", "2026-10-22T23:59:00", "2026-10-23", "2026-09-14", None)
        ]
        == [0, 0, 1, None, None],
        "a time falls in the period holding its day",
    )


def self_test_numbers(t: Tap) -> None:
    t.check(hours("2026-10-01T00:00:00.000+0000", "2026-10-01T01:30:00Z") == 1.5, "hours between two stamps")
    t.check((median([1, 2, 10]), median([])) == (2, None), "a median, and none of nothing")
    t.check(p85(list(range(1, 21))) == 18 and p85([]) is None, "the 85th percentile, and none of nothing")
    t.check((share(1, 4), share(1, 0)) == (25.0, None), "a share, and none of a zero whole")
    t.check(slack_day("1798329600") == "2026-12-27T00:00:00", "a Slack ts is a UTC time")
    t.check(
        group_of({"a": "mgmt"}, "x", "a") == "mgmt" and group_of({}, "x") == OTHERS,
        "a person is in the group any of their ids names, else others",
    )
    t.check(
        kinds_from("# c\nBug = bug\nStory=feature\n") == {"Bug": "bug", "Story": "feature"},
        "kinds are read as type=kind lines",
    )
    t.check(
        statuses_from("In Progress\n\n Testing \n") == {"In Progress", "Testing"}, "statuses are one a line"
    )


def pr(n, user, created, merged=None, closed=None, title="x"):
    return {
        "org": "o",
        "repo": "r",
        "n": n,
        "user": user,
        "title": title,
        "created": created,
        "merged": merged,
        "closed": closed or merged,
    }


def self_test_prs(t: Tap) -> None:
    spans = periods("10d", 2, dt.date(2026, 10, 20))
    prs = [
        pr(1, "ann", "2026-10-11T00:00:00Z", "2026-10-12T00:00:00Z"),
        pr(2, "ann", "2026-10-12T00:00:00Z", "2026-10-13T00:00:00Z", title="Revert x"),
        pr(3, "boss", "2026-10-01T00:00:00Z"),
        pr(4, "dep[bot]", "2026-10-12T00:00:00Z", "2026-10-12T01:00:00Z"),
        pr(5, "ann", "2026-10-02T00:00:00Z", None, "2026-10-05T00:00:00Z"),
    ]
    reviews = [
        {"org": "o", "repo": "r", "n": 1, "user": "bo", "author": "ann", "submitted": "2026-10-11T06:00:00Z"},
        {"org": "o", "repo": "r", "n": 1, "user": "bo", "author": "ann", "submitted": "2026-10-11T03:00:00Z"},
        {
            "org": "o",
            "repo": "r",
            "n": 2,
            "user": "ann",
            "author": "ann",
            "submitted": "2026-10-12T01:00:00Z",
        },
        {"org": "o", "repo": "r", "n": 2, "user": "bo", "author": "ann", "submitted": "2026-10-14T00:00:00Z"},
        {
            "org": "o",
            "repo": "r",
            "n": 2,
            "user": "ai[bot]",
            "author": "ann",
            "submitted": "2026-10-12T00:30:00Z",
        },
    ]
    rows = Rows(2)
    pr_rows(rows, spans, prs, reviews, {"boss": "mgmt"})
    pr_medians(rows, ["mgmt", OTHERS])
    review_rows(rows, spans, reviews)
    v = rows.values
    t.check(
        v[("prs", "opened", OTHERS)] == [1, 2] and v[("prs", "opened", "mgmt")] == [1, 0],
        "PRs are counted by group, bots left out",
        str(v),
    )
    t.check(
        v[("prs", "open at period end", "mgmt")] == [1, 1]
        and v[("prs", "open at period end", OTHERS)] == [0, 0],
        "a PR is open at a period's end until it closes",
        str(v),
    )
    t.check(v[("prs", "median hours to merge", OTHERS)] == [None, 24.0], "time to merge", str(v))
    t.check(
        v[("prs", "median hours to first review", OTHERS)] == [None, 25.5],
        "the earliest review by someone else counts, even one after the merge",
        str(v),
    )
    t.check(
        v[("prs", "merged with no review", OTHERS)] == [0, 1]
        and v[("prs", "% merged with no review", OTHERS)] == [None, 50.0],
        "a self-review or one after the merge leaves a PR unreviewed",
        str(v),
    )
    t.check(v[("prs", "reverts", OTHERS)] == [0, 1], "a revert is a PR titled so")
    t.check(
        v[("reviews", "reviews given", "all")] == [0, 3] and v[("reviewers", "bo", "all")] == [0, 3],
        "reviews are counted per reviewer, self-reviews left out",
        str(v),
    )


def issue(key, kind, created, resolved=None, resolution=None, history=(), reporter="Ann", priority="P1"):
    return {
        "key": key,
        "fields": {
            "issuetype": {"name": kind},
            "created": created,
            "resolutiondate": resolved,
            "resolution": {"name": resolution} if resolution else None,
            "reporter": {"displayName": reporter},
            "priority": {"name": priority},
        },
        "changelog": {
            "histories": [
                {"created": at, "author": {"displayName": who, "accountId": "id-" + who}, "items": [item]}
                for at, who, item in history
            ]
        },
    }


def status(to):
    return {"field": "status", "toString": to}


def self_test_jira(t: Tap) -> None:
    spans = periods("10d", 2, dt.date(2026, 10, 20))
    work = {"In Progress"}
    issues = [
        issue(
            "A-1",
            "Bug",
            "2026-10-02T00:00:00",
            "2026-10-14T00:00:00",
            DONE,
            [
                ("2026-10-03T00:00:00", "Ann", status("To Do")),
                ("2026-10-04T00:00:00", "Ann", status("In Progress")),
                ("2026-10-14T00:00:00", "Ann", {"field": "resolution", "fromString": None, "toString": DONE}),
                (
                    "2026-10-15T00:00:00",
                    "Boss",
                    {"field": "resolution", "fromString": DONE, "toString": None},
                ),
                ("2026-10-15T01:00:00", "Boss", {"field": "assignee"}),
            ],
        ),
        issue(
            "A-2",
            "Story",
            "2026-10-12T00:00:00",
            "2026-10-12T00:30:00",
            DONE,
            [("2026-10-12T00:00:00", "Ann", status("In Progress"))],
        ),
        issue("A-3", "Story", "2026-10-12T00:00:00", "2026-10-13T00:00:00", "Won't Do"),
    ]
    issues += [
        issue(f"B-{n}", "Bug", "2026-10-13T00:00:00", reporter="Sweep", priority="P0") for n in range(BULK)
    ]
    rows = Rows(2)
    jira_rows(rows, spans, issues, work, {"Bug": "bug", "Story": "feature"}, {"id-Boss": "mgmt"})
    jira_summary(rows)
    v = rows.values
    t.check(
        v[("jira", "delivered", "all")] == [0, 1] and v[("jira", "delivered: bug", "all")] == [0, 1],
        "a ticket worked for over an hour and resolved Done is delivered",
        str(v),
    )
    t.check(
        v[("jira", "closed without work", "all")] == [0, 2],
        "one resolved within the hour, or not Done, is not",
    )
    t.check(v[("jira", "median cycle days", "all")] == [None, 10.0], "cycle runs from the first work status")
    t.check(
        v[("jira", "reopens", "all")] == [0, 1]
        and v[("jira", "reopens per 100 delivered", "all")] == [None, 100.0],
        "a cleared resolution is a reopen",
        str(v),
    )
    t.check(
        v[("jira", "filed in bulk sweeps: bug", "all")] == [0, BULK]
        and v[("jira", "reported one by one: bug P1", "all")] == [1, 0]
        and ("jira", "reported one by one: bug P0", "all") not in v,
        "a sweep of one type by one person on one day is set apart",
        str(v),
    )
    t.check(
        v[("jira", "assignee changes", "mgmt")] == [0, 1] and v[("jira", "edits", OTHERS)] == [2, 2],
        "changes are counted by the group of whoever made them",
        str(v),
    )
    one_short = [issue(f"C-{n}", "Bug", "2026-10-13T00:00:00", reporter="Few") for n in range(BULK - 1)]
    t.check(batches(one_short)[batch_key(one_short[0])] < BULK, "one short of a sweep is reported one by one")


def self_test_edges(t: Tap) -> None:
    merged = pr(1, "ann", "2026-10-11T00:00:00Z", "2026-10-12T00:00:00Z")
    t.check(
        [
            unreviewed(merged, at)
            for at in ("2026-10-11T23:00:00Z", "2026-10-12T00:00:00Z", "2026-10-12T01:00:00Z", None)
        ]
        == [False, False, True, True],
        "a review at or before the merge counts, one after it or none does not",
    )
    closes = pr(2, "ann", "2026-10-11T09:00:00Z", None, "2026-10-13T09:00:00Z")
    t.check(
        [open_at(closes, day) for day in ("2026-10-10", "2026-10-11", "2026-10-12", "2026-10-13")]
        == [False, True, True, False],
        "a PR is open from the day it opens until the day it closes",
    )
    hour = issue(
        "H-1",
        "Bug",
        "2026-10-01T00:00:00",
        "2026-10-02T01:00:00",
        DONE,
        [("2026-10-02T00:00:00", "Ann", status("In Progress"))],
    )
    t.check(
        not delivered(hour, {"In Progress"}), "resolved exactly an hour after work started is not delivered"
    )
    t.check(
        person({"displayName": "Ann", "accountId": "a1"}) == ("Ann", "a1") and person(None) == (None, None),
        "a person is their name and id, or neither",
    )


def self_test_slack(t: Tap) -> None:
    spans = periods("10d", 1, dt.date(2026, 12, 27))
    messages = [
        {"channel": "c", "user": "U1", "ts": "1798243200.1", "reactions": [{"count": 2}, {"count": 1}]},
        {"channel": "c", "user": "U1", "ts": "1798243200.1"},
        {"channel": "c", "user": "U2", "ts": "1798156800.2"},
        {"channel": "c", "user": "U3", "ts": "1798329600.3", "bot_id": "B"},
        {"channel": "c", "user": "U3", "ts": "1798329600.4", "subtype": "channel_join"},
    ]
    rows = Rows(1)
    slack_rows(rows, spans, messages, {"U2": "mgmt"})
    v = rows.values
    t.check(
        v[("slack", "messages", OTHERS)] == [1] and v[("slack", "messages", "mgmt")] == [1],
        "a message is counted once, by group, bots and joins left out",
        str(v),
    )
    t.check(v[("slack", "reactions", OTHERS)] == [3], "reactions are summed")
    t.check(
        v[("slack", "weekend messages", OTHERS)] == [1]
        and v.get(("slack", "weekend messages", "mgmt")) == [0],
        "a Sunday is a weekend, a Saturday too, a Friday not",
        str(v),
    )
    pages = [{"history": {"createdBy": {"accountId": "a1"}, "createdDate": "2026-12-20T10:00:00.000Z"}}, {}]
    rows = Rows(1)
    confluence_rows(rows, spans, pages, {"a1": "mgmt"})
    t.check(
        rows.values
        == {("confluence", "pages created", "mgmt"): [1], ("confluence", "pages created", OTHERS): [0]},
        "pages are counted by creator",
        str(rows.values),
    )


def self_test_folder(t: Tap, d: str) -> None:
    os.makedirs(os.path.join(d, "sentiment"))
    files = {
        "prs.jsonl": "",
        "reviews.jsonl": "",
        "slack.jsonl": "",
        "jira.json": "[]",
        "confluence.json": "[]",
        "sentiment/key.tsv": "".join(f"{n}\t2026-12-2{n}T00:00:00\tW\n" for n in range(3)),
        "sentiment/labels.tsv": "0\tpos\t1\n1\tneg\n2\tneu\t1\n",
    }
    for name, text in files.items():
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    result = measure(d, periods("10d", 1, dt.date(2026, 12, 27)), {}, set(), {})
    got = {(r["section"], r["metric"]): r["values"] for r in result["rows"]}
    t.check(
        got[("sentiment", "sampled")] == [3]
        and got[("sentiment", "pos")] == [1]
        and got[("sentiment", "under pressure")] == [2],
        "blind labels are joined to their periods; a missing pressure mark is 0",
        str(got),
    )
    t.check(
        got[("jira", "reopens per 100 delivered")] == [None],
        "an empty folder measures without error",
        str(got),
    )
    os.remove(os.path.join(d, "sentiment", "labels.tsv"))
    unlabelled = measure(d, periods("10d", 1, dt.date(2026, 12, 27)), {}, set(), {})
    t.check(
        not [r for r in unlabelled["rows"] if r["section"] == "sentiment"],
        "a sample not yet labelled adds no sentiment rows",
    )
    self_test_main(t, d)


def self_test_main(t: Tap, d: str) -> None:
    import contextlib
    import io
    import subprocess

    project = os.path.join(d, "p")
    os.makedirs(os.path.join(project, ".claude"))
    for name, text in {
        "project": "p\n",
        "team_work_statuses": "In Progress\n",
        "team_issue_kinds": "Bug=bug\n",
    }.items():
        with open(os.path.join(project, ".claude", name), "w") as f:
            f.write(text)
    groups = os.path.join(d, "groups.json")
    with open(groups, "w") as f:
        json.dump({"mgmt": {"slack": ["U1"]}}, f)
    here = os.getcwd()
    os.chdir(project)
    try:
        out = os.path.join(d, "m.json")
        status = main(
            [d, "--period", "10d", "--count", "1", "--end", "2026-12-27", "--groups", groups, "--out", out]
        )
        with open(out) as f:
            written = json.load(f)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            main([d, "--period", "month", "--count", "2", "--end", "2026-12-27"])
    finally:
        os.chdir(here)
    t.check(
        status == 0 and written["periods"][0]["end"] == "2026-12-27", "the command writes its JSON to --out"
    )
    t.check(len(json.loads(printed.getvalue())["periods"]) == 2, "and prints it without --out")
    refused = [
        subprocess.run(
            [sys.executable, __file__, d, "--period", p, "--count", c], capture_output=True
        ).returncode
        for p, c in (("week", "1"), ("10d", "0"), ("0d", "1"))
    ]
    missing = [
        subprocess.run([sys.executable, __file__, d, *flags], capture_output=True).returncode
        for flags in (["--count", "1"], ["--period", "10d"])
    ]
    t.check(
        refused + missing == [2] * 5,
        "a period it does not know, or none, or no count, is a usage error",
        str(refused + missing),
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    sys.exit(main(sys.argv[1:]))
