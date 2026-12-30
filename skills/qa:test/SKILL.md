---
name: qa:test
description: "Run a ticket's QA instructions, whoever wrote them, and post the evidence: find the instructions (a Jira comment, a page a comment links, the ticket's QA section), set up whatever the environment lacks, run every step, and post the results as a threaded reply. A branch with no ticket gets its plan run on both instances and an evidence page. User-invoked via `/qa:test [KEY or branch]`, or when the user asks to test a ticket, run its testing steps or instructions, or post QA evidence."
argument-hint: <ticket-key or branch> [instructions link]
---

# /qa:test — run the instructions, post the evidence

Test $ARGUMENTS. The product is the **QA evidence**: a run of the ticket's QA instructions, posted as a threaded reply to the comment that holds them or links them. The evidence numbers its tests to match the instructions one for one. When the project's memory names a reference pair of comments, the evidence follows its layout.

## A branch with no ticket

What runs is the plan `/qa:init` wrote and its two instances. The product is one evidence page in place of the comment, and the steps below hold with these changes:

- **Steps (§3).** Run every step on both instances. Stop both at the end.
- **Results (§4).** The table has a column for each instance. A step the fix is for passes only when the first instance shows the defect.
- **The page.** Commit, date, setup, results, a screenshot of each instance, the checks with their counts, and what is not covered. Beside it go the scripts that repeat the run, which hold no private path, name or token. It is published only once the user approves, on a branch of the user's fork that is separate from the fix.

## 1. Find the instructions and what they test

- The instructions are the first of: a link the user gave, a ticket comment that holds testing steps or links a page of them, the description's QA section. Read the whole thread, since a later comment can move the steps or hand the testing to someone. Record the id of the comment the evidence replies to, the one that holds or links the instructions.
- Instructions someone else wrote stay theirs: their comment or page is never edited.
- Find the PRs from the ticket's comments, or with `gh_ticket_prs.sh <KEY>`. For each one, read the diff at its current head, and record the head SHA. When the instructions name a commit other than the head, read the commits between and test the head.
- Say the mechanism to yourself: what the user does, what the code does in response, and what changed. The tests exercise that path.
- Take the instructions' list of what the environment cannot show, and add any limit it misses.

## 2. Set up what the environment lacks

Check everything each step assumes before the run, and set up what is missing.

- **Environment.** The one the instructions name. A PR environment comes from `pr_env.sh <owner/repo>#<N>`: read its `--help`, and ask the user once which options to use, since bringing one up is outward-facing and costs money. A local run follows the instructions. A clone another session is working in is switched only once that session's work is committed and pushed, and is switched back after the run.
- **Accounts and fixtures.** Your own, never the tester's or the author's: your address plus-addressed `<local>+<ticket>-<case>@<domain>`. Create them through the service the UI's controller calls, or the project's fixture script, never by inserting rows, and never reseed a fixture someone else may be testing on.
- **Shared data.** Some data is shared beyond the environment; `pr_env.sh --help` and the scripts it names state where. Change such data only with the user's approval, and only after saving its before-state in the scratchpad. Open a note to restore it (`journal.sh -n`).
- **This machine.** A step written for another machine, such as a command another OS provides, runs as its equivalent here, and the evidence says so under *How I ran it*.

## 3. Run every step

- **Code and database reads in the environment.** The way to run code there and read its database is in the `--help` of the script `pr_env.sh` names for that repository. Never write a database URL to a file.
- **API steps.** Make each call with `curl` against the environment and quote the status and the response fields in *Observed*.
- **Browser steps.** Drive them with Playwright, saving each screenshot in the folder the Playwright server is allowed to write to. Read the page with `browser_evaluate` so the evidence quotes text and `href` values exactly.
- **When a result differs from the instructions:**
  - The step is wrong, in instructions `/qa:init` wrote for the user: correct them. If no one has acted on the comment yet, edit it in place (`jira_comment.sh --edit <id> <KEY> <file.wiki>`) and rerun. Otherwise post a correction.
  - The step is wrong, in instructions someone else wrote: run the corrected step, and record the step, the correction and why under *How I ran it*.
  - The product misbehaved: decide whether the fix caused it. Read the same code on the default branch. If it is there too, the problem existed before the fix. Record it in the evidence. Do not fail the fix for it.

## 4. Post the evidence

The evidence is written with the `normative` skill: load it with the Skill tool before writing it.

Attach the screenshots first, since a comment can only embed an attachment that already exists:

```bash
jira_attach.sh <KEY> <shot>.png …
```

Then post the evidence comment as a reply to the comment §1 recorded:

```bash
jira_comment.sh --reply <instructions-id> <KEY> <file.wiki>
```

- **What was tested.** Each PR, with its SHA and the environment running it, the date and UTC time window, the fixture ids, and the invitees.
- **How I ran it.** Every place where the run departed from the instructions, with the step each departure stands in for.
- **Results table.** Columns `||Test||Expected||Observed||Result||`, with one row per step, in the same order as the instructions. *Observed* quotes the page, the response and the database; it does not paraphrase. The Result column uses `(/)` for a pass and `(x)` for a fail.
- **Screenshots.** Embed them with `!name.png|thumbnail!`.
- **Secrets.** Shorten every token to 8 characters wherever the evidence shows it, in text and in screenshots.
- **Not covered here.** What this environment cannot show, and who checks it after release.
- **Found during the run, not caused by these PRs.** List each problem with the `file:line` on the default branch.

Journal the run: the evidence comment's id, the pass/fail count, and a note for each problem that existed before the fix. Stop each local process the run started, and switch each clone back to the branch it was on. Leave a PR environment up: the PR's own lifecycle tears it down when the PR closes.
