#!/usr/bin/env python3
"""script_map.py — the scripts as one system: each script's part, and who calls whom, read from the code.

Usage:
    script_map.py                    # print every edge: from, to, kind
    script_map.py --check [--copy] [TREE]   # exit 1 on a script the map cannot place
    script_map.py --out DIR [TREE]          # write the pages into DIR
    script_map.py --write [TREE]            # write the parts table into ARCHITECTURE.md
    script_map.py --help
    script_map.py --self-test

The tree is TREE, else the folder above this script. Its scripts are the *.sh and *.py
files its git tracks or would track once added, outside any fixtures/
folder; a call names a script by its file name, never its folder. architecture/model.json says what code
cannot: the part each script belongs to, what the part is for and the state
it keeps, what starts a script that nothing in the tree names, the flows, and
the edges the reader gets wrong.

An edge is read from code outside the script's self-test, never from a
comment, a heredoc body or a docstring. Shell runs a script it names after
`--script ` or a `/`, and sources one whose file is not executable, which is
what a library is. Python imports a script by `import`, `from … import` or
`module('…')`, and runs one a whole string constant names, or the last part
of a path one names. A Python self-test is a function named self_test… and a
module constant named SELF_TEST…. A trigger is what starts a script from
outside the scripts: a hook or the status line in settings.json, a skill or
CLAUDE.md naming it, the CI workflow, or a trigger the model states. A name
no tracked script has, such as a project's own verb, is no edge.

--check fails on:
  - a name that is not lower_snake_case with its extension;
  - a name ending in _lib whose file is executable, since a library is only
    sourced or imported;
  - a part that does not say its purpose, what its scripts share, or the
    state it keeps, an empty list when it keeps none;
  - a tracked script in no part, or in two;
  - a script the model names that the tree does not track; --copy, for the
    exported copy, which leaves some scripts out, passes over these;
  - a flow that does not say its title or its story, the words the map tells
    a newcomer it in;
  - a part whose `travels` names a script it does not hold. A part marked
    `job` serves the services of the user's job, all but its `travels`, and
    index.html counts its scripts by that;
  - a flow step that is neither an edge nor a trigger;
  - an exception that drops an edge the reader no longer finds;
  - a call by path into a part the model marks by_name, from outside that
    part: a project may override those scripts, so a call from another part
    runs one through `project_file.sh --script` or resolve.py's script(), and
    imports one through module(). A call by path is a shell path ending
    `/name`, and in Python a `/` or join() whose last part is the name, or
    an import statement;
  - an ARCHITECTURE.md whose table between <!-- parts:begin --> and
    <!-- parts:end --> is not the model's parts, each with its purpose, what
    its scripts share and the state it keeps. --write puts it there.

--out writes the pages script_map_pages.py draws into DIR: the system, one
page per part and one per script, with each script's functions, their lines
and the calls between them, read outside the self-test as edges are. It
writes nothing for a tree that `--check --copy` fails.

Exit 0 printed, in step or written; 1 a check failed, so no pages; 2 usage.
"""
import ast
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from change_gate_base import SHELL_TEXT, block_end, shell_code, test_region
from hook_list import block_of, header, summary, written
from script_map_pages import write
from tap import Tap, scratch

TREE = Path(__file__).resolve().parent.parent
MODEL = Path('architecture/model.json')
SUMMARY = Path('ARCHITECTURE.md')
PARTS = ('<!-- parts:begin -->', '<!-- parts:end -->')
SCRIPT_GLOBS = ('*.sh', '*.py')
FIXTURES = re.compile(r'(^|/)fixtures/')
NAME_RE = re.compile(r'^[a-z][a-z0-9]*(_[a-z0-9]+)*\.(sh|py)$')
LIB_RE = re.compile(r'_lib\.(sh|py)$')


# ── The scripts ─────────────────────────────────────────────────────

def tracked(tree: Path) -> dict[str, bool]:
    """Every script git tracks in the tree, or would track once added, by its path in the tree,
    and whether its file is executable, as git records it on a commit."""
    out = subprocess.run(['git', '-C', str(tree), 'ls-files', '--cached', '--others', '--exclude-standard',
                          '--', *SCRIPT_GLOBS], capture_output=True, text=True, check=True).stdout
    paths = sorted({p for p in out.splitlines() if (tree / p).is_file() and not FIXTURES.search(p)})
    return {p: bool((tree / p).stat().st_mode & 0o111) for p in paths}


def by_name(scripts: dict[str, bool]) -> dict[str, bool]:
    """Each script's file name, and whether it runs as a command."""
    return {Path(p).name: x for p, x in scripts.items()}


# ── Edges in shell ──────────────────────────────────────────────────

SHELL_REF = re.compile(r'(?:--script\s+["\']?|/)([a-z0-9_]+\.(?:sh|py))\b')


