#!/usr/bin/env python3
"""claim_gate.py — no session commits a file another live session is still editing.

  claim_gate.py claim                 # PostToolUse(Edit|Write|NotebookEdit): claim the file edited
  claim_gate.py clear                 # SessionEnd: drop the session's claims, and dead sessions'
  claim_gate.py --who SESSION PATH…   # the live claims on PATHs of every session but SESSION
  claim_gate.py --self-test           # offline

``claim`` records the file an edit tool wrote, as its real path and the git
blob id of its bytes after the edit, in
``~/.claude/state/claims/<session_id>.json``. A claim holds while its session
is live and HEAD does not hold the claimed bytes: once they are committed,
by any session, the work it guarded is in. A session is live while
``~/.claude/sessions/<pid>.json``, which Claude Code writes, names it and
that pid's process started at the ``procStart`` it records, so a pid reused
by another process is no session.

``--who`` prints one tab-separated line per live claim on a named path:
path, session id, session name, pid, and nothing when there is none. It
exits 0 with its answer, 2 on a usage error, and any other code is no
answer. tooling_commit.sh asks it before a commit.

The hook sees only the Edit, Write and NotebookEdit tools, so a write
through Bash claims nothing, and a subagent shares its session's id and so
its claims. Each hook mode reads its payload on stdin and exits 0; a payload
or record it cannot read claims nothing. CLAIM_GATE_DIR names another
directory for the records, and CLAUDE_SESSIONS_DIR another for the sessions.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from hook_lib import dispatch, record_file
from tap import Tap, scratch

HOME = Path(__file__).resolve().parent.parent
PROC_START = 19  # starttime, field 22 of /proc/<pid>/stat, counted after the name


def claims_dir():
    return Path(os.environ.get('CLAIM_GATE_DIR', HOME / 'state' / 'claims'))


def sessions_dir():
    return Path(os.environ.get('CLAUDE_SESSIONS_DIR', HOME / 'sessions'))


def loaded(path):
    """A JSON object read from path; {} when it is missing, unreadable or not one."""
    try:
        value = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# ── Claims ───────────────────────────────────────────────────────────

def path_of(payload):
    """The file an edit tool wrote, or None when the payload names none."""
    tool_input = payload.get('tool_input')
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    return tool_input.get('file_path') or tool_input.get('notebook_path')


def blob(path):
    """The git blob id of a file's bytes, or None when it cannot be read."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    header = b'blob %d\0' % len(data)
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()  # mutation: equivalent — the flag only refuses sha1 on a FIPS build


def claim(payload):
    record, name = record_file(claims_dir(), payload.get('session_id')), path_of(payload)
    full = os.path.realpath(name) if name else ''
    sha = blob(full) if record and full else None
    if sha:
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({**loaded(record), full: sha}))
    return None


def clear(payload):
    """Drop this session's claims, and those of every session no longer live."""
    record = record_file(claims_dir(), payload.get('session_id'))
    if record:
        record.unlink(missing_ok=True)
    live = live_sessions()
    for stale in claims_dir().glob('*.json'):
        if stale.stem not in live:
            stale.unlink(missing_ok=True)  # mutation: equivalent — a record the glob just listed is gone only if another session's clear raced this one
    return None


MODES = {'claim': claim, 'clear': clear}


def run(mode, stdin_text):
    """What the hook prints for this payload, or '' for nothing."""
    return dispatch(MODES, mode, stdin_text)


# ── Who holds a path ─────────────────────────────────────────────────

def started(pid):
    """The start time /proc gives a process, or None when there is none."""
    try:
        stat = Path(f'/proc/{int(pid)}/stat').read_text()
    except (OSError, TypeError, ValueError):
        return None
    return stat.rsplit(')', 1)[1].split()[PROC_START]


def live_sessions():
    """Each live session's id, mapped to (name, pid)."""
    live = {}
    for entry in map(loaded, sessions_dir().glob('*.json')):
        if entry.get('sessionId') and started(entry.get('pid')) == str(entry.get('procStart')):
            live[entry['sessionId']] = (entry.get('name') or '', entry['pid'])
    return live


