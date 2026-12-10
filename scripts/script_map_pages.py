"""script_map_pages.py — script_map.py's pages: the system, each part and each script, drawn from the facts it read.

Usage:
    script_map_pages.py --help
    script_map_pages.py --self-test

    from script_map_pages import write
    write(facts, out)

write() puts index.html, one <part>.html per part and scripts/<name>.html per
script in the folder out, and returns how many pages it wrote. The facts are
the dict script_map.py builds: parts and flows from the model, and for each
script its path, part, line count, header and functions, the edges and the
triggers. A page loads brand.css, brand.js and analytics.js from the site
root, two folders above index.html, as every page the site serves does. Each
diagram is Mermaid at a pinned version, drawn in the page's theme and drawn
again when the theme changes, and a table beside it carries the same facts,
so a reader with no script, or no sight of the diagram, misses nothing. A
part's diagram draws each family of two or more scripts, the name up to its
first _ or ., as one box, so a large part fits its page; its table keeps a
row per script.
"""
import html
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from tap import Tap, scratch

MERMAID = 'https://cdn.jsdelivr.net/npm/mermaid@11.12.1/dist/mermaid.esm.min.mjs'
TOP = 10
ICON = ('<link rel="icon" href="data:image/svg+xml,'
        + "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Ccircle cx='16' cy='16' r='14' fill='%23137333'/%3E%3Cpath d='M9 16.5l4.5 4.5L23 11' fill='none' stroke='white' stroke-width='3.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E" + '">')
REPO = 'https://github.com/iguigova/dotclaude/blob/main/'

STYLE = """
  .lead { font-size: 17px; max-width: 64ch; }
  figure { margin: 8px 0 14px; }
  .dia { overflow-x: auto; border: 1px solid var(--hair); border-radius: 6px; padding: 10px; background: var(--bg); }
  .dia svg { max-width: none; }
  figcaption { color: var(--muted); font-size: 13px; margin-top: 6px; }
  .scroll { overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; font-size: 14px; margin: 6px 0 14px; }
  th, td { text-align: left; vertical-align: top; padding: 6px 8px; border-bottom: 1px solid var(--hair); }
  th { font-weight: 600; }
  td.n { text-align: right; font-variant-numeric: tabular-nums; }
"""

DRAW = """
import mermaid from '%s';
const root = document.documentElement;
const dark = () => (root.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark';
async function draw() {
  mermaid.initialize({ startOnLoad: false, theme: dark() ? 'dark' : 'neutral', securityLevel: 'strict', flowchart: { useMaxWidth: false } });
  for (const [i, box] of document.querySelectorAll('.dia[data-src]').entries()) {
    const { svg } = await mermaid.render('d' + i, box.dataset.src);
    box.innerHTML = svg;
  }
}
draw();
new MutationObserver(draw).observe(root, { attributes: true, attributeFilter: ['data-theme'] });
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', draw);
""" % MERMAID


# ── Words and links ─────────────────────────────────────────────────

def esc(text) -> str:
    return html.escape(str(text))


