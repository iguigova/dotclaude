#!/usr/bin/env python3
"""wall_check.py — refuse a text people would find a wall: one dense
paragraph, or a long text with no list, table or heading.

Usage:
    wall_check.py [file]     # text from file, or stdin if omitted
    wall_check.py --self-test

Two measures, each a range. A text over the lower bound goes out with a
warning on stderr; a text at the upper bound is refused.

    a prose paragraph        warn over 59 words    refuse from 122
    a text with no structure warn over 135 words   refuse from 155

A paragraph is a run of lines that are not a list item, a table row, a
heading or part of a code block. A text has structure when it holds any
of those. Markdown (``- ``, ``1. ``, ``# ``, ``|``) and Jira wiki
(``* ``, ``# ``, ``h3. ``, ``||``) are both read.

Each lower bound is the longest text of its kind the user kept, and each
upper bound the shortest they sent back as too much. A text that lands
outside a range moves the bound.

jira-comment.sh and slack_post.py run it on every text before sending it.

Exit 0 when the text may go (warnings on stderr), 1 when it is refused,
2 on a usage error or an unreadable file.
"""
import argparse
import re
import sys
from collections import namedtuple
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

from tap import Tap, scratch

Range = namedtuple('Range', 'kept sent_back')
PARAGRAPH = Range(kept=59, sent_back=122)
UNSTRUCTURED = Range(kept=135, sent_back=155)

STRUCTURE = re.compile(r'\s*(?:(?:\*+|#+|-|\d+\.)\s|\||h\d\.\s)')
FENCE = re.compile(r'\s*(?:```|\{code|\{noformat)')
REFUSE, WARN = 'refuse', 'warn'


def kinds(text):
    """(kind, words) per line: 'break' for a blank line, 'structure' for a
    list item, table row, heading or code, 'prose' for the rest."""
    inside = False
    for line in text.splitlines():
        fence = bool(FENCE.match(line))
        inside ^= fence
        if not line.strip():
            yield 'break', 0
        elif fence or inside or STRUCTURE.match(line):
            yield 'structure', 0
        else:
            yield 'prose', len(line.split())


def paragraph_words(seen):
    """The word count of each prose paragraph, in order."""
    counts, run = [], 0
    for kind, words in seen:
        if kind == 'prose':
            run += words
        else:
            counts.append(run)
            run = 0
    return counts + [run]


def level(bounds, words):
    if words >= bounds.sent_back:
        return REFUSE
    if words > bounds.kept:
        return WARN
    return None


def finding(bounds, words, what, advice):
    """(level, message) when words is over the range's lower bound, else None."""
    found = level(bounds, words)
    if found == REFUSE:
        return found, (f'{what} is too much for one read; the limit is '
                       f'{bounds.sent_back - 1} words. {advice}')
    if found == WARN:
        return found, (f'{what} is long; past {bounds.kept} words it is hard '
                       f'to scan. {advice}')
    return None


def judge(text):
    """(refusals, warnings) for text: each a message naming the measure and
    what to change."""
    seen = list(kinds(text))
    longest = max(paragraph_words(seen))
    total = sum(words for _, words in seen)
    structured = any(kind == 'structure' for kind, _ in seen)
    found = [finding(PARAGRAPH, longest, f'a paragraph of {longest} words',
                     'Split it, or set its parallel points as a list.')]
    if not structured:
        found.append(finding(
            UNSTRUCTURED, total, f'{total} words with no list, table or heading',
            'Cut it, or set its parallel points as a list or table.'))
    found = [f for f in found if f]
    return ([m for lvl, m in found if lvl == REFUSE],
            [m for lvl, m in found if lvl == WARN])


def read(path):
    if path is None:
        return sys.stdin.read()
    with open(path, encoding='utf-8') as handle:
        return handle.read()


