---
name: draft
description: Write an update for people to read — a ticket comment or description, a wiki page section, a PR comment, a chat post. Use before posting or editing one, and when asked for an update or summary. Triggered by `/draft` or the bare word "draft".
argument-hint: "[where it goes — ticket key, page id, PR or channel]"
---

# Draft

The reader was not in the session. They scan for the one thing they
need: the answer, a decision, their next step.

The text goes out as the user, so it says only what the user stands
behind. A step it promises, a task it hands someone and a recommendation
it makes are ones the user chose in this session, put to them in the
question dialog before the text is written. "We" is only a team the
user speaks for.

## Understand the need first

Read the destination as it stands now: the whole thread, the ticket's
latest comments and its status. The draft joins that conversation. When
someone else was asked to answer, or has answered already, the opening
clause says how this reply relates to that ("I also looked —"). Match
the structure and length of the author's own recent posts in that
medium.

Then work out what the asker needs, before drafting an answer:

- Who they are, and what their role asks of them at this stage of the
  work.
- What else they said on the same subject, in this place and in any
  other thread they are part of, and in what order.
- The need behind the words. A question about a step is often about the
  outcome the step serves.

When the words allow more than one need, do not answer the one you
assumed. Ask which they mean, and offer each plausible reading as a
choice they can pick.

A reply answers what the asker asked and the need behind it, and
nothing beyond that. What the work turned up for the team, such as an
internal ticket, a gap in logging or an offer to do more, stays out of
it unless the user picks it for the reply in the question dialog.

## Claims first

Before any text, list each fact the draft will state, with the output
or link that shows it beside it: a query result, a `file:line`, a
message, a ticket. Write only from that list. A fact with nothing
beside it is measured first, or left out. A link the reader needs
(a ticket, a comment) is on the list, so it is in the text.

## Team update voice

Read `~/.claude/voices/team-update.md` before writing, and write in it.

## Markup

Each medium has a writer, and the writer owns the markup. Write what
its `--help` says it takes, and never call the medium's API by hand.
Slack's writer is
`slack_post.py`. A ticket
or wiki writer is the project's own helper.

A reply or an edit to a Slack post starts by reading its thread with
`slack_thread.py`, whose
`--help` states what it writes.

## Check, then post

Before showing the draft, read it once against the Team update voice.
Then strike each sentence in turn. If the draft still gives the
reader what the request asked for without it, the sentence goes. Check
that no two bullets contradict, and that nothing the reader already has
is repeated.

Then run the `voice` skill on the text. Its brief opens
`Voice: team-update`, then the text, then what the reader has just read:
the thread's last messages, or the ticket's latest comments, as they
are, never a summary of what they ask. The brief holds those and nothing
else: a note on what the author kept or struck on purpose answers the
check before it runs. Rewrite each passage it returns so it sounds
right and still says what it said, and run it again on the final
wording, a wording the user changes included. A text written only for
this chat skips it.

Then check every number, name, date and link against its source, and
check them again after the last edit: an edit can make a checked
sentence false, and a moved sentence can lose the scope it was true in.

With no destination, the draft is the chat reply and nothing is posted.
Otherwise:

1. Tell the user the answer first, as the credo's Answer asks: what
   was found, how it works and what stays unknown. Then show each text
   whole in the message, block-quoted, apart from the facts gathered
   for it. Pointing at a file or at a tool's output is not showing it.
2. Once it is approved, read the destination again. Anything new since
   the draft was written (a message, an answer, a status change) voids
   the approval. Do not post. Show what arrived and how it changes the
   draft.
3. Post it through the medium's writer.
4. Read the posted message back and confirm it rendered as intended,
   unless the writer does this itself.

Edit an earlier version in place rather than adding a second one.
