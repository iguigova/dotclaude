# dotclaude

My Claude Code setup. Claude Code is an AI that writes code in my terminal,
and an hour into a task the rules I gave it are buried in the conversation.
So the rules that matter most are small programs here, which can refuse a
step before it happens. Every script tests itself, and a remembered fact is
deleted when its own check contradicts it.

[Run one of the gates in your browser](https://iguigova.github.io/dotclaude/),
or see [what happens when I commit, end a session or go to bed](https://iguigova.github.io/dotclaude/map/).

## What's here

This repo mirrors `~/.claude`.

| Path | What it holds |
|---|---|
| `CLAUDE.md` | The global rules every session loads. |
| `credo.md` | Who I am and how I work, imported by `CLAUDE.md`. |
| `*_guidelines.md` | Coding, style and accessibility guidelines, and one per language. |
| `skills/` | What a session can be asked to do, such as `/audit` or `/journal`. |
| `voices/` | How text for one kind of reader sounds, and the samples the `voice` skill is tested on. |
| `scripts/` | The scripts the rules and skills call. Each offers `--self-test`. |
| `settings.json`, `statusline.sh` | Hooks, permissions and the status line. |
| `index.html` | The page with the gate you can run. |
| `architecture/` | How the tooling is built, what runs when, and `architecture/model.json`, which places every script in one of nine parts. [The map](https://iguigova.github.io/dotclaude/map/) is drawn from it and the code each time the site is built: the parts, the flows and a page per script. |
| `shell/`, `keybindings.json` | The shell functions `~/.bashrc` sources, and the key bindings. |
| `skill_triggers.json` | The prompts that say when each skill should fire. |
| `plugin/`, `.claude-plugin/` | [Two of the gates](plugin/README.md) as a Claude Code plugin, and the marketplace file that lists it. The export adds the scripts it runs. |
| `pages/` | Drawings, one a page: [`gh_pr_structure.py` in C4](https://iguigova.github.io/dotclaude/pages/gh_pr_structure.c4.html), whose line numbers and quotes come from the code, and [a software factory that can go back](https://iguigova.github.io/dotclaude/pages/software_factory.html), the loop `/ticket` takes its check after shipping from. |

The look of my pages and documents is one file, the way the credo is:
[`brand.css`](https://github.com/iguigova/iguigova.github.io/blob/main/brand.css),
shown with itself at [iguigova.github.io/style.html](https://iguigova.github.io/style.html).
Beside it, [`brand.js`](https://github.com/iguigova/iguigova.github.io/blob/main/brand.js)
gives every page the same Light and Dark switch, and
[`analytics.js`](https://github.com/iguigova/iguigova.github.io/blob/main/analytics.js)
counts the page's visits with Google Analytics, which sets cookies.

## Layers

Two layers: `~/.claude` holds the methods, scripts and rules every project
shares, and each project's own `.claude/` holds its values, secrets, verbs
and records. [`ARCHITECTURE.md`](ARCHITECTURE.md) states the parts;
[`architecture/building.md`](architecture/building.md) states how each kind
of item is built, added, changed or removed, and
[`architecture/flows.md`](architecture/flows.md) what runs when.

## The loop

A rule names the script that enforces it. The script carries its own
`--self-test`, and `scripts/selftest.sh` runs every one of them, with
`shellcheck`, the frontmatter lint and the settings lint. It then holds the
code the change touched to `coding_guidelines.md`'s bar through
`scripts/change_gate.py`: no function above cyclomatic complexity 10, and
every mutant on a changed line killed by the script's own self-test. A
project's gate runs the same script over its own code in Python, Ruby,
JavaScript and TypeScript, Go, Dart, Rust, Clojure and Haskell, naming a language's
test command with `--test` where the gate cannot find one. For Python it reuses the coverage file CI already wrote.
C# has no mutation runner yet, so a C# change fails the gate. A change
is committed only when that selftest passes, and the session records it in a
journal. A check that settles a decision is written there before it runs, with
the result that would prove it wrong, and what it showed goes in a later entry.

## Memory

What a session keeps for the next one is a fact: one file, one claim, and a
`verify:` command that exits 0 while the claim holds. `scripts/memory_fact.sh`
writes a fact only when its command passes, and `scripts/memory_check.sh --all`
re-runs every command each night and deletes a fact its own command
contradicts. `scripts/memory_schedule.sh install` schedules that run on a
systemd user timer, which catches up on a night the machine missed. The facts
stay on the machine; only the scripts are here.

## Voice

Anything a session writes for people, a post, a ticket comment or a page,
goes to the `voice` skill before I see it. A reviewer that didn't write
the text checks it against "My voice" in the credo, the voice of the skill
that wrote it and texts I liked or rejected; the voices and the samples
live in `voices/`. `scripts/voice_test.py` tests the reviewer on my
samples: it hides my verdict on each one, has the reviewer judge it three
times, and passes only when the reviewer agrees with me on every sample.

## Use it

Two of the gates install as a plugin, beside your own hooks. They need
`python3`. In a Claude Code session:

```
/plugin install gates --marketplace iguigova/dotclaude
```

[`plugin/README.md`](plugin/README.md) says what each one does, how to remove
them and what they miss.

The rest is there to read and borrow from. The whole setup is mine, credo and
settings included, so it belongs in `~/.claude` only on a machine without
one: clone it there and source `shell/memcap.sh` from `~/.bashrc`. The scripts
resolve paths from `$HOME`, and this runs every test:

```bash
~/.claude/scripts/selftest.sh
```

The selftest needs `git`, `jq`, `rev`, `xz`, `uv`, `shellcheck`, and `python3` with
`pytest`, `pytest-cov` and `yaml`. `scripts/install_shellcheck.sh` installs
`shellcheck`.

To bring a machine back, [`architecture/recovery.md`](architecture/recovery.md)
states what each copy holds and the order to restore in.

## Edges

- Nothing measures the outcome. The tests show each part works; nothing
  shows the whole makes the work better.
- The gates have gaps. The question gate sends a reply back once, then lets
  the turn end. The guide gate watches the editing tools, so a file written
  by a shell command gets past it.
- Two sessions in one folder can trip over each other's half-finished edits.
- The nightly memory check runs only while I'm logged in. A missed night
  runs at the next login.

## How it is published

`~/.claude` is a private repo, and everything here, this README and the
page included, is written there. `scripts/dotclaude_export.sh` copies it, as
committed, into this repo. It refuses the copy on any denylisted name, token
shape, Slack id, real email or binary file, runs the copy's selftest, and commits.
When any session ends, `scripts/session_end_export.sh` runs that export for
a new `~/.claude` commit and pushes the result; a refusal opens a note.
Each `~/.claude` commit made through `scripts/tooling_commit.sh` runs the
export's scan on the new HEAD first and prints any hit to the session that
committed it, so a refusal is seen before the session ends.

Every push then runs the selftest on GitHub, in `.github/workflows/selftest.yml`,
and a push to `main` publishes the page from that commit.

## Licence

MIT. See [LICENSE](LICENSE).
