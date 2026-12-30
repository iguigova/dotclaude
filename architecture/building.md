# Building the tooling

How the tooling is built: its layers, the kinds of item it holds, how they
compose, how scripts are named and placed in parts, and how anything is
added, changed or removed. [`ARCHITECTURE.md`](../ARCHITECTURE.md) states the
parts, and [`architecture/flows.md`](flows.md) what runs when.

## Layers

Two layers, and every session runs in exactly one project.

- **Global**: `~/.claude`. The methods every project can run, the scripts
  they call, the rules and the hooks. It names no employer.
- **Project**: `<project>/.claude`. That project's values, secrets, verbs,
  domain skills and records. Nothing about one project lives anywhere else.

A folder is one of three things to the tooling:

- **Project**: a folder whose `.claude/project` names it, written by
  `scripts/project_init.sh`. It holds the project layer and the records.
  Its `.claude/` is versioned in the project's own repository, or, when the
  project spans several repositories, in a private repository at the
  project's folder that ignores the clones beneath it. A public
  repository ignores the records, which stay on this machine.
- **Clone**: a git repository the project works in, listed in the project's
  `.claude/clones`. A clone's own `.claude/`
  belongs to the clone's repository and is never a layer. A clone that is
  itself a project carries its own `.claude/project`, and inside it that
  nearer project is the layer.
- **Root**: a folder that holds projects, such as `~/src`. It has no project
  layer: its values, secrets, clones and records stop with exit 1, and scripts
  resolve in the global layer alone. A session starts in a project's
  folder: Claude Code keeps a session's transcript under the folder it
  starts in, and a SessionStart hook,
  `scripts/session_start_project.sh`, names the project the session
  resolved to, and tells the user when it started at a root or below its
  project's folder, so transcripts and records never split by start folder.

The project is the nearest folder at or above the working directory whose
`.claude/` holds `project`; `~/.claude` is never taken for one, and a
`.claude/` without the marker is passed over. `scripts/project_file.sh
--root` is the one finder: every script that needs the project calls it. A
name resolves in the project first, then in the global layer, and a name in
neither stops the caller with exit 1. Nothing guesses and nothing falls back
to a default.

## Kinds of item

| Kind | What it is | Layers |
|---|---|---|
| value | One setting, one file, such as `atlassian_site` | Project only; no global defaults |
| secret | One credential, one file in `<project>/.secrets/`, never versioned | Project only |
| clone | A git repository the project works in: one line of `<project>/.claude/clones` | Project only |
| script | One verb: its contract in `--help`, proven by `--self-test` | Both; a project script overrides the global one of the same name and keeps its contract |
| skill | A method: the order of steps, the judgement, the claim each step proves | Global for shared workflows, project for domain work; never overridden |
| voice | How text for one kind of reader sounds: `voices/<name>.md`, with the user's samples in `voices/samples.json` | Both; a name lives in one layer |
| rule | A `CLAUDE.md` line, loaded every turn | Both, by Claude Code's own layering |
| setting | Permissions, plugins and hooks in `settings.json`, and in `<project>/.claude/settings.json`, versioned with the project. The approvals Claude Code's prompts save go to `<project>/.claude/settings.local.json`, which it keeps out of git itself | Both; a project's settings are not inherited from parent directories |
| plugin | The gates anyone can install: `plugin/` holds the manifest, the hooks and the README, and `scripts/dotclaude_export.sh` bundles the scripts the hooks run, which it lists | Global |
| record | Session history, notes and memory facts | Project only |

### Value and secret

`scripts/project_file.sh --value <name>` prints a value without its blank
and `#` lines, and exits 1 naming where it looked when the file is missing or
holds no value. `scripts/secret_file.sh <name>` prints the path of
`<project>/.secrets/<name>`, and exits 1 when it is absent or empty.
`project_file.sh --root` prints the project's folder. A script reads every
value and credential, and finds the project, through these, never from a path
of its own or from where the script itself sits.

### Clone

`<project>/.claude/clones` lists one clone a line, `<name> <path>
<remote>`, whitespace-separated, with blank and `#` lines ignored. The path
is from the project's folder, and the remote is the clone's `git remote
get-url origin`. `scripts/clones.sh --add <path>` writes the line from the
clone itself. `project_file.sh --clones` prints every listed clone, and
refuses a line in another shape or a name listed twice. `project_file.sh
--clone <name>` prints the clone's folder, and exits 1 naming the manifest
when the name is not listed or the folder's origin is not that remote.
`clones.sh` reports every clone through `clone_status.sh`, and `--sync` clones
the missing ones. A script reaches a clone only by its name, with one
exception: `git_sweep.sh` sweeps every repository with an origin under the
project's folder, listed or not, since an unlisted clone still collects
finished branches. It passes over a nested project's folder, which that
project's own sweep covers, so no clone is swept twice. A self-test
reads a clone and never writes to one: `change_gate.py` links each listed
clone into the copy it tests in.

### Script

