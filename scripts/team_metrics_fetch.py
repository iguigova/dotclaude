#!/usr/bin/env python3
"""Collect a date range of a team's tickets, PRs, chat and pages into a folder.

Usage:
    team_metrics_fetch.py OUT --from YYYY-MM-DD --to YYYY-MM-DD
                          [--only jira,github,slack,confluence]
    team_metrics_fetch.py --self-test     # stubbed systems, no network

It writes what team_metrics.py reads, one file per system, each replaced
whole on every run:

    jira.json        every issue in the project's team_jira_projects that
                     was created or updated in the range, as Jira sends it,
                     each with its whole changelog
    prs.jsonl        every PR in the project's github_orgs that was open
                     at some time in the range:
                     {org, repo, n, user, title, created, merged, closed}
    reviews.jsonl    each review on those PRs:
                     {org, repo, n, user, author, submitted, state}
    slack.jsonl      every message and thread reply in the channels the
                     project's team_slack_channels lists by id, each with
                     "channel" added as the channel's current name; replies
                     are read for threads started in range
    confluence.json  every page and blog post created in the range, with
                     its history: who created it and when

It reads Jira and Confluence through jira-search.sh, jira-changelog.sh and
confluence-search.sh, GitHub through gh, and Slack with the project's
slack-token secret. GitHub's search answers at most 1,000 results a query,
so PRs opened in the range are searched a month at a time, and those opened
before it by whether they are still open, closed during it a month at a
time, or closed after it. GitHub's search and Slack's history are paced
under their rate limits. A call that fails on the network (a timeout, a
reset, a 502, 503 or 504, a rate limit) is tried again after 10 and then 60
seconds; any other refusal, or a third failure, ends the run, exit 1,
naming the call.
"""

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.expanduser("~/.claude/scripts"))

from resolve import script, secret_path, value  # noqa: E402
from tap import Tap, scratch  # noqa: E402

SYSTEMS = ("jira", "github", "slack", "confluence")
SLACK_API = "https://slack.com/api"
JIRA_FIELDS = "summary,issuetype,priority,status,resolution,resolutiondate,created,reporter,assignee,project"
SEARCH_PAUSE = 2.1
SLACK_PAUSE = 1.2
PAGE = 100
RETRY_WAITS = (10, 60)
TRANSIENT = re.compile(r"timed out|timeout|connection reset|unexpected EOF|HTTP 50[234]|rate limit", re.I)


class FetchError(Exception):
    """A system refused a call; the message names the call."""


class TransientError(Exception):
    """A call failed on the network, so trying it again can succeed."""


# ── Plumbing, replaced by stubs in the self-test ─────────────────────


def with_retries(attempt, wait=time.sleep):
    """attempt()'s value, tried again after each of RETRY_WAITS while it fails transiently."""
    for pause in (*RETRY_WAITS, None):
        try:
            return attempt()
        except TransientError as error:
            if pause is None:
                raise FetchError(f"{error}, after {len(RETRY_WAITS) + 1} tries") from error
            wait(pause)


def run(*command: str, wait=time.sleep) -> str:
    return with_retries(lambda: run_once(command), wait)


def run_once(command: tuple) -> str:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode == 0:
        return result.stdout
    message = f"{' '.join(command[:3])} exited {result.returncode}: {result.stderr.strip()[:400]}"
    raise (TransientError if TRANSIENT.search(result.stderr) else FetchError)(message)


def slack_call(token: str, method: str, params: dict, wait=time.sleep) -> dict:
    url = f"{SLACK_API}/{method}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    label = slack_label(method, params)
    return with_retries(lambda: slack_ok(label, slack_read(label, request)), wait)


def slack_label(method: str, params: dict) -> str:
    """The call as an error names it: the method, and the channel when there is one."""
    return " ".join([method, *([params["channel"]] if "channel" in params else [])])


def slack_read(method: str, request) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except OSError as error:
        raise TransientError(f"slack {method}: {error}") from error


def slack_ok(method: str, body: dict) -> dict:
    if body.get("error") == "ratelimited":
        raise TransientError(f"slack {method}: ratelimited")
    if not body.get("ok"):
        raise FetchError(f"slack {method}: {body.get('error')}")
    return body


def lines(text: str) -> list:
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


