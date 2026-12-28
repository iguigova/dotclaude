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
triggers. The system page opens for someone who has never seen the tooling:
each flow under its title and story, as boxes nested by what starts what,
then the parts, then the wiring and the health tables as reference. A page
loads brand.css, brand.js and analytics.js from the site root, two folders
above index.html, as every page the site serves does. A flow's boxes are HTML. Every other diagram is Mermaid at a pinned version,
drawn in the page's theme and drawn again when the theme changes, each box
that has a page linked to it, and a table beside it carries the same facts,
so a reader with no script, or no sight of the diagram, misses nothing. A
part's diagram draws each family of two or more scripts, the name up to its
first _ or ., as one box, so a large part fits its page; its table keeps a
row per script.
"""
import html
import json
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
SITE = 'https://iguigova.github.io/'
TITLE = 'How my Claude Code setup fits together'
STARTERS = {'timer': 'a timer', 'rules': 'a rule in CLAUDE.md', 'ci': 'the CI workflow', 'statusline': 'the status line'}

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
  .dia a:hover rect, .dia a:focus-visible rect { stroke: var(--link) !important; stroke-width: 2.5px !important; }
  .flow { margin: 0 0 30px; }
  .flow p { font-size: 16px; }
  .flow ul { list-style: none; margin: 0; padding: 0 0 0 18px; max-width: none; }
  .flow > ul { padding: 0; }
  .flow li { margin: 0; position: relative; }
  .flow li li { padding: 8px 0 0 16px; border-left: 2px solid var(--hair); }
  .flow li li:last-child { border-left-color: transparent; }
  .flow li li::before { content: ""; position: absolute; left: -2px; top: 0; width: 16px; height: 30px;
    border: solid var(--hair); border-width: 0 0 2px 2px; border-bottom-left-radius: 8px; }
  .step { display: block; border: 1px solid var(--hair); border-radius: 8px; padding: 9px 12px; background: var(--bg);
    color: var(--ink); font-size: 14px; line-height: 1.4; max-width: 62ch; overflow-wrap: anywhere; }
  .step b { font: 600 13px var(--mono); }
  a.step b { color: var(--link); }
  a.step:hover, a.step:focus-visible { border-color: var(--link); text-decoration: none; }
  .step.start { border-style: dashed; display: inline-block; color: var(--muted); }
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
    link(box);
  }
}
function link(box) {
  const pages = JSON.parse(box.dataset.links);
  for (const shape of box.querySelectorAll('g.node')) {
    const [, id] = shape.id.match(/flowchart-(.+)-\\d+$/) || [];
    if (!pages[id]) continue;
    const a = document.createElementNS('http://www.w3.org/2000/svg', 'a');
    a.setAttribute('href', pages[id]);
    shape.replaceWith(a);
    a.append(shape);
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

def card(title: str, about: str) -> str:
    """What a link to the map's front page shows where it is shared."""
    said = {'og:type': 'website', 'og:url': SITE + 'dotclaude/map/', 'og:title': title, 'og:description': about,
            'og:image': SITE + 'dotclaude-card.png'}
    tags = [f'<meta property="{k}" content="{esc(v)}">' for k, v in said.items()]
    return '\n'.join(tags + ['<meta name="twitter:card" content="summary_large_image">'])


def page(title: str, lead: str, sections: list[tuple[str, str]], depth: int, about: str, head: str = '') -> str:
    """A whole page: depth is how far its folder sits below the map's own, about what a search result says of it."""
    up = '../' * (depth + 2)
    body = '\n'.join(f'<section aria-labelledby="h{i}">\n  <h2 id="h{i}">{esc(h)}</h2>\n  <div>\n{content}\n  </div>\n</section>'
                     for i, (h, content) in enumerate(sections))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(about)}">
{head}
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


def figure(src: str, caption: str, links: dict[str, str]) -> str:
    """A diagram, with the page each of its nodes opens."""
    return (f'<figure><div class="dia" role="group" aria-label="{esc(caption)}" data-src="{esc(src)}" '
            f'data-links="{esc(json.dumps(links))}"></div>'
            f'<figcaption>{esc(caption)}</figcaption></figure>')


