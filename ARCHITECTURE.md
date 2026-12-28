# Architecture

The tooling every Claude Code session on this machine works with. Rules in
`CLAUDE.md` load on every turn. Hooks hold a tool call until the rule
behind it is met. Skills hold the methods a person asks for by name, and
tested scripts take every step a method takes. It lives in two layers:
`~/.claude`, shared by every project, and each project's `.claude/`, which
holds that project's values, secrets, verbs and records.

- [`architecture/building.md`](architecture/building.md) states how it is
  built: the layers, the kinds of item, how they compose, names, parts, and
  how anything is added, changed or removed. Read it before any such change.
- [`architecture/flows.md`](architecture/flows.md) states what runs when: on
  every turn, with the hook list; on a commit; at session start and end;
  each night; in the daily backup; in a PR review and a ticket.
- [`architecture/recovery.md`](architecture/recovery.md) states what backs up
  the tooling and the machine, and how to bring both back.

## The parts

Every global script sits in one of these parts. `architecture/model.json`
places each script and states each part, and `scripts/script_map.py
--write` puts this table here from it.

<!-- parts:begin -->
| Part | What it is for | What its scripts share | State it keeps |
|---|---|---|---|
| foundation | Find the project, and through it every value, secret, script and clone; run a command safely; print what every self-test prints. | project_file.sh is the one finder: every other part resolves a name through it or through resolve.py. | `<project>/.claude/project`, `<project>/.claude/clones`, `<project>/.claude/<value>`, `<project>/.secrets/<name>` |
| session guards | Hooks that hold a tool call until the session has done what a rule requires: read the guidelines, loaded the writing skill, asked the blocked question. | hook_lib.py: each gate keeps one record per session and dispatches on the hook's payload. | `~/.claude/state/<gate>/<session>.json` |
| change control | Prove a change before it is kept: every self-test, the lints, the complexity cap and the mutation check, then commit only the named paths. | gate_lib.sh holds the checks every tooling repo's selftest.sh runs; change_gate.py holds the changed code to the cap and the mutants. | nothing |
| records | What a session did and learned outlives it: the session history with its notes and predictions, and memory facts that are rechecked every night. | journal_lib.sh states the history's format once for its writer and readers; memory_lib.sh does the same for the memory store. | `<project>/.claude/session_history.md`, `~/.claude/projects/<slug>/memory/<fact>.md`, `<project>/.claude/memory_check.last` |
| unattended runs | What runs while nobody is here, at a session's end or on a timer, the machine's backup among it, and the reports the next session shows. | Each run detaches, holds a lock, and leaves one report in the project's .claude/ that session_start_reports.sh shows once. | `<project>/.claude/session_end.last`, `<project>/.claude/git_sweep.last`, `~/.claude/stray_sweep.last`, `~/.claude/ask_rate.last`, `~/.claude/machine_backup.last`, `~/.claude/state/machine_backup.ran`, `the public dotclaude clone` |
| service adapters | One script per action on an outside system: Jira, Confluence, GitHub, Slack and the browser logins. | atlassian_lib.sh reads the site and token for every Jira and Confluence script, and atlassian_get is the one read, which stops on any status but 2xx; gh_pr_ref.py is the one parser of a PR reference; slack_lib.py is the one Slack client, and retries only a read. | `/tmp/gh-pr-review-<uid>/<owner>-<repo>-<number>/` |
| workflow engines | The steps a skill would otherwise do by hand: they compose the adapters and decide what to post, and the skill keeps the judgement. | Each writes to people only through an adapter, after draft_gate.py has seen the writing skill loaded. | nothing |
| introspection | The system described from its own code: the census, the search by header, the hook list, a page's filled references and this map. | Each reads the scripts' headers and code and writes nothing a person maintains. | nothing |
| machine health | What this machine is doing now: its heat, its fans, its memory and the processes that keep it busy. | Each reads the kernel's own figures, from /proc and /sys, and changes nothing. | nothing |
| picture pages | Make a page that explains with a picture: find a free photo, and see the page as its readers will. | The dk skill runs both, and keeps the judgement. | nothing |
<!-- parts:end -->

[The map](https://iguigova.github.io/dotclaude/map/) tells each flow as a
story, for someone who has never seen the tooling, then draws the parts and
the calls between them from the code each time the site is built, with a page
per part and per script; `scripts/script_map.py --out <dir>`
builds it locally.

## Keeping it healthy

- **Every change passes the gate.** `scripts/tooling_commit.sh` commits only
  when every self-test, every lint, the map check, the complexity cap and
  the mutation check pass. `script_map.py --check` refuses a script in no
  part or two, a name that breaks the naming rules, and a flow step the code
  does not take.
- **Every memory fact is rechecked each night,** and one its own check
  contradicts is deleted.
- **The map's health table** lists the parts that call each other both ways,
  the scripts nothing in the tree calls or starts, and the most-called and
  largest scripts.
- **`/inventory`** censuses the skills, commands, scripts, rules, settings and
  memory, with each item's callers, runs and cost.
  `scripts/script_find.py <words>` finds a script by what its header says.

## Extending it

A new skill, script, value, secret, project or part is added as
`architecture/building.md` states, in the layer it names. A global script
joins a part in the same commit, and a step that differs between projects is
a verb the project provides.