def head_blob(full):
    """The blob id HEAD holds at a path, or None when it holds none there."""
    folder, base = os.path.split(full)
    found = subprocess.run(['git', '-C', folder, 'rev-parse', '--verify', '-q', f'HEAD:./{base}'],
                           capture_output=True, text=True)
    return found.stdout.strip() if found.returncode == 0 else None


def open_claims(session):
    """The paths a session claims whose claimed bytes HEAD does not hold."""
    record = record_file(claims_dir(), session)
    claims = loaded(record) if record else {}
    return {full for full, sha in claims.items() if head_blob(full) != sha}


def who(me, paths):
    """One line per live claim on paths held by a session other than me."""
    wanted = {os.path.realpath(p) for p in paths}
    rows = []
    for session, (name, pid) in sorted(live_sessions().items()):
        held = sorted(open_claims(session) & wanted) if session != me else []
        rows += [f'{full}\t{session}\t{name}\t{pid}' for full in held]
    return rows


# ── Self-test ────────────────────────────────────────────────────────

def self_test():
    t = Tap()
    with scratch(), tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        os.environ['CLAIM_GATE_DIR'], os.environ['CLAUDE_SESSIONS_DIR'] = str(root / 'state' / 'claims'), str(root / 'sessions')
        (root / 'sessions').mkdir()
        repo = self_test_repo(root)
        self_test_sessions(root)
        self_test_claims(t, root, repo)
        self_test_who(t, root, repo)
        self_test_clear(t, root)
        self_test_payloads(t, root, repo)
        self_test_main(t, repo)
    return t.end()


def self_test_repo(root):
    repo = root / 'repo'
    repo.mkdir()
    git = ['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t']
    (repo / 'f.txt').write_text('one\n')
    subprocess.run([*git, 'init', '-q'], check=True)
    subprocess.run([*git, 'add', 'f.txt'], check=True)
    subprocess.run([*git, 'commit', '-qm', 'one'], check=True)
    (root / 'link').symlink_to(repo)
    return repo


def self_test_sessions(root):
    """Live 'other' and 'me', both this process; 'gone', a pid that started at another time."""
    me = os.getpid()
    for sid, name, proc_start in (('other', 'oceanhue-7', started(me)), ('me', 'mine', started(me)),
                                  ('gone', 'old', '1')):
        entry = {'pid': me, 'sessionId': sid, 'name': name, 'procStart': proc_start}
        (root / 'sessions' / f'{sid}.json').write_text(json.dumps(entry))
    (root / 'sessions' / 'broken.json').write_text('{')


def self_test_call(mode, session, path):
    return run(mode, json.dumps({'session_id': session, 'tool_input': {'file_path': str(path)}}))


def self_test_claims(t, root, repo):
    f = repo / 'f.txt'
    f.write_text('two\n')
    self_test_call('claim', 'other', root / 'link' / 'f.txt')
    self_test_call('claim', 'gone', f)
    held = loaded(claims_dir() / 'other.json')
    t.check(held == {str(f.resolve()): blob(f)}, 'a claim records the real path and the blob id of its bytes', str(held))
    want = subprocess.run(['git', 'hash-object', str(f)], capture_output=True, text=True).stdout.strip()
    t.check(blob(f) == want, "a blob id is the one git gives the same bytes", blob(f), want)
    book = repo / 'n.ipynb'
    book.write_text('{}\n')
    run('claim', json.dumps({'session_id': 'nb', 'tool_input': {'notebook_path': str(book)}}))
    t.check(loaded(claims_dir() / 'nb.json') == {str(book): blob(book)}, 'a notebook edit claims its notebook')
    (claims_dir() / 'nb.json').unlink()
    book.unlink()


