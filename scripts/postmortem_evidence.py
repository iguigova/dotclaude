#!/usr/bin/env python3
"""postmortem_evidence.py — gather a ticket's post-mortem evidence into files.

A post-mortem is written from the ticket's own record: its description,
every comment, and the dates it changed status, owner and priority. Jira
returns those as one large payload stamped in the author's local offset,
which is too large for the MCP reader and has to be converted to UTC by
hand. This writes them as readable Markdown with every time in UTC.

Writes into ``--out`` (default ``./postmortem-<KEY>``):

* ``<KEY>.md`` — fields, description, attachments, linked issues, every
  comment, the field history, all in UTC, and every issue key the text mentions
  resolved to its current key. A moved issue still answers to its old key,
  so two keys in the text can be one issue; the resolution says so.
* ``<LINKED>.md`` — the same for each directly linked issue, one hop only
* ``attachments/<id>-<filename>`` — every file attached to ``<KEY>``, as
  uploaded. A reporter's log or export is evidence to match against our
  own data; a linked issue's attachments are listed, not downloaded
* ``siblings.md`` — the reports already under the project's post-mortem
  parent page, newest first; the newest one's body is ``latest-sibling.storage.html``,
  an example of a finished report. The structure comes from the skill's
  template, not from this file
* ``slack.md`` — every Slack thread the issues' text links, each read by
  ``slack_thread.py`` into ``slack/<channel>-<ts>/``
  (``thread.md`` and its ``files/``), or the reason it could not be read.
  Two links into one thread read it once. The thread is often where the
  customer's report and the screenshots are; the ticket only points at it

Comments and history are paginated in full.

The project names its tracker and its parent page, each a value read by
``project_file.sh --value``: ``atlassian_site`` and ``postmortem_parent``.
The credentials are its ``jira-email`` and ``jira-token`` secrets
(``secret_file.sh``). Every Jira and Confluence call runs through
``atlassian_lib.sh`` and the Slack reader is ``slack_thread.py``, both resolved
by name (``project_file.sh --script``). A project without one of them stops
the run before any call, exit 1, naming it. A read the site refuses stops the
run, exit 75, with the library's message.

  postmortem_evidence.py XYZ-87669
  postmortem_evidence.py XYZ-87669 --out /tmp/pm --no-linked
  postmortem_evidence.py --self-test         # offline, no network
"""
import argparse
import contextlib
import functools
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
from datetime import datetime, timezone

from resolve import script, secret_path, value

PAGE_SIZE = 100
TIMEOUT = 30
HISTORY_FIELDS = ('status', 'assignee', 'priority', 'summary',
                  'resolution', 'Link', 'Fix Version', 'labels')
ISSUE_KEY = re.compile(r'\b[A-Z][A-Z0-9]+-\d+\b')
SLACK_LINK = re.compile(
    r'https://[a-z0-9-]+\.slack\.com/archives/[A-Z0-9]+/p\d+'
    r'(?:\?[^\s|\]\)]*)?')


@functools.cache
def site():
    return value('atlassian_site')


def utc(stamp):
    """A Jira or Confluence timestamp, as 'YYYY-MM-DD HH:MM UTC'."""
    if not stamp:
        return ''
    parsed = datetime.strptime(stamp.replace('Z', '+0000'),
                               '%Y-%m-%dT%H:%M:%S.%f%z')
    return parsed.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def name(person):
    return (person or {}).get('displayName', 'unassigned')


def history_lines(histories):
    """One line per changed field worth a timeline, oldest first."""
    lines = [(h['created'], name(h.get('author')), item)
             for h in histories for item in h.get('items', [])
             if item.get('field') in HISTORY_FIELDS]
    lines.sort(key=lambda line: utc(line[0]))
    return [f"- {utc(at)} — {who} — {item['field']}: "
            f"{item.get('fromString')} → {item.get('toString')}"
            for at, who, item in lines]


def link_lines(links):
    def one(link):
        other = link.get('outwardIssue') or link.get('inwardIssue') or {}
        verb = (link['type']['outward'] if 'outwardIssue' in link
                else link['type']['inward'])
        fields = other.get('fields', {})
        return (f"- {verb} {other.get('key')} "
                f"[{fields.get('status', {}).get('name')}] "
                f"{fields.get('summary')}")
    return [one(link) for link in links]


