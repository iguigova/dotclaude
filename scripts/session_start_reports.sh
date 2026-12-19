#!/usr/bin/env bash
# session_start_reports.sh — SessionStart hook: show what ran while nobody was here.
#
# Usage:
#   session_start_reports.sh              # reads the hook payload on stdin
#   session_start_reports.sh --help
#   session_start_reports.sh --self-test
#
# The harness puts what this prints into the session's context. It prints, whole,
# each report an unattended run left in the project's .claude/:
#   memory_check.last  the facts the nightly check deleted, whose text survives
#                      only there and in the journal
#   session_end.last   what the SessionEnd hook's unattended /notes placed, left
#                      open and committed
#   git_sweep.last     the daily git sweep's verdict on every branch, stash and
#                      worktree, and its exit status; a record with no `run
#                      finished` line is a run that was killed. While a sweep
#                      holds session_end_sweep.sh's lock it is still writing
#                      the record, which then waits for the next session start
# and then moves each to ~/.claude/state/last/<project>/, so each is shown once.
# Their writers add to an unread report rather than replace it.
#
# It also prints four reports of current state, which their writers remove
# once nothing is left to report, so each is shown while it exists and never
# moved:
#   ~/.claude/memory_check.last  the stores the nightly check skipped or failed
#                      on and the facts it left unchecked, each since the night
#                      it was first left so
#   ~/.claude/stray_sweep.last   what this user left running or lying around on
#                      the machine, as the stray sweep last found it: once a
#                      day, and after each session's Claude Code process exits
#   ~/.claude/ask_rate.last      a rise in how often the user takes the
#                      recommended option on judgment calls, as the daily
#                      sweep's ask_rate.py last measured it
#   ~/.claude/machine_backup.last  each step of the machine's backup that was
#                      skipped or failed in its last run, and the downloads
#                      that wait for the user
#
# A backup whose last full run is over BACKUP_DAYS days old is said too, since
# a run that never starts writes no report.
#
# The project is the one the payload's cwd lies in (project_file.sh --root),
# found by its history. It exits 0 on every path, since a session starts
# whether or not a report is readable, and prints nothing for an unattended run
# (CLAUDE_TOOLING_UNATTENDED), which is nobody's session.
# SESSION_START_LAST_STATE names another folder for the moved reports, and
# SESSION_START_LAST_GLOBAL, SESSION_START_LAST_STRAYS, SESSION_START_LAST_ASKS
# and SESSION_START_LAST_BACKUP the other four; SESSION_START_BACKUP_RAN names
# the file a full backup run touches.
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=journal_lib.sh
. "$SELF_DIR/journal_lib.sh"
REPORTS=(memory_check.last session_end.last git_sweep.last)
STATE="${SESSION_START_LAST_STATE:-$HOME/.claude/state/last}"
GLOBAL="${SESSION_START_LAST_GLOBAL:-$HOME/.claude/memory_check.last}"
STRAYS="${SESSION_START_LAST_STRAYS:-$HOME/.claude/stray_sweep.last}"
ASKS="${SESSION_START_LAST_ASKS:-$HOME/.claude/ask_rate.last}"
BACKUP="${SESSION_START_LAST_BACKUP:-$HOME/.claude/machine_backup.last}"
BACKUP_RAN="${SESSION_START_BACKUP_RAN:-$HOME/.claude/state/machine_backup.ran}"
BACKUP_DAYS=3
# The lock session_end_sweep.sh holds for a sweep's whole run, named by its own variable.
SWEEP_LOCK="${SESSION_END_SWEEP_STATE:-$HOME/.claude/state}/git_sweep.lock"
HEADING="What ran while nobody was here. Tell the user what each report says before other work."

show() { printf '== %s%s ==\n%s\n\n' "$1" "$2" "$(<"$1")"; }  # <file> <note>

# project_reports <claude-dir> — show each report there, then move it aside.
# A sweep writes git_sweep.last for as long as it runs, so that one waits while
# a sweep holds the lock.
project_reports() {
  local dir=$1 aside="$STATE/${1//\//_}" name
  for name in "${REPORTS[@]}"; do
    [[ -s "$dir/$name" ]] || continue
    if [[ "$name" == git_sweep.last ]] && ! sweep_idle; then
      printf '== %s ==\na git sweep is writing it now; it is shown at the next session start\n\n' "$dir/$name"
      continue
    fi
    show "$dir/$name" ""
    mkdir -p "$aside" && mv -f -- "$dir/$name" "$aside/$name"
  done
}

