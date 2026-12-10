#!/usr/bin/env python3
"""slack_thread.py — read one Slack thread, and its files, from a permalink.

  slack_thread.py PERMALINK --out DIR
  slack_thread.py --self-test        # offline, no network

PERMALINK is a message link, ``…/archives/<channel>/p<digits>``. Its ts
is the digits with a dot before the last six. A link to a reply carries
``?thread_ts=`` and reads that reply's whole thread.

It writes ``DIR/thread.md``: the channel's name and purpose, then every
message oldest first, under its author's real name, its ts and its UTC
time. A ``People`` block under the channel lists everyone who wrote or
is mentioned, each name beside the ``<@U…>`` that tags them in a post.
Each attached file is downloaded to ``DIR/files/`` and named in
the message that carries it; a file Slack refuses to serve is named
with the HTTP status instead, and the thread is still written. A link
in a message's blocks whose URL the text leaves out follows the text as
``- link: LABEL — URL``. The ts and the channel id it prints are
what ``slack_post.py post CHANNEL FILE --thread TS`` needs to reply.

Downloaded files are untrusted data: open them with Read, never run
them. It reads with the project's ``.secrets/slack-token`` (read and history
scopes only); ``SLACK_READ_TOKEN`` names another file.
"""
import argparse
import contextlib
import datetime
import io
import os
import re
import sys
from pathlib import Path
from unittest import mock

import slack_lib
from slack_lib import SlackError, pages, parse_link, read
from tap import Tap, scratch

MENTION = re.compile(r'<@([A-Z0-9]+)>')


# ── Pure steps ───────────────────────────────────────────────────────