# ── Jira ─────────────────────────────────────────────────────────────


def jira_jql(projects: list, start: str, end: str) -> str:
    keys = ", ".join(projects)
    return (
        f'project in ({keys}) AND (created >= "{start}" OR updated >= "{start}") AND created <= "{end} 23:59"'
    )


def truncated(issue: dict) -> bool:
    log = issue.get("changelog") or {}
    return log.get("total", 0) > len(log.get("histories", []))


def jira(call, projects: list, start: str, end: str) -> list:
    issues = json.loads(
        call(
            script("jira-search.sh"),
            jira_jql(projects, start, end),
            "--all",
            "--raw",
            "--expand",
            "changelog",
            "--max",
            str(PAGE),
            "--fields",
            JIRA_FIELDS,
        )
    )
    for issue in filter(truncated, issues):
        issue["changelog"]["histories"] = json.loads(call(script("jira-changelog.sh"), issue["key"]))
    return issues


# ── GitHub ───────────────────────────────────────────────────────────


def months(start: str, end: str) -> list:
    """(first, last) day pairs covering start..end, a calendar month or less each."""
    spans, day, stop = [], dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    while day <= stop:
        following = (day.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        spans.append((day.isoformat(), min(following - dt.timedelta(days=1), stop).isoformat()))
        day = following
    return spans


def shape_pr(item: dict) -> dict:
    org, repo = item["repository_url"].split("/")[-2:]
    return {
        "org": org,
        "repo": repo,
        "n": item["number"],
        "user": (item.get("user") or {}).get("login"),
        "title": item["title"],
        "created": item["created_at"],
        "merged": (item.get("pull_request") or {}).get("merged_at"),
        "closed": item["closed_at"],
    }


def search_prs(call, pause, query: str) -> list:
    found, page = [], 1
    while True:
        body = json.loads(
            call(
                "gh",
                "api",
                "-X",
                "GET",
                "search/issues",
                "-f",
                f"q={query}",
                "-f",
                f"per_page={PAGE}",
                "-f",
                f"page={page}",
            )
        )
        pause(SEARCH_PAUSE)
        found += body["items"]
        if len(body["items"]) < PAGE:
            return found
        page += 1


def reviews_of(call, pr: dict) -> list:
    pages = json.loads(
        call("gh", "api", "--paginate", "--slurp", f"repos/{pr['org']}/{pr['repo']}/pulls/{pr['n']}/reviews")
    )
    return [
        {
            "org": pr["org"],
            "repo": pr["repo"],
            "n": pr["n"],
            "user": (r.get("user") or {}).get("login"),
            "author": pr["user"],
            "submitted": r.get("submitted_at"),
            "state": r.get("state"),
        }
        for page in pages
        for r in page
    ]


def pr_queries(org: str, start: str, end: str) -> list:
    """Searches that together find every PR open at some time in the range, each under 1,000 results."""
    before = f"org:{org} is:pr created:<{start}"
    spans = months(start, end)
    return [
        *(f"org:{org} is:pr created:{first}..{last}" for first, last in spans),
        f"{before} is:open",
        *(f"{before} closed:{first}..{last}" for first, last in spans),
        f"{before} closed:>{end}",
    ]


def github(call, pause, orgs: list, start: str, end: str) -> tuple:
    prs = {}
    for query in (q for org in orgs for q in pr_queries(org, start, end)):
        for item in search_prs(call, pause, query):
            pr = shape_pr(item)
            prs[(pr["org"], pr["repo"], pr["n"])] = pr
    found = sorted(prs.values(), key=lambda p: p["created"])
    return found, [r for pr in found for r in reviews_of(call, pr)]


# ── Slack ────────────────────────────────────────────────────────────


def epoch(day: str, *, end_of_day: bool = False) -> str:
    stamp = dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc)
    return str(int(stamp.timestamp()) + (86399 if end_of_day else 0))


def paged(slack, pause, method: str, params: dict, key: str) -> list:
    items, cursor = [], ""
    while True:
        body = slack(method, {**params, "limit": 200, **({"cursor": cursor} if cursor else {})})
        pause(SLACK_PAUSE)
        items += body.get(key, [])
        cursor = (body.get("response_metadata") or {}).get("next_cursor", "")
        if not cursor:
            return items


