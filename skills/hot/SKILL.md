---
name: hot
description: "Show this computer's heat, CPU and memory usage, and find out why it is hot, loud or slow: which process is spinning, using the CPU or holding the memory; then, once approved, stop that process and prove it helped. Triggered by `/hot`, and when the user asks why the computer or laptop is hot or slow, why its fans are loud, what is using the CPU or the memory, or whether something is stuck or spinning on this machine."
argument-hint: "[seconds to watch]   (default: 10)"
---

# /hot

`machine_heat.py --help` states what it reads and what makes each finding.

## Look

1. Run `machine_heat.py`, with `--seconds <n>` when the user gave a length.
2. Give three lines, always: **heat**, **CPU** and **memory**, each with its
   reading and the process that accounts for most of it.
   When **unnamed** is more than the busiest process uses, say how much
   CPU has no name yet, and run it a few times with `--seconds 2`: fewer
   processes end within a short watch.
3. Then the cause of each finding: the process, how long it has run and what
   started it.

Nothing found is an answer too: say the readings are normal. If
the user still feels heat or hears the fans, watch again for 60 seconds, since
a burst can fall outside a short watch.

## Explain a busy process

A finding says a process is busy, not that it is stuck. Before calling it
stuck, find what it is for:

- what started it, and whether that is still there and waiting for it
- whether it is a job someone wants: a build, a test run, a backup, another
  Claude session's work
- whether it is getting anywhere, from its output, its log or its open files

Say which of these was checked and what is still a guess. A cause that was not
seen is named as likely, never as fact.

## Stop it

Never stop a process unasked. Ask through the question dialog, naming its pid
and command, and what is lost if it ends.

Once approved, check that the pid still runs that command, then end it with a
plain `kill <pid>`. One that ignores it is a second question, before `kill -9`.

Then run `machine_heat.py` again and give the temperature before and after. If
it did not fall, that process was not the cause: say so, and look again. Check
that it did not come back, and say what would start it again.

## The other findings

- **hot** or **throttle** with nothing spinning: a burst, or many small loads
  together. Watch for 60 seconds before naming a cause.
- **fan**: a fan that stays at 0 rpm on a hot CPU is a hardware fault until
  shown otherwise. Tell the user first, before any process, and advise against
  heavy work until it is checked.
- **memory**: a machine short of memory swaps, which is slow more than hot. A
  browser or an editor runs as many processes, so add up one program's lines
  before naming the largest, and say the sum counts shared memory twice.
