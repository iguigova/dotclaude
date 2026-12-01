#!/usr/bin/env python3
"""Render team_metrics.py's JSON as one HTML page, every number from the file.

Usage:
    team_metrics_page.py METRICS.json --title TEXT [--notes FILE] [--top N]
                         [--out FILE]
    team_metrics_page.py --self-test     # fixtures only

Each section of the JSON becomes a table: a row per metric and group, a
column per period, the last period marked, and a trend line for the row.
Reviewers are cut to the --top N (default 10) with the most reviews in all.
--notes is plain text, paragraphs split by blank lines, set above the
tables: the reading of the numbers, which only a person or a model can
write. It is escaped, so it carries no markup. The page follows light and
dark mode, needs no script and loads nothing from outside.
"""

import argparse
import html
import json
import os
import sys

sys.path.insert(0, os.path.expanduser("~/.claude/scripts"))

from tap import Tap  # noqa: E402

SECTIONS = (
    ("prs", "Pull requests"),
    ("reviews", "Reviews"),
    ("reviewers", "Top reviewers"),
    ("jira", "Tickets"),
    ("slack", "Chat"),
    ("confluence", "Documentation"),
    ("sentiment", "Sentiment, blind-labelled sample"),
)
SPARK_W, SPARK_H = 96, 24
DARK = "--bg:#171714;--fg:#ecebe6;--mute:#a9a69c;--rule:#3a3934;--acc:#f0a060;--band:#22211d"

STYLE = """
:root{--bg:#fbfaf7;--fg:#1d1d1b;--mute:#5d5b55;--rule:#dedbd2;--acc:#a1440f;--band:#f2efe8}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){DARK}}
:root[data-theme="dark"]{DARK}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:1.6rem;margin:0 0 8px}h2{font-size:1.2rem;margin:32px 0 8px}
p{max-width:70ch}.note{color:var(--mute);font-size:.9rem}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:6px 8px;border-bottom:1px solid var(--rule);text-align:right;white-space:nowrap}
th[scope=row]{text-align:left;font-weight:500;white-space:normal}
thead th{font-size:.85rem;color:var(--mute);font-weight:600}
td.last,th.last{background:var(--band);font-weight:600}
td.spark{width:110px}
svg polyline{fill:none;stroke:var(--acc);stroke-width:2}
""".replace("DARK", DARK)


def cell(v) -> str:
    if v is None:
        return "–"
    return f"{v:,}" if isinstance(v, int) else f"{v:,.1f}"


def spark(values: list) -> str:
    """A trend line, or nothing when fewer than two periods have a value."""
    known = [(k, v) for k, v in enumerate(values) if v is not None]
    if len(known) < 2:
        return ""
    low, high = min(v for _, v in known), max(v for _, v in known)
    span, step = (high - low) or 1, SPARK_W / (len(values) - 1)
    points = " ".join(
        f"{k * step:.1f},{SPARK_H - 2 - (v - low) / span * (SPARK_H - 4):.1f}" for k, v in known
    )
    label = html.escape("trend: " + ", ".join(cell(v) for v in values))
    return (
        f'<svg width="{SPARK_W}" height="{SPARK_H}" viewBox="0 0 {SPARK_W} {SPARK_H}" role="img" '
        f'aria-label="{label}"><polyline points="{points}"/></svg>'
    )


def row_name(row: dict) -> str:
    group = "" if row["group"] == "all" else f" — {row['group']}"
    return html.escape(row["metric"] + group)


def table_row(row: dict) -> str:
    cells = [
        f"<td{' class=last' if k == len(row['values']) - 1 else ''}>{cell(v)}</td>"
        for k, v in enumerate(row["values"])
    ]
    trend = f'<td class="spark">{spark(row["values"])}</td>'
    return f'<tr><th scope="row">{row_name(row)}</th>{"".join(cells)}{trend}</tr>'


def head(periods: list) -> str:
    cols = [
        f'<th scope="col"{" class=last" if k == len(periods) - 1 else ""}>{html.escape(p["label"])}</th>'
        for k, p in enumerate(periods)
    ]
    return f'<thead><tr><th scope="col">Measure</th>{"".join(cols)}<th scope="col">Trend</th></tr></thead>'


def top(rows: list, n: int) -> list:
    return sorted(rows, key=lambda r: -sum(v or 0 for v in r["values"]))[:n]


def section(key: str, title: str, periods: list, rows: list, n: int) -> str:
    mine = [r for r in rows if r["section"] == key]
    if key == "reviewers":
        mine = top(mine, n)
    if not mine:
        return ""
    body = "".join(table_row(r) for r in mine)
    return (
        f'<section aria-labelledby="{key}"><h2 id="{key}">{title}</h2><div class="scroll"><table>'
        f"{head(periods)}<tbody>{body}</tbody></table></div></section>"
    )


def notes(text: str) -> str:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    return "".join(f"<p>{html.escape(p)}</p>" for p in paragraphs)


