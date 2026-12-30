#!/usr/bin/env python3
"""Check brand.css, the base style, against every page and document using it.

    brand_check.py [--root DIR] [--offline] [--diff REV] [--strays]
    brand_check.py --self-test

ROOT (default ~/src/oceanhue) mirrors https://iguigova.github.io: the hub
repo, iguigova.github.io, is the site root and holds brand.css, every other
repo is /<repo>/, and ROOT/brand.css is a symlink to the hub's file, as
ROOT/brand.js, the theme switch beside it, and ROOT/analytics.js, the visit
counter, are to their own. Run it
after every change to brand.css, or to a project's theme colours.

Checks, each printing `ok` or `FAIL <what>`:

  link      ROOT/brand.css, ROOT/brand.js and ROOT/analytics.js are symlinks
            to the hub's files
  contrast  every colour token meets its WCAG AA ratio in both themes, on
            --bg and --panel, and --ink on --mark: text 4.5:1, large
            titles and rules 3:1; a colour token this script has no role
            for fails, so none goes unchecked
  imports   every reference to brand.css in a repo's CSS or HTML resolves
            to the hub's file, or sits in a repo whose build copies
            ../brand.css (boca)
  themes    no consumer repo's CSS or HTML uses prefers-color-scheme: a
            project colour is light-dark(light, dark), so it follows the
            color-scheme brand.css sets, data-theme included
  switch    every page but a printed document loads brand.js: a page by a
            path resolving to the hub's file, a page in a repo whose build
            copies it by its bare name
  counter   every page but a printed document loads the hub's analytics.js,
            and no page a build copies loads it, so an extension counts
            nothing
  copies    every built copy (dist/brand.css, dist/brand.js) equals the
            hub's file
  live      the site serves origin/main's brand.css (skipped by --offline)

A file git ignores, such as a project's scratch, is never published, and no
check reads it. Nor does one read a skills folder: a template there is no page,
and its links resolve only where a page made from it lands.

--diff REV also renders every consumer page as committed (the hub at REV,
every other repo at its HEAD) and as it is in the working trees, in light and
dark, and prints the differing pixels of each, so an uncommitted change to
brand.css or to a project's own CSS shows; a page whose CSS sets @page is a
document and is printed too, with its page count. A page with no committed
copy, such as a built document, is its working file on both sides.
Every page is rendered three times from each file, over a local server laid
out like the site, and the closest old and new pair is reported: headless
Chrome now and then renders a page in a second state, and a real change
differs in every pair. Beside it is how far the new file's own renders vary.
A refactor shows 0 everywhere; an intended change shows where it lands.
Differences are reported, never failed. A page in a repo whose build copies
brand.css is not rendered: its copy is what `copies` checks.

--strays also lists, for each file that styles a page of the brand, what it
sets outside brand.css: a type size brand.css does not use, a colour it does
not hold, a font named outright, and a button rule that sets its own look. A
print layout's points count too. It then lists the pages that slip from two
habits style.html states: a list of steps where a step has no picture, and more
than one row of captions. Both are reported, never failed: a project may need
one, and the list is where that is decided.

Exit 0 when every check passes, 1 when one fails, 75 when all pass but the
site gave no answer.
"""
import argparse
import contextlib
import functools
import http.server
import io
import itertools
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request

from tap import Tap

HUB = "iguigova.github.io"
SITE = "https://iguigova.github.io/brand.css"
TEXT = {"--ink", "--muted", "--link", "--good", "--bad"}
LARGE = {"--title", "--rule", "--line"}
SURFACE = {"--bg", "--hair", "--band", "--panel", "--mark", "--paper"}
# The grounds text stands on, with what stands there.
GROUNDS = {"--bg": TEXT | LARGE, "--panel": TEXT | LARGE, "--mark": {"--ink"}}
RENDERS = 3
THEME_FLAGS = {"light": [], "dark": ["--force-dark-mode"]}
PAGES = re.compile(rb"Pages:\s+(\d+)")
SKIP_DIRS = {"node_modules", "dist", ".git", "test", "coverage", "skills"}
NO_REPO = "not a git repository"
REF = re.compile(
    r"""(?:url\(\s*["']?|href=["'])([^"')]*brand\.css)""")
LINK = re.compile(r"""href=["']([^"']+\.css)["']""")
STYLE = re.compile(r"<style[^>]*>(.*?)</style>", re.S)
HREF = re.compile(r"""href=["'][^"']+\.css["']""")
SCRIPT = re.compile(r"""<script[^>]*\ssrc=["']([^"']+\.js)["']""")
LINKED = ("brand.css", "brand.js", "analytics.js")
HEX = r"#[0-9a-fA-F]{6}"
TOKEN = re.compile(
    rf"(--[\w-]+):\s*(?:light-dark\(\s*({HEX}),\s*({HEX})\s*\)|({HEX}))")

