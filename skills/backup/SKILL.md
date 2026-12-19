---
name: backup
description: "Back up this machine now, or the steps named, then take up what the run left: a place for each download no rule files, and each step that was skipped or failed. Also answers what is backed up, where, and what is left out, and adds, drops or restores an item. Triggered by `/backup`, and when the user asks to run, check, change or restore the machine's backup."
argument-hint: "[step… | show | restore <item>]   (default: every step)"
---

# /backup

`machine_backup.py --help` states the commands and the steps;
`architecture/recovery.md` in `~/.claude` states what holds what, and how to
recover a machine.

## Run

1. `machine_backup.py run [step…]` in the background, its output to a file in
   the scratchpad: the first send of a large folder takes over an hour.
2. Report one line per step: its state, and what it sent or why it did not.

A question about the setup is answered from `machine_backup.py show`, and
nothing runs.

## Place the waiting downloads

Each file named after `wait for a rule` needs the user. Read enough of it to
say what it is, then propose, in one table, for every file:

- **move**: a paper to `~/Documents/Archived/{year}`, a photo or video to
  `~/Pictures/{month}__`, a work file to the work project's `docs`
- **delete**: an installer, a duplicate, a generated page
- **leave**: it stays in Downloads, named again at each run

Name every file to delete: no copy of it exists anywhere. Ask once, then do what
was approved and nothing more. A secret among them goes to the
`<project>/.secrets/` it belongs to, never to `Documents`.

For a kind of file that will come again, propose a line for `filing.tsv` too.
A rule that deletes runs unattended, so it matches that kind and nothing else:
test it against every name in the folders it could file into.

## Take up a step that is not ok

- **skipped**: name what it needs, such as the locked volume or the PC that is
  off. Once the user says it is there, run that step again.
- **failed**: find the cause before running it again. A push refused because a
  repository is not private is told to the user at once, with the repository.

## Change the setup

Edit the tables in the setup folder `machine_backup.py show` names first, run
`show` again to prove the change, and commit it there. Adding a folder is a
line of `manifest.tsv`. Dropping an item leaves the copy already made; say
where it is, and delete it only when asked.

## Restore

`machine_backup.py restore <item> <folder> [glob…]` writes only into an empty
folder. Restore beside the original, show what differs, and let the user
choose before anything is replaced.