def channel_names(slack, pause, ids: list) -> dict:
    """Each channel id's current name: a channel keeps its id when it is renamed."""
    names = {}
    for cid in ids:
        names[cid] = slack("conversations.info", {"channel": cid})["channel"]["name"]
        pause(SLACK_PAUSE)
    return names


def channel_messages(slack, pause, name: str, cid: str, start: str, end: str) -> list:
    window = {
        "channel": cid,
        "oldest": epoch(start),
        "latest": epoch(end, end_of_day=True),
        "inclusive": "true",
    }
    top = paged(slack, pause, "conversations.history", window, "messages")
    replies = [
        r
        for m in top
        if m.get("reply_count")
        for r in paged(slack, pause, "conversations.replies", {"channel": cid, "ts": m["ts"]}, "messages")[1:]
    ]
    return [{**m, "channel": name} for m in top + replies]


def slack_all(slack, pause, ids: list, start: str, end: str) -> list:
    return [
        m
        for cid, name in channel_names(slack, pause, ids).items()
        for m in channel_messages(slack, pause, name, cid, start, end)
    ]


# ── Confluence ───────────────────────────────────────────────────────


def confluence(call, start: str, end: str) -> list:
    after = (dt.date.fromisoformat(end) + dt.timedelta(days=1)).isoformat()
    cql = f'type in (page, blogpost) and created >= "{start}" and created < "{after}"'
    return json.loads(call(script("confluence-search.sh"), "--raw", "--limit", "100000", cql))


# ── Entry ────────────────────────────────────────────────────────────


def write(folder: str, name: str, rows) -> None:
    path = os.path.join(folder, name)
    with open(path + ".part", "w") as f:
        if name.endswith(".jsonl"):
            f.writelines(json.dumps(r) + "\n" for r in rows)
        else:
            json.dump(rows, f)
    os.replace(path + ".part", path)


def fetch(folder: str, start: str, end: str, only: list, call=run, slack=None, pause=time.sleep) -> None:
    os.makedirs(folder, exist_ok=True)
    if "jira" in only:
        write(folder, "jira.json", jira(call, lines(value("team_jira_projects")), start, end))
    if "github" in only:
        prs, reviews = github(call, pause, lines(value("github_orgs")), start, end)
        write(folder, "prs.jsonl", prs)
        write(folder, "reviews.jsonl", reviews)
    if "slack" in only:
        write(
            folder,
            "slack.jsonl",
            slack_all(slack or token_call(), pause, lines(value("team_slack_channels")), start, end),
        )
    if "confluence" in only:
        write(folder, "confluence.json", confluence(call, start, end))


def token_call():
    with open(secret_path("slack-token")) as f:
        token = f.read().strip()
    return lambda method, params: slack_call(token, method, params)


def arguments(argv: list) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out")
    parser.add_argument("--from", dest="start", required=True, type=dt.date.fromisoformat)
    parser.add_argument("--to", dest="end", required=True, type=dt.date.fromisoformat)
    parser.add_argument("--only", default=",".join(SYSTEMS))
    args = parser.parse_args(argv)
    args.only = args.only.split(",")
    if args.start > args.end or not set(args.only) <= set(SYSTEMS):
        parser.error(f"--from must not follow --to, and --only names some of {','.join(SYSTEMS)}")
    return args


def main(argv: list) -> int:
    args = arguments(argv)
    try:
        fetch(args.out, args.start.isoformat(), args.end.isoformat(), args.only)
    except FetchError as error:
        print(f"team_metrics_fetch: {error}", file=sys.stderr)
        return 1
    return 0


# ── Self-test ────────────────────────────────────────────────────────


def self_test() -> int:
    t = Tap()
    self_test_pure(t)
    with scratch() as d:
        self_test_fetch(t, d)
    return t.end()


