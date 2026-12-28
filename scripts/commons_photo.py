#!/usr/bin/env python3
"""commons_photo.py — find and fetch a freely licensed photo from Wikimedia Commons.

  commons_photo.py search "<words>" --to <folder> [--limit N]
  commons_photo.py fetch "File:<title>" --to <file> [--width N]
  commons_photo.py --self-test

search saves a preview of each photo it finds as <folder>/<n>.<ext> and prints
one line for each: the preview, its full size, its licence, its author and its
title. fetch saves one photo at --width pixels, or whole when it is narrower,
and prints the credit its page must carry, as HTML.

Only a photo in the public domain, or under CC0, CC BY or CC BY-SA, is listed
or fetched. The author and the licence are what Commons states, as text.

The search words go to Wikimedia. Requests run one after another, as its API
asks, and a busy or rate-limited reply is retried after a wait. It names no
contact in its User-Agent.

--width is one of the sizes Commons serves: 250, 330, 500, 960, 1280 or 1920.

  0   photos listed, or the photo fetched
  1   no photo matched, or the licence is not one of those above
  2   usage
  75  Commons did not answer; stderr says why
"""
import argparse
import contextlib
import html
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from tap import Tap, scratch

API = 'https://commons.wikimedia.org/w/api.php'
AGENT = 'commons-photo/1.0'
WAITS = (5, 20, 60)
WIDTHS = (250, 330, 500, 960, 1280, 1920)
PREVIEW = 500
FREE = re.compile(r'(public domain|cc0|cc by(-sa)?)( [\d.]+)?( [a-z]{2,3})?', re.I)
BUSY = re.compile(r'too-busy|ratelimited|maxlag')
TAG = re.compile(r'<[^>]+>')
EX_TEMPFAIL = 75


class NoAnswer(Exception):
    """Commons refused, or could not be reached."""


class NoPhoto(Exception):
    """Commons answered, and holds no photo that may be used."""


# ---- requests ---------------------------------------------------------------

def request(url):
    """The reply's body; a refusal raises NoAnswer naming its status."""
    asked = urllib.request.Request(url, headers={'User-Agent': AGENT})
    try:
        with urllib.request.urlopen(asked, timeout=30) as reply:
            return reply.read()
    except OSError as e:
        raise NoAnswer(f'{urllib.parse.urlsplit(url).netloc}: {e}') from e


def patiently(attempt, sleep):
    """attempt(), tried again after each wait while Commons gives no answer."""
    for wait in WAITS:
        try:
            return attempt()
        except NoAnswer:
            sleep(wait)
    return attempt()


def answer(body):
    """The reply as data; Commons states an error inside a 200 reply."""
    reply = json.loads(body)
    error = reply.get('error')
    if error and BUSY.search(error['code']):
        raise NoAnswer(error['info'])
    if error:
        raise NoPhoto(error['info'])
    return reply


def ask(get, sleep, params):
    fixed = {'action': 'query', 'format': 'json', 'formatversion': 2,
             'prop': 'imageinfo', 'iiprop': 'url|size|extmetadata'}
    url = f'{API}?{urllib.parse.urlencode(fixed | params)}'
    reply = patiently(lambda: answer(get(url)), sleep)
    return reply.get('query', {}).get('pages', [])


# ---- photos -----------------------------------------------------------------

def plain(fragment):
    return ' '.join(html.unescape(TAG.sub('', fragment)).split())


def photo(page):
    """What a page and its credit need of one Commons file."""
    info = page['imageinfo'][0]
    stated = {k: plain(str(v['value'])) for k, v in info['extmetadata'].items()}
    return {'title': page['title'],
            'size': f"{info['width']}x{info['height']}",
            'image': info.get('thumburl') or info['url'],
            'page': info['descriptionurl'],
            'author': stated.get('Artist') or 'Unknown author',
            'licence': stated.get('LicenseShortName', 'no licence stated'),
            'deed': stated.get('LicenseUrl', '')}


def free(shot):
    return bool(FREE.fullmatch(shot['licence']))


def link(url, text):
    return f'<a href="{html.escape(url)}">{html.escape(text)}</a>'


def credit(shot):
    licence = shot['licence']
    deed = link(shot['deed'], licence) if shot['deed'] else html.escape(licence)
    name = shot['title'].removeprefix('File:').rsplit('.', 1)[0]
    return f"{link(shot['page'], name)} by {html.escape(shot['author'])}, {deed}"


def save(get, sleep, shot, path):
    body = patiently(lambda: get(shot['image']), sleep)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def suffix(shot):
    return Path(urllib.parse.urlsplit(shot['image']).path).suffix.lower()


# ---- commands ---------------------------------------------------------------