COMMENT = re.compile(r"/\*.*?\*/", re.S)
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
SIZE = re.compile(r"(?<![\w-])font(?:-size)?:\s*([^;}]*)")
LENGTH = re.compile(r"(?<![\w.])\d*\.?\d+(?:px|pt|rem|em|vh|cqi)\b")
ANY_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
FACE = re.compile(r"(?<![\w-])font-family:\s*([^;}]*)")
BUTTON = re.compile(r"(?<![\w.#-])button(?![\w-])")
STEPS = re.compile(r'<ol class="[^"]*\bsteps\b[^"]*">(.*?)</ol>', re.S)
STEP = re.compile(r"<li\b")
FIGURE = re.compile(r"<figure\b")
CAPTIONS = re.compile(r'class="[^"]*\bcaptions\b')
BUTTON_LOOK = re.compile(
    r"(?<![\w-])(?:color|background|border|border-radius|font|font-size):")


class Report:
    def __init__(self, quiet=False):
        self.failed = False
        self.quiet = quiet

    def ok(self, msg):
        if not self.quiet:
            print(f"  ok   {msg}")

    def fail(self, msg):
        if not self.quiet:
            print(f"  FAIL {msg}")
        self.failed = True


def lum(hexcol):
    def chan(c):
        c = int(c, 16) / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (chan(hexcol[i:i + 2]) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def tokens(css):
    """Each colour token of the first :root block as (light, dark)."""
    block = css[css.index(":root {"):]
    block = block[:block.index("}")]
    out = {}
    for name, light, dark, both in TOKEN.findall(block):
        out[name] = (light, dark) if light else (both, both)
    return out


def check_ground(name, pair, ground, need, rep):
    """NAME's colours on GROUND's, in each theme."""
    for theme, col, bg in zip(("light", "dark"), pair, ground):
        r = ratio(col, bg)
        if r < need:
            rep.fail(f"contrast: {name} {theme} {col} is {r:.2f}:1"
                     f" on {bg}, needs {need}:1")


def check_role(name, pair, toks, rep):
    """NAME on each ground its role puts it on."""
    need = 4.5 if name in TEXT else 3.0 if name in LARGE else None
    if need is None:
        rep.fail(f"contrast: {name} has no role here (text, large or"
                 " surface); add it to brand_check.py")
        return
    for ground, standing in GROUNDS.items():
        if name in standing and ground in toks:
            check_ground(name, pair, toks[ground], need, rep)


def check_contrast(css, rep):
    before = rep.failed
    rep.failed = False
    toks = tokens(css)
    if "--bg" not in toks:
        rep.fail("contrast: brand.css has no --bg colour token")
        return
    for name, pair in toks.items():
        if name not in SURFACE:
            check_role(name, pair, toks, rep)
    if not rep.failed:
        rep.ok(f"contrast: {len(toks)} colour tokens pass in both themes")
    rep.failed |= before


def walk(repo):
    """Every CSS and HTML file of REPO the site can serve: none git
    ignores, such as a project's scratch, which is never published."""
    found = list(styles_under(repo))
    skip = ignored(repo, found)
    return [f for f in found if f not in skip]


def styles_under(repo):
    for dirpath, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith((".css", ".html")) and f != "brand.css":
                yield pathlib.Path(dirpath, f)


def ignored(repo, files):
    """The FILES git ignores in REPO, none in a folder that is no repo."""
    run = subprocess.run(
        ["git", "-C", str(repo), "check-ignore", "-z", "--stdin"],
        input="\0".join(map(str, files)), capture_output=True, text=True)
    if run.returncode > 1 and NO_REPO not in run.stderr:
        raise subprocess.CalledProcessError(run.returncode, run.args,
                                            run.stdout, run.stderr)
    return {pathlib.Path(p) for p in run.stdout.split("\0") if p}


def styling(f):
    """The text of f that loads styles: all of a CSS file; an HTML file's
    links and <style> blocks, never its prose, which may quote an import."""
    text = f.read_text(errors="replace")
    if f.suffix == ".css":
        return text
    return "\n".join(HREF.findall(text) + STYLE.findall(text))


def resolve(root, src, url):
    if url.startswith("/"):
        return (root / url.lstrip("/")).resolve()
    return (src.parent / url).resolve()


def builds_copy(repo):
    pkg = repo / "package.json"
    return pkg.exists() and "cp ../brand.css" in pkg.read_text()


def consumers(root):
    """{repo: [(file, url, resolved)]} for every repo referring to it. A link
    to a folder is not a repo: its files are read where they are."""
    found = {}
    for repo in sorted(p for p in root.iterdir() if p.is_dir()):
        if repo.name.startswith(".") or repo.is_symlink():
            continue
        for f in walk(repo):
            for url in REF.findall(styling(f)):
                found.setdefault(repo, []).append(
                    (f, url, resolve(root, f, url)))
    return found


def check_imports(root, brand, found, rep):
    if not found:
        rep.fail("imports: no file refers to brand.css; the scan is broken")
        return
    n = 0
    for repo, refs in found.items():
        for f, url, target in refs:
            n += 1
            if target == brand:
                continue
            if builds_copy(repo):
                continue
            rep.fail(f"imports: {f.relative_to(root)} loads {url},"
                     f" which is {target}, not {brand}")
    rep.ok(f"imports: {n} references in {len(found)} repos")


def check_themes(root, found, rep):
    bad = [f for repo in found for f in walk(repo)
           if "prefers-color-scheme" in styling(f)]
    for f in bad:
        rep.fail(f"themes: {f.relative_to(root)} uses prefers-color-scheme;"
                 " write the colour as light-dark(light, dark)")
    if not bad:
        rep.ok("themes: no consumer switches theme on its own")


def loads(root, page, js, copied):
    """True when PAGE loads JS: by a path resolving to it, or, in a page a
    build COPIED, by its bare name."""
    srcs = SCRIPT.findall(page.read_text(errors="replace"))
    return any(s == js.name if copied else resolve(root, page, s) == js
               for s in srcs)


def check_switch(root, found, rep):
    js = (root / HUB / "brand.js").resolve()
    want = [(f, False) for f, is_doc in pages(root, found) if not is_doc]
    want += [(f, True) for f in built(root, found)]
    bad = []
    for f, copied in sorted(set(want)):
        if not loads(root, f, js, copied):
            bad.append(f)
            rep.fail(f"switch: {f.relative_to(root)} does not load brand.js")
    if not bad:
        rep.ok(f"switch: {len(set(want))} pages load brand.js")


def counter_faults(root, found):
    """The pages that must load analytics.js, and (page, fault) for each
    that breaks the rule: a page that misses it, a built page that loads
    it."""
    js = (root / HUB / "analytics.js").resolve()
    want = sorted({f for f, is_doc in pages(root, found) if not is_doc})
    faults = [(f, "does not load analytics.js") for f in want
              if not loads(root, f, js, False)]
    faults += [(f, "is built into an extension and loads analytics.js")
               for f in built(root, found) if loads(root, f, js, True)]
    return want, faults


def check_counter(root, found, rep):
    want, faults = counter_faults(root, found)
    for f, fault in faults:
        rep.fail(f"counter: {f.relative_to(root)} {fault}")
    if not faults:
        rep.ok(f"counter: {len(want)} pages load analytics.js")


def check_copies(root, brand, found, rep):
    for repo in found:
        if not builds_copy(repo):
            continue
        for src in (brand, brand.with_name("brand.js")):
            copy = repo / "dist" / src.name
            if not copy.exists():
                continue
            if copy.read_bytes() == src.read_bytes():
                rep.ok(f"copies: {copy.relative_to(root)} is current")
            else:
                rep.fail(f"copies: {copy.relative_to(root)} is stale;"
                         " rebuild it")


def rules(css):
    """(selector, declarations) of each innermost rule of CSS."""
    return [(sel.strip(), body)
            for sel, body in RULE.findall(COMMENT.sub("", css))]


def type_sizes(css):
    """Each length a font or font-size sets, a shorthand's line height out."""
    return {n for value in SIZE.findall(COMMENT.sub("", css))
            for n in LENGTH.findall(re.sub(r"/\s*[\w.]+", "", value))}


def colours(css):
    return {c.lower() for _, body in rules(css) for c in ANY_HEX.findall(body)}


def own_faces(css):
    return {v.strip() for v in FACE.findall(COMMENT.sub("", css))
            if "var(" not in v and v.strip() != "inherit"}


def own_buttons(css):
    return {" ".join(sel.split()) for sel, body in rules(css)
            if BUTTON.search(sel) and BUTTON_LOOK.search(body)}


def strays(css, brand):
    """{kind: values} of what CSS sets outside BRAND, empty kinds left out."""
    found = {"sizes": type_sizes(css) - type_sizes(brand),
             "colours": colours(css) - colours(brand),
             "fonts": own_faces(css),
             "buttons": own_buttons(css)}
    return {kind: sorted(values) for kind, values in found.items() if values}


def css_of(f):
    """The CSS in F, an HTML file's being its <style> blocks."""
    text = f.read_text(errors="replace")
    return text if f.suffix == ".css" else "\n".join(STYLE.findall(text))


def stylers(root, found):
    """Every file that styles a page of the brand: the page, each CSS file it
    links, and each CSS file that imports brand.css."""
    brand = (root / HUB / "brand.css").resolve()
    files = {f.resolve() for refs in found.values() for f, _, _ in refs}
    for page, _ in pages(root, found):
        files.add(page.resolve())
        files |= {resolve(root, page, u)
                  for u in LINK.findall(page.read_text(errors="replace"))}
    return sorted(f for f in files if f.exists() and f != brand)


def habits(html):
    """What PAGE's HTML does that style.html's habits are against."""
    bare = [steps for steps in STEPS.findall(html)
            if len(STEP.findall(steps)) > len(FIGURE.findall(steps))]
    rows = len(CAPTIONS.findall(html))
    return ([f"steps with no picture: {len(bare)}"] if bare else []) + (
        [f"rows of captions: {rows}"] if rows > 1 else [])


def report_habits(root, found):
    print("== habits: where a page slips from style.html ==")
    for f in sorted({f for f, is_doc in pages(root, found) if not is_doc}):
        for slip in habits(f.read_text(errors="replace")):
            print(f"  {f.relative_to(root)} {slip}")


def report_strays(root, found):
    brand = (root / HUB / "brand.css").read_text()
    print("== strays: what a page sets outside brand.css ==")
    for f in stylers(root, found):
        for kind, values in strays(css_of(f), brand).items():
            print(f"  {f.relative_to(root.resolve())} {kind}: "
                  + ", ".join(values))


def git(hub, *args):
    return subprocess.run(["git", "-C", str(hub), *args],
                          capture_output=True, check=True).stdout


def check_live(hub, rep):
    """True when the site answered."""
    want = git(hub, "show", "origin/main:brand.css")
    try:
        with urllib.request.urlopen(SITE, timeout=15) as r:
            got = r.read()
    except OSError as e:
        print(f"  ---  live: no answer from {SITE} ({e})")
        return False
    if got == want:
        rep.ok("live: the site serves origin/main's brand.css")
    else:
        rep.fail("live: the site differs from origin/main (Pages may still"
                 " be deploying)")
    return True


def built(root, found):
    """Every HTML page a build copies with brand.css: in a repo whose build
    copies it, a page whose link misses the hub's file."""
    brand = (root / HUB / "brand.css").resolve()
    return sorted({f for repo, refs in found.items() if builds_copy(repo)
                   for f, _, target in refs
                   if f.suffix == ".html" and target != brand})


def pages(root, found):
    """Every HTML page styled by brand.css, directly or through its CSS; in
    a repo whose build copies it, a page linking the hub's file directly."""
    brand = (root / HUB / "brand.css").resolve()
    styled = {f.resolve() for refs in found.values() for f, _, _ in refs}
    out = []
    for repo, refs in found.items():
        out += (linked_pages(refs, brand) if builds_copy(repo)
                else styled_pages(root, repo, styled))
    return sorted(out)


def linked_pages(refs, brand):
    """(page, False) for each HTML page of REFS that links BRAND itself."""
    return [(f, False) for f, _, target in refs
            if f.suffix == ".html" and target == brand]


def styled_pages(root, repo, styled):
    """(page, prints) for each HTML page of REPO that is a STYLED file or
    links one; prints when a stylesheet it links holds an @page rule."""
    html = [f for f in walk(repo) if f.suffix == ".html"]
    return [hit for f in html if (hit := styled_page(root, f, styled))]


def styled_page(root, page, styled):
    links = {resolve(root, page, u)
             for u in LINK.findall(page.read_text(errors="replace"))}
    if page.resolve() not in styled and not links & styled:
        return None
    return page, prints(links)


def prints(links):
    return any("@page" in p.read_text(errors="replace")
               for p in links if p.exists())


def repos(root):
    """Every repo of ROOT but the hub. A link to a folder is not a repo."""
    return [p for p in sorted(root.iterdir()) if p.is_dir()
            and not p.is_symlink() and p.name != HUB and not p.name.startswith(".")]


def mirror(root, dest):
    """The site as the working trees serve it, made of symlinks: the hub's
    files at the top and every other repo at /<repo>/."""
    for p in (root / HUB).iterdir():
        if p.name != ".git":
            (dest / p.name).symlink_to(p)
    for p in repos(root):
        (dest / p.name).symlink_to(p)


def archive(repo, ref, dest):
    dest.mkdir(exist_ok=True)
    tar = subprocess.run(["git", "-C", str(repo), "archive", ref],
                         capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=tar, check=True)


def snapshot(root, rev, dest):
    """The site as committed: the hub at REV and every other repo at its
    HEAD. A folder that is no repo is the same on both sides."""
    archive(root / HUB, rev, dest)
    for p in repos(root):
        if (p / ".git").exists():
            archive(p, "HEAD", dest / p.name)
        else:
            (dest / p.name).symlink_to(p)


def url_path(root, page):
    """The path the site serves a file of ROOT at."""
    rel = page.relative_to(root)
    if rel.parts[0] == HUB:
        rel = rel.relative_to(HUB)
    return "/" + rel.as_posix()


@contextlib.contextmanager
def serve(directory):
    """A local web server over directory, so a page's root-relative links
    (style.html's frames of /) reach the mirror, not the filesystem."""
    handler = functools.partial(QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def chrome(*args):
    # Reduced motion: brand.css then stops every animation, so a render
    # is the same each time instead of catching a pulse mid-beat.
    subprocess.run(["google-chrome", "--headless", "--hide-scrollbars",
                    "--force-prefers-reduced-motion",
                    "--virtual-time-budget=3000", *args],
                   capture_output=True, timeout=60)


def differing(a, b):
    r = subprocess.run(["compare", "-metric", "AE", str(a), str(b),
                        "null:"], capture_output=True, text=True)
    return float(r.stderr.split()[0])


def render_diff(root, rev, rep):
    for tool in ("google-chrome", "compare", "pdfinfo", "pdftoppm"):
        if not shutil.which(tool):
            rep.fail(f"diff: {tool} is not installed, so --diff did not run")
            return
    found = consumers(root)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        old, new = tmp / "old", tmp / "new"
        snapshot(root, rev, old)
        new.mkdir()
        mirror(root, new)
        print(f"== diff: the hub at {rev} and every repo at HEAD,"
              " against the working trees ==")
        found_pages = pages(root, found)
        for page, _ in found_pages:
            uncommitted(root, page, old)
        with serve(old) as old_site, serve(new) as new_site:
            sites = {"old": old_site, "new": new_site}
            for page, is_doc in found_pages:
                render_page(root, page, is_doc, sites, tmp)


def uncommitted(root, page, old):
    """A page with no committed copy, such as a built document, is its
    working file on both sides, so only the styles around it differ."""
    dest = old / url_path(root, page).lstrip("/")
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(page, dest)


def render_page(root, page, is_doc, sites, tmp):
    """Print what the new brand.css changes on one page."""
    rel = page.relative_to(root)
    path = url_path(root, page)
    for theme, flags in THEME_FLAGS.items():
        change, noise = spread(differing, screenshots(sites, path, flags, tmp))
        print(f"  {rel} {theme}: {change:g} differing pixels"
              f" (its own renders vary by up to {noise:g})")
    if is_doc:
        render_print(rel, path, sites, tmp)


def screenshots(sites, path, flags, tmp):
    """RENDERS screenshots of PATH on each site, by the site's name."""
    shots = {name: [tmp / f"{name}{i}.png" for i in range(RENDERS)]
             for name in sites}
    for name, site in sites.items():
        for shot in shots[name]:
            chrome(*flags, "--window-size=1200,1600", f"--screenshot={shot}",
                   site + path)
    return shots


def spread(differ, shots):
    """The change, the fewest pixels any old render differs from any new
    one by, and the noise, the most two new renders differ by."""
    change = min(differ(o, n) for o in shots["old"] for n in shots["new"])
    noise = max(differ(a, b)
                for a, b in itertools.combinations(shots["new"], 2))
    return change, noise


def render_print(rel, path, sites, tmp):
    """Print each site's printed page count, and how page 1 differs."""
    pdfs = {name: tmp / f"{name}.pdf" for name in sites}
    for name, site in sites.items():
        chrome("--no-pdf-header-footer", f"--print-to-pdf={pdfs[name]}",
               site + path)
    counts = [page_count(pdfinfo(p)) for p in pdfs.values()]
    pngs = [first_page(p, tmp / f"{name}-pdf") for name, p in pdfs.items()]
    print(f"  {rel} printed: pages {counts[0]} -> {counts[1]},"
          f" {differing(*pngs):g} differing pixels on page 1")


def pdfinfo(pdf):
    return subprocess.check_output(["pdfinfo", str(pdf)])


def page_count(info):
    return PAGES.search(info).group(1).decode()


def first_page(pdf, stem):
    """Page 1 of PDF as STEM.png."""
    subprocess.run(["pdftoppm", "-r", "60", "-png", "-f", "1", "-l", "1",
                    "-singlefile", str(pdf), str(stem)])
    return stem.with_name(stem.name + ".png")


def run(root, offline, rev, stray):
    rep = Report()
    hub = root / HUB
    brand = (hub / "brand.css").resolve()
    print(f"== brand_check: {root} ==")
    for name in LINKED:
        link, want = root / name, (hub / name).resolve()
        if link.is_symlink() and link.resolve() == want:
            rep.ok(f"link: ROOT/{name} is a symlink to the hub's file")
        else:
            rep.fail(f"link: {link} is not a symlink to {want}")
    check_contrast(brand.read_text(), rep)
    found = consumers(root)
    check_imports(root, brand, found, rep)
    check_themes(root, found, rep)
    check_switch(root, found, rep)
    check_counter(root, found, rep)
    check_copies(root, brand, found, rep)
    answered = True if offline else check_live(hub, rep)
    if stray:
        report_strays(root, found)
        report_habits(root, found)
    if rev:
        render_diff(root, rev, rep)
    if rep.failed:
        return 1
    return 0 if answered else 75


def self_test():
    t = Tap()
    good = self_test_palette(t)
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        self_test_links(t, root, good)
        self_test_build(t, root, good)
        self_test_counter(t, root)
        self_test_site(t, root, good)
    self_test_strays(t)
    self_test_habits(t)
    self_test_render(t)
    return t.end()


def self_test_expecter(t):
    def expect(cond, msg):
        t.check(bool(cond), msg)
    return expect


def self_test_palette(t):
    """Checks the contrast rules; returns the passing palette."""
    expect = self_test_expecter(t)
    good = (":root {\n  --bg: light-dark(#ffffff, #0a0a0a);"
            " --ink: light-dark(#666666, #f2f2f2); --title: #cc6633;\n"
            "  --hair: #cccccc; --sans: Arial;\n}\nbody { color: red }\n")
    rep = Report(quiet=True)
    check_contrast(good, rep)
    expect(not rep.failed, "a passing palette passes")
    expect(tokens(good)["--ink"] == ("#666666", "#f2f2f2")
           and tokens(good)["--title"] == ("#cc6633", "#cc6633"),
           "light-dark() and plain tokens both parse")
    rep = Report(quiet=True)
    check_contrast(good.replace("#666666", "#bbbbbb"), rep)
    expect(rep.failed, "a text colour under 4.5:1 fails")
    rep = Report(quiet=True)
    check_contrast(good.replace("--hair", "--new"), rep)
    expect(rep.failed, "a colour token with no role fails")
    rep = Report(quiet=True)
    check_contrast(good.replace("--hair: #cccccc", "--panel: #dddddd"), rep)
    expect(rep.failed, "a text colour that passes on the page and fails on a"
           " panel fails")
    rep = Report(quiet=True)
    check_contrast(good.replace("--hair: #cccccc", "--mark: #999999"), rep)
    expect(rep.failed, "--ink that cannot be read on --mark fails")
    rep = Report(quiet=True)
    grey, white = ("#666666",) * 2, ("#ffffff",) * 2
    check_ground("--ink", grey, white, ratio(grey[0], white[0]), rep)
    expect(not rep.failed, "a colour exactly at its ratio passes")
    expect(f"{ratio('#cc6633', '#ffffff'):.2f}" == "3.81",
           "ratio matches the published 3.81:1 for the title")
    return good


def self_test_links(t, root, good):
    """A hub, a project linking it through its CSS, and the import, theme
    and switch checks over them."""
    expect = self_test_expecter(t)
    hub = root / HUB
    hub.mkdir()
    (hub / "brand.css").write_text(good)
    (root / "brand.css").symlink_to(hub / "brand.css")
    (hub / "brand.js").write_text("switch")
    (root / "brand.js").symlink_to(hub / "brand.js")
    proj = root / "proj" / "demo"
    proj.mkdir(parents=True)
    (proj / "a.css").write_text('@import url("../../brand.css");\n')
    (proj / "p.html").write_text('<link rel="stylesheet" href="a.css">')
    (hub / "index.html").write_text('<link href="brand.css">')
    brand = (hub / "brand.css").resolve()
    (root / "linked").symlink_to(root / "proj")
    found = consumers(root)
    expect({p.name for p in found} == {HUB, "proj"},
           "a link to a folder is not read as a repo")
    expect([p.name for p in repos(root)] == ["proj"],
           "a link to a folder is not rendered as a repo")
    rep = Report(quiet=True)
    check_imports(root, brand, found, rep)
    check_themes(root, found, rep)
    expect(not rep.failed, "a correct relative import passes")
    expect([p.name for p, _ in pages(root, found)]
           == ["index.html", "p.html"],
           "pages finds a direct link and one through a project CSS")
    rep = Report(quiet=True)
    check_switch(root, found, rep)
    expect(rep.failed, "a page that does not load brand.js fails")
    (hub / "index.html").write_text(
        '<link href="brand.css"><script src="brand.js"></script>')
    (proj / "p.html").write_text(
        '<link rel="stylesheet" href="a.css">'
        '<script src="../brand.js"></script>')
    rep = Report(quiet=True)
    check_switch(root, found, rep)
    expect(rep.failed, "a brand.js path that misses the hub's file fails")
    (proj / "p.html").write_text(
        '<link rel="stylesheet" href="a.css">'
        '<script src="../../brand.js"></script>')
    (proj / "a.css").write_text(
        '@import url("../../brand.css");\n@page { size: A4 }\n')
    (proj / "d.html").write_text('<link rel="stylesheet" href="a.css">')
    rep = Report(quiet=True)
    check_switch(root, consumers(root), rep)
    expect(not rep.failed, "pages load the hub's brand.js; a printed"
           " document need not")
    (proj / "d.html").unlink()
    (proj / "b.css").write_text('@import url("../brand.css");\n')
    rep = Report(quiet=True)
    check_imports(root, brand, consumers(root), rep)
    expect(rep.failed, "an import that misses the hub's file fails")
    (proj / "b.css").write_text("@media (prefers-color-scheme: dark)"
                                " { :root { --x: #000 } }\n")
    rep = Report(quiet=True)
    check_themes(root, consumers(root), rep)
    expect(rep.failed, "a consumer with prefers-color-scheme fails")
    (proj / "b.css").unlink()
    self_test_ignored(t, root, proj)


def self_test_ignored(t, root, proj):
    """A page git ignores is scratch the site never serves, so no check
    reads it; in a folder that is no repo, nothing is ignored."""
    expect = self_test_expecter(t)
    repo = proj.parent
    scratch = proj / "out" / "r.html"
    scratch.parent.mkdir()
    scratch.write_text("<style>@media (prefers-color-scheme: dark)"
                       " { body { color: #fff } }</style>")
    rep = Report(quiet=True)
    check_themes(root, consumers(root), rep)
    expect(rep.failed, "in a folder that is no repo, every page is read")
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
    rep = Report(quiet=True)
    check_themes(root, consumers(root), rep)
    expect(rep.failed, "in a repo, a page git does not ignore is read")
    (repo / ".gitignore").write_text("out/\n")
    rep = Report(quiet=True)
    check_themes(root, consumers(root), rep)
    expect(not rep.failed and scratch not in walk(repo)
           and proj / "p.html" in walk(repo),
           "a page git ignores is skipped, and the rest still read")
    try:
        ignored(repo, [root / "elsewhere.html"])
        expect(False, "a path git refuses raises")
    except subprocess.CalledProcessError:
        expect(True, "a path git refuses raises")
    shutil.rmtree(repo / ".git")
    (repo / ".gitignore").unlink()
    shutil.rmtree(scratch.parent)


def self_test_build(t, root, good):
    """A repo whose build copies brand.css and brand.js."""
    expect = self_test_expecter(t)
    brand = (root / HUB / "brand.css").resolve()
    ext = root / "ext"
    (ext / "static").mkdir(parents=True)
    (ext / "dist").mkdir()
    (ext / "package.json").write_text('"build": "cp ../brand.css dist/"')
    (ext / "static" / "p.html").write_text(
        '<link href="brand.css"><script src="brand.js"></script>')
    (ext / "dist" / "brand.css").write_text(good)
    (ext / "dist" / "brand.js").write_text("old")
    found = consumers(root)
    rep = Report(quiet=True)
    check_imports(root, brand, {ext: found[ext]}, rep)
    check_switch(root, {ext: found[ext]}, rep)
    expect(not rep.failed, "a repo that builds a copy may link it bare")
    (ext / "index.html").write_text(
        '<link href="../brand.css"><script src="brand.js"></script>')
    found = consumers(root)
    rep = Report(quiet=True)
    check_switch(root, {ext: found[ext]}, rep)
    expect(rep.failed and [p.name for p, _ in pages(root, {ext: found[ext]})]
           == ["index.html"], "a page beside a build that links the hub's"
           " brand.css is a page, and loads the hub's brand.js")
    (ext / "index.html").write_text(
        '<link href="../brand.css"><script src="../brand.js"></script>')
    rep = Report(quiet=True)
    check_switch(root, {ext: consumers(root)[ext]}, rep)
    expect(not rep.failed, "so it passes when it loads ../brand.js")
    (ext / "index.html").unlink()
    found = consumers(root)
    rep = Report(quiet=True)
    check_copies(root, brand, found, rep)
    expect(rep.failed, "a stale built copy of brand.js fails")


def self_test_counter(t, root):
    """Every page loads the hub's analytics.js; a page a build copies
    never does."""
    expect = self_test_expecter(t)
    hub, proj, ext = root / HUB, root / "proj" / "demo", root / "ext"
    index, page, built_page = (hub / "index.html", proj / "q.html",
                               ext / "static" / "p.html")
    (hub / "analytics.js").write_text("count")
    (root / "analytics.js").symlink_to(hub / "analytics.js")
    index_text, built_text = index.read_text(), built_page.read_text()
    page.write_text('<link href="../../brand.css">')

    def faults():
        return [(f.name, fault) for f, fault
                in counter_faults(root, consumers(root))[1]]

    expect(faults() == [("index.html", "does not load analytics.js"),
                        ("q.html", "does not load analytics.js")],
           "each page that does not load analytics.js is a fault")
    index.write_text(index_text + '<script src="analytics.js"></script>')
    page.write_text('<link href="../../brand.css">'
                    '<script src="analytics.js"></script>')
    expect(faults() == [("q.html", "does not load analytics.js")],
           "a project page loading analytics.js by its bare name misses"
           " the hub's file")
    page.write_text('<link href="../../brand.css">'
                    '<script src="../../analytics.js"></script>')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        check_counter(root, consumers(root), Report())
    expect(out.getvalue() == "  ok   counter: 2 pages load analytics.js\n",
           "pages loading the hub's analytics.js pass, and a built page"
           " need not")
    built_page.write_text(built_text + '<script src="analytics.js"></script>')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        check_counter(root, consumers(root), Report())
    expect(out.getvalue() == "  FAIL counter: ext/static/p.html is built"
           " into an extension and loads analytics.js\n",
           "a page a build copies that loads analytics.js fails, alone")
    index.write_text(index_text)
    built_page.write_text(built_text)
    page.unlink()
    (root / "analytics.js").unlink()
    (hub / "analytics.js").unlink()


def self_test_site(t, root, good):
    """The mirror, the snapshot and the server over the fixture."""
    expect = self_test_expecter(t)
    hub, proj, ext = root / HUB, root / "proj" / "demo", root / "ext"
    brand = (hub / "brand.css").resolve()
    dest = root.parent / (root.name + "-mirror")
    dest.mkdir()
    snap = root.parent / (root.name + "-snapshot")
    try:
        mirror(root, dest)
        expect((dest / "brand.css").resolve() == brand
               and (dest / "index.html").resolve()
               == (hub / "index.html")
               and (dest / "proj").resolve() == (root / "proj")
               and not (dest / HUB).exists(),
               "the mirror is the site: hub at the top, repos below")
        for repo in (hub, root / "proj"):
            g = ["git", "-C", str(repo), "-c", "user.name=t",
                 "-c", "user.email=t@example.com"]
            subprocess.run([*g, "init", "-q"], check=True)
            subprocess.run([*g, "add", "-A"], check=True)
            subprocess.run([*g, "commit", "-qm", "one"], check=True)
        (hub / "brand.css").write_text("NEW")
        (proj / "a.css").write_text("NEW")
        snapshot(root, "HEAD", snap)
        expect((snap / "brand.css").read_text() == good
               and (snap / "proj" / "demo" / "a.css").read_text()
               .startswith("@import")
               and (snap / "ext").resolve() == ext,
               "the snapshot is every repo as committed, and a folder"
               " that is no repo as it is")
        built = proj / "built.html"
        built.write_text("BUILT")
        uncommitted(root, built, snap)
        (proj / "p.html").write_text("CHANGED")
        uncommitted(root, proj / "p.html", snap)
        expect((snap / "proj" / "demo" / "built.html").read_text()
               == "BUILT"
               and "a.css" in (snap / "proj" / "demo" / "p.html")
               .read_text(),
               "a page with no committed copy is its working file on"
               " both sides, and a committed one stays as committed")
        expect(url_path(root, hub / "index.html") == "/index.html"
               and url_path(root, proj / "p.html")
               == "/proj/demo/p.html",
               "a file's site path drops the hub's folder name")
        with serve(dest) as site:
            with urllib.request.urlopen(site + "/proj/demo/a.css") as r:
                expect(r.read() == b"NEW",
                       "the server reaches a repo's working tree"
                       " through its symlink")
    finally:
        shutil.rmtree(dest)
        shutil.rmtree(snap, ignore_errors=True)


def self_test_strays(t):
    expect = self_test_expecter(t)
    brand = ("body { font: 15px/1.6 var(--sans); color: #666666; }"
             " h1 { font-size: clamp(28px, 5vw, 40px); }")
    expect(strays("p { font: 15px/20px var(--mono); color: #666666; }"
                  " /* 9px #123456 */ i { font-size: 40px; }", brand) == {},
           "the brand's sizes and colours, a line height and a comment"
           " are no strays")
    expect(strays("p { font-size: 14px; } b { font: 700 .92em Arial; }"
                  " a { margin: 3px; color: #ABC; }", brand)
           == {"sizes": [".92em", "14px"], "colours": ["#abc"]},
           "a size and a colour of its own are, a margin is not")
    expect(strays("@media print { q { font-family: Georgia; } }"
                  " s { font-family: var(--head); }"
                  " u { font-family: inherit; }", brand)
           == {"fonts": ["Georgia"]},
           "a font named outright is one, inside @media too")
    expect(strays("button { justify-self: start; } .button { color: red; }"
                  " .try button:hover { color: red; }", brand)
           == {"buttons": [".try button:hover"]},
           "a button rule is one only when it sets the button's look")
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / HUB).mkdir()
        (root / "p").mkdir()
        (root / HUB / "brand.css").write_text(brand)
        (root / "p" / "own.css").write_text("i { font-size: 9px; }")
        (root / "p" / "far.css").write_text("i { font-size: 8px; }")
        (root / "p" / "skills").mkdir()
        (root / "p" / "skills" / "t.html").write_text(
            '<link href="../brand.css"><style>i { color: #654321; }</style>')
        (root / "p" / "a.html").write_text(
            f'<link rel="stylesheet" href="../{HUB}/brand.css">'
            '<link rel="stylesheet" href="own.css">'
            '<link rel="stylesheet" href="gone.css">'
            "<style>b { color: #123456; }</style> #abcdef")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report_strays(root, consumers(root))
        expect(out.getvalue().splitlines()[1:]
               == ["  p/a.html colours: #123456", "  p/own.css sizes: 9px"],
               "the page and the CSS it links are read; prose, an unlinked"
               " file, a missing one and a skill's template are not")


def self_test_habits(t):
    expect = self_test_expecter(t)
    drawn = '<ol class="steps"><li><figure></figure>a</li></ol>'
    bare = ('<ol class="steps wide">\n<li><figure></figure>a</li>'
            "<li>b</li></ol>")
    row = '<div class="captions"></div>'
    expect(habits(drawn + row + "<ol><li>c</li></ol>") == [],
           "steps with a picture each, one row of captions and a plain list"
           " keep the habits")
    expect(habits(drawn + bare) == ["steps with no picture: 1"],
           "one step without a picture is told, a second class or not")
    expect(habits(row * 2) == ["rows of captions: 2"],
           "a second row of captions is told")
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / HUB).mkdir()
        (root / "p").mkdir()
        (root / HUB / "brand.css").write_text("")
        link = f'<link rel="stylesheet" href="../{HUB}/brand.css">'
        (root / "p" / "a.html").write_text(link + bare)
        (root / "p" / "b.html").write_text(link + drawn)
        (root / "p" / "c.html").write_text(
            link + bare + '<link rel="stylesheet" href="print.css">')
        (root / "p" / "print.css").write_text("@page { margin: 0; }")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report_habits(root, consumers(root))
        expect(out.getvalue().splitlines()[1:]
               == ["  p/a.html steps with no picture: 1"],
               "a page that slips is named, a sound one and a printed"
               " document are not")


def self_test_render(t):
    expect = self_test_expecter(t)
    shots = {"old": [10, 30], "new": [14, 17, 40]}
    expect(spread(lambda a, b: abs(a - b), shots) == (4, 26),
           "the change is the closest old and new renders, the noise the"
           " farthest two new ones")
    expect(page_count(b"Title: x\nPages:          12\n") == "12",
           "the page count is read from pdfinfo")
    expect(THEME_FLAGS["dark"] == ["--force-dark-mode"]
           and THEME_FLAGS["light"] == [], "only the dark render forces it")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default="~/src/oceanhue")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--diff", metavar="REV")
    ap.add_argument("--strays", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    root = pathlib.Path(args.root).expanduser()
    return run(root, args.offline, args.diff, args.strays)


if __name__ == "__main__":
    sys.exit(main())
