#!/usr/bin/env python3
"""voice_context.py — what the voice reviewer reads: My voice, every voice and the samples.

  voice_context.py               # the voice skill's !-line: print the reviewer's context
  voice_context.py --help
  voice_context.py --self-test   # offline

A voice is a file, voices/<name>.md, in the project's .claude/ or in
~/.claude. It prints My voice from the credo, then every voice both layers
hold, each under its name, then the samples, texts the user liked or
rejected, from voices/samples.json in both layers; a name in both layers is
the project's. It runs as the voice skill loads, in the session's folder, so
a /voice the user types reads the same as a skill's call. The caller's brief
names the voice its text is in, and the reviewer applies that one.

``context(mine, voices, samples)`` is the text it prints, and voice_test.py
hands the reviewer the same, so the test reviews what a session reads.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from tap import Tap, project, scratch

HOME = Path(__file__).resolve().parent.parent
SAMPLES = 'samples.json'


# ── The text ─────────────────────────────────────────────────────────

def section(document, heading):
    """The body of the level-2 section `heading` in a markdown text, '' when absent."""
    match = re.search(rf'^## {re.escape(heading)}\n(.*?)(?=^## |\Z)', document, re.S | re.M)
    return match.group(1).strip() if match else ''


def my_voice():
    """The credo's My voice section."""
    return section((HOME / 'credo.md').read_text(), 'My voice')


def context(mine, voices, samples):
    """What the reviewer reads: My voice, each voice by name, then the samples."""
    held = ''.join(f'Voice "{name}":\n{text.strip()}\n\n' for name, text in voices.items())
    listed = json.dumps(samples, indent=1, ensure_ascii=False)
    return f'My voice:\n{mine}\n\n{held}Samples:\n{listed}'


# ── Finding the files ────────────────────────────────────────────────

def project_root(cwd):
    """The project folder a session in `cwd` runs in, or None at a root."""
    finder = HOME / 'scripts' / 'project_file.sh'
    try:
        done = subprocess.run([str(finder), '--root'], cwd=cwd, capture_output=True, text=True)
    except OSError:
        return None
    return Path(done.stdout.strip()) if done.returncode == 0 else None


def roots(cwd):
    """The layers a session in `cwd` reads, the project's first."""
    folder = project_root(cwd)
    return ([folder / '.claude'] if folder else []) + [HOME]


def voices(places):
    """Every voice the layers hold, by name; a name in two layers is the first layer's."""
    files = [f for place in reversed(places) for f in sorted((Path(place) / 'voices').glob('*.md'))]
    return {f.stem: f.read_text() for f in files}


def samples(places):
    """Every layer's samples, the project's first; a layer without the file adds none."""
    files = (Path(place) / 'voices' / SAMPLES for place in places)
    return [case for f in files if f.is_file() for case in json.loads(f.read_text())]


def shown(cwd):
    """The reviewer's context for a session in `cwd`."""
    places = roots(cwd)
    return context(my_voice(), voices(places), samples(places))


# ── Self-test ────────────────────────────────────────────────────────

def self_test():
    t = Tap()
    with scratch() as tmp:
        self_test_pure(t, Path(tmp))
        self_test_project(t, Path(tmp))
    self_test_main(t)
    return t.end()


def self_test_pure(t, tmp):
    doc = '# S\n## My voice\nNo small numbers.\n### Sub\nkept\n## Formats\ny\n'
    t.check(section(doc, 'My voice') == 'No small numbers.\n### Sub\nkept',
            'a section runs to the next level-2 heading, its subsections kept')
    t.check(section(doc, 'Missing') == '', 'a missing section is empty')
    t.check(context('M', {'a': '# A\na\n', 'b': 'b'}, [{'text': 'é'}])
            == 'My voice:\nM\n\nVoice "a":\n# A\na\n\nVoice "b":\nb\n\nSamples:\n[\n {\n  "text": "é"\n }\n]',
            'the context holds My voice, each voice under its name, then the samples')
    t.check(context('M', {}, []) == 'My voice:\nM\n\nSamples:\n[]', 'with no voices, the context is My voice and the samples')
    near, far = tmp / 'near', tmp / 'far'
    for layer, names in ((near, ('job-application', 'shared')), (far, ('team-update', 'shared'))):
        (layer / 'voices').mkdir(parents=True)
        for name in names:
            (layer / 'voices' / f'{name}.md').write_text(f'{name} in {layer.name}')
        (layer / 'voices' / SAMPLES).write_text(f'[{{"text": "{layer.name}"}}]')
    (far / 'voices' / 'notes.txt').write_text('not a voice')
    t.check(voices([near, tmp / 'nowhere', far])
            == {'job-application': 'job-application in near', 'shared': 'shared in near', 'team-update': 'team-update in far'},
            "every layer's voices are read, a name in two is the first layer's, and other files are none")
    t.check(samples([near, tmp / 'nowhere', far]) == [{'text': 'near'}, {'text': 'far'}],
            "every layer's samples are read, the first layer's first, and a layer without them adds none")


def self_test_project(t, tmp):
    folder = Path(project(str(tmp / 'proj')))
    (folder / 'sub').mkdir()
    t.check(project_root(str(folder / 'sub')) == folder, 'a session inside a project finds its folder')
    t.check(project_root(str(tmp)) is None and project_root(str(tmp / 'gone')) is None,
            'a folder in no project, or one that is gone, has no project')
    t.check(roots(str(folder)) == [folder / '.claude', HOME] and roots(str(tmp)) == [HOME],
            "the project's layer is read before the global one")
    (folder / '.claude' / 'voices').mkdir()
    (folder / '.claude' / 'voices' / 'zz-local.md').write_text('Local.')
    t.check('Voice "zz-local":\nLocal.' in shown(str(folder)) and 'zz-local' not in shown(str(tmp)),
            "a session reads its own project's voices, and no other project's")


def self_test_main(t):
    def run(*args):
        return subprocess.run([sys.executable, __file__, *args], capture_output=True, text=True)
    printed = run()
    t.check(printed.returncode == 0 and printed.stdout.startswith('My voice:\n') and 'Samples:\n[' in printed.stdout,
            'with no argument it prints the context for the folder it runs in')
    t.check(run('nope').returncode == 2 and run('a', 'b').returncode == 2, 'any other argument is a usage error')
    t.check(run('--help').stdout.startswith('voice_context.py'), '--help prints the header')


def main(argv):
    if argv[1:2] in (['-h'], ['--help']):
        print(__doc__.strip())
        return 0
    if argv[1:] == ['--self-test']:
        return self_test()
    if argv[1:]:
        print(__doc__.split('\n\n')[0], file=sys.stderr)
        return 2
    print(shown(os.getcwd()))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