def self_test_who(t, root, repo):
    f, row = repo / 'f.txt', f"{(repo / 'f.txt').resolve()}\tother\toceanhue-7\t{os.getpid()}"
    t.check(who('me', [f]) == [row], "a live session's claim on a path is named, with its session, name and pid",
            str(who('me', [f])))
    t.check(who('me', [root / 'link' / 'f.txt']) == [row], 'a path through a symlink is the file it names')
    t.check(who('other', [f]) == [], "a session's own claims are not named to it")
    t.check(who('me', [repo / 'g.txt']) == [], 'a path nobody claims is named by nothing')
    t.check(live_sessions().keys() == {'other', 'me'},
            'a session whose pid started at another time, or an unreadable entry, is no live session',
            str(live_sessions()))
    new = repo / 'new.txt'
    new.write_text('new\n')
    self_test_call('claim', 'other', new)
    t.check(len(who('me', [new])) == 1, 'a claim on a file HEAD does not have holds')
    f.write_text('three\n')
    t.check(who('me', [f]) == [row], 'a claim holds while HEAD lacks the claimed bytes, whatever is on disk now')
    f.write_text('two\n')
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t',
                    'commit', '-qam', 'two'], check=True)
    f.write_text('four\n')
    t.check(who('me', [f]) == [], 'once HEAD holds the claimed bytes the claim is over, though the file changed again')


def self_test_clear(t, root):
    (claims_dir() / 'ghost.json').write_text('{}')
    self_test_call('clear', 'me', '')
    t.check(sorted(p.stem for p in claims_dir().glob('*.json')) == ['other'],
            "clearing drops the claims of every session not live and keeps a live one's",
            str(list(claims_dir().iterdir())))
    self_test_call('clear', 'other', '')
    t.check(not (claims_dir() / 'other.json').exists(), "a session's end drops its claims")


def self_test_payloads(t, root, repo):
    f = repo / 'f.txt'
    for bad in ('not json', '[1]', json.dumps({'session_id': 'a/b', 'tool_input': {'file_path': str(f)}}),
                json.dumps({'session_id': 'x', 'tool_input': 'nope'})):
        run('claim', bad)
    self_test_call('claim', 'x', repo / 'missing.txt')
    t.check(not list(claims_dir().glob('*.json')),
            'an unreadable payload, a session id that could name another path, no file, or a missing one claims nothing')
    (claims_dir() / 'other.json').write_text('[1]')
    t.check(who('me', [f]) == [], 'a record that is not an object claims nothing')
    t.check(started('x') is None and started(None) is None, 'a pid that is not a number started at no time')


def self_test_main(t, repo):
    def call(*args, stdin='{}'):
        return subprocess.run([sys.executable, __file__, *args], input=stdin, capture_output=True, text=True)
    t.check(call('claim').returncode == 0, 'a hook mode reads its payload and exits 0')
    t.check(all(call(*a).returncode == 2 for a in ((), ('nope',), ('claim', 'x'), ('--who', 'me'))),
            'no mode, an unknown one, an extra argument, or --who with no path is a usage error')
    self_test_call('claim', 'other', repo / 'f.txt')
    named = call('--who', 'me', str(repo / 'f.txt'))
    t.check(named.returncode == 0 and '\tother\t' in named.stdout, '--who exits 0 and prints the claim it finds',
            named.stdout, named.stderr)
    nobody = call('--who', 'me', str(repo / 'nobody.txt'))
    t.check(nobody.returncode == 0 and nobody.stdout == '', '--who exits 0 and prints nothing when nothing is claimed')


def main(argv):
    if argv[1:2] in (['-h'], ['--help']):
        print(__doc__.strip())
        return 0
    if argv[1:] == ['--self-test']:
        return self_test()
    if argv[1:2] == ['--who'] and len(argv) > 3:
        for row in who(argv[2], argv[3:]):
            print(row)
        return 0
    if len(argv) != 2 or argv[1] not in MODES:
        print(__doc__.split('\n\n')[0], file=sys.stderr)
        return 2
    run(argv[1], sys.stdin.read())
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
