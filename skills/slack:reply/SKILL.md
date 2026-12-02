---
name: slack:reply
description: "Answer a question asked in a Slack thread — usually a product or support question about how a setting behaves — from the code on the default branch and live production data. The full answer is a comment on the thread's ticket and the thread gets a short summary linking it, both posted after one confirmation. User-invoked via `/slack:reply [permalink]`, or when the user hands over a Slack thread link and asks for help answering it."
argument-hint: <slack-permalink>
---

# /slack:reply — answer a Slack thread from code and data

Answer the thread at $ARGUMENTS.

An answer says what to do, then how the thing works. Every claim in it traces to code on the default branch, a production measurement or a file the asker attached, matched against them. When the thread belongs to a ticket, the full answer is a comment on the ticket and the thread gets a short summary that links to it. A thread with no ticket gets the full answer as its reply. Nothing is posted until the user approves the text.

## 1. Read the thread

Load the `draft` skill, then read the thread as it says, with `slack_thread.py`, then open every file it names with Read.

Find the thread's ticket: the key the card carries, else a `jira-search.sh` on the card's summary, and the delivery ticket when a support ticket links to one.

Write down the question as the asker put it, and the setting, screen or customer it is about. A screenshot shows how the asker configured something. It is their claim, not a fact: what it shows is confirmed in §3 or is reported as unconfirmed.

## 2. Read the code that decides it

The question names a UI label. The code names a column. Find the column first, then every place that reads it.

- Bring the repo current: `"$(~/.claude/scripts/project_file.sh --script dev_setup.sh)" <repo>`. If the branch it reports is behind, read `origin/<default>` with `git show origin/<default>:<path>` and `git grep <pattern> origin/<default>`, not the checkout.
- Go from the label to the column: grep the locale files for the label's text, then the view or serializer that uses the key.
- Find every reader of the column: `git grep -n <column> origin/<default>`, plus a grep across the project's other repositories. The answer often depends on one reader the asker never sees.
- Trace the flow the question is about end to end, such as how a recurring plan creates its records. Name the method where the setting is read or ignored.
- Find the specs that cover the asker's case. A spec that sets up their exact configuration is the strongest code evidence there is.
- Read the ticket that added the setting (`git log -S<column> --reverse origin/<default>`, then the ticket key in the commit) to learn what it was meant to do.

Cite `file:line` at the commit you read.

## 3. Measure it in production

Production SQL runs through the project's `prod_sql.sh` verb: SQL in, rows out, read-only. Its `--help` states its scopes and what the database holds that its models do not say; read it first. A project without the verb stops here, and the answer says what went unmeasured. Ask the user once to allow it, then run:

```bash
"$(~/.claude/scripts/project_file.sh --script prod_sql.sh)" <scratchpad>/q.sql > <scratchpad>/q.txt
```

Find the asker's records and check that they are set up as the screenshot shows. Then look at what the system actually did with them, for example the records a setting produced in the last 30 days, grouped by the field the question is about.

Measure the scale over everything the same code path covers, such as every office, zone or plan of the customer, not only the asker's: the asker's own record is one case, and the scope next to it may be worse.

Every count in the answer carries its query and the date it was run. A question you cannot yet explain is traced further, by a query or a code path, before the reply is written. Only what stays out of reach is reported as untraced, and never guessed at.

## 4. Write the ticket comment

With a ticket, write its comment first, with the `draft` skill, to `<scratchpad>/comment.wiki`. It holds the full answer as a mechanism with its evidence (`file:line`, each count with its date), the scale, a numbered recommendation and a list of what is not traced. The description stays as it is.

The recommendation says whether the defect needs a quick fix on this ticket, and by when: before the next run of the job that triggers it. It names each finding that needs a ticket of its own, a feature request or a separate defect, which is created through the project's ticket helper in the Definition of Ready's shape and linked from the comment. A finding that gets no ticket says why.

## 5. Write the thread reply

Write the reply with `draft`, to `<scratchpad>/reply.md`. With a ticket it is about three sentences in the asker's words: the cause, who is affected in one clause, and where the fix stands, ending on `{{comment_url}}` as the link to the ticket comment. The counts, tables and per-person detail stay in the comment, and it opens on its answer, not on "I looked into this". When the comment is waiting on someone who has not been asked, such as a ticket with no owner and a deadline, the reply ends on one line that asks that person, tagged, and nobody else. Without a ticket it holds the full answer. The asker knows the product, not the code: when the setting they asked about is not the one that matters, the reply says what it does instead. `file:line`, SQL and internal ids stay in the comment and the terminal, never in the reply.

## 6. Confirm, then post

A claim about the present (today, now, currently, every) rests on a measurement of the last few hours, and is measured again just before posting: a figure aggregated over earlier days describes those days. Show the comment, each new ticket and the reply beside the evidence for each claim, and confirm as `draft`'s "Check, then post" says.

With a ticket, one script posts both, the comment first because the reply needs its link, and refuses a reply with no link:

```bash
"$(~/.claude/scripts/project_file.sh --script thread_answer.sh)" <ticket> <scratchpad>/comment.wiki <channel> <scratchpad>/reply.md --thread <thread-ts>
```

A correction replaces what is posted, with `--edit-comment <id> --edit-reply <ts>` in place of `--thread`, so the thread never holds the answer twice. Without a ticket the reply goes alone with `slack_post.py post <channel> <scratchpad>/reply.md --thread <thread-ts>`.

## 7. Close

- Journal it: `"$(~/.claude/scripts/project_file.sh --script journal.sh)" -t "<TICKET> <topic>" -b "<the answer>" -b "<the evidence>" -b "<the comment's and the reply's links>"`. A finding that needs work, such as a defect the trace turned up, is a note (`-n`), and becomes a ticket through `/notes`.
- Name the session: tell the user to run `/rename <title>`, with the journal entry's title word for word, ticket key first (`ABC-123 <topic>`), so the two match. `/rename` is a built-in command and only the user can run it.
- The ticket in the title is the one from §1. A thread with no ticket takes the customer's name in its place.
- Say it is a safe point to `/compact`: the answer, its evidence and the links are in the journal.