def shell_lines(text: str) -> list[str]:
    """Each line with comments and heredoc bodies blanked and quoted text kept,
    so a call through a quoted path is read and a name in prose is not."""
    def keep(m: re.Match) -> str:
        head = m['head'] or ''
        if head or m[0].startswith('#'):
            return head + re.sub(r'[^\n]', ' ', m[0][len(head):])
        return m[0]
    return SHELL_TEXT.sub(keep, text).splitlines()


def shell_edges(text: str, runnable: dict[str, bool]) -> set[tuple[str, str]]:
    """(name, kind) for each script a shell script names outside its self-test."""
    skip = test_region(text.splitlines(), 'shell')
    named = {name for n, line in enumerate(shell_lines(text), 1) if n not in skip
             for name in SHELL_REF.findall(line)}
    return {(name, 'runs' if runnable.get(name) else 'sources') for name in named}


# ── Edges in Python ─────────────────────────────────────────────────

SELF_TEST_DEF = re.compile(r'^_?self_test')
IMPORTERS = {'module'}


def is_test(node: ast.AST) -> bool:
    """A self-test function, or a module constant only a self-test reads."""
    if isinstance(node, ast.FunctionDef):
        return bool(SELF_TEST_DEF.match(node.name))
    return any(getattr(t, 'id', '').startswith('SELF_TEST') for t in getattr(node, 'targets', []))


def py_nodes(tree: ast.AST):
    """Every node outside the self-test."""
    for node in ast.iter_child_nodes(tree):
        if not is_test(node):
            yield node
            yield from py_nodes(node)


def called(node: ast.Call) -> str:
    return getattr(node.func, 'id', None) or getattr(node.func, 'attr', '')


def py_imports(node: ast.AST) -> list[str]:
    """The modules a node imports: by statement, or by module('…')."""
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if isinstance(node, ast.ImportFrom) and node.module:
        return [node.module]
    if isinstance(node, ast.Call) and called(node) in IMPORTERS:
        return [a.value for a in node.args if isinstance(a, ast.Constant)]
    return []


def py_string(node: ast.AST) -> str | None:
    """The file a string constant names: the whole string, or the last part of a path."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.rsplit('/', 1)[-1]
    return None


def py_edges(text: str, names: set[str]) -> set[tuple[str, str]]:
    """(name, kind) for each script a Python script imports or runs, outside its self-test."""
    nodes = list(py_nodes(ast.parse(text)))
    imports = {f'{m}.py' for node in nodes for m in py_imports(node)} & names
    runs = {py_string(node) for node in nodes} & names - imports
    return {(n, 'imports') for n in imports} | {(n, 'runs') for n in runs}


PATH_REF = re.compile(r'/([a-z0-9_]+\.(?:sh|py))\b')
PATH_JOINS = {'join'}


def sh_paths(text: str, names: set[str]) -> set[str]:
    """The scripts a shell script reaches by a path, outside its self-test."""
    skip = test_region(text.splitlines(), 'shell')
    return {name for n, line in enumerate(shell_lines(text), 1) if n not in skip
            for name in PATH_REF.findall(line)} & names


def py_path_named(node: ast.AST) -> list[str | None]:
    """What a node reaches by a path: the last part of a / or a join(), or an imported module."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return [py_string(node.right)]
    if isinstance(node, ast.Call) and called(node) in PATH_JOINS:
        return [py_string(a) for a in node.args]
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [f'{m}.py' for m in py_imports(node)]
    return []


def py_paths(text: str, names: set[str]) -> set[str]:
    """The scripts a Python script reaches by a path or an import statement, outside its self-test."""
    return {name for node in py_nodes(ast.parse(text)) for name in py_path_named(node)} & names


def path_calls(tree: Path, scripts: dict[str, bool]) -> set[tuple[str, str]]:
    """(from, to) for every call by path between tracked scripts."""
    names, out = set(by_name(scripts)), set()
    for path in scripts:
        name, text = Path(path).name, (tree / path).read_text()
        found = py_paths(text, names) if name.endswith('.py') else sh_paths(text, names)
        out.update((name, to) for to in found if to != name)
    return out


def found_edges(tree: Path, scripts: dict[str, bool]) -> set[tuple[str, str, str]]:
    """(from, to, kind) for every call the reader finds between tracked scripts."""
    runnable = by_name(scripts)
    out = set()
    for path in scripts:
        name, text = Path(path).name, (tree / path).read_text()
        found = py_edges(text, set(runnable)) if name.endswith('.py') else shell_edges(text, runnable)
        out.update((name, to, kind) for to, kind in found if to in runnable and to != name)
    return out


# ── Triggers ────────────────────────────────────────────────────────

HOOK_SCRIPT = re.compile(r'^(?:\$HOME|~)/\.claude/(\S+)')
PROSE_NAME = re.compile(r'(?<![\w.-])([a-z0-9_]+\.(?:sh|py))\b')