def slug(part: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', part.lower()).strip('-')


def node(name: str) -> str:
    """A Mermaid node id for a name that may hold dots, colons or spaces."""
    return 'n_' + re.sub(r'\W', '_', name)


def label(text: str) -> str:
    """Text a Mermaid label shows, its quotes written as Mermaid's entity."""
    return '"' + text.replace('"', '#quot;') + '"'


def code_list(names) -> str:
    return ', '.join(f'<code>{esc(n)}</code>' for n in names) or '—'


def script_link(name: str, depth: int) -> str:
    return f'<a href="{"../" * depth}scripts/{esc(name)}.html"><code>{esc(name)}</code></a>'


# ── The page ────────────────────────────────────────────────────────

def page(title: str, lead: str, sections: list[tuple[str, str]], depth: int) -> str:
    """A whole page: depth is how far its folder sits below the map's own."""
    up = '../' * (depth + 2)
    body = '\n'.join(f'<section aria-labelledby="h{i}">\n  <h2 id="h{i}">{esc(h)}</h2>\n  <div>\n{content}\n  </div>\n</section>'
                     for i, (h, content) in enumerate(sections))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
{ICON}
<link rel="stylesheet" href="{up}brand.css">
<script src="{up}brand.js"></script>
<script src="{up}analytics.js"></script>
<style>{STYLE}</style>
</head>
<body>
<div class="wrap">
<header>
  <div><h1>{esc(title)}</h1><p class="tag">{lead}</p></div>
</header>
<main>
{body}
</main>
<footer>
  <div class="line"><a href="{'../' * depth}index.html">The map</a> · <a href="{'../' * (depth + 1)}">dotclaude</a> · <a href="/">Ilka Guigova</a></div>
  <div class="band" aria-hidden="true"></div>
</footer>
</div>
<script type="module">{DRAW}</script>
</body>
</html>
"""


def figure(src: str, caption: str) -> str:
    return (f'<figure><div class="dia" role="img" aria-label="{esc(caption)}" data-src="{esc(src)}"></div>'
            f'<figcaption>{esc(caption)}</figcaption></figure>')


def table(head: list[str], rows: list[list[str]]) -> str:
    th = ''.join(f'<th scope="col">{h}</th>' for h in head)
    tr = ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in row) + '</tr>\n' for row in rows)
    return f'<div class="scroll"><table><thead><tr>{th}</tr></thead><tbody>\n{tr}</tbody></table></div>'


# ── What the facts say ──────────────────────────────────────────────

def part_of(facts: dict) -> dict[str, str]:
    return {n: s['part'] for n, s in facts['scripts'].items()}


def callers(facts: dict, name: str) -> list[str]:
    return sorted({a for a, b, _ in facts['edges'] if b == name})


def callees(facts: dict, name: str) -> list[tuple[str, str]]:
    return sorted((b, k) for a, b, k in facts['edges'] if a == name)


def started_by(facts: dict, name: str) -> list[str]:
    return sorted({by for by, n in facts['triggers'] if n == name})


def between_parts(facts: dict) -> Counter:
    """How many calls run from one part to another."""
    of = part_of(facts)
    return Counter((of[a], of[b]) for a, b, _ in facts['edges'] if of[a] != of[b])


def triggered_parts(facts: dict) -> Counter:
    """How many scripts of each part each kind of trigger starts."""
    of = part_of(facts)
    return Counter((by.split(':')[0], of[n]) for by, n in facts['triggers'])


def cycles(pairs) -> list[tuple[str, str]]:
    """Each pair of parts that call each other."""
    return sorted({tuple(sorted(pair)) for pair in pairs if pair[::-1] in pairs})


def orphans(facts: dict) -> list[str]:
    reached = {b for _, b, _ in facts['edges']} | {n for _, n in facts['triggers']}
    return sorted(set(facts['scripts']) - reached)


def most_called(facts: dict) -> list[tuple[str, int]]:
    count = Counter(b for _, b, _ in facts['edges'])
    return sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP]


def largest(facts: dict) -> list[tuple[str, int]]:
    sizes = ((n, s['lines']) for n, s in facts['scripts'].items())
    return sorted(sizes, key=lambda kv: (-kv[1], kv[0]))[:TOP]


# ── The system page ─────────────────────────────────────────────────

def system_diagram(facts: dict) -> str:
    lines = ['flowchart LR']
    lines += [f'  {node(p["name"])}[{label(p["name"])}]' for p in facts['parts']]
    lines += [f'  {node("t:" + t)}([{label(t)}])' for t in sorted({t for t, _ in triggered_parts(facts)})]
    lines += [f'  {node("t:" + t)} -- {n} --> {node(p)}' for (t, p), n in sorted(triggered_parts(facts).items())]
    lines += [f'  {node(a)} -- {n} --> {node(b)}' for (a, b), n in sorted(between_parts(facts).items())]
    return '\n'.join(lines)


def parts_table(facts: dict) -> str:
    calls = between_parts(facts)
    rows = [[f'<a href="{slug(p["name"])}.html">{esc(p["name"])}</a>', esc(p['purpose']),
             str(len(p['scripts'])),
             esc(', '.join(f'{b} ({n})' for (a, b), n in sorted(calls.items()) if a == p['name']) or '—')]
            for p in facts['parts']]
    return table(['Part', 'What it is for', 'Scripts', 'Calls into'], rows)


def flow_section(flow: dict) -> str:
    src = 'flowchart LR\n' + '\n'.join(f'  {node(a)}[{label(a)}] --> {node(b)}[{label(b)}]' for a, b in flow['steps'])
    steps = ''.join(f'<li><code>{esc(a)}</code> → <code>{esc(b)}</code></li>' for a, b in flow['steps'])
    return f'<h3>{esc(flow["name"])}</h3>\n{figure(src, "The " + flow["name"] + " flow, step by step")}<ol>{steps}</ol>'


def health(facts: dict) -> str:
    pairs = set(between_parts(facts))
    loops = [[esc(a), esc(b)] for a, b in cycles(pairs)]
    alone = [[script_link(n, 0), esc(facts['scripts'][n]['part'])] for n in orphans(facts)]
    called = [[script_link(n, 0), str(c)] for n, c in most_called(facts)]
    big = [[script_link(n, 0), str(c)] for n, c in largest(facts)]
    return ('<h3>Parts that call each other</h3>' + table(['Part', 'Part'], loops)
            + '<h3>Scripts nothing here calls or starts</h3>'
            + '<p>A project\'s own skills and scripts may start these; nothing in this tree does.</p>'
            + table(['Script', 'Part'], alone)
            + '<h3>Most depended on</h3>' + table(['Script', 'Callers'], called)
            + '<h3>Largest</h3>' + table(['Script', 'Lines'], big))


def system_page(facts: dict) -> str:
    lead = (f'{len(facts["scripts"])} scripts in {len(facts["parts"])} parts, joined by {len(facts["edges"])} calls '
            'read from the code each time this page is built.')
    sections = [
        ('The parts', figure(system_diagram(facts), 'The parts, what starts them, and how many calls run between them')
         + parts_table(facts)),
        ('Flows', '\n'.join(flow_section(f) for f in facts['flows'])),
        ('Health', health(facts)),
    ]
    return page('The scripts as one system', lead, sections, 0)


# ── A part's page ───────────────────────────────────────────────────

def family(name: str) -> str:
    """A script's family: its name up to the first _ or ., which the naming rule puts first."""
    return re.split(r'[_.]', name, maxsplit=1)[0]


def pattern(fam: str, members: list[str]) -> str:
    """The glob a family's box shows: jira_* when every member follows the family with _, else tap*."""
    seps = {m[len(fam)] for m in members}
    return fam + (seps.pop() if len(seps) == 1 else '') + '*'


def boxes(names: list[str]) -> dict[str, str]:
    """Each script's box in a part's diagram: its family's glob when the family has two or more, else its name."""
    members = defaultdict(list)
    for n in names:
        members[family(n)].append(n)
    return {n: pattern(family(n), members[family(n)]) if len(members[family(n)]) > 1 else n for n in names}


def part_diagram(facts: dict, part: dict) -> str:
    box = boxes(part['scripts'])
    lines = ['flowchart LR', f'  subgraph {node(part["name"])}[{label(part["name"])}]', *box_lines(box), '  end',
             *call_lines(facts, part['name'], box)]
    return '\n'.join(dict.fromkeys(lines))


def box_lines(box: dict) -> list[str]:
    size = Counter(box.values())
    return [f'    {node(b)}[{label(b if n == 1 else f"{b} ({n})")}]' for b, n in size.items()]


def call_lines(facts: dict, part: str, box: dict) -> list[str]:
    """The parts the boxes call or are called by, then each call between two boxes, once."""
    of = part_of(facts)
    touching = [(a, b) for a, b, _ in sorted(facts['edges']) if a in box or b in box]
    near = {of[n] for pair in touching for n in pair} - {part}
    ends = [(edge_end(a, box, of), edge_end(b, box, of)) for a, b in touching]
    return [f'  {node("part " + p)}[[{label(p)}]]' for p in sorted(near)] + [f'  {node(a)} --> {node(b)}' for a, b in ends if a != b]


def edge_end(name: str, box: dict, of: dict) -> str:
    """A script inside the part by its box; one outside by its part's, drawn as one box."""
    return box.get(name) or 'part ' + of[name]


def script_row(facts: dict, name: str) -> list[str]:
    s = facts['scripts'][name]
    return [script_link(name, 0), esc(s['summary']), code_list(started_by(facts, name) + callers(facts, name)),
            code_list(b for b, _ in callees(facts, name)), str(s['lines'])]


def part_page(facts: dict, part: dict) -> str:
    sections = [
        ('What it shares', f'<p>{esc(part["shares"])}</p>'),
        ('State it keeps', f'<ul>{"".join(f"<li><code>{esc(s)}</code></li>" for s in part["state"])}</ul>'
         if part['state'] else '<p>None of its own.</p>'),
        ('Its scripts', figure(part_diagram(facts, part), f'The {part["name"]} scripts by family, and the parts they call')
         + table(['Script', 'Its job', 'Started by', 'Calls', 'Lines'], [script_row(facts, n) for n in part['scripts']])),
    ]
    return page(part['name'], esc(part['purpose']), sections, 0)


# ── A script's page ─────────────────────────────────────────────────

def neighbours_diagram(facts: dict, name: str) -> str:
    lines = ['flowchart LR', f'  {node(name)}[{label(name)}]']
    lines += [f'  {node("t:" + t)}([{label(t)}]) --> {node(name)}' for t in started_by(facts, name)]
    lines += [f'  {node(a)}[{label(a)}] --> {node(name)}' for a in callers(facts, name)]
    lines += [f'  {node(name)} -- {k} --> {node(b)}[{label(b)}]' for b, k in callees(facts, name)]
    return '\n'.join(lines)


def neighbours_table(facts: dict, name: str) -> str:
    of = part_of(facts)
    rows = [['started by', esc(t), '—'] for t in started_by(facts, name)]
    rows += [['called by', script_link(a, 1), esc(of[a])] for a in callers(facts, name)]
    rows += [[esc(k), script_link(b, 1), esc(of[b])] for b, k in callees(facts, name)]
    return table(['How', 'Who', 'Part'], rows)


def functions_table(script: dict) -> str:
    rows = [[f'<code>{esc(f)}</code>', str(line), code_list(calls)] for f, line, calls in script['functions']]
    return table(['Function', 'Line', 'Calls'], rows) if rows else '<p>No functions: it runs top to bottom.</p>'


def script_page(facts: dict, name: str) -> str:
    s = facts['scripts'][name]
    part = f'<a href="../{slug(s["part"])}.html">{esc(s["part"])}</a>'
    lead = f'{esc(s["summary"])} Part of {part}; <a href="{REPO}{esc(s["path"])}">{esc(s["path"])}</a>, {s["lines"]} lines.'
    sections = [
        ('Neighbours', figure(neighbours_diagram(facts, name), f'What starts {name}, what calls it and what it calls')
         + neighbours_table(facts, name)),
        ('Contract', f'<pre>{esc(s["header"])}</pre>'),
        ('Code', functions_table(s)),
    ]
    return page(name, lead, sections, 1)


# ── Writing ─────────────────────────────────────────────────────────

def write(facts: dict, out: Path) -> int:
    pages = {Path('index.html'): system_page(facts)}
    pages.update({Path(f'{slug(p["name"])}.html'): part_page(facts, p) for p in facts['parts']})
    pages.update({Path('scripts') / f'{n}.html': script_page(facts, n) for n in facts['scripts']})
    for path, text in pages.items():
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        (out / path).write_text(text)
    return len(pages)


# ── Self-test ───────────────────────────────────────────────────────

def self_test_facts() -> dict:
    def script(part, lines, functions=()):
        return {'path': f'scripts/{part}', 'part': part, 'lines': lines, 'summary': 'does "it".',
                'header': 'x.sh — does <it>.', 'functions': list(functions)}
    return {
        'parts': [{'name': 'Part A', 'purpose': 'for a', 'shares': 'lib', 'state': ['~/s'], 'scripts': ['a.sh', 'b.py']},
                  {'name': 'b', 'purpose': 'for b', 'shares': 'none', 'state': [], 'scripts': ['c.sh', 'd.sh']}],
        'flows': [{'name': 'go', 'steps': [['hook:Stop', 'a.sh'], ['a.sh', 'c.sh']]}],
        'scripts': {'a.sh': script('Part A', 30, [('main', 3, ['helper']), ('helper', 9, [])]),
                    'b.py': script('Part A', 40), 'c.sh': script('b', 20), 'd.sh': script('b', 5)},
        'edges': [('a.sh', 'b.py', 'runs'), ('a.sh', 'c.sh', 'runs'), ('c.sh', 'a.sh', 'sources'),
                  ('b.py', 'c.sh', 'imports')],
        'triggers': [('hook:Stop', 'a.sh'), ('skill:x', 'a.sh'), ('skill:y', 'b.py')],
    }


def self_test_reading(t: Tap) -> None:
    facts = self_test_facts()
    t.check(slug('Part A') == 'part-a' and node('skill:review pr.sh') == 'n_skill_review_pr_sh',
            'a part names its page, and any name a diagram node')
    t.check(label('a "b"') == '"a #quot;b#quot;"', 'a label quotes its text, and a quote in it is an entity')
    t.check(between_parts(facts) == Counter({('Part A', 'b'): 2, ('b', 'Part A'): 1}),
            'calls are counted between parts, and a call inside a part is not', str(between_parts(facts)))
    t.check(triggered_parts(facts) == Counter({('hook', 'Part A'): 1, ('skill', 'Part A'): 2}),
            'a trigger counts by its kind, each script it starts once', str(triggered_parts(facts)))
    t.check(cycles(set(between_parts(facts))) == [('Part A', 'b')], 'two parts that call each other are a cycle, once')
    t.check(orphans(facts) == ['d.sh'], 'a script nothing calls and nothing starts is alone')
    t.check(most_called(facts) == [('c.sh', 2), ('a.sh', 1), ('b.py', 1)], 'the most called come first, ties by name')
    t.check(largest(facts) == [('b.py', 40), ('a.sh', 30), ('c.sh', 20), ('d.sh', 5)], 'the largest come first')
    big = dict(facts, scripts={f'{i:02}.sh': {'lines': i} for i in range(TOP + 2)}, edges=[('x', f'{i:02}.sh', 'r') for i in range(TOP + 2)])
    t.check(len(largest(big)) == TOP == len(most_called(big)), 'each ranking stops at its top ten')


def self_test_system(t: Tap) -> None:
    facts = self_test_facts()
    system = system_page(facts)
    t.check('4 scripts in 2 parts, joined by 4 calls' in system, 'the system page counts what it drew')
    t.check(esc('n_Part_A -- 2 --> n_b') in system and esc('n_t_skill -- 2 --> n_Part_A') in system
            and esc('n_t_hook([') in system, 'the system diagram joins the parts and the triggers by their counts')
    t.check('<td><a href="part-a.html">Part A</a></td><td>for a</td><td>2</td><td>b (2)</td>' in system,
            'the parts table links each part, with its scripts and the calls it makes')
    t.check('<li><code>hook:Stop</code> → <code>a.sh</code></li>' in system, 'each flow lists its steps')
    t.check('<tr><td><a href="scripts/d.sh.html"><code>d.sh</code></a></td><td>b</td></tr>' in system,
            'the health section names a script nothing calls, and links its page')
    t.check('href="../../brand.css"' in system and '<a href="../">dotclaude</a>' in system,
            'the system page reaches the site root and the showcase from its folder')
    t.check(MERMAID in system and system.count('<section') == 3, 'a page loads the pinned Mermaid and holds its sections')


def self_test_part(t: Tap) -> None:
    facts = self_test_facts()
    part = part_page(facts, facts['parts'][0])
    t.check(esc('n_a_sh --> n_part_b') in part and esc('n_part_b --> n_a_sh') in part and part.count(esc('n_a_sh --> n_part_b')) == 1,
            'a part draws a script outside it as its part, each line once')
    t.check(esc('n_part_b[["b"]]') in part and 'n_part_Part_A' not in part,
            'a part outside is drawn with its name, and the part itself is not drawn outside itself')
    t.check('<code>~/s</code>' in part and 'None of its own.' in part_page(facts, facts['parts'][1]),
            'a part lists the state it keeps, or says it keeps none')
    t.check('<td><code>hook:Stop</code>, <code>skill:x</code>, <code>c.sh</code></td><td><code>b.py</code>, <code>c.sh</code></td><td>30</td>'
            in part, 'a script row says what starts and calls it, what it calls, and its size')
    names = ['jira_x.sh', 'jira_y.sh', 'tap.sh', 'tap_z.sh', 'solo.sh']
    calls = [('jira_x.sh', 'jira_y.sh', 'runs'), ('jira_x.sh', 'c.sh', 'runs'), ('jira_y.sh', 'c.sh', 'runs'),
             ('solo.sh', 'jira_x.sh', 'runs')]
    grouped = dict(facts, scripts={**facts['scripts'], **{n: {'part': 'C'} for n in names}}, edges=facts['edges'] + calls)
    drawn = part_diagram(grouped, {'name': 'C', 'scripts': names})
    t.check('n_jira__["jira_* (2)"]' in drawn and 'n_tap_["tap* (2)"]' in drawn and 'n_solo_sh["solo.sh"]' in drawn,
            'a part draws a family of two or more as one box with its glob and count, and a lone script by its name', drawn)
    t.check(drawn.count('n_jira__ --> n_part_b') == 1 and 'n_solo_sh --> n_jira__' in drawn and 'n_jira__ --> n_jira__' not in drawn,
            'a family box draws each call once, and a call inside the family not at all', drawn)


def self_test_script(t: Tap) -> None:
    facts = self_test_facts()
    script = script_page(facts, 'a.sh')
    t.check('<pre>x.sh — does &lt;it&gt;.</pre>' in script and 'does &quot;it&quot;. Part of <a href="../part-a.html">' in script,
            'a script page quotes its header and links its part')
    t.check('<tr><td>runs</td><td><a href="../scripts/b.py.html"><code>b.py</code></a></td><td>Part A</td></tr>' in script
            and '<tr><td>called by</td><td><a href="../scripts/c.sh.html">' in script
            and '<tr><td>started by</td><td>hook:Stop</td><td>—</td></tr>' in script, 'a script page lists who starts, calls and is called')
    t.check(esc('n_a_sh -- runs --> n_b_py["b.py"]') in script and esc('n_t_skill_x(["skill:x"]) --> n_a_sh') in script,
            'a script page draws its neighbours')
    t.check('<td><code>main</code></td><td>3</td><td><code>helper</code></td>' in script
            and 'No functions' in script_page(facts, 'd.sh'), 'a script page lists its functions, or says it has none')
    t.check('href="../../../brand.css"' in script and '<a href="../index.html">The map</a>' in script,
            'a script page reaches the site root and the map from its folder')


def self_test_write(t: Tap) -> None:
    import tempfile
    out = Path(tempfile.mkdtemp()) / 'site' / 'map'
    n = write(self_test_facts(), out)
    names = sorted(str(p.relative_to(out)) for p in out.rglob('*.html'))
    t.check(n == 7 and names == ['b.html', 'index.html', 'part-a.html', 'scripts/a.sh.html', 'scripts/b.py.html',
                                 'scripts/c.sh.html', 'scripts/d.sh.html'], 'write puts every page in its place', *names)


def self_test() -> int:
    t = Tap()
    self_test_reading(t)
    self_test_system(t)
    self_test_part(t)
    self_test_script(t)
    self_test_write(t)
    return t.end()


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        with scratch():
            sys.exit(self_test())
    if sys.argv[1:2] in (['-h'], ['--help']):
        print(__doc__.strip())
        sys.exit(0)
    sys.exit(__doc__)
