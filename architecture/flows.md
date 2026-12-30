# Flows

What runs when: on every turn, on a commit, when a session starts and ends,
each night, in the daily backup, and in the two longest workflows, a PR
review and a ticket.
`architecture/model.json` holds each flow's steps, `scripts/script_map.py
--check` refuses a step the code does not take, and
[the map](https://iguigova.github.io/dotclaude/map/) draws each one.
[`architecture/building.md`](building.md) states how the parts are built.

## Every turn

`CLAUDE.md` and `credo.md`, which it imports, are in every turn's context
and say how every session works. The `*_guidelines.md` files are read on
demand, before a code edit. A rule that can be checked names the script that
enforces it, and hooks in `settings.json` run these scripts, each said in the
first sentence of its own header. `scripts/hook_list.py --write` writes the
list below, and `selftest.sh` refuses one out of step with the hooks or the
headers.

<!-- hooks:begin -->
- `scripts/session_end_notes.sh` (SessionEnd): SessionEnd hook: place what the ending session noticed, unattended.
- `scripts/session_end_sweep.sh` (SessionEnd): SessionEnd hook: sweep the project's git clones and the machine's strays, at most once a day, and report what the ending session leaves running.
- `statusline.sh` (SessionEnd --end): the status line, and the SessionEnd hook that removes its caches.
- `scripts/session_end_export.sh` (SessionEnd): SessionEnd hook: publish ~/.claude's public part whenever it has moved.
- `scripts/block_gate.py` (SessionEnd clear; PermissionDenied denied; PreToolUse gate; PostToolUse[AskUserQuestion] clear; UserPromptSubmit clear): once auto mode blocks a call, no other tool runs until the user answers.
- `scripts/guideline_gate.py` (SessionEnd clear; PreToolUse[Edit|Write|NotebookEdit] edit; PostToolUse[Read] read; SessionStart[compact] clear): no code is edited with the edit tools before its guidelines are read in that session.
- `scripts/draft_gate.py` (SessionEnd clear; PostToolUse[Skill] loaded; SessionStart[compact] clear): no text is sent to people before its writing skill is loaded in that session.
- `scripts/claim_gate.py` (SessionEnd clear; PostToolUse[Edit|Write|NotebookEdit] claim): no session commits a file another live session is still editing.
- `echo 'Credo nudge: what is the cause, and does this address it rather than a symptom? What result would prove it wrong? Is this the simplest correct solution? Is it worth its cost?'` (UserPromptSubmit): no such script
- `scripts/ask_gate.py` (Stop stop): a reply asks nothing in prose; a question to the user is the dialog.
- `scripts/session_start_notes.sh` (SessionStart): SessionStart hook: say how much is in the note queue, before the session forgets to ask.
- `scripts/session_start_reports.sh` (SessionStart): SessionStart hook: show what ran while nobody was here.
- `scripts/claude_account.sh` (SessionStart check): run a project under its own Claude Code account, sharing every piece of the tooling in ~/.claude.
- `scripts/session_start_project.sh` (SessionStart): SessionStart hook: name the project a session resolved to, and say so when the session started where its records split.
<!-- hooks:end -->

A turn that changes state ends with one entry in the project's
`<project>/.claude/session_history.md`, written by `scripts/journal.sh`, which
commits it through `tooling_commit.sh`. `/timelog` bills from it.

- **Notes.** `journal.sh -n` opens a note in the same file;
  `scripts/journal_queue.sh` reads the queue, for `/notes` and `/recap`.
  `/notes` places each note as a fact, skill, script, rule, setting or
  ticket.
- **Predictions.** `journal.sh -p` records a claim and the result that would
  refute it before the check runs; `--outcome` closes it, held or refuted, in a
  later entry. They share the notes' reader, `journal_queue.sh --predictions`,
  under markers of their own, so `/notes` never places one; `/recap` lists a
  session's.

## Commit

Every change is proven before it is kept. `scripts/tooling_commit.sh -m
<message> -- <path>…` commits the named paths only, and only when the gate
is green:

1. `claim_gate.py` refuses a path another live session is still editing.
2. `scripts/selftest.sh` runs every script's `--self-test`, `shellcheck`, and
   the lints for frontmatter, settings, allowed tools, flag values, prose
   names and page references, `hook_list.py --check` and
   `script_map.py --check`. `scripts/gate_lib.sh` holds the checks every
   tooling repo shares.
3. `scripts/change_gate.py` holds the changed code to the complexity cap and
   the mutation check.
4. In `~/.claude`, `dotclaude_export.sh --scan` prints each name in the
   change that the public copy would refuse, so it is fixed before the
   session ends.

## Session start

SessionStart hooks run before the first turn:

- `scripts/session_start_project.sh` names the project the session resolved
  to through `project_file.sh`, puts its scripts on PATH, and says when the
  session started where its records would split.
- `scripts/claude_account.sh` says when the session runs under another
  account than the one the project's `.claude/config_dir` names.
- `scripts/session_start_reports.sh` shows what ran while nobody was here.
  Each unattended run adds a report to the project's `.claude/`:
  `memory_check.last`, `session_end.last` or `git_sweep.last`, each shown
  once, whole, and moved aside. Four reports of current state,
  `~/.claude/memory_check.last` from the nightly check,
  `~/.claude/stray_sweep.last` from the stray sweep,
  `~/.claude/ask_rate.last` from the recommended-option rate and
  `~/.claude/machine_backup.last` from the backup, are shown while they
  exist; each writer removes its own once nothing is left.
- `scripts/session_start_notes.sh` reports the note queue through
  `journal_queue.sh`.

## Session end

SessionEnd hooks run when a session ends, and each starts its work
detached through `detach.sh`, so the hook returns at once:

- **Notes.** `scripts/session_end_notes.sh`, when a note is open, starts
  `session_end_notes_run.sh`, which holds the lock, places what it can
  unattended, and runs `session_end_notes_report.sh` to write
  `.claude/session_end.last` for the next session.
- **Sweep.** `scripts/session_end_sweep.sh`, at most once a day, runs
  `scripts/git_sweep.sh`, which removes git state that is proven finished
  and writes `.claude/git_sweep.last`, then `scripts/stray_sweep.py
  --apply`, which removes the stale temp folders and reports the processes
  and files this user left on the machine, then `scripts/ask_rate.py`,
  which reports when the user has started taking the recommended option on
  judgment calls more often than in the 90 days before. Every session end also runs the
  stray sweep once that session's Claude Code process has exited, so the
  next session sees what the last one left running.
- **Export.** `~/.claude` is a private repo. For each new commit,
  `scripts/session_end_export.sh` runs `scripts/dotclaude_export.sh`, which
  copies the allowlisted part into the public dotclaude clone, refuses any
  name in `dotclaude_denylist.txt`, runs the copy's selftest and commits;
  then `session_end_export.sh` pushes the clone. Text in the global layer is
  therefore public, and names no employer. The public repo's workflow builds
  the site, the map included, from that copy.

## Nightly check

A systemd user timer, which `scripts/memory_schedule.sh` installs, runs
`scripts/memory_check.sh --all` at 04:30 and catches up a missed night. It
reruns every memory fact's `verify` command and deletes, through
`memory_fact.sh remove`, a fact its own command contradicts; a fact whose
command gets no answer is reported, never deleted. It records what it did
through `journal.sh` and leaves `.claude/memory_check.last`.

`scripts/memory_fact.sh` is the one writer of the store: it writes a fact
only when its `verify` command passes and `memory_lint.sh` passes the store.
`scripts/git_fact.sh` checks a claim about a file in a repository. A
project's facts live in `~/.claude/projects/<slug>/memory/`;
`architecture/building.md` states which repository versions them.

## Backup

A systemd user timer, which `scripts/machine_backup.py install` writes, runs
`scripts/machine_backup.py run` once a day and catches up a missed day;
`/backup` runs it on request. It files the downloads folder through
`backup_downloads_lib.py`, puts the small files on a private repository through
`backup_data_lib.py` and sends the large folders and the sessions to another
PC through `backup_pc_lib.py`, where `backup_receive.sh` takes them in. Each
step stands alone. [`architecture/recovery.md`](recovery.md)
states what holds what and how
to recover.

## PR review

`/review:pr` reviews a GitHub PR:

1. `gh_pr_start.sh` resolves the PR, fetches it with `gh_pr_fetch.sh` into
   its working directory and names the session after it with
   `gh_pr_name_session.sh`.
2. `gh_pr_structure.py` measures what the PR does to the shape of each
   source file it changes.
3. `gh_pr_review_post.py` posts one batched review, once `draft_gate.py`
   has seen the writing skill loaded.
4. `jira_review.sh` moves the PR's ticket through code review, through
   `jira_transition.sh`.

## Ticket

`/ticket` works a Jira ticket through its cycle, routing each phase to the
skill or script that does it. `jira_progress.sh` posts each progress
comment the ticket's story needs, once `draft_gate.py` has seen the writing
skill loaded, through `jira_comment.sh`, and moves the ticket with
`jira_transition.sh`. `ticket_prs.py` says where the ticket's code stands
on GitHub. The check that closes a ticket after its change ships comes from
[a software factory that can go back](../pages/software_factory.html).
