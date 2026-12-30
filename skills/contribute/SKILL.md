---
name: contribute
description: "Contribute to an open source repository someone else maintains, by its own rules: read its guidelines, check the problem is real and new, fix it on a branch with a test that fails first, review and QA that branch, put the evidence on the user's fork, and draft the issue. Opens a pull request only when the user asks. User-invoked via `/contribute [repo or issue]`, or when the user asks to report or fix something in a public project."
argument-hint: <repo, issue URL or branch>
---

# /contribute — a change to someone else's project

Take $ARGUMENTS from a suspicion to a report its maintainers can act on. The
maintainers' written rules outrank every habit of this tooling, commit
trailers and branch names included.

## 1. Read their rules

At the current default branch, read the contributing guide, the issue and pull
request templates, the security policy, the rules written for coding agents,
and the note or doc for the feature in question. Write down, each with its
quote:

- What they merge without asking, what needs a maintainer's yes first, and
  what they close.
- What a fix must bring: the kind of test, the evidence, the platforms.
- Limits on open pull requests, and how work is claimed.
- How AI use is declared, whether a commit may carry an AI line, and what the
  author attests to in person.

These decide the route: an issue, a branch offered in an issue, a pull request,
or a private report. **A security flaw goes only through their private channel**,
never into an issue, a public fork or a commit message.

## 2. Show that it is real and new

- **New.** Search open and closed issues and pull requests in several wordings,
  by symptom and by file name, and read what last changed the file. When it is
  there already, what is new becomes a comment.
- **Reproduced.** Show it on their current default branch, in the running
  product, the way a user meets it.
- **Met in the wild.** Find a real input that causes it, such as a published
  page or file, and link it. An input made up for the purpose shows the
  mechanism, not that anyone meets it. When their rules want a person's report
  and there is none, the issue says so.

A problem that fails one of these stops here: say which, and what was found.

## 3. Fix it on a branch

- Branch from the default branch as fetched now, one topic.
- The test comes first, and its failure on their code is saved as evidence.
  When the code cannot be tested where it stands, move it unchanged, watch the
  test fail, then fix it.
- Make the smallest change that fixes the cause, in the file's own style.
- Commit as their history and rules say.

## 4. Check it as they would

Run every command their CI workflow runs, then the full test suite. A failure is
theirs only once the same command, in the same environment, fails on the
default branch too; an environment variable set for safety is the first
suspect. A check that cannot run locally is named, and runs on the fork's CI.

## 5. Review and QA the branch

- `/review:pr <branch>`: its section on a branch with no pull request.
- `/audit <branch>`: the change and the evidence for it.
- `/qa:init <branch>`, then `/qa:test <branch>`: each one's section on a branch with no ticket.

`/review:bot` applies once a pull request exists. Fix what the reviews find,
then repeat §4 on the final commit.

## 6. Publish, once approved

Load `draft` for the issue and fill in their template. It gives the cause with
a permanent link to the lines, the real input, what was not tested, and that AI
was used. It links the fix and the evidence. Take out anything private: names,
hosts, paths, tokens.

Show the whole text and ask, in one question dialog, for everything that
becomes public: the branches, the evidence, the fork's CI and the issue. Then,
in this order:

1. Push the fix branch and the evidence to the fork, and start its CI. The
   workflow's triggers and runner conditions say what a fork must set first.
2. Once CI passes, repeat the search of §2. Anything new voids the approval.
3. File the issue, and read it back.
4. Remove what was only there to run CI.

Open a pull request only when the user asks for one, their rules allow it, and
the user has read every changed line and tried the change, where the template
has the author attest to that.

## 7. After

Journal the issue, the branches and what each now waits for. A maintainer's
reply decides the next step. Keep a branch until they have merged their own
version or declined it.