def settings_triggers(settings: dict) -> set[tuple[str, str]]:
    """(trigger, name) for each hook and the status line settings.json runs."""
    found = set()
    for event, entries in settings.get('hooks', {}).items():
        commands = (h.get('command', '') for e in entries for h in e.get('hooks', []))
        found.update((f'hook:{event}', Path(m[1]).name) for c in commands if (m := HOOK_SCRIPT.match(c)))
    if m := HOOK_SCRIPT.match(settings.get('statusLine', {}).get('command', '')):
        found.add(('statusline', Path(m[1]).name))
    return found


def prose_triggers(tree: Path) -> list[tuple[str, Path]]:
    """(trigger, file) for each file whose prose starts a script by naming it."""
    files = [(f'skill:{p.relative_to(tree / "skills").parts[0]}', p) for p in sorted(tree.glob('skills/*/**/*.md'))]
    files += [('ci', p) for p in sorted(tree.glob('.github/workflows/*.yml'))]
    return files + [('rules', p) for p in [tree / 'CLAUDE.md'] if p.is_file()]


def triggers(tree: Path, names: set[str], model: dict) -> set[tuple[str, str]]:
    """(trigger, name) for everything that starts a script from outside the scripts."""
    settings = tree / 'settings.json'
    found = settings_triggers(json.loads(settings.read_text())) if settings.is_file() else set()
    found.update((by, n) for by, path in prose_triggers(tree)
                 for n in set(PROSE_NAME.findall(path.read_text())) & names)
    return found | {(t['by'], t['runs']) for t in model.get('triggers', [])}


# ── The map ─────────────────────────────────────────────────────────

def load(tree: Path) -> dict:
    return json.loads((tree / MODEL).read_text())


def dropped(model: dict) -> set[tuple[str, str]]:
    return {(d['from'], d['to']) for d in model.get('exceptions', {}).get('drop', [])}


def edges(tree: Path, model: dict) -> list[tuple[str, str, str]]:
    """(from, to, kind) for every call between tracked scripts, less the model's dropped edges."""
    drop = dropped(model)
    return sorted(e for e in found_edges(tree, tracked(tree)) if e[:2] not in drop)


def placed(model: dict) -> dict[str, list[str]]:
    """Each script the model places, and the parts it is in."""
    parts: dict[str, list[str]] = {}
    for part in model['parts']:
        for name in part['scripts']:
            parts.setdefault(name, []).append(part['name'])
    return parts


# ── Functions ───────────────────────────────────────────────────────

SH_FUNCTION = re.compile(r'^(\s*)(?:function\s+)?([A-Za-z_][\w]*)\s*\(\)\s*\{?')
WORD = re.compile(r'[A-Za-z_]\w*')


