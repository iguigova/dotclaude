#!/usr/bin/env python3
"""slack_lib.py — the one Slack Web API client: its tokens, a read, a write, paging, a permalink and its errors.

Usage:
    slack_lib.py --help
    slack_lib.py --self-test

    from slack_lib import SlackError, read, write    # beside it, in the service adapters
    slack = resolve.module('slack_lib')              # from any other part

read_token() is the file SLACK_READ_TOKEN names, else the project's
.secrets/slack-token (secret_file.sh); write_token() is the file
SLACK_WRITE_TOKEN names, else .secrets/slack-token-write, which carries
chat:write alone. A token is read from its file when a call is made.

read(method, params, token) calls a method with GET, with the read token
unless another is given, and returns its body. A read is asked again, up to
three more times, when Slack answers HTTP 429, after the seconds its
Retry-After header names, at most 30, or a 5xx, or the connection fails,
after 1, 2 and 4 seconds. pages(method, params, key) reads every page of a
method that pages by cursor and joins the lists under key. fetch(url) is a
private file's bytes, read with the read token and asked again as read() is.

write(method, payload) sends a JSON body with the write token, write_form()
sends form fields, and put_bytes(url, data) sends a file's bytes to an
upload URL. Each is sent once and never again, so a failure cannot post
twice.

parse_link(link) is the (channel, ts) a message permalink names: the ts is
the digits after /p with a dot before the last six, and a link to a reply
names its thread's ts in ?thread_ts=.

A body that is not ok is SlackError, with Slack's error string as .code. An
HTTP status Slack answers with, after any retries, is SlackError with
.status; a connection that fails every try is SlackError with neither.
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from resolve import secret_path
from tap import Tap

SLACK_API = 'https://slack.com/api'
TIMEOUT = 30
# Seconds before each retry of a read, and the longest Retry-After honoured.
WAITS = (1, 2, 4)
LONGEST_WAIT = 30
PERMALINK = re.compile(r'/archives/([A-Z0-9]+)/p(\d{7,})')


class SlackError(Exception):
    """Slack answered ok: false or an HTTP error, or could not be reached.
    ``code`` is Slack's own error string, ``status`` the HTTP status."""

    def __init__(self, message, code=None, status=None):
        super().__init__(message)
        self.code, self.status = code, status


# ── Tokens ───────────────────────────────────────────────────────────

def token_file(env, name):
    """The path env names, else the project's .secrets/<name>."""
    return Path(os.environ[env]) if os.environ.get(env) else Path(secret_path(name))


def read_token():
    return token_file('SLACK_READ_TOKEN', 'slack-token')


def write_token():
    return token_file('SLACK_WRITE_TOKEN', 'slack-token-write')


def bearer(token):
    return {'Authorization': f'Bearer {token.read_text().strip()}'}


# ── Asking ───────────────────────────────────────────────────────────

def once(request):
    """The response's bytes; urllib raises an HTTP error or a failed connection."""
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read()


def failure(error):
    """SlackError for an HTTP error or a connection that failed."""
    if isinstance(error, urllib.error.HTTPError):
        return SlackError(f'Slack answered HTTP {error.code}', status=error.code)
    return SlackError(f'Slack could not be reached: {getattr(error, "reason", error)}')


def retry_wait(error, wait):
    """Seconds to wait before asking again, or None when the failure is final."""
    if wait is None:
        return None
    if not isinstance(error, urllib.error.HTTPError):
        return wait
    if error.code == 429:
        return min(float((error.headers or {}).get('Retry-After', wait)), LONGEST_WAIT)
    return wait if error.code >= 500 else None


def asked(request):
    """A read's bytes, asked again after a rate limit, a 5xx or a failed connection."""
    for wait in (*WAITS, None):
        try:
            return once(request)
        except OSError as error:
            pause = retry_wait(error, wait)
            if pause is None:
                raise failure(error) from error
            time.sleep(pause)


def sent(request):
    """A write's bytes, asked once."""
    try:
        return once(request)
    except OSError as error:
        raise failure(error) from error


def answer(method, raw):
    """The body of an ok answer, else SlackError with Slack's code."""
    body = json.loads(raw)
    if not body.get('ok'):
        raise SlackError(f'{method}: {body.get("error")}', code=body.get('error'))
    return body


# ── Reads ────────────────────────────────────────────────────────────

def read(method, params=None, token=None):
    query = '?' + urllib.parse.urlencode(params) if params else ''
    request = urllib.request.Request(f'{SLACK_API}/{method}{query}', headers=bearer(token or read_token()))
    return answer(method, asked(request))


def pages(method, params, key):
    """Every item under key, across the pages a cursor links."""
    items, cursor = [], None
    while True:
        body = read(method, {**params, 'cursor': cursor} if cursor else params)
        items += body[key]
        cursor = body.get('response_metadata', {}).get('next_cursor')
        if not cursor:
            return items


def fetch(url, token=None):
    return asked(urllib.request.Request(url, headers=bearer(token or read_token())))


