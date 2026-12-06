#!/usr/bin/env python3
"""voice_section.py — the voice reviewer gets the voice section of the writing skill in use.

  voice_section.py loaded        # PostToolUse(Skill): remember the writing skill loaded
  voice_section.py supply        # PreToolUse(Skill): hand a voice call its writer's section
  voice_section.py clear         # SessionEnd: forget the writer
  voice_section.py --help
  voice_section.py --self-test   # offline

A writing skill names the voice its readers need in its frontmatter,
`voice: <heading>`: a level-2 section of its own SKILL.md, such as job:apply's
"Job application voice". ``loaded`` records the skill the Skill tool loaded as
the session's writer when its frontmatter names a voice, in
``~/.claude/state/voice/<session_id>.json``; the writer loaded last is the one
in use. ``supply`` runs before the model's call to the voice skill and appends
the writer's section to the call's args, read from the skill as it is then, so
no caller hands the section by hand. A writer whose skill lacks the section it
names refuses the call, saying which. With no writer recorded the reviewer
reads My voice alone. A /voice the user types reaches no hook: Claude Code
fires PreToolUse only for the model's own Skill calls. ``clear`` forgets the
writer when the session ends. A compaction keeps it: the section is read from
the skill's file, not from the context the summary dropped.

``section(document, heading)`` and ``block(heading, body)`` are the text the
reviewer is handed; voice_test.py hands each sample its section through the
same two, so the test reviews what a session sends. A payload that is not a
JSON object does nothing. VOICE_SECTION_DIR names another directory for the
records.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

from hook_lib import dispatch, record_file
from tap import Tap, project, scratch

HOME = Path(__file__).resolve().parent.parent
REVIEWER = 'voice'
FRONTMATTER = re.compile(r'\A---\n(.*?)\n---\n', re.S)


# ── The section ──────────────────────────────────────────────────────

def section(document, heading):
    """The body of the level-2 section `heading` in a markdown text, '' when absent."""
    match = re.search(rf'^## {re.escape(heading)}\n(.*?)(?=^## |\Z)', document, re.S | re.M)
    return match.group(1).strip() if match else ''


def block(heading, body):
    """What the reviewer is handed for one voice section."""
    return f'\n\nOther voice section, {heading}:\n{body}'


def declared(skill_text):
    """The heading a skill's frontmatter names as its voice, or None."""
    match = FRONTMATTER.match(skill_text)
    try:
        meta = yaml.safe_load(match.group(1)) if match else None
    except yaml.YAMLError:
        return None
    voice = meta.get('voice') if isinstance(meta, dict) else None
    return voice if isinstance(voice, str) and voice else None


# ── Finding the skill ────────────────────────────────────────────────

def project_root(cwd):
    """The project folder a session in `cwd` runs in, or None at a root."""
    finder = HOME / 'scripts' / 'project_file.sh'
    try:
        done = subprocess.run([str(finder), '--root'], cwd=cwd, capture_output=True, text=True)
    except OSError:
        return None
    return Path(done.stdout.strip()) if done.returncode == 0 else None


def roots(cwd):
    """Where a skill may live, the project's layer first."""
    project = project_root(cwd) if cwd else None
    return ([project / '.claude'] if project else []) + [HOME]


def skill_file(name, places):
    """The SKILL.md of `name` under the first place that holds it, or None."""
    if not name or '/' in name or name.startswith('.'):
        return None
    files = (Path(place) / 'skills' / name / 'SKILL.md' for place in places)
    return next((f for f in files if f.is_file()), None)


# ── The record ───────────────────────────────────────────────────────

def record_path(session):
    """The session's record file, or None when the id names no session."""
    return record_file(os.environ.get('VOICE_SECTION_DIR', HOME / 'state' / 'voice'), session)


def writer(path):
    """The recorded writer, {'file', 'heading'}, or None when there is none."""
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and {'file', 'heading'} <= found.keys() else None


def skill_named(payload):
    """The skill a Skill-tool payload names, or None."""
    given = payload.get('tool_input')
    skill = given.get('skill') if isinstance(given, dict) else None
    return skill if isinstance(skill, str) else None


# ── Hook modes ───────────────────────────────────────────────────────