def py_functions(text: str) -> list[tuple[str, int, list[str]]]:
    """(name, line, calls) for each function outside the self-test, the calls being to the file's own."""
    defs = [n for n in py_nodes(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    names = {d.name for d in defs}
    return sorted((d.name, d.lineno, sorted({called(c) for c in ast.walk(d) if isinstance(c, ast.Call)}
                                            & names - {d.name})) for d in defs)


def sh_functions(text: str) -> list[tuple[str, int, list[str]]]:
    """(name, line, calls) for each shell function outside the self-test, the calls being to the file's own."""
    lines, skip = shell_code(text), test_region(text.splitlines(), 'shell')
    starts = [(i, m) for i, line in enumerate(lines) if (m := SH_FUNCTION.match(line)) and i + 1 not in skip]
    names = {m[2] for _, m in starts}
    body = {m[2]: ' '.join(lines[i + 1:block_end(lines, i, m[1], 'shell')]) for i, m in starts}
    return sorted((m[2], i + 1, sorted(set(WORD.findall(body[m[2]])) & names - {m[2]})) for i, m in starts)


# ── The facts a page is drawn from ──────────────────────────────────

def script_facts(tree: Path, path: str, part: str) -> dict:
    text = (tree / path).read_text()
    functions = py_functions(text) if path.endswith('.py') else sh_functions(text)
    return {'path': path, 'part': part, 'lines': len(text.splitlines()), 'functions': functions,
            'header': header(tree / path), 'summary': summary(tree / path)}


def facts(tree: Path, model: dict) -> dict:
    """What the pages are drawn from: the model's parts and flows, and each script's facts, edges and triggers."""
    paths = {Path(p).name: p for p in tracked(tree)}
    parts = [dict(p, scripts=[n for n in p['scripts'] if n in paths]) for p in model['parts']]
    scripts = {n: script_facts(tree, paths[n], p['name']) for p in parts for n in p['scripts']}
    return {'parts': parts, 'flows': model.get('flows', []), 'scripts': scripts, 'edges': edges(tree, model),
            'triggers': sorted(triggers(tree, set(paths), model))}


# ── The checks ──────────────────────────────────────────────────────

def name_problems(scripts: dict[str, bool]) -> list[str]:
    names = by_name(scripts)
    bad = [f'{n}: a script is named in lower_snake_case' for n in names if not NAME_RE.match(n)]
    return bad + [f'{n}: a _lib script is only sourced or imported, so its file is not executable'
                  for n, x in names.items() if x and LIB_RE.search(n)]


def place_problems(names: set[str], model: dict, copy: bool) -> list[str]:
    parts = placed(model)
    out = [f'{n}: in no part of {MODEL}' for n in sorted(names - set(parts))]
    out += [f'{n}: in {len(p)} parts, {", ".join(p)}' for n, p in sorted(parts.items()) if len(p) > 1]
    named = set(parts) | {t['runs'] for t in model.get('triggers', [])}
    return out + ([] if copy else [f'{n}: {MODEL} names it, and the tree tracks no such script'
                                   for n in sorted(named - names)])


PART_FIELDS = ('purpose', 'shares', 'state')
FLOW_FIELDS = ('title', 'story')


def unsaid(kind: str, items: list[dict], fields: tuple[str, ...]) -> list[str]:
    return [f'{kind} {i["name"]}: says no {f}' for i in items for f in fields if f not in i]


def part_problems(model: dict) -> list[str]:
    return unsaid('part', model['parts'], PART_FIELDS)


def travel_problems(model: dict) -> list[str]:
    return [f'part {p["name"]}: {n} travels, and is not in the part'
            for p in model['parts'] for n in p.get('travels', []) if n not in p['scripts']]


def flow_problems(calls: set[tuple[str, str]], model: dict) -> list[str]:
    return [f'flow {f["name"]}: {a} → {b} is no edge and no trigger'
            for f in model.get('flows', []) for a, b in f['steps'] if (a, b) not in calls]


def stale_problems(found: set[tuple[str, str]], model: dict) -> list[str]:
    return [f'{a} → {b}: the exception drops an edge the reader no longer finds'
            for a, b in sorted(dropped(model) - found)]


def cell(text: str) -> str:
    return text.replace('|', '\\|')


def part_row(part: dict) -> str:
    state = ', '.join(f'`{s}`' for s in part['state']) or 'nothing'
    return f"| {part['name']} | {cell(part['purpose'])} | {cell(part['shares'])} | {cell(state)} |"


def parts_table(model: dict) -> str:
    head = ['| Part | What it is for | What its scripts share | State it keeps |', '|---|---|---|---|']
    return '\n'.join(head + [part_row(p) for p in model['parts']])


def summary_doc(tree: Path) -> str | None:
    """ARCHITECTURE.md's text, or None when it holds no parts markers."""
    doc = tree / SUMMARY
    text = doc.read_text() if doc.is_file() else ''
    return text if block_of(PARTS, text) is not None else None


def summary_problems(tree: Path, model: dict) -> list[str]:
    text = summary_doc(tree)
    if text is None:
        return [f'{SUMMARY}: holds no {PARTS[0]} … {PARTS[1]} pair']
    same = block_of(PARTS, text) == parts_table(model)
    return [] if same else [f'{SUMMARY}: its parts table is not {MODEL}\'s; run script_map.py --write']


def guarded(model: dict) -> dict[str, str]:
    """Each script of a part marked by_name, with its part."""
    return {s: p['name'] for p in model['parts'] if p.get('by_name') for s in p['scripts']}


def call_problems(paths: set[tuple[str, str]], model: dict) -> list[str]:
    parts, of = guarded(model), placed(model)
    return [f'{a} → {b}: reaches a script of {parts[b]} by its path; a project may override it, '
            f'so call it through project_file.sh --script or resolve.py'
            for a, b in sorted(paths) if b in parts and parts[b] not in of.get(a, [])]


def problems(tree: Path, model: dict, copy: bool) -> list[str]:
    scripts = tracked(tree)
    names = set(by_name(scripts))
    found = {(a, b) for a, b, _ in found_edges(tree, scripts)}
    calls = found | triggers(tree, names, model)
    told = part_problems(model)
    return (name_problems(scripts) + told + place_problems(names, model, copy)
            + unsaid('flow', model.get('flows', []), FLOW_FIELDS) + travel_problems(model)
            + flow_problems(calls, model) + stale_problems(found, model)
            + call_problems(path_calls(tree, scripts), model)
            + ([] if told else summary_problems(tree, model)))


def check(tree: Path, copy: bool) -> int:
    found = problems(tree, load(tree), copy)
    for p in found:
        print(f'script_map.py: {p}', file=sys.stderr)
    if not found:
        print(f'ok  every script is placed in {MODEL}, named by the rules, and every flow step is in the code')
    return 1 if found else 0


def out(folder: Path, tree: Path) -> int:
    """Write the pages, once the tree is one the map can place: the copy's rules, since CI builds from it."""
    model = load(tree)
    if found := problems(tree, model, copy=True):
        print('script_map.py: no pages for a tree the map cannot place:', *found, sep='\n  ', file=sys.stderr)
        return 1
    print(f'wrote {write(facts(tree, model), folder)} pages to {folder}')
    return 0


def write_summary(tree: Path) -> int:
    """Put the model's parts table in ARCHITECTURE.md, once every part says what the table shows."""
    model, text = load(tree), summary_doc(tree)
    found = part_problems(model) + ([] if text is not None else summary_problems(tree, model))
    for p in found:
        print(f'script_map.py: {p}', file=sys.stderr)
    if found:
        return 1
    (tree / SUMMARY).write_text(written(PARTS, text, parts_table(model)))
    print(f'wrote the {len(model["parts"])} parts into {SUMMARY}')
    return 0


def main(argv: list[str], tree: Path = TREE) -> int:
    if argv[:1] in (['-h'], ['--help']):
        print(__doc__.strip())
        return 0
    if argv == ['--self-test']:
        with scratch():
            return self_test()
    if not argv:
        for e in edges(tree, load(tree)):
            print('\t'.join(e))
        return 0
    if (asked := check_args(argv, tree)) is not None:
        return check(*asked)
    return writing(argv, tree)


def writing(argv: list[str], tree: Path) -> int:
    """--out DIR [TREE] or --write [TREE]; any other command line is a usage error."""
    if argv[:1] == ['--out'] and len(argv) in (2, 3):
        return out(Path(argv[1]), Path(argv[2]) if len(argv) == 3 else tree)
    if argv[:1] == ['--write'] and len(argv) in (1, 2):
        return write_summary(Path(argv[1]) if len(argv) == 2 else tree)
    print(__doc__.split('\n\n')[1], file=sys.stderr)
    return 2


def check_args(argv: list[str], tree: Path) -> tuple[Path, bool] | None:
    """The tree and the copy flag --check was given, or None for any other command line."""
    rest = [a for a in argv[1:] if a != '--copy']
    if argv[:1] != ['--check'] or len(rest) > 1 or any(a.startswith('-') for a in rest):
        return None
    return (Path(rest[0]) if rest else tree), '--copy' in argv


# ── Self-test ───────────────────────────────────────────────────────

def self_test_files() -> dict:
    return {
        'scripts/a_lib.sh': ('#!/usr/bin/env bash\n# a library\nx=1\n', False),
        'scripts/b.sh': ('#!/usr/bin/env bash\n# b.sh — runs c and sources a_lib\n'
                         '. "$here/a_lib.sh"  # and not $here/d.sh, a comment\n'
                         '"$(project_file.sh --script c.py)" go\n'
                         '"$(project_file.sh --script verb.sh)" a project verb\n'
                         'go() {\n  stop "x"\n}\ngo\nstop() { :; }\nawk \'function flush() { }\'\n'
                         'self_test() {\n  go\n}\n'
                         'cat <<EOF\n$here/d.sh in a heredoc\nEOF\n'
                         'if [ "${1:-}" = --self-test ]; then\n  "$here/d.sh"\nfi\n', True),
        'scripts/c.py': ('"""c.py — imports e, runs d.sh, names nothing in its docstring: b.sh."""\n'
                         'import e\nfrom f import g\nh = module("k")\nRUN = HERE / "d.sh"\n'
                         'msg = "run b.sh first"\nSELF_TEST_NAMES = ["b.sh"]\n'
                         'def run():\n    return helper()\ndef helper():\n    return 1\n'
                         'def self_test():\n    return "b.sh"\n', True),
        'scripts/d.sh': ('#!/usr/bin/env bash\n# d.sh\n', True),
        'scripts/e.py': ('"""e.py"""\n', False),
        'scripts/f.py': ('"""f.py"""\n', False),
        'scripts/k.py': ('"""k.py"""\n', False),
        'scripts/fixtures/zz-z.sh': ('#!/usr/bin/env bash\n', True),
        'statusline.sh': ('#!/usr/bin/env bash\n', True),
    }


def self_test_model(change=None) -> dict:
    model = {
        'parts': [
            {'name': 'one', 'purpose': 'p', 'shares': 's', 'state': [],
             'scripts': ['a_lib.sh', 'b.sh', 'c.py', 'd.sh']},
            {'name': 'two', 'purpose': 'p', 'shares': 's', 'state': ['x'],
             'scripts': ['e.py', 'f.py', 'k.py', 'statusline.sh']},
        ],
        'triggers': [{'by': 'timer', 'runs': 'd.sh', 'why': 'w'}],
        'exceptions': {'drop': [{'from': 'b.sh', 'to': 'c.py', 'why': 'w'}]},
        'flows': [{'name': 'f', 'title': 't', 'story': 's', 'steps': [['hook:Stop', 'b.sh'], ['b.sh', 'a_lib.sh'], ['skill:s', 'c.py'],
                                          ['statusline', 'statusline.sh'], ['rules', 'e.py'], ['ci', 'f.py'],
                                          ['timer', 'd.sh']]}],
    }
    if change:
        change(model)
    return model


def self_test_tree(root: Path, files: dict, model: dict) -> Path:
    for path, (text, runnable) in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
        (root / path).chmod(0o755 if runnable else 0o644)
    (root / 'architecture').mkdir(exist_ok=True)
    (root / MODEL).write_text(json.dumps(model))
    (root / 'skills/s/x').mkdir(parents=True, exist_ok=True)
    (root / 'skills/s/x/SKILL.md').write_text('run `c.py`, not my-c.py\n')
    (root / '.github/workflows').mkdir(parents=True, exist_ok=True)
    (root / '.github/workflows/ci.yml').write_text('run: f.py\n')
    (root / 'CLAUDE.md').write_text('e.py is the writer\n')
    (root / SUMMARY).write_text(f'# A\n\n{PARTS[0]}\n{parts_table(self_test_model())}\n{PARTS[1]}\n')
    hooks = {'Stop': [{'hooks': [{'command': '$HOME/.claude/scripts/b.sh stop'}, {'command': 'echo'}]}]}
    status = {'command': '~/.claude/statusline.sh'}
    (root / 'settings.json').write_text(json.dumps({'hooks': hooks, 'statusLine': status}))
    subprocess.run(['git', '-C', str(root), 'init', '-q'], check=True)
    subprocess.run(['git', '-C', str(root), 'add', '-A'], check=True)
    return root


def self_test_quiet(fn, *args):
    """fn's result and what it printed, kept out of the TAP."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        return fn(*args), out.getvalue()


def self_test_reading(t: Tap, root: Path) -> None:
    model = self_test_model()
    tree = self_test_tree(root, self_test_files(), model)
    want = [('b.sh', 'a_lib.sh', 'sources'), ('c.py', 'd.sh', 'runs'), ('c.py', 'e.py', 'imports'),
            ('c.py', 'f.py', 'imports'), ('c.py', 'k.py', 'imports')]
    t.check(edges(tree, model) == want, 'each call is read with its kind, and no comment, heredoc, '
            'message, docstring, self-test or dropped edge is one', str(edges(tree, model)))
    t.check(('b.sh', 'c.py', 'runs') in found_edges(tree, tracked(tree)),
            'a call through project_file.sh --script is an edge before the model drops it')
    t.check('zz-z.sh' not in by_name(tracked(tree)), 'a fixture is no script of the tree')
    try:
        refused = tracked(root.parent) is None
    except subprocess.CalledProcessError:
        refused = True
    t.check(refused, 'a folder git does not track is refused, not read as holding no script')
    got = triggers(tree, set(by_name(tracked(tree))), model)
    t.check(got == {('hook:Stop', 'b.sh'), ('statusline', 'statusline.sh'), ('skill:s', 'c.py'),
                    ('ci', 'f.py'), ('rules', 'e.py'), ('timer', 'd.sh')},
            'a hook, the status line, a skill, the CI workflow, CLAUDE.md and the model start a script', str(got))
    code, out = self_test_quiet(main, [], tree)
    t.check(code == 0 and out.splitlines()[0] == 'b.sh\ta_lib.sh\tsources', 'a bare run prints each edge', out)


def self_test_seen(t: Tap, root: Path) -> None:
    tree = self_test_tree(root, self_test_files(), self_test_model())
    (tree / 'scripts/new.sh').write_text('#!/usr/bin/env bash\n')
    (tree / '.gitignore').write_text('scripts/ignored.sh\n')
    (tree / 'scripts/ignored.sh').write_text('#!/usr/bin/env bash\n')
    (tree / 'scripts/d.sh').unlink()
    (tree / 'scripts/e.py').chmod(0o755)
    seen = by_name(tracked(tree))
    t.check('new.sh' in seen and 'ignored.sh' not in seen and 'd.sh' not in seen,
            'a script not yet added is one, and an ignored or deleted file is not', str(sorted(seen)))
    t.check(seen['e.py'] and not seen['new.sh'], 'whether a script runs is its file mode now, not the one git last recorded')


def self_test_rename(files: dict, model: dict) -> None:
    files['scripts/k-x.py'] = files.pop('scripts/k.py')
    model['parts'][1]['scripts'][2] = 'k-x.py'


def self_test_guard(files: dict, model: dict) -> None:
    files['scripts/c.py'] = (files['scripts/c.py'][0].replace('from f import g\n', ''), True)
    model['parts'][1]['by_name'] = True
    model['parts'][0]['by_name'] = True


def self_test_breaks() -> list:
    return [
        (self_test_rename, 'k-x.py: a script is named in lower_snake_case', 'a hyphenated name fails'),
        (lambda f, m: f.update({'scripts/a_lib.sh': (f['scripts/a_lib.sh'][0], True)}),
         'a_lib.sh: a _lib script is only sourced or imported', 'an executable library fails'),
        (lambda f, m: m['parts'][1]['scripts'].remove('k.py'), 'k.py: in no part', 'an unplaced script fails'),
        (lambda f, m: m['parts'][0].pop('shares'), 'part one: says no shares', 'a part that does not say what it shares fails'),
        (lambda f, m: m['parts'][1]['scripts'].append('d.sh'), 'd.sh: in 2 parts, one, two',
         'a script in two parts fails'),
        (lambda f, m: m['parts'][1]['scripts'].append('gone.sh'), 'gone.sh: architecture/model.json names it',
         'a placed script the tree lacks fails'),
        (lambda f, m: m['triggers'].append({'by': 'x', 'runs': 'away.sh'}), 'away.sh: architecture/model.json',
         'a triggered script the tree lacks fails'),
        (lambda f, m: m['flows'][0]['steps'].append(['d.sh', 'b.sh']), 'flow f: d.sh → b.sh is no edge',
         'a flow step the code lacks fails'),
        (lambda f, m: m['flows'][0].pop('story'), 'flow f: says no story', 'a flow with no story fails'),
        (lambda f, m: m['parts'][0].update(travels=['b.sh', 'k.py']), 'part one: k.py travels, and is not in the part',
         'a script said to travel from a part that does not hold it fails'),
        (lambda f, m: m['exceptions']['drop'].append({'from': 'd.sh', 'to': 'b.sh'}),
         'd.sh → b.sh: the exception drops an edge the reader no longer finds', 'a stale exception fails'),
        (lambda f, m: m['parts'][0].update(purpose='q'), "ARCHITECTURE.md: its parts table is not architecture/model.json's",
         'a summary whose parts table differs from the model fails'),
        (self_test_guard, 'c.py → e.py: reaches a script of two by its path',
         'an import from another part into a by_name part fails; module() and a path inside the part pass'),
    ]


def self_test_checks(t: Tap, root: Path) -> None:
    for n, (change, want, name) in enumerate(self_test_breaks()):
        files, model = self_test_files(), self_test_model()
        change(files, model)
        tree = self_test_tree(root / str(n), files, model)
        code, out = self_test_quiet(main, ['--check'], tree)
        t.check(code == 1 and out.startswith(f'script_map.py: {want}') and out.count('\n') == 1, name, out)
    gone = self_test_model(lambda m: m['parts'][1]['scripts'].append('gone.sh'))
    tree = self_test_tree(root / 'copy', self_test_files(), gone)
    t.check(self_test_quiet(main, ['--check', '--copy', str(tree)])[0] == 0,
            'on an exported copy, a script the copy leaves out passes, the tree named on the command line')
    code, out = self_test_quiet(main, ['--check'], self_test_tree(root / 'clean', self_test_files(), self_test_model()))
    t.check(code == 0 and out.startswith('ok  every script is placed'), 'a tree in step with its model passes', out)


def self_test_pages(t: Tap, root: Path) -> None:
    files = self_test_files()
    b, c = files['scripts/b.sh'][0], files['scripts/c.py'][0]
    line = {n: text.splitlines().index(d) + 1 for n, text, d in (('go', b, 'go() {'), ('stop', b, 'stop() { :; }'),
                                                                   ('run', c, 'def run():'), ('helper', c, 'def helper():'))}
    t.check(sh_functions(b) == [('go', line['go'], ['stop']), ('stop', line['stop'], [])],
            'a shell function and the ones it calls are read, and none from a quoted awk program', str(sh_functions(b)))
    t.check(py_functions(c) == [('helper', line['helper'], []), ('run', line['run'], ['helper'])],
            'a Python function and the ones it calls are read, and no self-test', str(py_functions(c)))
    tree = self_test_tree(root / 'tree', files, self_test_model())
    got = facts(tree, self_test_model())['scripts']['b.sh']
    t.check((got['part'], got['lines'], got['summary']) == ('one', len(b.splitlines()), 'runs c and sources a_lib'),
            'a script\'s facts are its part, its size and its header\'s first sentence', str(got))
    code, out = self_test_quiet(main, ['--out', str(root / 'out')], tree)
    t.check(code == 0 and out == f'wrote 11 pages to {root / "out"}\n' and (root / 'out/scripts/b.sh.html').is_file(),
            '--out writes the system, each part and each script', out)
    code, _ = self_test_quiet(main, ['--out', str(root / 'named'), str(tree)])
    t.check(code == 0 and (root / 'named/index.html').is_file(), '--out takes the tree on the command line')
    copy = self_test_tree(root / 'copy', files, self_test_model(lambda m: m['parts'][1]['scripts'].append('gone.sh')))
    code, out = self_test_quiet(main, ['--out', str(root / 'from-copy')], copy)
    t.check(code == 0 and 'gone.sh' not in (root / 'from-copy/two.html').read_text(),
            '--out draws an exported copy, leaving out a script the copy does not hold', out)
    broken = self_test_tree(root / 'broken', files, self_test_model(lambda m: m['parts'][1]['scripts'].remove('k.py')))
    code, out = self_test_quiet(main, ['--out', str(root / 'none')], broken)
    t.check(code == 1 and 'k.py: in no part' in out and not (root / 'none').exists(),
            '--out writes nothing for a tree the map cannot place', out)


def self_test_summary(t: Tap, root: Path) -> None:
    want = ('| Part | What it is for | What its scripts share | State it keeps |\n|---|---|---|---|\n'
            '| one | p\\|q | s | nothing |\n| two | p | s | `x`, `y` |')
    model = self_test_model(lambda m: m['parts'][0].update(purpose='p|q') or m['parts'][1].update(state=['x', 'y']))
    t.check(parts_table(model) == want, 'the parts table has a row per part, a pipe escaped and no state said as nothing',
            parts_table(model))
    tree = self_test_tree(root / 'write', self_test_files(), model)
    code, out = self_test_quiet(main, ['--write'], tree)
    text = (tree / SUMMARY).read_text()
    t.check(code == 0 and out == 'wrote the 2 parts into ARCHITECTURE.md\n'
            and text == f'# A\n\n{PARTS[0]}\n{want}\n{PARTS[1]}\n', '--write replaces only the parts table', text)
    t.check(self_test_quiet(main, ['--check'], tree)[0] == 0, 'a written summary passes the check')
    (tree / SUMMARY).write_text('# A\n')
    code, out = self_test_quiet(main, ['--write', str(tree)])
    t.check(code == 1 and 'holds no <!-- parts:begin -->' in out and (tree / SUMMARY).read_text() == '# A\n',
            '--write refuses a summary with no markers, the tree named on the command line', out)
    (tree / SUMMARY).unlink()
    code, out = self_test_quiet(main, ['--check'], tree)
    t.check(code == 1 and out == 'script_map.py: ARCHITECTURE.md: holds no <!-- parts:begin --> … <!-- parts:end --> pair\n',
            'a tree with no summary fails the check', out)
    broken = self_test_tree(root / 'broken', self_test_files(), self_test_model(lambda m: m['parts'][0].pop('shares')))
    code, out = self_test_quiet(main, ['--write'], broken)
    t.check(code == 1 and out == 'script_map.py: part one: says no shares\n', '--write refuses a part that does not say it all', out)


def self_test_paths(t: Tap) -> None:
    names = {'x.sh', 'y.sh', 'z.sh', 'w.py', 'v.py', 'u.sh'}
    sh = ('"$here/x.sh" go\n"$(project_file.sh --script y.sh)"\n# "$here/u.sh"\n'
          'self_test() {\n  "$here/u.sh"\n}\n')
    t.check(sh_paths(sh, names) == {'x.sh'},
            'a shell path is a call by path; --script, a comment and the self-test are not', str(sh_paths(sh, names)))
    py = ('A = HERE / "x.sh"\nB = join(HERE, "y.sh")\nC = script("z.sh")\nimport w\nh = module("v")\n'
          'D = HERE / name\nE = "u.sh"\ndef self_test():\n    return HERE / "u.sh"\n')
    t.check(py_paths(py, names) == {'x.sh', 'y.sh', 'w.py'},
            'a / or join() ending in a name, or an import, is a call by path; script(), module(), '
            'a bare string and the self-test are not', str(py_paths(py, names)))


def self_test_usage(t: Tap) -> None:
    usage = (['--help'], ['--bogus'], ['--check', '--bogus'], ['--check', 'a', 'b'], ['--bogus', '--check'],
             ['--out'], ['--out', 'a', 'b', 'c'], ['--write', 'a', 'b'])
    codes = [self_test_quiet(main, argv)[0] for argv in usage]
    t.check(codes == [0, 2, 2, 2, 2, 2, 2, 2], '--help exits 0; an unknown flag or a second tree is a usage error', str(codes))


def self_test() -> int:
    t = Tap()
    root = Path(tempfile.mkdtemp())
    self_test_reading(t, root / 'tree')
    self_test_seen(t, root / 'seen')
    self_test_checks(t, root / 'checks')
    self_test_pages(t, root / 'pages')
    self_test_summary(t, root / 'summary')
    self_test_paths(t)
    self_test_usage(t)
    return t.end()


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