def comment_blocks(comments):
    return [f"### {name(c.get('author'))} — {utc(c['created'])}\n\n"
            f"{c.get('body', '')}\n" for c in comments]


def mentioned_keys(issue, comments):
    """Issue keys the description and comments name, other than its own."""
    text = ' '.join([issue['fields'].get('description') or '']
                    + [c.get('body', '') for c in comments])
    return sorted(set(ISSUE_KEY.findall(text)) - {issue['key']})


def slack_links(issue, comments):
    """Slack message links the description and comments carry, in order."""
    text = ' '.join([issue['fields'].get('description') or '']
                    + [c.get('body', '') for c in comments])
    return list(dict.fromkeys(SLACK_LINK.findall(text)))


def slack_threads(links, parse_link):
    """Each thread once, as (folder, link, issue keys), in first-seen order.
    ``links`` is (issue key, link) pairs; a reply link names its thread."""
    threads = {}
    for key, link in links:
        channel, ts = parse_link(link)
        folder = f'{channel}-{ts}'
        _, _, keys = threads.setdefault(folder, (folder, link, []))
        if key not in keys:
            keys.append(key)
    return list(threads.values())


def slack_lines(results):
    """``results`` is (folder, link, keys, error or None) per thread."""
    return [f"- {link} (from {', '.join(keys)}) → "
            + (f'not read: {error}' if error
               else f'slack/{folder}/thread.md')
            for folder, link, keys, error in results]


def resolution_lines(resolved):
    """``resolved`` maps a mentioned key to its current key, or None when
    it names no issue (UTF-8 matches the key pattern too)."""
    return [f'- {key} → {now} (moved)' if now != key else f'- {key}'
            for key, now in sorted(resolved.items()) if now]


def listed(lines):
    """Lines as one block, or 'none' when there are none."""
    return '\n'.join(lines) or 'none'


def dossier_header(issue):
    f = issue['fields']
    return [
        f"# {issue['key']}: {f.get('summary')}",
        '',
        f"- type: {f.get('issuetype', {}).get('name')}",
        f"- status: {f.get('status', {}).get('name')}",
        f"- priority: {(f.get('priority') or {}).get('name')}",
        f"- created: {utc(f.get('created'))}",
        f"- resolved: {utc(f.get('resolutiondate')) or 'unresolved'}",
        f"- reporter: {name(f.get('reporter'))}",
        f"- assignee: {name(f.get('assignee'))}",
        f"- labels: {', '.join(f.get('labels') or []) or 'none'}",
        f"- url: {site()}/browse/{issue['key']}",
    ]


def dossier(issue, comments, histories, resolved):
    """The Markdown evidence file for one issue."""
    f = issue['fields']
    sections = [
        '\n'.join(dossier_header(issue)),
        '## Description\n\n' + (f.get('description') or '(empty)'),
        '## Attachments\n\n' + listed(attachment_lines(f.get('attachment') or [])),
        '## Linked issues\n\n' + listed(link_lines(f.get('issuelinks') or [])),
        '## Issues mentioned in the text\n\n' + listed(resolution_lines(resolved)),
        '## Comments\n\n' + listed(comment_blocks(comments)),
        '## History (UTC)\n\n' + listed(history_lines(histories)),
    ]
    return '\n\n'.join(sections) + '\n'


def attachment_lines(attachments):
    """One line per attached file, oldest first."""
    return [f"- {attachment_name(a)} — {name(a.get('author'))}, "
            f"{utc(a['created'])}, {a['size']} bytes"
            for a in sorted(attachments, key=lambda a: utc(a['created']))]


def attachment_name(attachment):
    """The saved file's name: the id keeps two uploads of one name apart,
    and the basename keeps a crafted name inside the folder."""
    return f"{attachment['id']}-{os.path.basename(attachment['filename'])}"


def sibling_lines(pages):
    """Existing reports, newest first."""
    ordered = sorted(pages, key=lambda p: p['history']['createdDate'],
                     reverse=True)
    return [f"- {utc(p['history']['createdDate'])} — {p['title']} — "
            f"{site()}/wiki/pages/viewpage.action?pageId={p['id']}"
            for p in ordered], ordered