# ── Writes ───────────────────────────────────────────────────────────

def write(method, payload, token=None):
    headers = {**bearer(token or write_token()), 'Content-Type': 'application/json; charset=utf-8'}
    data = json.dumps(payload).encode()
    return answer(method, sent(urllib.request.Request(f'{SLACK_API}/{method}', data=data, headers=headers)))


def write_form(method, fields, token=None):
    headers = {**bearer(token or write_token()), 'Content-Type': 'application/x-www-form-urlencoded'}
    data = urllib.parse.urlencode(fields).encode()
    return answer(method, sent(urllib.request.Request(f'{SLACK_API}/{method}', data=data, headers=headers)))


def put_bytes(url, data):
    sent(urllib.request.Request(url, data=data, headers={'Content-Type': 'application/octet-stream'}))


# ── Links ────────────────────────────────────────────────────────────

def parse_link(link):
    """(channel, thread ts) a permalink names."""
    match = PERMALINK.search(link)
    if not match:
        raise SlackError(f'{link} is not a message permalink')
    channel, digits = match.groups()
    query = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
    return channel, query.get('thread_ts', [f'{digits[:-6]}.{digits[-6:]}'])[0]


# ── Self-test ────────────────────────────────────────────────────────

@contextlib.contextmanager
def self_test_slack(*answers):
    """urlopen answering each call with the next of answers, and sleep recorded:
    bytes are a 200 body, an int an HTTP error, (429, seconds) a rate limit,
    and None a connection that fails."""
    seen, slept = [], []
    queue = list(answers)

    def urlopen(request, timeout=None):
        seen.append(request)
        given = queue.pop(0)
        if given is None:
            raise urllib.error.URLError('down')
        if isinstance(given, bytes):
            return io.BytesIO(given)
        code, after = given if isinstance(given, tuple) else (given, None)
        headers = {'Retry-After': str(after)} if after is not None else None
        raise urllib.error.HTTPError(request.full_url, code, 'no', headers, None)

    saved = urllib.request.urlopen, time.sleep
    urllib.request.urlopen, time.sleep = urlopen, slept.append
    try:
        yield seen, slept
    finally:
        urllib.request.urlopen, time.sleep = saved


def self_test_raised(call, *args):
    """The SlackError call raises, or None."""
    try:
        call(*args)
    except SlackError as error:
        return error
    return None


def self_test_reads(t, read_file):
    ok = b'{"ok": true, "n": 1}'
    with self_test_slack(ok) as (seen, slept):
        body = read('users.info', {'user': 'U1'})
    t.check(body == {'ok': True, 'n': 1} and seen[0].full_url == f'{SLACK_API}/users.info?user=U1'
            and seen[0].get_header('Authorization') == 'Bearer r-token' and seen[0].data is None,
            'a read is a GET with its query and the read token, and returns the body')
    with self_test_slack(b'{"ok": false, "error": "not_in_channel"}'):
        error = self_test_raised(read, 'auth.test')
    t.check(error.code == 'not_in_channel' and str(error) == 'auth.test: not_in_channel',
            'a body whose ok is false is SlackError carrying Slack\'s code', str(error))
    with self_test_slack(ok) as (seen, _):
        read('auth.test', None, read_file)
    t.check(seen[0].full_url == f'{SLACK_API}/auth.test', 'a read with no params has no query', seen[0].full_url)


def self_test_retries(t):
    ok = b'{"ok": true}'
    with self_test_slack((429, 7), ok) as (seen, slept):
        read('auth.test')
    t.check(len(seen) == 2 and slept == [7.0], 'a rate-limited read waits the seconds Slack names, then asks again', str(slept))
    with self_test_slack((429, 99), (429, None), ok) as (seen, slept):
        read('auth.test')
    t.check(slept == [30, 2], 'a Retry-After is honoured up to 30 seconds, and its absence waits as a 5xx does', str(slept))
    with self_test_slack(500, None, 500, 502) as (seen, slept):
        error = self_test_raised(read, 'auth.test')
    t.check(len(seen) == 4 and slept == [1, 2, 4] and error.status == 502,
            'a 5xx or a failed connection is asked again three times, then is SlackError with the status', str(slept))
    with self_test_slack(None, None, None, None):
        error = self_test_raised(read, 'auth.test')
    t.check(error.status is None and str(error) == 'Slack could not be reached: down',
            'a connection that fails every try is SlackError with no status', str(error))
    with self_test_slack(499) as (seen, slept):
        error = self_test_raised(read, 'auth.test')
    t.check(len(seen) == 1 and not slept and error.status == 499, 'any other HTTP error is final at once', str(slept))