def self_test_pure(t: Tap) -> None:
    t.check(
        months("2026-07-15", "2026-09-02")
        == [("2026-07-15", "2026-07-31"), ("2026-08-01", "2026-08-31"), ("2026-09-01", "2026-09-02")],
        "a range is searched a calendar month at a time",
        str(months("2026-07-15", "2026-09-02")),
    )
    t.check(
        months("2026-12-01", "2026-12-01") == [("2026-12-01", "2026-12-01")], "a one-day range is one search"
    )
    t.check(
        months("2026-12-30", "2027-01-01")[-1] == ("2027-01-01", "2027-01-01"), "a range crosses the year"
    )
    t.check(
        (epoch("2026-12-27"), epoch("2026-12-27", end_of_day=True)) == ("1798329600", "1798415999"),
        "a day runs from its first second to its last, UTC",
    )
    t.check(
        jira_jql(["A", "B"], "2026-07-01", "2026-07-31")
        == 'project in (A, B) AND (created >= "2026-07-01" OR updated >= "2026-07-01") '
        'AND created <= "2026-07-31 23:59"',
        "the JQL spans the range by creation or update",
    )
    t.check(
        [truncated({"changelog": {"total": n, "histories": [1, 2]}}) for n in (3, 2)] + [truncated({})]
        == [True, False, False],
        "a changelog is read whole only when search cut it short",
    )
    t.check(lines("# c\nA\n\n B \n") == ["A", "B"], "a value is one entry a line, comments left out")
    t.check(run("printf", "x") == "x", "a command's output is returned")
    try:
        run("false")
        refused = ""
    except FetchError as error:
        refused = str(error)
    t.check(refused.startswith("false exited 1"), "a command that fails is a FetchError naming it", refused)
    t.check(slack_ok("m", {"ok": True}) == {"ok": True}, "a Slack answer that is ok is returned")
    t.check(
        self_test_raised(lambda: slack_ok("conversations.history", {"ok": False, "error": "not_in_channel"}))
        == ("FetchError", "slack conversations.history: not_in_channel"),
        "a refusal from Slack ends the run",
    )
    t.check(
        self_test_raised(lambda: slack_ok("m", {"ok": False, "error": "ratelimited"}))
        == ("TransientError", "slack m: ratelimited"),
        "a Slack rate limit is tried again",
    )
    t.check(
        self_test_raised(lambda: slack_read("m", "http://127.0.0.1:9/nothing"))[0] == "TransientError",
        "a Slack call that cannot connect is tried again",
    )
    self_test_retries(t)
    item = {
        "repository_url": "u/o/r",
        "number": 1,
        "user": None,
        "title": "t",
        "created_at": "c",
        "closed_at": "x",
    }
    t.check(
        (
            shape_pr({**item, "pull_request": {"merged_at": "m"}})["merged"],
            shape_pr(item)["merged"],
            shape_pr(item)["user"],
        )
        == ("m", None, None),
        "a PR's merge time and author come through, or none",
    )
    every = arguments(["o", "--from", "2026-07-01", "--to", "2026-07-01", "--only", ",".join(SYSTEMS)])
    t.check(every.only == list(SYSTEMS), "every system can be named at once")


def self_test_stub_call(seen: list):
    reviews = [
        [{"user": {"login": "bo"}, "submitted_at": "2026-07-02T00:00:00Z", "state": "APPROVED"}],
        [{"user": None, "submitted_at": None, "state": "PENDING"}],
    ]
    items = [
        {
            "repository_url": "https://api.github.com/repos/o/r",
            "number": n,
            "user": {"login": "ann"},
            "title": "t",
            "created_at": "2026-07-01T00:00:00Z",
            "closed_at": None,
            "pull_request": {"merged_at": None},
        }
        for n in range(PAGE)
    ]

    def call(*command):
        seen.append(command)
        name = os.path.basename(command[0])
        if name == "jira-search.sh":
            return json.dumps(
                [
                    {"key": "A-1", "changelog": {"total": 2, "histories": [{"id": "1"}]}},
                    {"key": "A-2", "changelog": {"total": 0, "histories": []}},
                ]
            )
        if name == "jira-changelog.sh":
            return json.dumps([{"id": "1"}, {"id": "2"}])
        if name == "confluence-search.sh":
            return json.dumps([{"id": "9"}])
        if "search/issues" in command:
            return json.dumps({"items": items if command[-1] == "page=1" else items[:1]})
        return json.dumps(reviews)

    return call