# sweep_idle — true when no sweep runs, holding the sweep's lock on fd 8 until
# the hook exits, so none starts writing while the report is shown and moved. A
# lock that cannot be opened means no sweep ever ran here.
sweep_idle() {
  { exec 8>"$SWEEP_LOCK"; } 2>/dev/null || return 0
  flock -n 8
}

# late_backup — say so when the last full backup run is over BACKUP_DAYS days old.
late_backup() {
  local late
  late=$(find "$BACKUP_RAN" -mmin +$((BACKUP_DAYS * 1440)) -printf '%TF' 2>/dev/null)
  [[ -z "$late" ]] || printf '== machine_backup ==\nthe last full backup ran on %s, over %s days ago: run /backup\n\n' "$late" "$BACKUP_DAYS"
}

# reports — every report for the project at $PWD, then the four of current state.
reports() {
  local hist
  hist=$(journal_hist session_start_reports.sh 2>/dev/null) && project_reports "$(dirname "$hist")"
  [[ -s "$GLOBAL" ]] && show "$GLOBAL" " (the nightly check's current state, shown until it clears)"
  [[ -s "$STRAYS" ]] && show "$STRAYS" " (the stray sweep's last finding, shown until it clears)"
  [[ -s "$ASKS" ]] && show "$ASKS" " (the recommended-option rate's last finding, shown until it clears)"
  [[ -s "$BACKUP" ]] && show "$BACKUP" " (the machine backup's last run, shown until a run is clean)"
  late_backup
}

# main — the reports under one heading, or nothing at all. Its status is
# never read: the hook exits 0 whatever happened.
main() {
  local payload cwd out
  [[ -n "${CLAUDE_TOOLING_UNATTENDED:-}" ]] && return
  payload=$(timeout 2 cat 2>/dev/null)
  cwd=$(jq -r '.cwd // empty' <<<"$payload" 2>/dev/null)
  [[ -d "$cwd" ]] && { cd "$cwd" || return; }
  out=$(reports)
  [[ -n "$out" ]] && printf '%s\n\n%s\n' "$HEADING" "$out"
}