def loaded(payload):
    path = record_path(payload.get('session_id'))
    name = skill_named(payload)
    found = path and name != REVIEWER and skill_file(name, roots(payload.get('cwd')))
    heading = found and declared(found.read_text())
    if heading:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'file': str(found), 'heading': heading}))


def supply(payload):
    path = record_path(payload.get('session_id'))
    found = skill_named(payload) == REVIEWER and path and writer(path)
    return decision(payload['tool_input'], found) if found else None


def decision(given, found):
    """The PreToolUse answer that hands the voice call its writer's section."""
    body = body_of(found)
    if not body:
        return refusal(found)
    args = given.get('args') or ''
    extra = block(found['heading'], body)
    if extra in args:
        return None
    return answer('allow', updatedInput={**given, 'args': args + extra})


def body_of(found):
    """The writer's section as its skill reads now, '' when the file or section is gone."""
    try:
        return section(Path(found['file']).read_text(), found['heading'])
    except OSError:
        return ''


def refusal(found):
    reason = (f"voice_section: {found['file']} names the voice \"{found['heading']}\" in its "
              f"frontmatter but holds no \"## {found['heading']}\" section; fix the skill, then "
              f"call the voice skill again.")
    return answer('deny', permissionDecisionReason=reason)


def answer(verdict, **fields):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': verdict, **fields}}


def clear(payload):
    path = record_path(payload.get('session_id'))
    if path:
        path.unlink(missing_ok=True)


HOOKS = {'loaded': loaded, 'supply': supply, 'clear': clear}


# ── Self-test ────────────────────────────────────────────────────────

def self_test():
    t = Tap()
    with scratch() as tmp:
        state = Path(tmp) / 'deep' / 'state'
        os.environ['VOICE_SECTION_DIR'] = str(state)
        skills = self_test_skills(Path(tmp))
        self_test_pure(t, skills)
        self_test_project(t, Path(tmp))
        self_test_records(t, skills)
        self_test_bad_records(t, state)
        self_test_main(t)
    os.environ.pop('VOICE_SECTION_DIR', None)
    return t.end()


def self_test_skills(tmp):
    """A layer holding a writer, a skill with no voice, and a writer missing its section."""
    layer = tmp / 'layer'
    writers = {
        'job:apply': '---\nname: job:apply\nvoice: Job application voice\n---\n# J\n'
                     '## Job application voice\nGive a reason to hire.\n## Formats\nx\n',
        'audit': '---\nname: audit\n---\n# A\n',
        'broken': '---\nname: broken\nvoice: Gone voice\n---\n# B\n',
    }
    for name, text in writers.items():
        (layer / 'skills' / name).mkdir(parents=True)
        (layer / 'skills' / name / 'SKILL.md').write_text(text)
    (layer / 'skills' / 'SKILL.md').write_text(writers['job:apply'])
    (layer / 'skills' / 'a' / 'b').mkdir(parents=True)
    (layer / 'skills' / 'a' / 'b' / 'SKILL.md').write_text(writers['job:apply'])
    return layer


def self_test_project(t, tmp):
    folder = Path(project(str(tmp / 'proj')))
    (folder / 'sub').mkdir()
    t.check(project_root(str(folder / 'sub')) == folder, 'a session inside a project finds its folder')
    t.check(project_root(str(tmp)) is None and project_root(str(tmp / 'gone')) is None,
            'a folder in no project, or one that is gone, has no project')
    t.check(roots(str(folder)) == [folder / '.claude', HOME] and roots(None) == [HOME],
            "the project's layer is searched before the global one")


def self_test_bad_records(t, state):
    def supplied(session):
        return supply({'session_id': session, 'tool_input': {'skill': 'voice', 'args': 'T'}})
    (state / 'r1.json').write_text('{"file": "x"}')
    (state / 'r2.json').write_text('["file", "heading"]')
    (state / 'r3.json').write_text('{')
    t.check(supplied('r1') is None and supplied('r2') is None and supplied('r3') is None,
            'a record missing a field, not a mapping or unreadable names no writer')
    clear({'session_id': 'never-recorded'})
    t.check(True, 'clearing a session with no record is not an error')