def search(args, get, sleep):
    pages = ask(get, sleep, {
        'generator': 'search', 'gsrnamespace': 6, 'gsrlimit': args.limit,
        'gsrsearch': f'{args.what} filetype:bitmap', 'iiurlwidth': PREVIEW})
    ranked = sorted(pages, key=lambda page: page['index'])
    shots = [shot for shot in map(photo, ranked) if free(shot)]
    if not shots:
        raise NoPhoto(f'no free photo matches {args.what!r}')
    for n, shot in enumerate(shots, 1):
        path = Path(args.to) / f'{n}{suffix(shot)}'
        save(get, sleep, shot, path)
        print(path, shot['size'], shot['licence'], shot['author'], shot['title'], sep=' | ')


def fetch(args, get, sleep):
    pages = ask(get, sleep, {'titles': args.what, 'iiurlwidth': args.width})
    if not pages or 'imageinfo' not in pages[0]:
        raise NoPhoto(f'Commons has no {args.what}')
    shot = photo(pages[0])
    if not free(shot):
        raise NoPhoto(f"{shot['title']} is not free to use here: {shot['licence']}")
    save(get, sleep, shot, Path(args.to))
    print(credit(shot))


def parser():
    top = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    verbs = top.add_subparsers(required=True, metavar='search|fetch')
    for run in (search, fetch):
        verb = verbs.add_parser(run.__name__)
        verb.set_defaults(run=run)
        verb.add_argument('what')
        verb.add_argument('--to', required=True)
    verbs.choices['search'].add_argument('--limit', type=int, default=4)
    verbs.choices['fetch'].add_argument('--width', type=int, default=1280, choices=WIDTHS)
    return top


def main(argv, get=request, sleep=time.sleep):
    if argv == ['--self-test']:
        return self_test()
    args = parser().parse_args(argv)
    try:
        args.run(args, get, sleep)
    except NoPhoto as e:
        print(f'commons_photo: {e}', file=sys.stderr)
        return 1
    except NoAnswer as e:
        print(f'commons_photo: no answer: {e}', file=sys.stderr)
        return EX_TEMPFAIL
    return 0


# ---- self-test --------------------------------------------------------------

def self_test():
    t = Tap()
    with scratch() as d:
        self_test_search(t, d)
        self_test_fetch(t, d)
        self_test_refused(t, d)
        self_test_busy(t, d)
    self_test_licences(t)
    self_test_request(t)
    self_test_usage(t)
    return t.end()


def self_test_page(title='File:A cup.jpg', index=1, licence='CC BY-SA 4.0', **meta):
    stated = {'LicenseShortName': licence, 'Artist': '<a href="x">Ann &amp; Co</a>',
              'LicenseUrl': 'https://cc/by-sa'} | meta
    return {'title': title, 'index': index, 'imageinfo': [{
        'width': 3000, 'height': 2000, 'url': 'https://up/full.png',
        'thumburl': f'https://up/{index}.JPG?utm=1', 'descriptionurl': 'https://c/File:A',
        'extmetadata': {k: {'value': v} for k, v in stated.items()}}]}


def self_test_pages(*found):
    return {'query': {'pages': list(found)}}


def self_test_run(argv, *replies):
    """main() on canned replies: its status, output, the URLs asked and the waits."""
    left, asked, waits = list(replies), [], []

    def get(url):
        asked.append(url)
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, bytes) else json.dumps(reply).encode()

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = main(argv, get, waits.append)
    return status, out.getvalue(), err.getvalue(), asked, waits


def self_test_search(t, d):
    to = os.path.join(d, 'deep', 'er')
    st, out, _, asked, waits = self_test_run(
        ['search', 'a cup', '--to', to],
        self_test_pages(self_test_page('File:B.jpg', 2), self_test_page('File:Shut.jpg', 3, 'All rights reserved'), self_test_page()),
        b'one', b'two')
    t.check(st == 0 and out.splitlines() == [
        f'{to}/1.jpg | 3000x2000 | CC BY-SA 4.0 | Ann & Co | File:A cup.jpg',
        f'{to}/2.jpg | 3000x2000 | CC BY-SA 4.0 | Ann & Co | File:B.jpg'],
        'search lists the free photos in rank order, and leaves out the rest', out)
    t.check(Path(to, '1.jpg').read_bytes() == b'one' and waits == [], 'and saves a preview of each, with no wait')
    t.check('gsrlimit=4' in asked[0] and 'a+cup+filetype%3Abitmap' in asked[0] and 'iiurlwidth=500' in asked[0],
            'the words, the limit and the preview width reach Commons', asked[0])
    st, _, err, *_ = self_test_run(['search', 'x', '--to', to], {'batchcomplete': True})
    t.check(st == 1 and "no free photo matches 'x'" in err, 'a search that matches nothing exits 1', err)