def page(metrics: dict, title: str, text: str, n: int) -> str:
    periods = metrics["periods"]
    span = f"{periods[0]['start']} to {periods[-1]['end']}" if periods else "no periods"
    body = "".join(section(key, name, periods, metrics["rows"], n) for key, name in SECTIONS)
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title>"
        f"<style>{STYLE}</style></head><body><main><h1>{html.escape(title)}</h1>"
        f'<p class="note">{len(periods)} periods, {span}. The last period is shaded.</p>'
        f"{notes(text)}{body}</main></body></html>\n"
    )


def arguments(argv: list) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("metrics")
    parser.add_argument("--title", required=True)
    parser.add_argument("--notes")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--out")
    return parser.parse_args(argv)


def read(path) -> str:
    if not path:
        return ""
    with open(path) as f:
        return f.read()


def main(argv: list) -> int:
    args = arguments(argv)
    text = page(json.loads(read(args.metrics)), args.title, read(args.notes), args.top)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    return 0


# ── Self-test ────────────────────────────────────────────────────────


SELF_TEST_PERIODS = [
    {"label": "Jan", "start": "2026-01-01", "end": "2026-01-31"},
    {"label": "Feb <b>", "start": "2026-02-01", "end": "2026-02-28"},
]
SELF_TEST_ROWS = [
    {"section": "prs", "metric": "merged", "group": "all", "values": [3, 1234]},
    {"section": "prs", "metric": "median hours", "group": "mgmt", "values": [None, 2.25]},
    {"section": "reviewers", "metric": "ann", "group": "all", "values": [1, 1]},
    {"section": "reviewers", "metric": "bo", "group": "all", "values": [5, None]},
    {"section": "elsewhere", "metric": "x", "group": "all", "values": [9, 9]},
]


def self_test() -> int:
    t = Tap()
    self_test_page(t)
    self_test_spark(t)
    self_test_main(t)
    return t.end()


def self_test_page(t: Tap) -> None:
    periods, rows = SELF_TEST_PERIODS, SELF_TEST_ROWS
    out = page({"periods": periods, "rows": rows}, "Team & flow", "First <i>.\n\n\nSecond.", 1)
    t.check(
        '<th scope="col">Jan</th><th scope="col" class=last>Feb &lt;b&gt;</th>' in out,
        "the last period's column is marked, the others not",
        out,
    )
    t.check(
        (cell(None), cell(1234), cell(2.25), cell(0)) == ("–", "1,234", "2.2", "0"),
        "a number is grouped, a ratio has one decimal, nothing is a dash",
    )
    t.check(
        '<th scope="row">median hours — mgmt</th><td>–</td><td class=last>2.2</td>' in out,
        "a group's row is named for it, the last period marked",
        out,
    )
    t.check('<th scope="row">merged</th>' in out, "a whole-team row carries no group")
    t.check(">bo<" in out and ">ann<" not in out, "only the top reviewers by total are kept")
    t.check(
        ">x<" not in out and 'id="sentiment"' not in out, "a section not listed, or with no rows, is left out"
    )
    t.check(
        "Feb &lt;b&gt;" in out
        and "Team &amp; flow" in out
        and "<p>First &lt;i&gt;.</p><p>Second.</p>" in out,
        "labels, title and notes are escaped; notes split on blank lines",
        out,
    )
    t.check("2 periods, 2026-01-01 to 2026-02-28" in out, "the span is stated from the periods")
    t.check(
        page({"periods": [], "rows": []}, "T", "", 1).count("<section") == 0, "an empty file is an empty page"
    )


def self_test_spark(t: Tap) -> None:
    t.check(spark([1, None]) == "" and spark([None, None, 3]) == "", "a trend needs two known values")
    t.check(
        'points="0.0,22.0 96.0,2.0"' in spark([1, 3]) and 'points="0.0,22.0 48.0,22.0' in spark([2, 2, 5]),
        "a trend rises with its values, a flat start stays at the floor",
        spark([1, 3]),
    )
    t.check(
        'aria-label="trend: 1, –, 3"' in spark([1, None, 3])
        and 'points="0.0,22.0 96.0,2.0"' in spark([1, None, 3]),
        "a gap keeps its place on the line and in the label",
        spark([1, None, 3]),
    )
    t.check(notes("") == "" and read(None) == "", "no notes is nothing")


def self_test_main(t: Tap) -> None:
    import contextlib
    import io
    import subprocess
    import tempfile

    periods, rows = SELF_TEST_PERIODS, SELF_TEST_ROWS
    with tempfile.TemporaryDirectory() as d:
        path, note, target = (os.path.join(d, n) for n in ("m.json", "n.txt", "p.html"))
        with open(path, "w") as f:
            json.dump({"periods": periods, "rows": rows}, f)
        with open(note, "w") as f:
            f.write("Read me.")
        main([path, "--title", "T", "--notes", note, "--out", target])
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            main([path, "--title", "T"])
        written = read(target)
        untitled = subprocess.run([sys.executable, __file__, path], capture_output=True).returncode
    t.check(
        "<p>Read me.</p>" in written and ">bo<" in written and ">ann<" in written,
        "the command writes the page to --out, ten reviewers by default",
        written[-400:],
    )
    t.check(printed.getvalue().startswith("<!doctype html>"), "and prints it without --out")
    t.check(untitled == 2, "a page with no title is a usage error")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    sys.exit(main(sys.argv[1:]))