def check(path):
    try:
        text = read(path)
    except (OSError, UnicodeDecodeError) as exc:
        print(f'wall_check: cannot read {path}: {exc}', file=sys.stderr)
        return 2
    refusals, warnings = judge(text)
    for line in warnings:
        print(f'wall_check: warning: {line}', file=sys.stderr)
    for line in refusals:
        print(f'wall_check: refused: {line}', file=sys.stderr)
    return 1 if refusals else 0


def words(n):
    return ' '.join(['word'] * n)


def paragraphs(count, each):
    """count prose paragraphs of each words, one blank line apart."""
    return '\n\n'.join(words(each) for _ in range(count))


def verdict(text):
    refusals, warnings = judge(text)
    return 'refuse' if refusals else 'warn' if warnings else 'ok'


def self_test_paragraph(t):
    for n, want in [(59, 'ok'), (60, 'warn'), (121, 'warn'), (122, 'refuse')]:
        t.check(verdict(words(n)) == want,
                f'a paragraph of {n} words is {want}', verdict(words(n)))
    wrapped = '\n'.join([words(41)] * 3)
    t.check(verdict(wrapped) == 'refuse',
            'wrapped lines of one paragraph count together')
    bold = '*Cause:* ' + words(60) + '\n\n- item'
    t.check(verdict(bold) == 'warn',
            'a bold label opening a line is prose, not a list item')


def self_test_unstructured(t):
    for n, want in [(135, 'ok'), (136, 'warn'), (154, 'warn'), (155, 'refuse')]:
        text = paragraphs(n // 20, 20) + '\n\n' + words(n % 20)
        t.check(verdict(text) == want,
                f'{n} words in short paragraphs, no structure, is {want}',
                verdict(text))
    listed = paragraphs(9, 20) + '\n\n- one point\n'
    t.check(verdict(listed) == 'ok', 'a list item is structure: 180 words pass')


def self_test_structure(t):
    body = paragraphs(9, 20)
    for name, mark in [('a markdown list', '- a'), ('a numbered list', '1. a'),
                       ('a markdown heading', '## A'), ('a pipe table', '| a |'),
                       ('a wiki bullet', '* a'), ('a wiki heading', 'h3. A'),
                       ('a wiki table', '||a||'), ('a fenced block', '```\nx\n```'),
                       ('a wiki code block', '{code}\nx\n{code}')]:
        t.check(verdict(f'{body}\n\n{mark}') == 'ok', f'{name} is structure')
    fenced = '{code}\n' + words(200) + '\n{code}\n\nshort'
    t.check(verdict(fenced) == 'ok', 'a code block is not counted as prose')
    t.check(verdict('') == 'ok', 'an empty text is ok')


def check_text(folder, text):
    """check() over text written to a file in folder: (exit code, stderr)."""
    path = Path(folder) / 'sample.md'
    path.write_text(text)
    err = StringIO()
    with redirect_stderr(err):
        return check(str(path)), err.getvalue()


def self_test_cli(t, folder):
    refused, said = check_text(folder, words(130))
    t.check(refused == 1 and 'refused: a paragraph of 130 words' in said
            and 'the limit is 121 words' in said,
            'a refused text exits 1, names its measure and the limit', said)
    warned, said = check_text(folder, words(70))
    t.check(warned == 0 and 'warning: a paragraph of 70 words' in said
            and 'past 59 words' in said,
            'a warned text exits 0 and says where it gets hard to scan', said)
    t.check(check_text(folder, words(10)) == (0, ''),
            'a short text exits 0 and says nothing')
    with redirect_stderr(StringIO()):
        t.check(check(str(Path(folder) / 'none.md')) == 2,
                'an unreadable file exits 2')


def self_test():
    t = Tap()
    self_test_paragraph(t)
    self_test_unstructured(t)
    self_test_structure(t)
    with scratch() as folder:
        self_test_cli(t, folder)
    return t.end()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('file', nargs='?')
    parser.add_argument('--self-test', action='store_true',
                        help='run offline checks and exit')
    args = parser.parse_args()
    return self_test() if args.self_test else check(args.file)


if __name__ == '__main__':
    sys.exit(main())