def self_test_fetch(t, d):
    shot = os.path.join(d, 'cup.jpg')
    st, out, _, asked, _ = self_test_run(['fetch', 'File:A cup.jpg', '--to', shot], self_test_pages(self_test_page()), b'cup')
    t.check(st == 0 and Path(shot).read_bytes() == b'cup' and out ==
            '<a href="https://c/File:A">A cup</a> by Ann &amp; Co, <a href="https://cc/by-sa">CC BY-SA 4.0</a>\n',
            'fetch saves the photo and prints its credit, escaped', out)
    t.check('iiurlwidth=1280' in asked[0], 'at 1280 pixels wide by default', asked[0])
    st, out, *_ = self_test_run(['fetch', 'File:A', '--to', shot],
                      self_test_pages(self_test_page(licence='Public domain', LicenseUrl='', Artist='')), b'x')
    t.check(st == 0 and out.endswith('by Unknown author, Public domain\n'),
            'a photo with no deed or author says so', out)
    whole = self_test_page()
    del whole['imageinfo'][0]['thumburl']
    *_, asked, _ = self_test_run(['fetch', 'File:A', '--to', shot], self_test_pages(whole), b'x')
    t.check(asked[1] == 'https://up/full.png', 'a photo with no scaled copy is fetched whole', str(asked))


def self_test_refused(t, d):
    gone = os.path.join(d, 'gone.jpg')
    st, _, err, *_ = self_test_run(['fetch', 'File:Shut.jpg', '--to', gone], self_test_pages(self_test_page('File:Shut.jpg', 1, 'Fair use')))
    t.check(st == 1 and 'Fair use' in err and not os.path.exists(gone), 'a photo that is not free is not saved', err)
    for case, found in (('no page', self_test_pages()), ('a missing page', self_test_pages({'title': 'File:No.jpg', 'missing': True}))):
        st, _, err, *_ = self_test_run(['fetch', 'File:No.jpg', '--to', gone], found)
        t.check(st == 1 and 'Commons has no File:No.jpg' in err, f'a title Commons answers with {case} exits 1', err)


def self_test_busy(t, d):
    shot, gone = os.path.join(d, 'cup.jpg'), os.path.join(d, 'gone.jpg')
    busy = {'error': {'code': 'cirrussearch-too-busy-error', 'info': 'Search is too busy'}}
    st, *_, waits = self_test_run(['fetch', 'File:A', '--to', shot], busy, NoAnswer('429'), self_test_pages(self_test_page()), b'x')
    t.check(st == 0 and waits == [5, 20], 'a busy or refused reply is asked again after a wait', str(waits))
    st, _, err, asked, waits = self_test_run(['fetch', 'File:A', '--to', gone], busy, busy, busy, busy)
    t.check(st == EX_TEMPFAIL and 'too busy' in err and waits == list(WAITS),
            'one that stays busy is no answer, never an empty result', err)
    st, _, err, *_, waits = self_test_run(['fetch', '|', '--to', gone], {'error': {'code': 'bad', 'info': 'Bad title'}})
    t.check(st == 1 and 'Bad title' in err and waits == [], 'any other error is final', err)


def self_test_licences(t):
    allowed = ['Public domain', 'CC0', 'CC BY 2.0', 'CC BY-SA 3.0', 'CC BY-SA 2.0 de']
    barred = ['CC BY-NC 2.0', 'CC BY-ND 4.0', 'GFDL', 'no licence stated', 'not CC0']
    t.check(all(free({'licence': name}) for name in allowed), 'each free licence is accepted')
    t.check(not any(free({'licence': name}) for name in barred), 'and every other one is not')
    t.check(not free(photo({**self_test_page(), 'imageinfo': [{**self_test_page()['imageinfo'][0], 'extmetadata': {}}]})),
            'a file that states no licence is not free')


def self_test_request(t):
    reply = mock.MagicMock()
    reply.__enter__.return_value.read.return_value = b'body'
    with mock.patch('urllib.request.urlopen', return_value=reply) as opened:
        t.check(request('https://up/a') == b'body' and opened.call_args.args[0].get_header('User-agent') == AGENT,
                'a request names its client and returns the body')
    refused = urllib.error.HTTPError('https://up/a', 429, 'Too Many Requests', {}, None)
    with mock.patch('urllib.request.urlopen', side_effect=refused):
        try:
            said = str(request('https://up/a'))
        except NoAnswer as e:
            said = f'NoAnswer {e}'
    t.check(said.startswith('NoAnswer up: ') and '429' in said, 'a refusal is no answer, naming host and status', said)


def self_test_usage(t):
    for case, argv in (('no verb', []), ('no --to', ['search', 'x']), ('a width Commons does not serve',
                       ['fetch', 'File:A', '--to', 'x', '--width', '800'])):
        try:
            status, *_ = self_test_run(argv)
        except SystemExit as e:
            status = e.code
        t.check(status == 2, f'{case} is a usage error', str(status))


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