self_test() {
  # shellcheck source=tap.sh
  . "$SELF_DIR/tap.sh"
  local fx out self="$SELF_DIR/session_start_reports.sh"
  fx=$(mktemp -d); trap 'rm -rf "$fx"' RETURN
  unset CLAUDE_TOOLING_UNATTENDED JOURNAL_HIST
  # A cwd that is gone leaves the hook where it was started: start it in the
  # fixture, so no case can reach a real project's reports.
  cd "$fx" || return 1
  mkdir -p "$fx/p/.claude" "$fx/p/sub" "$fx/q/.claude"; tap_project "$fx/p"; tap_project "$fx/q"
  : > "$fx/p/.claude/session_history.md"; : > "$fx/q/.claude/session_history.md"
  printf 'deleted x\n' > "$fx/p/.claude/memory_check.last"
  printf 'git_sweep 2026: p\nrun finished rc=0\n' > "$fx/p/.claude/git_sweep.last"
  : > "$fx/p/.claude/session_end.last"
  printf 'skipped store y\n' > "$fx/global"
  fixed() {  # [<env>…] — the hook, reading only the fixture's reports; the payload is stdin
    env SESSION_START_LAST_STATE="$fx/state" SESSION_START_LAST_GLOBAL="$fx/global" \
      SESSION_START_LAST_STRAYS="$fx/strays" SESSION_START_LAST_ASKS="$fx/asks" \
      SESSION_START_LAST_BACKUP="$fx/backup" SESSION_START_BACKUP_RAN="$fx/ran" \
      SESSION_END_SWEEP_STATE="$fx/sweep" "$@" "$self"
  }
  hook() {  # <cwd> [<env>…] — the hook, as the harness invokes it
    local cwd=$1; shift
    printf '{"cwd":"%s","source":"startup"}' "$cwd" | fixed "$@"
  }

  out=$(hook "$fx/p/sub")
  tap_is "the heading comes first, telling the session to report" "${out%%$'\n'*}" "$HEADING"
  tap_is "each report is shown whole, under its path" \
    "$(grep -c "^== $fx/p/.claude/memory_check.last ==$" <<<"$out") $(grep -c '^deleted x$' <<<"$out") $(grep -c '^run finished rc=0$' <<<"$out")" "1 1 1"
  tap_is "an empty report is not shown" "$(grep -c 'session_end.last' <<<"$out")" 0
  tap_is "the global report is shown as the checker's current state" \
    "$(grep -c "^== $fx/global (the nightly check's current state" <<<"$out") $(grep -c '^skipped store y$' <<<"$out")" "1 1"
  tap_is "a shown report is moved aside, and the global one stays" \
    "$([[ ! -e "$fx/p/.claude/memory_check.last" && -s "$fx/state/${fx//\//_}_p_.claude/memory_check.last" && -s "$fx/global" ]] && echo moved)" moved
  tap_is "so the next start shows only the global one" "$(hook "$fx/p" | grep -c '^== ')" 1
  rm "$fx/global"
  printf 'orphan 7\n' > "$fx/strays"
  tap_is "the stray report is shown as the sweep's last finding, and stays" \
    "$(hook "$fx/p" | grep -c -e "^== $fx/strays (the stray sweep's last finding" -e '^orphan 7$') $([[ -s "$fx/strays" ]] && echo kept)" "2 kept"
  rm "$fx/strays"
  printf 'judgment risen\n' > "$fx/asks"
  tap_is "the rate report is shown as its last finding, and stays" \
    "$(hook "$fx/p" | grep -c -e "^== $fx/asks (the recommended-option rate's last finding" -e '^judgment risen$') $([[ -s "$fx/asks" ]] && echo kept)" "2 kept"
  rm "$fx/asks"
  printf 'skipped pictures\n' > "$fx/backup"
  tap_is "the backup's report is shown as its last run, and stays" \
    "$(hook "$fx/p" | grep -c -e "^== $fx/backup (the machine backup's last run" -e '^skipped pictures$') $([[ -s "$fx/backup" ]] && echo kept)" "2 kept"
  rm "$fx/backup"
  touch -d '-4310 minutes' "$fx/ran"
  tap_is "a backup run within three days says nothing" "$(hook "$fx/p")" ""
  touch -d '-4330 minutes' "$fx/ran"
  tap_is "one over three days old is said" "$(hook "$fx/p" | grep -c 'over 3 days ago: run /backup')" 1
  rm "$fx/ran"
  tap_is "with nothing to show it prints nothing" "$(hook "$fx/p")" ""
  printf 'deleted z\n' > "$fx/q/.claude/memory_check.last"
  tap_is "an unattended run's start prints nothing and moves nothing" \
    "$(hook "$fx/q" CLAUDE_TOOLING_UNATTENDED=1)$([[ -s "$fx/q/.claude/memory_check.last" ]] && echo kept)" kept
  tap_is "a folder in no project, or a cwd that is gone, prints nothing and exits 0" \
    "$(hook /; echo "rc=$?")$(hook "$fx/gone"; echo "rc=$?")" "rc=0rc=0"
  tap_is "a payload that is not JSON exits 0" "$(printf 'nope' | fixed; echo "rc=$?")" "rc=0"

  # A sweep holds its lock for its whole run, writing the report as it goes.
  printf 'git_sweep 2026: p run started\n' > "$fx/p/.claude/git_sweep.last"
  mkdir -p "$fx/sweep"
  out=$(flock "$fx/sweep/git_sweep.lock" env fx="$fx" self="$self" bash -c "$(declare -f hook fixed); hook \"\$fx/p\"")
  tap_is "a report a running sweep is writing stays where it is, and says it waits" \
    "$(grep -c 'a git sweep is writing it now' <<<"$out") $(grep -c 'run started' <<<"$out") $([[ -s "$fx/p/.claude/git_sweep.last" ]] && echo kept)" \
    "1 0 kept"
  tap_is "once the sweep ends it is shown and moved" \
    "$(hook "$fx/p" | grep -c 'run started') $([[ -e "$fx/p/.claude/git_sweep.last" ]] && echo kept || echo moved)" "1 moved"
  tap_is "--help prints the header" "$("$self" --help | head -1)" \
    "session_start_reports.sh — SessionStart hook: show what ran while nobody was here."
}

[[ "${1:-}" == --self-test ]] && { self_test; tap_end; }
main
exit 0
