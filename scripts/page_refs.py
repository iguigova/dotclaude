#!/usr/bin/env python3
"""page_refs.py — fill a page's line numbers, line counts and --help quotes from the files they name.

Usage:
    page_refs.py --check <page>      # exit 1 when a filled value differs from its file
    page_refs.py --write <page>      # fill every value in place
    page_refs.py --help
    page_refs.py --self-test

A page that describes code says where each claim sits and quotes the
contract it describes. Typed by hand, both go stale the moment the code
moves; filled from the files, they are what the files say, and selftest.sh
runs --check on every page in pages/, so a commit that moves them without
rewriting the page is refused. Three elements are filled, each naming a
file by its path from the tree, the folder above the page's own:

    <span data-file="F" data-at="T">N</span>
        N is the line of F holding the text T; with data-to="U" it is
        N-M, running to the line holding U.
    <span data-lines="F">N</span>
        N is F's line count.
    <pre data-help="F" data-after="T">…</pre>
        The first indented block after the line of `F --help` holding T,
        dedented, its <, > and & escaped.

T and U must each sit on exactly one line. Attribute values are read
HTML-unescaped, and nothing else on the page is touched.

Exit 0 filled or in step; 1 a value has drifted, the page fills nothing, or
a file, a text or a --help block it names is missing or on more than one
line; 2 usage.
"""
import contextlib
import html
import io
import itertools
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

from tap import Tap, scratch

FILLED_RE = re.compile(
    r'<(span|pre)\b([^>]*\bdata-(?:at|lines|help)="[^>]*)>(.*?)</\1>', re.S)
ATTR_RE = re.compile(r'\bdata-([a-z]+)="([^"]*)"')


class Unfilled(Exception):
    """A value its file cannot give: no such file, or text on no line or on two."""


# ── Reading what a value names ──────────────────────────────────────

def attrs(raw: str) -> dict:
    return {k: html.unescape(v) for k, v in ATTR_RE.findall(raw)}


def need(found: dict, key: str) -> str:
    if key not in found:
        raise Unfilled(f'an element filling a value names no data-{key}')
    return found[key]


def path_of(tree: Path, name: str) -> Path:
    path = tree / name
    if not path.is_file():
        raise Unfilled(f'{name}: no such file in {tree}')
    return path


def line_of(lines: list, text: str, name: str) -> int:
    hits = [n for n, line in enumerate(lines, 1) if text in line]
    if len(hits) != 1:
        raise Unfilled(f'{name}: "{text}" is on {len(hits)} lines, not one')
    return hits[0]


def help_lines(tree: Path, name: str) -> list:
    run = subprocess.run([str(path_of(tree, name)), '--help'],
                         capture_output=True, text=True)
    if run.returncode != 0:
        raise Unfilled(f'{name} --help exited {run.returncode}')
    return run.stdout.splitlines()


def indented(line: str) -> bool:
    return line[:1].isspace()


def block_after(lines: list, start: int, name: str) -> str:
    """The first run of indented lines after the 1-based line start."""
    rest = itertools.dropwhile(lambda ln: not indented(ln), lines[start:])
    block = list(itertools.takewhile(indented, rest))
    if not block:
        raise Unfilled(f'{name}: no indented block after line {start}')
    return textwrap.dedent('\n'.join(block))


# ── The three values ────────────────────────────────────────────────

def at_value(tree: Path, found: dict) -> str:
    name = need(found, 'file')
    lines = path_of(tree, name).read_text().splitlines()
    first = line_of(lines, found['at'], name)
    if 'to' not in found:
        return str(first)
    return f'{first}-{line_of(lines, found["to"], name)}'


def lines_value(tree: Path, found: dict) -> str:
    return str(len(path_of(tree, found['lines']).read_text().splitlines()))


def help_value(tree: Path, found: dict) -> str:
    name = found['help']
    lines = help_lines(tree, name)
    start = line_of(lines, need(found, 'after'), f'{name} --help')
    return html.escape(block_after(lines, start, f'{name} --help'), quote=False)


FILLERS = {'at': at_value, 'lines': lines_value, 'help': help_value}


def value(tree: Path, found: dict) -> str:
    key = next(k for k in FILLERS if k in found)
    return FILLERS[key](tree, found)


# ── A page ──────────────────────────────────────────────────────────

def tree_of(page: Path) -> Path:
    return page.resolve().parent.parent


def read_page(page: Path) -> str:
    if not page.is_file():
        raise Unfilled('no such page')
    return page.read_text()


def drift(tree: Path, m: re.Match) -> "str | None":
    want = value(tree, attrs(m[2]))
    if want == m[3]:
        return None
    return f'<{m[1]}{m[2]}>: the page has {m[3]!r}, the file gives {want!r}'


def check(page: Path) -> int:
    doc, tree = read_page(page), tree_of(page)
    matches = list(FILLED_RE.finditer(doc))
    if not matches:
        raise Unfilled('the page fills nothing')
    drifted = [d for d in (drift(tree, m) for m in matches) if d]
    for d in drifted:
        print(f'page_refs.py: {page}: {d}', file=sys.stderr)
    if drifted:
        print(f'page_refs.py: run page_refs.py --write {page}', file=sys.stderr)
        return 1
    print(f'ok  {page} fills {len(matches)} values as its files give them')
    return 0