A script is one verb. Its header is its contract, `--help` prints it, and
its `--self-test` proves it; `shell_coding_guidelines.md` states the header,
the exit codes and the self-test. Its name follows [Names](#names), and a
global script sits in exactly one of the [parts](#parts);
`scripts/script_map.py --check` holds both.

`scripts/project_file.sh --script <name>` resolves a script: the project's
`.claude/scripts/<name>`, else `~/.claude/scripts/<name>`, else exit 1
naming both. A session's PATH holds the same two folders in the same order,
the project's `.claude/scripts` first: `session_start_project.sh` puts them
there when the session starts. That project is the one the session started
in, and stays so after a `cd`; work in another project, nested in this one
or not, gets a session started there. A project script that overrides a global one keeps the global
contract. The global script's `--self-test` proves it by running the
implementation `UNDER_TEST` names, and `gate_layer_names` in the project's
`selftest.sh` fails an override whose global script does not read
`UNDER_TEST`, or whose cases it does not pass.

### Skill

A skill holds the method and nothing else: the steps, the judgement, and the
claim each step proves. It calls a script by its bare name, which the
session's PATH resolves, and holds no value, ID or URL. It names a
capability, such as the tracker or the chat, where it can.

Claude Code loads a personal skill over a project skill of the same name, so
a skill name lives in one layer only; `gate_layer_names` fails a name both
hold. `skill_triggers.json` holds the cases that say when each skill should
fire, and `scripts/skill_trigger_test.py` runs them.

### Voice

How text for one kind of reader sounds, on top of My voice in the credo,
is a voice: `voices/<name>.md`, such as `team-update`. A skill that writes
for that reader reads it while writing, and opens the brief it hands the
`voice` skill with `Voice: <name>`. The user's samples, texts they liked or
rejected, sit in `voices/samples.json`, each naming the voice it was judged
under when it was not My voice alone. Both resolve project first, like
every name, so a project's voices and samples stay in that project.

The `voice` skill reviews a text in a forked agent that did not write it.
It loads with the output of `scripts/voice_context.py`: My voice, every
voice both layers hold, and both layers' samples, and it applies the voice
the brief names. A sample is added only when the user says so, and
`scripts/voice_test.py` then shows, from the project's folder, that the
reviewer still judges every sample as the user did, each with itself held
out.

## Composition

Skills call scripts by name, through the session's PATH. A script calls a
script of the service adapters or the workflow engines, the parts a project
may override and the model marks `by_name`, through `project_file.sh
--script`, because a hook or the timer runs it with no session PATH. A
sourced library such as `atlassian_lib.sh` is found the same way, and a
Python script resolves through `scripts/resolve.py`: `script()` for a script
it runs and `module()` for a library it imports, such as `gh_pr_ref.py`.
Every other call, and every call inside one part, runs or imports the
script beside the caller, so the gate's copy of the tree runs its own
scripts. `scripts/script_map.py --check` refuses a call from another part into
a `by_name` part by its path. The two resolvers are reached at
`~/.claude/scripts`, and a self-test sources `tap.sh` or imports `tap.py`
from beside itself. A step that differs between projects is a verb the project
provides. Its contract is the claim it proves. For example, `pr_env` takes a
PR reference, prints the environment's URL, and exits 0 only once the PR's
head commit is proven deployed there. How it gets there is the project's
business. `scripts/project_verbs.txt` lists every verb a global part calls,
with its contract, which the project's script carries word for word in its
`--help`; `gate_verb_contracts` fails a copy that differs. A project without the verb stops at that step. When two projects
implement a verb the same way, the implementation moves to the global layer.

## Names

Two rules hold for every script:

1. A script's name is `lower_snake_case` with its extension, in shell and
   Python alike: Python imports a module only by an identifier, so this is
   the one style both languages can use.
2. A name ending in `_lib` marks a file that is only sourced or imported,
   never run as a command, so git does not mark it executable, such as
   `atlassian_lib.sh` and `flag_lib.sh`. A
   library may go without the suffix: `tap.sh` and `resolve.py` keep their
   names.

`scripts/script_map.py --check` holds both.

A name is chosen by these conventions:

- The family comes first, then what the script does: `jira_comment.sh`,
  `gh_pr_fetch.sh`. Related scripts then sort together.
- `_gate` refuses an action, `_lint` checks files, and `_test` tests a
  model's behaviour.
- The name says what the script does now. A script whose job changes is
  renamed, with every caller, in one commit.

## Parts

A part is a set of global scripts that serve one purpose and share one
thing, such as a library or a way of running. `architecture/model.json`
states each part: its name, its purpose, what its scripts share, the state
it keeps (an empty list when it keeps none) and its scripts,
`by_name` when a project may override its scripts, as
[Composition](#composition) states, and `job` when its scripts serve the
services of the user's job, all but those in its `travels`. Each global script sits in exactly one
part.

The model also holds what code cannot say: a trigger that starts a script
from outside the tree, such as the nightly timer; the steps of each
flow in [`architecture/flows.md`](flows.md), under the title and the story
the map tells a newcomer it in; and each edge the code reader gets wrong, dropped with its
reason. Every other call between scripts, and every trigger from a hook, a
skill, `CLAUDE.md` or the CI workflow, is read from the code.

`scripts/script_map.py --check`, which `selftest.sh` runs, refuses a part
that does not say its purpose, what it shares or its state, a flow step the
code does not take, a dropped edge the reader does not find, and a call by
path into a `by_name` part from another.
`script_map.py --write` puts the parts table in `ARCHITECTURE.md`, and the
check refuses a table that differs from the model.

A call from one part into another makes the first depend on the second. The
map's health table lists the pairs of parts that call each other both ways.

## Where prose goes

| Prose | Home |
|---|---|
| A script's caveats | Its `--help` |
| A fact about one project | A memory fact in that project |
| A policy that holds every turn | `CLAUDE.md` |
| The method | The skill |
| A part, or an idea one is built on, drawn for a reader | A page in `pages/`, published with the export and linked from `README.md` |
| The scripts as one system | The map: `scripts/script_map.py --out` draws it from the code and `architecture/model.json` each time the site is built |

A page quotes no line number or `--help` block by hand: each is an element
`scripts/page_refs.py --write` fills from the file it names, and
`selftest.sh` refuses a page out of step with its files.

## Changing the system

### Add a skill

1. **Choose its layer.** A method any project could run goes in
   `~/.claude/skills/`; domain work goes in the project. The name must not
   exist in the other layer.
2. **The skill holds the method only.** It calls scripts by their bare
   name, and holds no value, ID or URL.
3. **Every step that touches a system is a script.**
   - Reuse one that fits (`script_find.py`).
   - A new one states its contract in `--help` and proves it with `--self-test`.
   - A step that differs per project is a verb the project provides.
4. **Every setting is a value file in the project, and every credential a secret.**
5. **Caveats go in `--help`, project facts in memory, and every-turn policy in `CLAUDE.md`.**
   A skill that writes for people names its reader's voice in its brief to
   the `voice` skill, as [Voice](#voice) states.
6. **In the same commit:** add the skill's cases to `skill_triggers.json`,
   get `selftest.sh` green, and update every document the skill makes false.

### Add a script

Search first with `script_find.py`. A new script is one verb, with its
header, its exit codes and its `--self-test`, and a global one joins a part of
`architecture/model.json` in the same commit. A verb that holds a project's
specifics lives in that project; one with none lives in the global layer. A
project verb that a global part calls is listed with its contract in
`scripts/project_verbs.txt`, in the same commit as its first caller. A
project verb moves to the global layer when a second project implements it
the same way.

### Add a project

Run `scripts/project_init.sh` in the repository, with `--account <config
dir>` when it runs under its own account. It writes the project's
`.claude/` and the `project` marker, an empty journal, the line that
re-includes `.claude/` in a repository that ignores all it does not name, a
private `<project>/.secrets/`, the ignore lines that keep secrets and
transcripts out of git, and the link from `~/.claude/projects/<slug>` into
`<project>/.claude-project-data/`. A second run has nothing to do.

Claude Code keeps a project's sessions and memory in
`~/.claude/projects/<slug>/`. That folder is either the link, and the
project's repository versions `<project>/.claude-project-data/memory/`, or a
folder of Claude Code's own, which `project_init.sh` refuses to replace; then
`~/.claude` versions `~/.claude/projects/<slug>/memory/`, and its
`.gitignore` keeps the transcripts out. `memory_lib.sh` reads the store through
`~/.claude/projects/<slug>/` either way.

List the repositories it works in with `scripts/clones.sh --add <path>`,
which `scripts/clones.sh --sync` clones on another machine. Then add the
project's `scripts/selftest.sh`, sourcing `gate_lib.sh` and running
`gate_layer_names`.

A project with its own Claude Code account names that account's directory
in `.claude/config_dir`, and `scripts/claude_account.sh` runs it there. That
directory links every shared entry back to `~/.claude`, so one copy of the
tooling serves every account. `claude-me`, from `shell/memcap.sh`, runs a
session in any project under the default `~/.claude` account instead.

### Add a part

A set of scripts that shares a purpose and a thing no existing part holds
becomes a part: add it to `architecture/model.json` with its purpose, what
it shares and its state, move its scripts into it, and run
`script_map.py --write` so `ARCHITECTURE.md` lists it, in one commit.

### Change an item

A changed contract changes its `--help`, its `--self-test` and every caller
`/inventory <name>` lists under "named by", in one commit. A changed part
in the model, its purpose, what it shares or its state, is written to
`ARCHITECTURE.md` by `script_map.py --write` in the same commit.

### Remove an item

`/inventory <name>` shows what names the item, and the map's page for a
script shows what calls it and what starts it. Remove or repoint those
callers first. Delete the item in the same commit as every document that
names it and its place in `architecture/model.json`. A part whose scripts
are all gone leaves the model, and `script_map.py --write` drops its row.
