# Backup and recovery

How this tooling, and the machine it runs on, is backed up and brought back.
`scripts/machine_backup.py --help` states the commands,
`scripts/backup_setup_lib.py --help` the tables they read.

## What holds what

| Copy | Holds |
|---|---|
| The public `dotclaude` repo | The shared tooling: rules, guidelines, skills, scripts, settings, shell functions and key bindings. |
| A private repo for `~/.claude` | The same, with its history and its memory facts. |
| A private repo per project layer | The project's `.claude/`: its values, verbs, journal and memory. |
| A private `backup` repo, branch `main` | The setup: the manifest, the skip list, the filing rules and the values. Its README names this machine's places. |
| The same repo, branch `data` | The small files nothing else holds: keys, logins, secrets, browser profiles, dotfiles, and lists of what was installed. |
| Another PC | The large folders, and every session compressed. |

The public repo alone restores the tooling, not its owner's use of it. It
holds no login, memory, journal, session, project layer, secret or MCP server.

The secrets on the `data` branch are not encrypted. Whoever can read that
repository can read them, so a push is refused unless GitHub says the
repository is private. A secret that leaks is changed, not only deleted.

## A run

`machine_backup.py run` files the downloads folder, runs each step of the
manifest, then expires old sessions. A systemd user timer starts it every day
and catches up a missed day; `/backup`, or the command itself, starts it at any
time, with the steps to run named after it.

Each step ends `ok`, `skipped` or `failed`, and the next one runs whatever
happened. A locked volume or a PC that is off skips only the steps that need
it, and what they backed up before stays. The next session shows each step
that was not ok, and says so when the last full run is over three days old.

A file damaged here replaces its good copy at the next run, since no copy but
a repository keeps a history.

## Change what is backed up

| To | Do |
|---|---|
| Add a folder, a file or a command's output | Add a line to `manifest.tsv`. |
| Leave a path out | Add it to `skip.tsv` with the reason. |
| File a kind of download | Add a line to `filing.tsv`; the first match decides. |
| Change a time, an age or a place | Edit the value in the setup's `.claude/`. |
| Back up a new kind of thing | Add its handler to `machine_backup.py`. |

`machine_backup.py show` prints the whole setup, and every repository whose
work is on this machine alone and that neither list names.

## Recover

On a new Linux machine:

1. **Sign in to GitHub.** Install `git`, `gh`, `jq`, `zstd`, `python3` and
   `curl`, then run `gh auth login` and `gh auth setup-git`. With two-factor
   login and no phone, this takes a recovery code kept on paper.
2. **Bring the tooling back.** Clone the private repo to `~/.claude`, or the
   public one when the private one is gone.
3. **Bring the setup back.** Clone the `backup` repo to the folder its README
   names, and write that folder's path to `~/.config/machine_backup/setup`.
   When that folder sits inside another repository, clone the outer one first.
4. **Restore the small files** into an empty folder, one item at a time, with
   `machine_backup.py restore <item> <folder>`, then move each into place.
   Start with the SSH keys. Put the desktop keyring back before the browser
   first starts, since Chrome's saved passwords are opened by a key it holds.
5. **Restore the large folders** the same way. The PC answers only the
   backup's own key, which the SSH item holds.
6. **Clone each project** and its repositories, with `clones.sh --sync` in a
   project that lists them, and link its sessions with `project_init.sh`.
7. **Start the scheduled runs:** `memory_schedule.sh install` and
   `machine_backup.py install <setup>`.
8. **Join a project's own account** with `claude_account.sh sync <dir>`, and
   sign in to Claude Code in each account.
9. **Check it:** with the tools `README.md` names under "Use it" installed,
   `selftest.sh` passes, and `machine_backup.py show` lists nothing under
   repositories on this machine alone.

`restore` writes only into an empty folder, so it never replaces a file. Globs
after the folder bring back a part: `restore pictures ~/back '202607__'`.