def self_test_pages_and_files(t):
    first = b'{"ok": true, "messages": [1, 2], "response_metadata": {"next_cursor": "c2"}}'
    last = b'{"ok": true, "messages": [3], "response_metadata": {"next_cursor": ""}}'
    with self_test_slack(first, last) as (seen, _):
        items = pages('conversations.replies', {'channel': 'C1'}, 'messages')
    t.check(items == [1, 2, 3] and seen[1].full_url.endswith('?channel=C1&cursor=c2'),
            'pages follow the cursor and join each page\'s list', str(items))
    with self_test_slack((429, 1), b'bytes') as (seen, _):
        got = fetch('https://files.invalid/a.png')
    t.check(got == b'bytes' and seen[1].get_header('Authorization') == 'Bearer r-token',
            'a file is fetched with the read token, and asked again as a read is')
    with self_test_slack(403):
        error = self_test_raised(fetch, 'https://files.invalid/a.png')
    t.check(error.status == 403, 'a refused file is SlackError with its status')


def self_test_writes(t):
    with self_test_slack(b'{"ok": true, "ts": "1.2"}') as (seen, _):
        body = write('chat.postMessage', {'channel': 'C1', 'text': 'é'})
    request = seen[0]
    t.check(body['ts'] == '1.2' and json.loads(request.data) == {'channel': 'C1', 'text': 'é'}
            and request.get_header('Authorization') == 'Bearer w-token'
            and request.get_header('Content-type') == 'application/json; charset=utf-8',
            'a write posts JSON with the write token')
    with self_test_slack(500, b'{"ok": true}') as (seen, slept):
        error = self_test_raised(write, 'chat.postMessage', {})
    t.check(len(seen) == 1 and not slept and error.status == 500,
            'a write that fails is never sent again, whatever the failure')


def self_test_forms(t, read_file):
    with self_test_slack(None) as (seen, _):
        error = self_test_raised(write_form, 'files.getUploadURLExternal', {'a': 1})
    t.check(len(seen) == 1 and error.status is None, 'a form write whose connection fails is not sent again')
    with self_test_slack(b'{"ok": true}') as (seen, _):
        write_form('files.getUploadURLExternal', {'filename': 'a b', 'length': 3}, read_file)
    t.check(seen[0].data == b'filename=a+b&length=3' and seen[0].get_header('Authorization') == 'Bearer r-token'
            and seen[0].get_header('Content-type') == 'application/x-www-form-urlencoded',
            'a form write sends its fields, with the token it is given')
    with self_test_slack(b'', 500) as (seen, _):
        put_bytes('https://files.invalid/up', b'xyz')
        error = self_test_raised(put_bytes, 'https://files.invalid/up', b'xyz')
    t.check(seen[0].data == b'xyz' and seen[0].get_header('Content-type') == 'application/octet-stream'
            and len(seen) == 2 and error.status == 500, 'an upload sends the bytes once, and its failure is SlackError')


def self_test_links(t):
    base = 'https://x.slack.com/archives/C00000000/p1792703410430689'
    t.check(parse_link(base) == ('C00000000', '1792703410.430689'), 'a parent link gives its own ts')
    reply = base[:-6] + '999999?thread_ts=1792703410.430689&cid=C00000000'
    t.check(parse_link(reply) == ('C00000000', '1792703410.430689'), 'a reply link reads its parent thread')
    error = self_test_raised(parse_link, 'https://x.slack.com/archives/C1')
    t.check(str(error) == 'https://x.slack.com/archives/C1 is not a message permalink',
            'a link that is not a message is refused', str(error))


def self_test_tokens(t, root):
    project = root / 'p'
    (project / '.claude').mkdir(parents=True)
    (project / '.claude' / 'project').write_text('p\n')
    (project / '.secrets').mkdir()
    (project / '.secrets' / 'slack-token').write_text('secret\n')
    saved, env = os.getcwd(), os.environ.pop('SLACK_READ_TOKEN')
    os.chdir(project)
    try:
        t.check(read_token() == project / '.secrets' / 'slack-token',
                'with no SLACK_READ_TOKEN, the read token is the project\'s secret', str(read_token()))
    finally:
        os.chdir(saved)
        os.environ['SLACK_READ_TOKEN'] = env


def self_test():
    t = Tap()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        read_file, write_file = root / 'read', root / 'write'
        read_file.write_text('r-token\n')
        write_file.write_text('w-token\n')
        saved = {k: os.environ.get(k) for k in ('SLACK_READ_TOKEN', 'SLACK_WRITE_TOKEN')}
        os.environ.update(SLACK_READ_TOKEN=str(read_file), SLACK_WRITE_TOKEN=str(write_file))
        try:
            self_test_reads(t, read_file)
            self_test_retries(t)
            self_test_pages_and_files(t)
            self_test_writes(t)
            self_test_forms(t, read_file)
            self_test_links(t)
            self_test_tokens(t, root)
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.update({k: v})
    return t.end()


if __name__ == '__main__':
    if sys.argv[1:] in (['-h'], ['--help']):
        print(__doc__.strip())
        sys.exit(0)
    if sys.argv[1:] == ['--self-test']:
        sys.exit(self_test())
    print('slack_lib.py: import it; run, it takes only --help or --self-test', file=sys.stderr)
    sys.exit(2)