# Sources the library, then runs one of its functions with its arguments.
LIB_CALL = 'source "$1" >&2 || exit 1; shift; "$@"'


class AtlassianError(Exception):
    """A call atlassian_lib.sh refused; the message is the library's."""


def atlassian(*call):
    """The stdout of one atlassian_lib.sh function called with its curl
    arguments; AtlassianError when it fails."""
    run = subprocess.run(['bash', '-c', LIB_CALL, '_', script('atlassian_lib.sh'), *call],
                         capture_output=True, text=True)
    if run.returncode:
        raise AtlassianError(run.stderr.strip())
    return run.stdout


def url(path, params):
    return f'{site()}{path}' + (f'?{urllib.parse.urlencode(params)}' if params else '')


def get(path, **params):
    return json.loads(atlassian('atlassian_get', '--max-time', str(TIMEOUT), url(path, params)))


def paged(path, key):
    """Every element of a startAt/maxResults collection."""
    items, start = [], 0
    while True:
        page = get(path, startAt=start, maxResults=PAGE_SIZE)
        items += page.get(key, [])
        start += len(page.get(key, []))
        if not page.get(key) or start >= page.get('total', 0):
            return items


def fetch_issue(key):
    issue = get(f'/rest/api/2/issue/{key}', fields='*all')
    comments = paged(f'/rest/api/2/issue/{key}/comment', 'comments')
    histories = paged(f'/rest/api/2/issue/{key}/changelog', 'values')
    return issue, comments, histories


def current_key(key):
    """The key Jira files ``key`` under now, or None when it holds no such
    issue; a 404 is an answer here, so the status is read, not refused."""
    answer = atlassian('atlassian_curl', '--max-time', str(TIMEOUT), '-w', '\n%{http_code}',
                       url(f'/rest/api/2/issue/{key}', {'fields': 'key'}))
    body, _, code = answer.rpartition('\n')
    if code == '404':
        return None
    if not code.startswith('2'):
        raise AtlassianError(f'HTTP {code} resolving {key}: {body[:500]}')
    return json.loads(body)['key']


def linked_keys(issue):
    return [(link.get('outwardIssue') or link.get('inwardIssue'))['key']
            for link in issue['fields'].get('issuelinks') or []]


def download(out, attachment):
    folder = os.path.join(out, 'attachments')
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, attachment_name(attachment))
    try:
        atlassian('atlassian_curl', '--max-time', str(TIMEOUT), '-f', '-L', '-o', path,
                  attachment['content'])
    except AtlassianError:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
        raise AtlassianError(f"downloading {attachment_name(attachment)} failed") from None
    print(path)


def write(out, filename, text):
    path = os.path.join(out, filename)
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(text)
    print(path)


def gather_issue(out, key):
    issue, comments, histories = fetch_issue(key)
    resolved = {k: current_key(k) for k in mentioned_keys(issue, comments)}
    write(out, f"{issue['key']}.md",
          dossier(issue, comments, histories, resolved))
    return issue, [(issue['key'], link)
                   for link in slack_links(issue, comments)]