def filled(doc: str, tree: Path) -> "tuple[str, int]":
    def one(m):
        return f'<{m[1]}{m[2]}>{value(tree, attrs(m[2]))}</{m[1]}>'
    return FILLED_RE.subn(one, doc)


def write(page: Path) -> int:
    doc, count = filled(read_page(page), tree_of(page))
    if not count:
        raise Unfilled('the page fills nothing')
    page.write_text(doc)
    return 0


MODES = {'--check': check, '--write': write}


def main(argv: list) -> int:
    if argv[:1] in (['-h'], ['--help']):
        print(__doc__.strip())
        return 0
    if argv == ['--self-test']:
        return self_test()
    if len(argv) != 2 or argv[0] not in MODES:
        print(__doc__.split('\n\n')[1], file=sys.stderr)
        return 2
    try:
        return MODES[argv[0]](Path(argv[1]))
    except Unfilled as stop:
        print(f'page_refs.py: {argv[1]}: {stop}', file=sys.stderr)
        return 1


# ── Self-test ───────────────────────────────────────────────────────

def self_test() -> int:
    t = Tap()
    with scratch() as tmp:
        tree = Path(tmp)

        def put(name, body, mode=0o644):
            path = tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
            os.chmod(path, mode)
            return path

        def quiet(fn, *args):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                return fn(*args)

        def said(*args):
            out = io.StringIO()
            with contextlib.redirect_stderr(out), \
                    contextlib.redirect_stdout(io.StringIO()):
                st = main(list(args))
            return st, out.getvalue()

        put('a.py', 'x = 1\ndef f():\n    return 2\n\ny = a & b\n')
        put('s.sh', '#!/bin/sh\nprintf "Usage:\\n    s <x> & \'y\'\\n'
                    '      more\\nafter\\n\\n    other\\n"\n', 0o755)
        put('bad.sh', '#!/bin/sh\nexit 3\n', 0o755)
        stale = ('<p>See <span data-file="a.py" data-at="def f(">9</span>,'
                 ' <span data-file="a.py" data-at="x = 1" '
                 'data-to="return 2">9</span>, '
                 '<span data-file="a.py" data-at="a &amp; b">9</span> of '
                 '<span data-lines="a.py">9</span>.</p>\n'
                 '<pre id="u" data-help="s.sh" data-after="Usage:">old</pre>\n')
        page = put('pages/p.html', stale)
        t.check(quiet(main, ['--check', str(page)]) == 1,
                'a page whose values have drifted fails the check')
        t.check(page.read_text() == stale, 'the check writes nothing')
        t.check(quiet(main, ['--write', str(page)]) == 0
                and quiet(main, ['--check', str(page)]) == 0,
                'a written page passes the check, its tree the folder above it')
        want = ('<p>See <span data-file="a.py" data-at="def f(">2</span>,'
                ' <span data-file="a.py" data-at="x = 1" '
                'data-to="return 2">1-3</span>, '
                '<span data-file="a.py" data-at="a &amp; b">5</span> of '
                '<span data-lines="a.py">5</span>.</p>\n'
                '<pre id="u" data-help="s.sh" data-after="Usage:">'
                's &lt;x&gt; &amp; \'y\'\n  more</pre>\n')
        t.check(page.read_text() == want,
                'a line, a range, an unescaped text, a count and a dedented, '
                'escaped --help block are filled, and nothing else changes',
                page.read_text())

        def fails(body, words, name):
            bad = put('pages/bad.html', body)
            st, err = said('--check', str(bad))
            st_w, _ = said('--write', str(bad))
            t.check(st == 1 and st_w == 1 and words in err
                    and bad.read_text() == body, name, f'exit {st}, {err!r}')

        fails('<span data-file="a.py" data-at="absent">1</span>',
              '"absent" is on 0 lines', 'text on no line fails, named')
        fails('<span data-file="a.py" data-at="=">1</span>',
              '"=" is on 2 lines', 'text on two lines fails, named')
        fails('<span data-file="nope.py" data-at="x">1</span>',
              'nope.py: no such file', 'a missing file fails, named')
        fails('<span data-at="x">1</span>', 'names no data-file',
              'a line with no file fails, named')
        fails('<pre data-help="bad.sh" data-after="x">1</pre>',
              'bad.sh --help exited 3', 'a failing --help fails, named')
        fails('<pre data-help="s.sh">1</pre>', 'names no data-after',
              'a --help block with no anchor fails, named')
        fails('<pre data-help="s.sh" data-after="other">1</pre>',
              'no indented block after line 6',
              'an anchor with no indented block after it fails, named')
        fails('<p>plain</p>', 'the page fills nothing',
              'a page that fills nothing fails, and is not written')
        st, err = said('--check', str(tree / 'pages' / 'none.html'))
        t.check(st == 1 and 'no such page' in err, 'a missing page fails')
        t.check(quiet(main, ['--check']) == 2
                and quiet(main, ['--bogus', 'x']) == 2,
                'a mode with no page, or an unknown one, is a usage error')
        t.check(quiet(main, ['--help']) == 0, '--help exits 0')
    return t.end()


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