def self_test_stub_slack(seen: list):
    def slack(method, params):
        seen.append((method, params))
        if method == "conversations.info":
            return {"ok": True, "channel": {"id": params["channel"], "name": "eng"}}
        if method == "conversations.replies":
            return {"ok": True, "messages": [{"ts": params["ts"]}, {"ts": "2.0", "user": "U2"}]}
        if params.get("cursor"):
            return {"ok": True, "messages": [{"ts": "3.0", "user": "U1"}]}
        return {
            "ok": True,
            "messages": [{"ts": "1.0", "user": "U1", "reply_count": 1}],
            "response_metadata": {"next_cursor": "next"},
        }

    return slack


def self_test_fetch(t: Tap, d: str) -> None:
    project = self_test_project(d)
    calls, slacks, pauses = [], [], []
    here = os.getcwd()
    os.chdir(project)
    try:
        out = os.path.join(d, "out")
        fetch(
            out,
            "2026-07-01",
            "2026-07-31",
            list(SYSTEMS),
            self_test_stub_call(calls),
            self_test_stub_slack(slacks),
            pauses.append,
        )
        missing = slack_label("conversations.info", {"channel": "C9"})
    finally:
        os.chdir(here)
    got = {name: self_test_load(out, name) for name in os.listdir(out)}
    self_test_files(t, got, calls)
    self_test_slack(t, got, slacks, pauses, calls, missing)
    self_test_main(t, d, project)


def self_test_files(t: Tap, got: dict, calls: list) -> None:
    t.check(
        sorted(got) == ["confluence.json", "jira.json", "prs.jsonl", "reviews.jsonl", "slack.jsonl"],
        "one file per system, no part files left",
        str(sorted(got)),
    )
    t.check(
        [len(i["changelog"]["histories"]) for i in got["jira.json"]] == [2, 0],
        "a cut-short changelog is read whole, a whole one left",
        str(got["jira.json"]),
    )
    t.check(
        len(got["prs.jsonl"]) == PAGE
        and got["prs.jsonl"][0]
        == {
            "org": "o",
            "repo": "r",
            "n": 0,
            "user": "ann",
            "title": "t",
            "created": "2026-07-01T00:00:00Z",
            "merged": None,
            "closed": None,
        },
        "a full page of results asks for the next, and PRs are kept once",
        str(got["prs.jsonl"][:1]),
    )
    searches = [c for c in calls if "search/issues" in c]
    t.check(len(searches) == 8, "each search is read to its last page", str(len(searches)))
    t.check(
        pr_queries("o", "2026-07-15", "2026-08-02")
        == [
            "org:o is:pr created:2026-07-15..2026-07-31",
            "org:o is:pr created:2026-08-01..2026-08-02",
            "org:o is:pr created:<2026-07-15 is:open",
            "org:o is:pr created:<2026-07-15 closed:2026-07-15..2026-07-31",
            "org:o is:pr created:<2026-07-15 closed:2026-08-01..2026-08-02",
            "org:o is:pr created:<2026-07-15 closed:>2026-08-02",
        ],
        "PRs opened in the range, and those opened before it still open, closed in it or closed after it",
        str(pr_queries("o", "2026-07-15", "2026-08-02")),
    )
    t.check(
        got["reviews.jsonl"][0]
        == {
            "org": "o",
            "repo": "r",
            "n": 0,
            "user": "bo",
            "author": "ann",
            "submitted": "2026-07-02T00:00:00Z",
            "state": "APPROVED",
        }
        and len(got["reviews.jsonl"]) == 2 * PAGE,
        "each review names its PR's author",
        str(got["reviews.jsonl"][:2]),
    )


def self_test_slack(t: Tap, got: dict, slacks: list, pauses: list, calls: list, missing: str) -> None:
    t.check(
        [m["ts"] for m in got["slack.jsonl"]] == ["1.0", "3.0", "2.0"]
        and {m["channel"] for m in got["slack.jsonl"]} == {"eng"},
        "every page of history, then each thread's replies, named by channel",
        str(got["slack.jsonl"]),
    )
    history = [p for m, p in slacks if m == "conversations.history"][0]
    t.check(
        (history["oldest"], history["latest"]) == ("1782864000", "1785542399"),
        "history is read from the first second of the range to its last",
        str(history),
    )
    t.check(SEARCH_PAUSE in pauses and SLACK_PAUSE in pauses, "searches and Slack calls are paced")
    t.check(
        got["confluence.json"] == [{"id": "9"}]
        and any(
            "--raw" in c and 'created >= "2026-07-01" and created < "2026-08-01"' in c[-1] for c in calls
        ),
        "pages come with their history, the range's last day included",
    )
    self_test_channels(t, slacks, missing)