def slack_reader():
    """The global Slack thread reader, loaded as a module.

    Its imports, such as tap, are siblings in its own directory.
    """
    path = script('slack_thread.py')
    here = os.path.dirname(path)
    if here not in sys.path:
        sys.path.insert(0, here)
    spec = importlib.util.spec_from_file_location('slack_thread', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def gather_slack(out, links):
    """Read each linked thread; one that cannot be read is listed, not
    fatal, since the token reaches only channels its user is in."""
    reader = slack_reader()
    results = []
    for folder, link, keys in slack_threads(links, reader.parse_link):
        try:
            reader.read_thread(link, os.path.join(out, 'slack', folder))
            error = None
        except (reader.SlackError, urllib.error.URLError, OSError) as e:
            error = str(e)
        results.append((folder, link, keys, error))
    write(out, 'slack.md', '# Slack threads the issues link\n\n'
          + ('\n'.join(slack_lines(results)) or 'none') + '\n')


def gather_siblings(out):
    pages = get('/wiki/rest/api/content/search',
                cql=f"type=page AND parent={value('postmortem_parent')}",
                expand='history', limit=PAGE_SIZE)['results']
    lines, ordered = sibling_lines(pages)
    write(out, 'siblings.md',
          '# Reports under the post-mortem parent page\n\n'
          + ('\n'.join(lines) or 'none') + '\n')
    if ordered:
        page = get(f"/wiki/api/v2/pages/{ordered[0]['id']}",
                   **{'body-format': 'storage'})
        write(out, 'latest-sibling.storage.html',
              page['body']['storage']['value'])


def gather(key, out, linked):
    for need in (site, lambda: value('postmortem_parent'),
                 lambda: secret_path('jira-email'), lambda: secret_path('jira-token'),
                 lambda: script('atlassian_lib.sh'), lambda: script('slack_thread.py')):
        need()
    os.makedirs(out, exist_ok=True)
    issue, links = gather_issue(out, key)
    for attachment in issue['fields'].get('attachment') or []:
        download(out, attachment)
    if linked:
        for other in linked_keys(issue):
            links += gather_issue(out, other)[1]
    gather_slack(out, links)
    gather_siblings(out)
    return 0


FAKE_READER = """import os, re, urllib.parse
class SlackError(Exception):
    pass
def parse_link(link):
    m = re.search(r'/archives/([A-Z0-9]+)/p(\\d+)(\\d{6})', link)
    query = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
    return m[1], query.get('thread_ts', [f'{m[2]}.{m[3]}'])[0]
def read_thread(link, out):
    if '/C2/' in link:
        raise SlackError('not_in_channel')
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, 'thread.md'), 'w') as handle:
        handle.write(link)
"""


def self_test_project(root):
    """A project holding the values, the secrets and a fake Slack reader;
    the run moves into it."""
    from tap import project
    claude = os.path.join(project(os.path.join(root, 'p')), '.claude')
    os.makedirs(os.path.join(claude, 'scripts'))
    os.makedirs(os.path.join(root, 'p', '.secrets'))
    project(os.path.join(root, 'bare'))
    for path, text in ((('.claude', 'atlassian_site'), 'https://site.example\n'),
                       (('.claude', 'postmortem_parent'), '# reports\n77001\n'),
                       (('.claude', 'session_history.md'), '# history\n'),
                       (('.claude', 'scripts', 'slack_thread.py'), FAKE_READER),
                       (('.secrets', 'jira-email'), 'me@example.com\n'),
                       (('.secrets', 'jira-token'), 'tok\n')):
        with open(os.path.join(root, 'p', *path), 'w') as handle:
            handle.write(text)
    os.chdir(os.path.join(root, 'p'))


FAKE_LIB = """ATLASSIAN_SITE=https://site.example
atlassian_get() { python3 "$PM_FAKE" get "$@"; }
atlassian_curl() { python3 "$PM_FAKE" curl "$@"; }
"""

# The fake's transport: answers each URL from $PM_ROUTES (JSON for an object,
# the text as sent for a string, that status for a number, 404 when absent) and
# logs [function, arguments] to $PM_SEEN. get refuses any status but 200 as
# atlassian_get does; curl takes -o, -w and -f as curl does.
FAKE_TRANSPORT = r"""import json, os, sys
mode, args = sys.argv[1], sys.argv[2:]
with open(os.environ['PM_SEEN'], 'a') as log:
    log.write(json.dumps([mode, args]) + '\n')
with open(os.environ['PM_ROUTES']) as handle:
    answer = json.load(handle).get(args[-1], 404)
code = answer if isinstance(answer, int) else 200
body = '' if code != 200 else answer if isinstance(answer, str) else json.dumps(answer)
if code != 200 and (mode == 'get' or '-f' in args):
    print(f'atlassian_lib.sh: HTTP {code} for {args[-1]}', file=sys.stderr)
    sys.exit(75 if mode == 'get' else 22)
if '-o' in args:
    with open(args[args.index('-o') + 1], 'w') as handle:
        handle.write(body)
else:
    sys.stdout.write(body + (f'\n{code}' if '-w' in args else '\n'))
"""


def self_test_fake(root, routes):
    """Serve ``routes`` through the fixture project's atlassian_lib.sh; the
    returned ``route`` adds or changes one, and ``seen`` lists the calls."""
    paths = {name: os.path.join(root, name) for name in ('PM_FAKE', 'PM_ROUTES', 'PM_SEEN')}
    os.environ.update(paths)
    with open(paths['PM_FAKE'], 'w') as handle:
        handle.write(FAKE_TRANSPORT)
    with open(os.path.join('.claude', 'scripts', 'atlassian_lib.sh'), 'w') as handle:
        handle.write(FAKE_LIB)

    def route(url, answer):
        routes[url] = answer
        with open(paths['PM_ROUTES'], 'w') as handle:
            json.dump(routes, handle)

    def seen():
        with open(paths['PM_SEEN']) as handle:
            return [json.loads(line) for line in handle]
    route('', 404)
    open(paths['PM_SEEN'], 'w').close()
    return route, seen


def self_test_issue(key, link_to=None, attach=False, text=''):
    links = ([{'type': {'inward': 'relates to', 'outward': 'relates to'},
               'outwardIssue': {'key': link_to, 'fields': {
                   'summary': 'L', 'status': {'name': 'Done'}}}}]
             if link_to else [])
    files = ([{'id': n, 'filename': 'log.txt', 'size': 3,
               'content': f'https://site.example/att/{n}',
               'author': {'displayName': 'K'},
               'created': '2026-08-04T10:00:00.000+0000'} for n in ('7', '8')]
             if attach else [])
    return {'key': key, 'fields': {'summary': key, 'description': text,
                                   'issuelinks': links, 'attachment': files}}


def self_test_routes():
    api = 'https://site.example/rest/api/2/issue'
    search = 'https://site.example/wiki/rest/api/content/search'
    pages = 'https://site.example/wiki/api/v2/pages'
    slack = 'https://w.slack.com/archives'
    routes = {
        f'{api}/XYZ-1?fields=%2Aall': self_test_issue(
            'XYZ-1', 'XYZ-2', True,
            f'see XYZ-9 and {slack}/C1/p1792703410430689 and {slack}/C2/p1792703410430690'),
        f'{api}/XYZ-2?fields=%2Aall': self_test_issue('XYZ-2'),
        f'{api}/XYZ-9?fields=key': {'key': 'XYZ-9'},
        f'{api}/XYZ-1?fields=key': {'key': 'XYZ-1'},
        'https://site.example/att/7': 'log',
        'https://site.example/att/8': 'log 2',
        f'{search}?cql=type%3Dpage+AND+parent%3D77001&expand=history&limit=100': {'results': [
            {'id': '5', 'title': 'old', 'history': {'createdDate': '2026-08-01T10:00:00.000Z'}},
            {'id': '6', 'title': 'new', 'history': {'createdDate': '2026-09-01T10:00:00.000Z'}}]},
        f'{pages}/6?body-format=storage': {'body': {'storage': {'value': '<p>newest</p>'}}},
    }
    for key in ('XYZ-1', 'XYZ-2'):
        routes[f'{api}/{key}/comment?startAt=0&maxResults=100'] = {
            'comments': [{'author': {'displayName': 'A'}, 'created': '2026-09-02T10:00:00.000+0000',
                          'body': f'{key} c1'}], 'total': 2}
        routes[f'{api}/{key}/comment?startAt=1&maxResults=100'] = {
            'comments': [{'author': {'displayName': 'A'}, 'created': '2026-09-03T10:00:00.000+0000',
                          'body': f'{key} c2'}], 'total': 2}
        routes[f'{api}/{key}/changelog?startAt=0&maxResults=100'] = {'values': []}
    return routes


def self_test_calls(t, root):
    """The steps that call out, over a fake Jira, Confluence and Slack."""
    def check(label, was, want):
        t.check(was == want, label, f'got {was!r}', f'want {want!r}')
    route, seen = self_test_fake(root, self_test_routes())
    out = os.path.join(root, 'out')
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        gather('XYZ-1', out, True)
    calls = seen()
    check('every JSON read is atlassian_get, bounded in time',
          {tuple(args[:2]) for mode, args in calls if mode == 'get'}, {('--max-time', '30')})
    check('an attachment is downloaded to its file, failing on an error status',
          [args[-1] for mode, args in calls if mode == 'curl' and '-o' in args and '-f' in args],
          ['https://site.example/att/7', 'https://site.example/att/8'])
    with open(os.path.join(out, 'XYZ-1.md')) as handle:
        dossier_text = handle.read()
    check('comments are read across pages',
          ('XYZ-1 c1' in dossier_text, 'XYZ-1 c2' in dossier_text), (True, True))
    check('a mentioned key is resolved', '- XYZ-9\n' in dossier_text, True)
    check('a linked issue gets its own file', os.path.exists(os.path.join(out, 'XYZ-2.md')), True)
    with open(os.path.join(out, 'attachments', '7-log.txt'), 'rb') as handle:
        check('an attachment is saved as uploaded', handle.read(), b'log')
    with open(os.path.join(out, 'attachments', '8-log.txt'), 'rb') as handle:
        check('a second attachment joins the first', handle.read(), b'log 2')
    check('an issue with no labels, history or description says so',
          ('- labels: none' in dossier_text, '## History (UTC)\n\nnone' in dossier_text,
           '## Description\n\n(empty)' in self_test_dossier_of(out, 'XYZ-2')), (True, True, True))
    with open(os.path.join(out, 'slack.md')) as handle:
        slack_text = handle.read()
    check('a readable thread is read',
          'C1-1792703410.430689/thread.md' in slack_text, True)
    check('an unreadable thread is listed with its reason', 'not read: not_in_channel' in slack_text, True)
    with open(os.path.join(out, 'siblings.md')) as handle:
        check('siblings are listed newest first, under the parent',
              handle.read().splitlines()[2].startswith('- 2026-09-01 10:00 UTC — new'), True)
    with open(os.path.join(out, 'latest-sibling.storage.html')) as handle:
        check('the newest sibling\'s body is saved', handle.read(), '<p>newest</p>')
    check('each file written is printed', os.path.join(out, 'XYZ-1.md') in printed.getvalue(), True)
    lone = os.path.join(root, 'lone')
    os.makedirs(lone)
    with contextlib.redirect_stdout(io.StringIO()):
        gather('XYZ-1', lone, False)
    check('--no-linked writes no linked issue', os.path.exists(os.path.join(lone, 'XYZ-2.md')), False)
    route('https://site.example/rest/api/2/issue/GONE-1?fields=key', 404)
    route('https://site.example/rest/api/2/issue/ERR-1?fields=key', 500)
    check('a key Jira does not hold resolves to none', current_key('GONE-1'), None)
    check('any other status is raised, naming it', self_test_error(current_key, 'ERR-1'),
          'HTTP 500 resolving ERR-1: ')
    check('a read the site refuses is raised with the library\'s message',
          self_test_error(get, '/nowhere'), 'atlassian_lib.sh: HTTP 404 for https://site.example/nowhere')
    route('https://site.example/x?startAt=0&maxResults=100', {'v': [1]})
    check('a page with no total ends the collection', paged('/x', 'v'), [1])
    route('https://site.example/y?startAt=0&maxResults=100', {'v': [], 'total': 5})
    check('an empty page ends the collection', paged('/y', 'v'), [])
    route('https://site.example/z', {'ok': 1})
    check('a call with no parameters has no query', get('/z'), {'ok': 1})
    route('https://site.example/att/8', 500)
    broken = os.path.join(root, 'broken')
    os.makedirs(broken)
    check('a failed download is raised, naming the file',
          self_test_error(download, broken, self_test_issue('XYZ-1', attach=True)['fields']['attachment'][1]),
          'downloading 8-log.txt failed')
    check('and leaves no partial file', os.listdir(os.path.join(broken, 'attachments')), [])
    route('https://site.example/att/8', 'log 2')
    argv, sys.argv = sys.argv, ['postmortem_evidence.py', 'XYZ-1']
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            main()
    finally:
        sys.argv = argv
    check('the default folder is postmortem-<KEY>, with the linked issues',
          os.path.exists(os.path.join('postmortem-XYZ-1', 'XYZ-2.md')), True)
    argv, sys.argv = sys.argv, ['postmortem_evidence.py', 'NONE-1', '--out', os.path.join(root, 'none-1')]
    try:
        with contextlib.redirect_stderr(io.StringIO()) as said:
            code = main()
    finally:
        sys.argv = argv
    check('an issue the site refuses stops the run, exit 75, with the library\'s message',
          (code, said.getvalue().startswith('postmortem_evidence: atlassian_lib.sh: HTTP 404')), (75, True))
    check('a link with no issue on either side renders, not fails',
          link_lines([{'type': {'inward': 'is hit by', 'outward': 'hits'}}]),
          ['- is hit by None [None] None'])


def self_test_error(call, *args):
    """The message of the AtlassianError ``call`` raises, or None."""
    try:
        call(*args)
    except AtlassianError as error:
        return str(error)
    return None


def self_test_dossier_of(out, key):
    with open(os.path.join(out, f'{key}.md')) as handle:
        return handle.read()


def self_test_exit(call, *args):
    """The message call exits with, or None when it returns."""
    try:
        call(*args)
    except SystemExit as stop:
        return str(stop.code)
    return None


def self_test_missing(t, root):
    """A project without the values stops the run before any call."""
    run = subprocess.run([sys.executable, os.path.abspath(__file__), 'XYZ-1', '--out',
                          os.path.join(root, 'none')],
                         cwd=os.path.join(root, 'bare'), capture_output=True, text=True,
                         env={**os.environ, 'HTTPS_PROXY': 'http://127.0.0.1:9'})
    t.check(run.returncode == 1, 'a project without the values stops the run, exit 1',
            f'got {run.returncode}')
    t.check('atlassian_site' in run.stderr, 'and names the value it lacks', run.stderr.strip())
    t.check(not os.path.exists(os.path.join(root, 'none')), 'and writes nothing')
    usage = subprocess.run([sys.executable, os.path.abspath(__file__)], capture_output=True, text=True)
    t.check(usage.returncode == 2, 'no key is a usage error', f'got {usage.returncode}')


def self_test():
    """Every conversion over a hand-built issue, and every call over fakes,
    in a fixture project."""
    sys.path.insert(0, os.path.expanduser('~/.claude/scripts'))
    from tap import Tap
    t = Tap()
    here = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        self_test_project(tmp)
        try:
            self_test_pure(t)
            self_test_calls(t, tmp)
            self_test_missing(t, tmp)
        finally:
            os.chdir(here)
    return t.end()


def self_test_pure(t):
    """Render a hand-built issue and check every conversion it needs."""
    issue = {'key': 'XYZ-1', 'fields': {
        'summary': 'Thing broke', 'issuetype': {'name': 'Bug'},
        'status': {'name': 'Done'}, 'priority': {'name': 'P2'},
        'created': '2026-08-04T15:57:19.995+0100',
        'resolutiondate': None, 'reporter': {'displayName': 'R'},
        'assignee': None, 'labels': ['client:X'],
        'description': 'h2. Mechanism',
        'attachment': [
            {'id': '9', 'filename': '../log.xlsx', 'size': 10,
             'author': {'displayName': 'K'},
             'created': '2026-08-05T10:00:00.000+0000'},
            {'id': '8', 'filename': 'log.xlsx', 'size': 20,
             'author': {'displayName': 'K'},
             'created': '2026-08-04T10:00:00.000+0000'}],
        'issuelinks': [{'type': {'inward': 'relates to',
                                 'outward': 'relates to'},
                        'outwardIssue': {'key': 'WC-2', 'fields': {
                            'summary': 'Incident',
                            'status': {'name': 'Done'}}}}]}}
    comments = [{'author': {'displayName': 'A'},
                 'created': '2026-09-02T22:18:02.470+0100',
                 'body': 'measured'}]
    histories = [
        {'created': '2026-09-04T19:47:00.000+0100',
         'author': {'displayName': 'B'},
         'items': [{'field': 'status', 'fromString': 'Review',
                    'toString': 'Testing'},
                   {'field': 'description', 'fromString': 'x',
                    'toString': 'y'}]},
        {'created': '2026-08-06T19:09:45.586+0100',
         'author': {'displayName': 'C'},
         'items': [{'field': 'assignee', 'fromString': 'C',
                    'toString': None}]},
    ]
    issue['fields']['description'] += ' see WC-2, WC-9 and UTF-8; XYZ-1'
    parent = 'https://w.slack.com/archives/C1/p1792703410430689'
    reply = ('https://w.slack.com/archives/C1/p1792761492970659'
             '?thread_ts=1792703410.430689&cid=C1')
    comments.append({'author': {'displayName': 'A'},
                     'created': '2026-09-03T10:00:00.000+0100',
                     'body': f'[thread|{parent}] and {reply} and {parent}'})
    links = slack_links(issue, comments)
    threads = slack_threads([('XYZ-1', link) for link in links]
                            + [('WC-2', parent)], slack_reader().parse_link)
    resolved = {'WC-2': 'WC-2', 'WC-9': 'XYZ-5', 'UTF-8': None}
    text = dossier(issue, comments, histories, resolved)
    siblings, ordered = sibling_lines([
        {'id': '1', 'title': 'old',
         'history': {'createdDate': '2026-08-01T10:00:00.000Z'}},
        {'id': '2', 'title': 'new',
         'history': {'createdDate': '2026-09-01T10:00:00.000Z'}}])

    checks = {
        'offset converted to UTC': (
            utc('2026-08-04T15:57:19.995+0100'), '2026-08-04 14:57 UTC'),
        'Z suffix accepted': (
            utc('2026-09-01T10:00:00.000Z'), '2026-09-01 10:00 UTC'),
        'history oldest first, untracked fields dropped': (
            history_lines(histories),
            ['- 2026-08-06 18:09 UTC — C — assignee: C → None',
             '- 2026-09-04 18:47 UTC — B — status: Review → Testing']),
        'comment time in UTC': ('A — 2026-09-02 21:18 UTC' in text, True),
        'link rendered': ('- relates to WC-2 [Done] Incident' in text, True),
        'attachments oldest first, path stripped, ids keep names apart': (
            attachment_lines(issue['fields']['attachment']),
            ['- 8-log.xlsx — K, 2026-08-04 10:00 UTC, 20 bytes',
             '- 9-log.xlsx — K, 2026-08-05 10:00 UTC, 10 bytes']),
        'attachments rendered': ('## Attachments\n\n- 8-log.xlsx' in text,
                                 True),
        'unresolved stated': ('- resolved: unresolved' in text, True),
        'unassigned stated': ('- assignee: unassigned' in text, True),
        'siblings newest first': ([p['id'] for p in ordered], ['2', '1']),
        'sibling line': (siblings[0].startswith('- 2026-09-01 10:00 UTC — new'),
                         True),
        'linked keys': (linked_keys(issue), ['WC-2']),
        'mentioned keys exclude its own': (
            mentioned_keys(issue, comments), ['UTF-8', 'WC-2', 'WC-9']),
        'moved key flagged, non-issue dropped': (
            resolution_lines(resolved), ['- WC-2', '- WC-9 → XYZ-5 (moved)']),
        'Slack links found once each, wiki-link markup stripped': (
            links, [parent, reply]),
        'a reply link and its parent are one thread, from both issues': (
            threads, [('C1-1792703410.430689', parent, ['XYZ-1', 'WC-2'])]),
        'a thread read or not read is listed with its reason': (
            slack_lines([('C1-1.2', parent, ['XYZ-1'], None),
                         ('C2-3.4', reply, ['WC-2'], 'not_in_channel')]),
            [f'- {parent} (from XYZ-1) → slack/C1-1.2/thread.md',
             f'- {reply} (from WC-2) → not read: not_in_channel']),
    }
    for label, (was, want) in checks.items():
        t.check(was == want, label, f'got {was!r}', f'want {want!r}')


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('key', nargs='?')
    parser.add_argument('--out')
    parser.add_argument('--no-linked', action='store_true')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()

    if args.self_test:
        return self_test()
    if not args.key:
        parser.error('an issue key is required')
    try:
        return gather(args.key, args.out or f'postmortem-{args.key}',
                      not args.no_linked)
    except AtlassianError as error:
        print(f'postmortem_evidence: {error}', file=sys.stderr)
        return 75


if __name__ == '__main__':
    sys.exit(main())
