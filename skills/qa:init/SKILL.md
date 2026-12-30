---
name: qa:init
description: "Prepare a fix for QA: read its PRs, bring up the PR environment, seed the tester's fixtures, and post QA instructions on the Jira ticket. A branch with no ticket gets two side-by-side instances and a test plan. It stops once the instructions are posted; `/qa:test` runs them. User-invoked via `/qa:init [KEY or branch]`, or when the user asks to prepare a ticket or a branch for QA, or for testing instructions."
argument-hint: <ticket-key or branch> [PR refs]
---

# /qa:init — prepare QA

Prepare $ARGUMENTS for QA. The product is one comment on the ticket, the **QA instructions**, written for the QA tester. The project's memory names the tester, their pronouns, their account id and their address; mention them as `[~accountid:<id>]`. When the project's memory names a reference pair of comments, the instructions follow its layout.

The skill ends once the instructions are posted. `/qa:test` runs them and posts the evidence as a threaded reply.

## A branch with no ticket

The product is a test plan and two running instances, and the steps below hold with these changes:

- **Environment (§2).** Run two instances of the product side by side, one built from the merge base and one from the branch, each with its own empty data folder and no access to real accounts. Stand in for an outside service at its network boundary only, so everything after it is the product's own code. Leave both running for `/qa:test`.
- **Steps (§3).** Cover what the change fixes, what already worked, and what must still be refused. At least one input is a real one, found in public, not made for the test. The plan is a file in the scratchpad, in the shape §3 gives the tests, and it is posted nowhere.

## 1. Read what is being tested

- Find the PRs from the ticket's comments, or with `gh_ticket_prs.sh <KEY>`. For each one, read the diff at its current head, not the version you remember. A PR can move while you work: another session may push review fixes. Record each head SHA now, and read the commit bodies of anything newer.
- Say the mechanism to yourself: what the user does, what the code does in response, and what changed. The tests exercise that path. They do not exercise the diff line by line.
- List what the environment **cannot** show before writing any step: a branch that only splits in production, a second region the environment does not run. A limit like that goes under *Notes* in the instructions, together with who checks it after release.

## 2. Bring up the environment

```bash
pr_env.sh <owner/repo>#<N> [options]
```

Read its `--help` first: it names each repository's environment, the options each takes, and what each costs. Bringing one up is outward-facing and costs money, so ask the user once which options to use. It exits 0 only once the environment runs the PR's head commit; a branch that moves after this step means running it again.

Some data is shared beyond the environment; `pr_env.sh --help` and the scripts it names state where. Change such data only with the user's approval, and only after saving its before-state in the scratchpad. Open a note to restore it (`journal.sh -n`), and name the change under *Notes* in the instructions.

## 3. Write the instructions and post them

The instructions are written with the `normative` skill: load it with the Skill tool before writing them.

- **What changed.** Explain the mechanism in the tester's words, then give one bullet per behaviour change.
- **Where.** The URLs `pr_env.sh` printed. Say plainly what the environment writes to beyond itself and where its email lands, as its `--help` states.
- **Setup.** A fixture the tester can reach from the UI, or for an API-only change, through the calls the tests make. Create it through the service the UI's controller calls, or the project's fixture script, never by inserting rows, and never reseed a fixture someone else may be testing on. Check it is live: a soft-deleted row is invisible in the UI. Invitees use synthetic addresses, the tester's own address plus-addressed `<local>+<ticket>-<case>@<domain>`, one per test group.
- **Tests.** Group them with letters (A, B, C…) and number the steps. Each step reads `action → expected result`, and the expected result says what the tester will see: on screen, or for an API call, the status and the response fields.
- **Notes.** What this environment cannot show, and any known quirk that the tester should not fail the test for.

Post the comment:

```bash
jira_comment.sh <KEY> <file.wiki>
```

Journal the instructions comment's id: `/qa:test` posts its evidence as a reply to it. Leave the environment up. The PR's own lifecycle tears it down when the PR closes.
