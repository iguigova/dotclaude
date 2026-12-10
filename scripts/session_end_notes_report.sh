#!/usr/bin/env bash
# Record what an unattended SessionEnd run did, for the next session to read.
#
# Usage:
#   session_end_notes_report.sh --session SID --rc N --after N --dir DIR \
#                         [--open ID]… [--commit "<one line>"]… \
#                         [--left "<one line>"]… [--log PATH] [--dry-run]
#   session_end_notes_report.sh --self-test
#
# The record is added to DIR/.claude/session_end.last, which the next session
# start shows and moves aside, so a run's record waits, beside any later run's,
# until a session has read it. It holds every note with its whole text, every
# commit and every path left uncommitted. --dry-run prints it instead of
# writing it.
#
# --open names each of the session's notes that was open when the run started,
# and only those can be the run's placements. A note another session closed
# while this one was alive is placed, but not by the run.
#
# Recording never fails the run. A run that placed work and could not say so
# still placed the work; an exit code here would turn a reporting problem into a
# lost one.
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=flag_lib.sh
. "$SCRIPTS_DIR/flag_lib.sh" || exit 1
# shellcheck source=journal_lib.sh
. "$SCRIPTS_DIR/journal_lib.sh"

SESSION="" ; RC="" ; AFTER="" ; DIR="" ; DRY=0
LOG="${SESSION_END_LOG:-$HOME/.claude/logs/session_end.log}"
OPEN=() ; COMMITS=() ; LEFT=() ; NOTES=""

say() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" >> "$LOG"; }

# ---------------------------------------------------------------- reading

# read_notes — the notes the ending session opened, as journal_queue.sh --session
# lists them, so journal_note_lines renders them unchanged.
read_notes() {
  (cd "$DIR" && "$SCRIPTS_DIR/journal_queue.sh" --session "$SESSION" 2>/dev/null) |
    awk -F'\t' '$4 ~ /opened/'
}

# notes_by BY — the notes in one section. BY is `open`, `run` for a note open
# when the run started and closed now, or `before` for one closed before the
# run, by this session or another.
notes_by() {
  awk -F'\t' -v want="$1" -v open=" ${OPEN[*]-} " '{
    by = $5 == "open" ? "open" : (index(open, " " $1 " ") ? "run" : "before")
    if (by == want) print }' <<<"$NOTES"
}

# ---------------------------------------------------------------- the record

