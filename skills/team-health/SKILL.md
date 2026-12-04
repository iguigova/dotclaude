---
name: team-health
description: "Measure how a team's work flows over a run of months, quarters or N-day periods — delivery, work mix, review, quality, chat activity and tone, documentation — from the tracker, the code host, the chat and the wiki, and publish the numbers as one page. Use when asked how the team is doing over time, to compare periods, or to put evidence behind a claim about a team's work. Triggered by `/team-health`."
argument-hint: "[month|quarter|<N>d] [count] [end date] — e.g. quarter 4, or 38d 4 2026-11-29"
---

# Team health

The numbers come from scripts, never from a hand count. The reading of
them, and what they cannot see, is the work of this skill.

## 1. Scope

- **Periods.** Take the period, the count and the end day from the
  argument. Ask, in one question dialog, only for what the request
  leaves open.
- **Groups.** A comparison between groups of people, such as management
  and everyone else, needs a groups file in the shape
  `team_metrics.py --help` states. It names people, so it lives in the
  session's scratchpad, never in a repository. Build it from the ids the
  data shows, and confirm who is in which group with the user.

## 2. Collect and measure

1. `"$(~/.claude/scripts/project_file.sh --script team_metrics_fetch.py)" <scratch>/data --from <start> --to <end>`.
   It runs for minutes, so run it in the background.
2. `"$(~/.claude/scripts/project_file.sh --script team_sentiment_sample.py)" <scratch>/data …`
   with the same periods.
   Exclude any group whose tone is not the question.
3. **Label blind.** Hand the blind file to a fresh agent, never the key.
   Tell it the labels and the pressure flag the sampler's `--help`
   states, and that a routine "thanks" or a neutral bug report is `neu`.
   It labels by judgment, line by line, never by keyword. Spot-check a
   dozen of its labels yourself before you join them.
4. `"$(~/.claude/scripts/project_file.sh --script team_metrics.py)"` over `<scratch>/data`, with the periods and groups
   from §1, into `<scratch>/metrics.json`; its `--help` states the flags.

## 3. Read before you write

A count is a finding only once you know what it is made of.

- **Batches.** A large count, such as bugs filed or tickets closed, can
  be one person's sweep or one bulk close. The JSON already sets bulk
  sweeps apart; read the titles of anything else that jumps before
  calling it a trend.
- **Feeds.** One alert or bot can dominate a channel. Bots are left out,
  but a person relaying alerts is not.
- **Confounders.** Departures, hires, holidays, launches, freezes and
  outages explain swings. Say which period each falls in.
- **Noise.** A difference of a few in a sample of 200 is noise. So is a
  rate built on a handful.
- **Dates.** Compute every date and epoch with a command. Never type one
  by hand.
- **Never DMs.** Private messages are not evidence, even when a token can
  read them.

## 4. Publish

1. Write the notes as plain text, in the user's voice: the verdict first,
   then each claim with its number and period, then what the data cannot
   see. Meetings, 1:1s and how people feel are invisible to it, and only
   a survey measures the last.
2. `"$(~/.claude/scripts/project_file.sh --script team_metrics_page.py)" <scratch>/metrics.json --title "<two to four words>" --notes <notes> --out <scratch>/team-health.html`,
   then publish that file as a private artifact.
3. Run `/audit` on the page before handing it over.