def table(head: list[str], rows: list[list[str]]) -> str:
    th = ''.join(f'<th scope="col">{h}</th>' for h in head)
    tr = ''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in row) + '</tr>\n' for row in rows)
    return f'<div class="scroll"><table><thead><tr>{th}</tr></thead><tbody>\n{tr}</tbody></table></div>'


def part_links(names: dict[str, str]) -> dict[str, str]:
    """The page each node of a part opens, names being each node's name and its part's."""
    return {node(n): f'{slug(part)}.html' for n, part in names.items()}


def script_links(names, folder: str) -> dict[str, str]:
    """The page each script's node opens, folder being where the page stands from the scripts' pages."""
    return {node(n): f'{folder}{n}.html' for n in names}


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


def starter(name: str) -> str:
    """What starts a script from outside the scripts, in words."""
    kind, _, which = name.partition(':')
    if kind == 'hook':
        return f'the {which} hook'
    return f'the /{which} skill' if kind == 'skill' else STARTERS[kind]


def step(facts: dict, name: str) -> str:
    """One box of a flow: a script with its job, opening its page, or what starts one."""
    if name not in facts['scripts']:
        return f'<span class="step start">{esc(starter(name))}</span>'
    said = facts['scripts'][name]['summary']
    return f'<a class="step" href="scripts/{esc(name)}.html"><b>{esc(name)}</b><br>{esc(said[:1].upper() + said[1:])}</a>'


def branch(facts: dict, steps: list, name: str, drawn: set) -> str:
    """A box and, nested in it, what it goes on to run; one drawn before is not opened again."""
    after = [] if name in drawn else [b for a, b in steps if a == name]
    drawn.add(name)
    nested = ''.join(branch(facts, steps, b, drawn) for b in after)
    return f'<li>{step(facts, name)}{"<ul>" + nested + "</ul>" if nested else ""}</li>'


def flow_section(facts: dict, flow: dict) -> str:
    steps, drawn = flow['steps'], set()
    roots = dict.fromkeys(a for a, _ in steps if a not in {b for _, b in steps})
    boxes_ = ''.join(branch(facts, steps, r, drawn) for r in roots)
    return f'<div class="flow"><h3>{esc(flow["title"])}</h3>\n<p>{esc(flow["story"])}</p>\n<ul>{boxes_}</ul></div>'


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
    count = len(facts['scripts'])
    lead = (f'What happens when I commit, end a session or go to bed, and which of my {count} scripts does each step. '
            'Open any box to read about that script. The boxes are checked against the code, and the rest is drawn from it, '
            'each time this page is built.')
    about = (f'What happens around an AI coding assistant when I commit, end a session or go to bed: {count} small scripts, '
             'drawn from their own code.')
    wiring = 'The parts, what starts them, and how many calls run between them'
    sections = [
        ('What happens', '\n'.join(flow_section(facts, f) for f in facts['flows'])),
        ('The parts', f'<p>The scripts sit in {len(facts["parts"])} parts, each with one purpose.</p>' + parts_table(facts)),
        ('Reference', '<p>This is for whoever changes the setup. An arrow is a call, or something that starts a script, '
         'and its number says how many.</p>' + figure(system_diagram(facts), wiring, part_links({p['name']: p['name'] for p in facts['parts']})) + health(facts)),
    ]
    return page(TITLE, lead, sections, 0, about, card(TITLE, about))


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
    others = {'part ' + p['name']: p['name'] for p in facts['parts'] if p != part}
    sections = [
        ('What it shares', f'<p>{esc(part["shares"])}</p>'),
        ('State it keeps', f'<ul>{"".join(f"<li><code>{esc(s)}</code></li>" for s in part["state"])}</ul>'
         if part['state'] else '<p>None of its own.</p>'),
        ('Its scripts', figure(part_diagram(facts, part), f'The {part["name"]} scripts by family, and the parts they call',
                               {**script_links(part['scripts'], 'scripts/'), **part_links(others)})
         + table(['Script', 'Its job', 'Started by', 'Calls', 'Lines'], [script_row(facts, n) for n in part['scripts']])),
    ]
    return page(part['name'], esc(part['purpose']), sections, 0, part['purpose'])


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
        ('Neighbours', figure(neighbours_diagram(facts, name), f'What starts {name}, what calls it and what it calls',
                              script_links(set(facts['scripts']) - {name}, ''))
         + neighbours_table(facts, name)),
        ('Contract', f'<pre>{esc(s["header"])}</pre>'),
        ('Code', functions_table(s)),
    ]
    return page(name, lead, sections, 1, s['summary'])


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
        'flows': [{'name': 'go', 'title': 'When I <go>', 'story': 'It & I go.',
                   'steps': [['hook:Stop', 'a.sh'], ['a.sh', 'c.sh'], ['a.sh', 'b.py'], ['skill:x', 'a.sh']]}],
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
    t.check('which of my 4 scripts does' in system and 'sit in 2 parts' in system, 'the system page counts what it drew')
    t.check(esc('n_Part_A -- 2 --> n_b') in system and esc('n_t_skill -- 2 --> n_Part_A') in system
            and esc('n_t_hook([') in system, 'the system diagram joins the parts and the triggers by their counts')
    t.check('<td><a href="part-a.html">Part A</a></td><td>for a</td><td>2</td><td>b (2)</td>' in system,
            'the parts table links each part, with its scripts and the calls it makes')
    t.check('<tr><td><a href="scripts/d.sh.html"><code>d.sh</code></a></td><td>b</td></tr>' in system,
            'the health section names a script nothing calls, and links its page')
    t.check('href="../../brand.css"' in system and '<a href="../">dotclaude</a>' in system,
            'the system page reaches the site root and the showcase from its folder')
    t.check(MERMAID in system and system.count('<section') == 3, 'a page loads the pinned Mermaid and holds its sections')