# compose_record — the full record, for the next session to read.
compose_record() {
  printf 'session_end %s: session %s ended\n' "$(date -u '+%Y-%m-%d %H:%M')" "$SESSION"
  printf '%s open at the end, %s placed by the run, %s still open. Run exit %s.\n' \
    "${#OPEN[@]}" "$(( ${#OPEN[@]} - AFTER ))" "$AFTER" "$RC"
  section 'Still open' "$(notes_by open | record_lines)"
  section 'Placed by the run' "$(notes_by run | record_lines)"
  section 'Placed before the run' "$(notes_by before | record_lines)"
  section Committed "$(indent ${COMMITS[@]+"${COMMITS[@]}"})"
  section 'Left uncommitted' "$(indent ${LEFT[@]+"${LEFT[@]}"})"
  [[ "$RC" -ne 0 || ${#LEFT[@]} -gt 0 ]] && printf 'Full log: %s\n' "$LOG"
  [[ "$AFTER" -gt 0 ]] && printf 'Run /notes --session %s to place what is still open.\n' "$SESSION"
  return 0
}

# record_lines — each note as journal_note_lines prints it, indented under its
# section. An empty section stays empty, so `section` can drop it.
record_lines() {
  local rows; rows=$(cat)
  [[ -n "$rows" ]] || return 0
  journal_note_lines <<<"$rows" | sed 's/^/  /'
}

indent() { [[ $# -gt 0 ]] && printf '  %s\n' "$@"; return 0; }

section() {  # TITLE BODY — a titled block, or nothing when BODY is empty
  [[ -n "$2" ]] && printf '%s:\n%s\n' "$1" "$2"
  return 0
}

# ---------------------------------------------------------------- self-test

self_test() {
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  local tmp out run hist ids long_note
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' RETURN
  jw() { JOURNAL_HIST="$hist" CLAUDE_CODE_SESSION_ID="$1" "$SCRIPTS_DIR/journal.sh" "${@:2}"; }

  DIR="$tmp/proj"; tap_project "$DIR"; hist="$DIR/.claude/session_history.md"
  : > "$hist"
  long_note="ci_gate.sh picks the wrong profile for this repository and runs without the region"
  jw s-1 -t "XYZ-7 x" -b b -n "Probe script — list servers and spaces" \
    -n "$long_note" -n "Placed here — by the session" >/dev/null
  ids=$(cd "$DIR" && "$SCRIPTS_DIR/journal_queue.sh" --ids)
  jw s-1 -t "XYZ-8 y" -b b --placed "$(sed -n 3p <<<"$ids"): rules — stated in the rule" >/dev/null
  jw s-run -t "chore: notes" -b b \
    --placed "$(sed -n 1p <<<"$ids"): skill:probe — the probe is a skill now" >/dev/null
  jw s-1 -t "XYZ-8 z" -b b -n "Swept stash — gone before the run" >/dev/null
  # Closed by another session while s-1 was alive: placed, but not by the run.
  local swept_id; swept_id=$(cd "$DIR" && "$SCRIPTS_DIR/journal_queue.sh" --ids |
                             grep -vxF -e "$(sed -n 2p <<<"$ids")")
  jw s-other -t "chore: git sweep" -b b --placed "$swept_id: - — no longer there" >/dev/null

  SESSION=s-1 RC=0 AFTER=1 LOG="$tmp/log"
  OPEN=("$(sed -n 1p <<<"$ids")" "$(sed -n 2p <<<"$ids")")
  COMMITS=("/repo abc1234 chore: placed") LEFT=()
  NOTES=$(read_notes)

  out=$(compose_record)
  tap_is "placed is what the queue lost, not a number passed in" "$(grep -o '[0-9]\+ placed by the run' <<<"$out")" \
    "1 placed by the run"
  # Each section is a table: its rows are read by cell — id, status, resolution,
  # note — and journal_lib.sh's self-test checks the table itself.
  rows_of() { sed -n "/^$1:\$/,/^[A-Z][a-z ]*:\$/p" <<<"$out" | grep -E '^  [|] [a-z0-9]{4} ' |
    awk -F' *[|] *' '{ print $2 " | " $4 " | " $5 " | " $3 }'; }
  tap_is "a note still open is listed with its whole text" \
    "$(rows_of 'Still open')" "$(sed -n 2p <<<"$ids") | open | - | $long_note"
  tap_is "a note the run placed says where it went" \
    "$(rows_of 'Placed by the run')" \
    "$(sed -n 1p <<<"$ids") | closed | skill:probe — the probe is a skill now | Probe script — list servers and spaces"
  tap_is "a note the session placed is not counted as the run's" "$(rows_of 'Placed before the run' | grep -F "$(sed -n 3p <<<"$ids")" | awk -F' [|] ' '{print $2 " | " $3}')" \
    "closed | rules — stated in the rule"
  tap_is "nor is one another session closed before the run" \
    "$(rows_of 'Placed before the run' | grep -F "$swept_id")" \
    "$swept_id | closed | - — no longer there | Swept stash — gone before the run"
  tap_is "and the run's section holds the run's note alone" "$(rows_of 'Placed by the run' | wc -l)" \
    "1"
  tap_is "a commit line is carried through" "$(grep '/repo' <<<"$out")" \
    "  /repo abc1234 chore: placed"
  tap_is "work left open names the command that reaches it" "$(grep -c 'notes --session s-1' <<<"$out")" \
    "1"
  tap_is "a clean run names no log" "$(grep -c '^Full log' <<<"$out")" "0"

  RC=3 OPEN=(x) AFTER=1 COMMITS=() LEFT=("/repo: stray.txt")
  out=$(compose_record)
  tap_is "a path left uncommitted is named" "$(grep stray <<<"$out")" "  /repo: stray.txt"
  tap_is "a run that committed nothing has no Committed section" "$(grep -c '^Committed' <<<"$out")" \
    "0"
  tap_is "and the record points at the log" "$(grep -c '^Full log' <<<"$out")" "1"

  # Everything above tests the functions. These drive the script itself, which is
  # where the flags, the required-flag check and the write actually live — the
  # half a self-test that only calls functions never reaches.
  run="$tmp/run"; tap_project "$run"; : > "$run/.claude/session_history.md"
  out=$("$0" --session s-e2e --rc 0 --open a --open b --open c --after 1 --dir "$run" \
        --log "$tmp/e2e.log" --commit "/r abc (2 paths)" --dry-run)
  # three --open and --after 1 means 2 were placed, computed here and nowhere else.
  tap_is "a dry run prints the record, placed count and all" "$(grep -o '3 open at the end, 2 placed' <<<"$out")" \
    "3 open at the end, 2 placed"
  tap_is "and leaves no file behind" "$([[ -e "$run/.claude/session_end.last" ]] && echo 1 || echo 0)" \
    "0"

  # The status is captured on the same line: read later, $? is the last check's.
  SESSION_END_LOG="$tmp/e2e.log" \
    "$0" --session s-e2e --rc 0 --open a --open b --open c --after 1 --dir "$run" >/dev/null 2>&1; local st=$?
  tap_is "a real run writes the record the next session reads" "$(grep -c '^session_end ' "$run/.claude/session_end.last" 2>/dev/null || echo 0)" \
    "1"
  tap_is "and exits 0" "$st" "0"
  SESSION_END_LOG="$tmp/e2e.log" \
    "$0" --session s-e2e --rc 0 --open a --after 1 --dir "$run" >/dev/null 2>&1
  tap_is "a second run's record is added after the unread first, a blank line between" \
    "$(grep -c '^session_end ' "$run/.claude/session_end.last") $(grep -B1 '^session_end ' "$run/.claude/session_end.last" | sed -n 3p)" "2 "

  tap_is "a missing required flag is refused by name" "$("$0" --session s --rc 0 --open a --after 0 >/dev/null 2>&1; echo $?)" \
    "2"
  tap_is "an unknown argument is refused" "$("$0" --session s --rc 0 --open a --after 0 --dir "$run" --nope >/dev/null 2>&1; echo $?)" \
    "2"
}

[[ "${1:-}" == --self-test ]] && { self_test; tap_end; }

# ---------------------------------------------------------------- main

while [[ $# -gt 0 ]]; do
  case "$1" in
    --session) flag_value --may-be-empty "$@"; SESSION="$2";    shift 2 ;;
    --rc)      flag_value --may-be-empty "$@"; RC="$2";         shift 2 ;;
    --open)    flag_value --may-be-empty "$@"; OPEN+=("$2");    shift 2 ;;
    --after)   flag_value --may-be-empty "$@"; AFTER="$2";      shift 2 ;;
    --dir)     flag_value --may-be-empty "$@"; DIR="$2";        shift 2 ;;
    --log)     flag_value --may-be-empty "$@"; LOG="$2";        shift 2 ;;
    --commit)  flag_value --may-be-empty "$@"; COMMITS+=("$2"); shift 2 ;;
    --left)    flag_value --may-be-empty "$@"; LEFT+=("$2");    shift 2 ;;
    --dry-run) DRY=1;        shift ;;
    *) echo "session_end_notes_report.sh: unknown argument: $1" >&2; exit 2 ;;
  esac
done
for v in SESSION RC AFTER DIR; do
  [[ -n "${!v}" ]] || { echo "session_end_notes_report.sh: --${v,,} is required" >&2; exit 2; }
done

NOTES=$(read_notes)
RECORD=$(compose_record)

if [[ "$DRY" -eq 1 ]]; then
  printf '%s\n' "$RECORD"
  exit 0
fi

mkdir -p "$DIR/.claude"
{ [[ -s "$DIR/.claude/session_end.last" ]] && echo; printf '%s\n' "$RECORD"; } >> "$DIR/.claude/session_end.last"
say "report: wrote $DIR/.claude/session_end.last"
exit 0