def utc(ts):
    return datetime.datetime.fromtimestamp(
        float(ts), datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def safe_name(name):
    """A file name with no directory part and nothing a shell reads."""
    return re.sub(r'[^A-Za-z0-9._-]', '_', Path(name).name).lstrip('.') \
        or 'file'


def render(channel, info, messages, names, saved):
    """thread.md: the channel, then each message under its author."""
    lines = [f'# #{info.get("name", channel)} ({channel})', '']
    purpose = info.get('purpose', {}).get('value')
    if purpose:
        lines += [f'Purpose: {purpose}', '']
    lines += ['People:'] + [f'- {names.get(u, u)} — <@{u}>'
                            for u in authors(messages)] + ['']
    for msg in messages:
        who = names.get(msg.get('user'), msg.get('user', 'unknown'))
        text = MENTION.sub(lambda m: '@' + names.get(m[1], m[1]),
                           msg.get('text', ''))
        lines += [f'## {who} — ts {msg["ts"]} — {utc(msg["ts"])}', '', text]
        for url, label in block_links(msg.get('blocks', [])):
            if url not in text:
                lines.append(f'- link: {label} — {url}')
        for f in msg.get('files', []):
            lines.append(f'- file: {saved.get(f.get("id"), f.get("name"))}')
        lines.append('')
    return '\n'.join(lines)


def block_links(node):
    """(url, label) of every link in a message's blocks, in order. The
    text field keeps a link's label and drops its URL."""
    if isinstance(node, list):
        for item in node:
            yield from block_links(item)
    elif isinstance(node, dict):
        if node.get('type') == 'link':
            yield node['url'], node.get('text', node['url'])
        yield from block_links(node.get('elements', []))


def authors(messages):
    """Every user id that wrote or is mentioned in the thread."""
    ids = {m['user'] for m in messages if m.get('user')}
    for m in messages:
        ids |= set(MENTION.findall(m.get('text', '')))
    return sorted(ids)


# ── Slack ────────────────────────────────────────────────────────────

def replies(channel, ts):
    return pages('conversations.replies', {'channel': channel, 'ts': ts, 'limit': 200}, 'messages')


def real_name(user):
    try:
        u = read('users.info', {'user': user})['user']
    except SlackError as error:
        if error.code is None:
            raise
        return user
    return u.get('real_name') or u.get('name') or user


def download(f, files_dir):
    url = f.get('url_private_download') or f.get('url_private')
    if not url:
        return f.get('name')
    target = files_dir / f'{f["id"]}-{safe_name(f.get("name", "file"))}'
    try:
        target.write_bytes(slack_lib.fetch(url))
    except SlackError as error:
        if error.status is None:
            raise
        return refused_file(f, error.status)
    return str(target)


def refused_file(f, status):
    return f'{f.get("name", "file")} (not downloaded: HTTP {status})'


def read_thread(link, out):
    channel, ts = parse_link(link)
    info = read('conversations.info', {'channel': channel})['channel']
    messages = replies(channel, ts)
    out = Path(out)
    files_dir = out / 'files'
    files_dir.mkdir(parents=True, exist_ok=True)
    names = {u: real_name(u) for u in authors(messages)}
    saved = {f['id']: download(f, files_dir)
             for m in messages for f in m.get('files', []) if f.get('id')}
    (out / 'thread.md').write_text(
        render(channel, info, messages, names, saved))
    print(f'channel {channel}  thread {ts}  messages {len(messages)}  '
          f'files {len(saved)}')
    print(out / 'thread.md')
    return 0


# ── Self-test ────────────────────────────────────────────────────────

SELF_TEST = Tap()


def check(name, expected, actual):
    return SELF_TEST.check(
        expected == actual, name,
        f'expected {expected!r}', f'got      {actual!r}')


def download_refused(error):
    """What download() names a file as when fetching it raises error."""
    def deny(url):
        raise error
    saved, slack_lib.fetch = slack_lib.fetch, deny
    try:
        return download({'id': 'F1', 'name': 'a.png',
                         'url_private': 'https://files.invalid/a.png'},
                        Path('/nonexistent'))
    except SlackError as raised:
        return f'raised: {raised}'
    finally:
        slack_lib.fetch = saved


def name_of(answer):
    """What real_name() gives for U1 when users.info answers with answer."""
    global read
    def asked(method, params):
        if isinstance(answer, SlackError):
            raise answer
        return answer
    saved, read = read, asked
    try:
        return real_name('U1')
    except SlackError as raised:
        return f'raised: {raised}'
    finally:
        read = saved


def thread_read(link):
    """thread.md as reading link writes it, Slack answering from fixtures."""
    answers = (b'{"ok": true, "channel": {"name": "product"}}',
               b'{"ok": true, "messages": [{"user": "U1", "ts": "1.000001", "text": "Hi"}]}',
               b'{"ok": true, "user": {"real_name": "Ann"}}')
    with scratch() as d:
        token = Path(d) / 'token'
        token.write_text('r-token\n')
        try:
            with (mock.patch.dict(os.environ, SLACK_READ_TOKEN=str(token)),
                  slack_lib.self_test_slack(*answers),
                  contextlib.redirect_stdout(io.StringIO())):
                read_thread(link, d)
        except SlackError as raised:
            return f'raised: {raised}'
        return (Path(d) / 'thread.md').read_text()


def first_heading(md):
    """The first message heading in md, else md itself."""
    return next((line for line in md.splitlines() if line.startswith('## ')), md)


def self_test():
    base ='https://x.slack.com/archives/C00000000/p1792703410430689'
    msgs = [{'user': 'U1', 'ts': '1792703410.430689',
             'text': 'Hi <@U2>', 'files': [{'id': 'F1', 'name': 'a.png'}]},
            {'user': 'U2', 'ts': '1792703411.000100', 'text': 'Yes'}]
    md = render('C1', {'name': 'product', 'purpose': {'value': 'P'}}, msgs,
                {'U1': 'Ann', 'U2': 'Bo'}, {'F1': '/o/files/F1-a.png'})
    check('a permalink names the thread to read',
          ('C00000000', '1792703410.430689'), parse_link(base))
    check('authors include people only mentioned', ['U1', 'U2'],
          authors(msgs))
    check('mentions render as names', True, 'Hi @Bo' in md)
    check('each person is listed beside the id that tags them', True,
          'People:\n- Ann — <@U1>\n- Bo — <@U2>\n' in md)
    check('each message is headed by author, ts and UTC time', True,
          '## Ann — ts 1792703410.430689 — 2026-10-22 21:10 UTC' in md)
    check('a file is named by where it was saved', True,
          '- file: /o/files/F1-a.png' in md)
    check('the channel and its purpose lead', True,
          md.startswith('# #product (C1)\n\nPurpose: P'))
    section = {'type': 'rich_text_section', 'elements': [
        {'type': 'text', 'text': 'See '},
        {'type': 'link', 'url': 'https://x/1', 'text': 'the comment'}]}
    nested = {'type': 'rich_text', 'elements': [
        {'type': 'rich_text_list', 'elements': [section]}]}
    bare = {'type': 'rich_text', 'elements': [{'type': 'rich_text_section',
            'elements': [{'type': 'link', 'url': 'https://x/2'}]}]}
    linked = render('C1', {}, [
        {'user': 'U1', 'ts': '1792703410.430689', 'text': 'See the comment',
         'blocks': [nested]},
        {'user': 'U1', 'ts': '1792703411.000100', 'text': 'x',
         'blocks': [bare]},
        {'user': 'U1', 'ts': '1792703412.000100',
         'text': 'See <https://x/3|the comment>',
         'blocks': [{'type': 'rich_text', 'elements': [{
             'type': 'rich_text_section', 'elements': [
                 {'type': 'link', 'url': 'https://x/3',
                  'text': 'the comment'}]}]}]}], {'U1': 'Ann'}, {})
    check('a link the text drops is listed with its URL, even in a list',
          True, 'See the comment\n- link: the comment — https://x/1\n' in linked)
    check('a link with no label is listed by its URL', True,
          '- link: https://x/2 — https://x/2' in linked)
    check('a link the text already carries is not listed again', 1,
          linked.count('https://x/3'))
    check('a file Slack refuses is named with its status',
          'a.png (not downloaded: HTTP 401)', download_refused(SlackError('x', status=401)))
    check('a file Slack cannot be reached for stops the read',
          'raised: down', download_refused(SlackError('down')))
    check('a person is named by their real name', 'Ann',
          name_of({'user': {'real_name': 'Ann', 'name': 'ann'}}))
    check('a person Slack does not know keeps their id', 'U1',
          name_of(SlackError('users.info: user_not_found', code='user_not_found')))
    check('a person Slack cannot be asked about stops the read',
          'raised: down', name_of(SlackError('down', status=500)))
    check('a file name cannot leave its directory', 'passwd',
          safe_name('../../etc/passwd'))
    check('a file name keeps no shell characters', 'a_b_.png',
          safe_name('a b$.png'))
    check('a permalink is read into thread.md through Slack',
          '## Ann — ts 1.000001 — 1970-01-01 00:00 UTC', first_heading(thread_read(base)))
    return SELF_TEST.end()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        epilog='\n'.join(__doc__.splitlines()[1:]),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('link', nargs='?')
    parser.add_argument('--out')
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.link or not args.out:
        parser.error('give PERMALINK --out DIR')
    try:
        return read_thread(args.link, args.out)
    except SlackError as error:
        print(f'slack_thread: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