def self_test_newcomer(t: Tap) -> None:
    system = system_page(self_test_facts())
    order = [system.index(f'>{h}</h2>') for h in ('What happens', 'The parts', 'Reference')]
    t.check(order == sorted(order) and system.index('class="flow"') < system.index('class="dia"'),
            'the system page opens with the flows, and the wiring comes last')
    t.check('<meta name="description" content="What happens around' in system and '<meta property="og:image"' in system
            and f'<meta property="og:title" content="{TITLE}">' in system, 'the system page says what a shared link shows')
    t.check(esc('"n_Part_A": "part-a.html"') in system, 'a box of the wiring opens its part')


def self_test_flow(t: Tap) -> None:
    facts = self_test_facts()
    system = system_page(facts)
    flow = system[system.index('<div class="flow">'):system.index('</div>', system.index('<div class="flow">'))]
    a, b, c = (step(facts, n) for n in ('a.sh', 'b.py', 'c.sh'))
    t.check(flow == '<div class="flow"><h3>When I &lt;go&gt;</h3>\n<p>It &amp; I go.</p>\n<ul>'
            f'<li><span class="step start">the Stop hook</span><ul><li>{a}<ul><li>{c}</li><li>{b}</li></ul></li></ul></li>'
            f'<li><span class="step start">the /x skill</span><ul><li>{a}</li></ul></li></ul>',
            'a flow nests what each step runs, and opens a step drawn before only once', flow)
    t.check(a == '<a class="step" href="scripts/a.sh.html"><b>a.sh</b><br>Does &quot;it&quot;.</a>', 'a step says its job and opens its page', a)
    t.check([starter(n) for n in ('timer', 'rules', 'ci', 'statusline')] == list(STARTERS.values()), 'what starts a flow is said in words')


def self_test_part_links(t: Tap) -> None:
    facts = self_test_facts()
    part = part_page(facts, facts['parts'][0])
    t.check(esc('"n_a_sh": "scripts/a.sh.html"') in part and esc('"n_part_b": "b.html"') in part and 'og:' not in part
            and '<meta name="description" content="for a">' in part, 'a part links its boxes and describes itself')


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
    t.check(esc('"n_b_py": "b.py.html"') in script and '"n_a_sh"' not in html.unescape(script).split('data-links')[1]
            and '<meta name="description" content="does &quot;it&quot;.">' in script,
            'a script page links its neighbours, not itself, and describes itself')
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
    self_test_newcomer(t)
    self_test_flow(t)
    self_test_part_links(t)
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