def self_test_channels(t: Tap, slacks: list, missing: str) -> None:
    looked_up = [p["channel"] for m, p in slacks if m == "conversations.info"]
    t.check(looked_up == ["C1"], "a channel is looked up by its id", str(looked_up))
    t.check(
        (missing, slack_label("conversations.list", {})) == ("conversations.info C9", "conversations.list"),
        "a refusal names the channel when the call has one",
        missing,
    )


def self_test_raised(attempt) -> tuple:
    try:
        attempt()
    except (FetchError, TransientError) as error:
        return type(error).__name__, str(error)
    return None, ""


def self_test_retries(t: Tap) -> None:
    waits = []
    with scratch() as d:
        count = os.path.join(d, "n")
        flaky = (
            f"n=$(cat {count} 2>/dev/null || echo 0); echo $((n+1)) > {count}; "
            '[ "$n" -ge 2 ] && echo done && exit 0; echo "read: connection timed out" >&2; exit 1'
        )
        t.check(
            run("sh", "-c", flaky, wait=waits.append) == "done\n" and waits == list(RETRY_WAITS),
            "a call that times out is tried again after each wait, then succeeds",
            str(waits),
        )
        os.remove(count)
        waits.clear()
        never = self_test_run_raised(["sh", "-c", "echo 'HTTP 503' >&2; exit 1"], waits)
        t.check(
            never
            == (
                "FetchError",
                f"sh -c echo 'HTTP 503' >&2; exit 1 exited 1: HTTP 503, after {len(RETRY_WAITS) + 1} tries",
            )
            and waits == list(RETRY_WAITS),
            "one that keeps failing ends the run after the last try",
            str(never),
        )
        waits.clear()
        refused = self_test_run_raised(["sh", "-c", "echo 'HTTP 404: Not Found' >&2; exit 1"], waits)
        t.check(
            refused[0] == "FetchError" and waits == [], "any other refusal ends the run at once", str(refused)
        )
        calls = []
        tried = with_retries(lambda: calls.append(1) or (len(calls) > 1 or self_test_flake()), waits.append)
        t.check(tried is True and len(calls) == 2, "a Slack call retried succeeds on its next try")


def self_test_flake():
    raise TransientError("slack m: ratelimited")


def self_test_run_raised(command: list, waits: list) -> tuple:
    return self_test_raised(lambda: run(*command, wait=waits.append))


def self_test_project(d: str) -> str:
    project = os.path.join(d, "p")
    os.makedirs(os.path.join(project, ".claude"))
    for name, text in {
        "project": "p\n",
        "team_jira_projects": "A\n",
        "github_orgs": "o\n",
        "team_slack_channels": "C1\n",
    }.items():
        with open(os.path.join(project, ".claude", name), "w") as f:
            f.write(text)
    return project


def self_test_load(folder: str, name: str):
    with open(os.path.join(folder, name)) as f:
        return [json.loads(line) for line in f] if name.endswith(".jsonl") else json.load(f)


def self_test_main(t: Tap, d: str, project: str) -> None:
    usage = [
        subprocess.run([sys.executable, __file__, d, *flags], capture_output=True).returncode
        for flags in (
            ["--from", "2026-07-02", "--to", "2026-07-01"],
            ["--from", "2026-07-01", "--to", "2026-07-01", "--only", "email"],
            ["--to", "2026-07-01"],
            ["--from", "2026-07-01"],
        )
    ]
    t.check(
        usage == [2, 2, 2, 2],
        "a backwards range, an unknown system or a missing end is a usage error",
        str(usage),
    )
    refused = subprocess.run(
        [
            sys.executable,
            __file__,
            os.path.join(d, "o2"),
            "--from",
            "2026-07-01",
            "--to",
            "2026-07-01",
            "--only",
            "slack",
        ],
        capture_output=True,
        text=True,
        cwd=project,
    )
    t.check(
        refused.returncode == 1 and "slack-token" in refused.stderr,
        "a missing credential ends the run, exit 1, naming it",
        refused.stderr,
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    sys.exit(main(sys.argv[1:]))