def self_test_pure(t, layer):
    doc = '# S\n## Job application voice\nNo small numbers.\n### Sub\nkept\n## Formats\ny\n'
    t.check(section(doc, 'Job application voice') == 'No small numbers.\n### Sub\nkept',
            'a section runs to the next level-2 heading, its subsections kept')
    t.check(section(doc, 'Missing') == '', 'a missing section is empty')
    t.check(block('H', 'b') == '\n\nOther voice section, H:\nb', 'the block names its heading')
    t.check(declared('---\nname: x\nvoice: Team update voice\n---\n') == 'Team update voice',
            'the frontmatter names the voice')
    t.check(declared('---\nname: x\n---\n') is None and declared('no frontmatter') is None
            and declared('---\nvoice: [a\n---\n') is None and declared('---\nvoice: 3\n---\n') is None,
            'no voice key, no frontmatter, bad YAML or a non-string voice names none')
    t.check(skill_file('', [layer]) is None and skill_file('a/b', [layer]) is None
            and skill_file('.x', [layer]) is None,
            'an empty name, or one that could reach another path, finds no skill')
    t.check(skill_file('job:apply', [Path('/nowhere'), layer]) == layer / 'skills' / 'job:apply' / 'SKILL.md',
            'a skill is found under the first place that holds it')


def self_test_records(t, layer):
    def hook(mode, skill, session='s1', **given):
        payload = {'session_id': session, 'cwd': '/', 'tool_input': {'skill': skill, **given}}
        return HOOKS[mode](payload)

    def with_layer(fn):
        global HOME
        saved, HOME = HOME, layer
        try:
            return fn()
        finally:
            HOME = saved

    t.check(hook('supply', 'voice', args='T') is None, 'with no writer, the voice call goes as written')
    with_layer(lambda: hook('loaded', 'audit'))
    t.check(hook('supply', 'voice', args='T') is None, 'a skill that names no voice is no writer')
    with_layer(lambda: hook('loaded', 'job:apply'))
    out = hook('supply', 'voice', args='T')
    given = out['hookSpecificOutput']['updatedInput']
    t.check(given == {'skill': 'voice', 'args': 'T\n\nOther voice section, Job application voice:\n'
                                                'Give a reason to hire.'}
            and out['hookSpecificOutput']['permissionDecision'] == 'allow',
            "the voice call gets the writer's section appended to its args", json.dumps(out))
    t.check(hook('supply', 'voice', args=given['args']) is None, 'a section already handed is not added twice')
    t.check(hook('supply', 'draft', args='T') is None, 'a call to another skill is left alone')
    t.check(hook('supply', 'voice', session='s2', args='T') is None, "one session's writer is not another's")
    with_layer(lambda: hook('loaded', 'voice'))
    t.check(hook('supply', 'voice', args='T') is not None, 'loading the reviewer itself keeps the writer')
    with_layer(lambda: hook('loaded', 'broken'))
    out = hook('supply', 'voice', args='T')['hookSpecificOutput']
    t.check(out['permissionDecision'] == 'deny' and 'Gone voice' in out['permissionDecisionReason'],
            'a writer whose skill lacks its section refuses the call, naming it')
    hook('clear', 'x')
    t.check(hook('supply', 'voice', args='T') is None, 'after the session ends, the writer is forgotten')


def self_test_main(t):
    def run(*args, stdin='{}'):
        return subprocess.run([sys.executable, __file__, *args], input=stdin,
                              capture_output=True, text=True)
    t.check(run('loaded').returncode == 0 and run('supply', stdin='not json').stdout == '',
            'a hook mode reads its payload and exits 0; an unreadable payload prints nothing')
    t.check(run().returncode == 2 and run('nope').returncode == 2 and run('loaded', 'x').returncode == 2,
            'no mode, an unknown one or a hook mode with arguments is a usage error')
    t.check(run('--help').stdout.startswith('voice_section.py'), '--help prints the header')


def main(argv):
    if argv[1:2] in (['-h'], ['--help']):
        print(__doc__.strip())
        return 0
    mode, rest = (argv + [''])[1], argv[2:]
    if mode == '--self-test' and not rest:
        return self_test()
    if mode in HOOKS and not rest:
        out = dispatch(HOOKS, mode, sys.stdin.read())
        if out:
            print(out)
        return 0
    print(__doc__.split('\n\n')[0], file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
