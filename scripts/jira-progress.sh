#!/usr/bin/env bash
# Post one of the progress comments ticket hygiene requires, so no ticket goes
# from created to closed without its story: a comment when work starts, when it
# is blocked and unblocked, when it goes to review, and when it needs another
# team's input.
#
# Each moment has one shape, so every ticket's history reads the same way:
#
#   started    Work started. <--note>
#              Moves the ticket to the in-progress status and, when it has
#              no assignee, assigns it to the token's account first.
#   blocked    Blocked: <--by>. Owner: <--owner>. Expected: <--until>.
#              Moves the ticket to the blocked status first.
#   unblocked  Unblocked: <--note>. Moves the ticket to the in-progress
#              status first.
#   review     In review: <--pr>, one per PR. <--note>
#   input      Input needed from <--from>: <--question>
#
# The status moves before the comment posts, so a comment never claims a status
# the ticket does not have; a refused move posts nothing. A session that has
# loaded neither the draft nor the normative skill, which jira-comment.sh
# requires, is refused by draft_gate.py before anything changes. A ticket
# already in the status is left there (jira-transition.sh), so a retry after a
# failed comment moves nothing twice. Each status is a
# project value naming a status of its Jira workflow: jira_status_in_progress
# and jira_status_blocked (project_file.sh --value). A moment whose value the
# project lacks stops, exit 1, naming it, a dry run included.
#
# jira-assign.sh, jira-transition.sh and jira-comment.sh are resolved by name
# (project_file.sh --script).
#
# Usage:
#   jira-progress.sh [--dry-run] <KEY> started   [--note <text>]
#   jira-progress.sh [--dry-run] <KEY> blocked   --by <what> --owner <who> --until <YYYY-MM-DD>
#   jira-progress.sh [--dry-run] <KEY> unblocked --note <what cleared it>
#   jira-progress.sh [--dry-run] <KEY> review    --pr <url> [--pr <url>…] [--note <text>]
#   jira-progress.sh [--dry-run] <KEY> input     --from <who> --question <text>
#   jira-progress.sh --self-test
#
# Text is Jira wiki markup; mention a person as [~accountid:<id>].
# --dry-run prints the status move and the comment, and changes nothing.
#
# Prints "<KEY>: <moment> comment <id>". Exit 0 posted; 2 usage; 1 the status
# move or the post failed, with the helper's own message on stderr.

set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"
# shellcheck source=flag_value.sh
. "$(dirname "${BASH_SOURCE[0]}")/flag_value.sh" || exit 1

usage() { echo "jira-progress: $1" >&2; exit 2; }

# Each moment's comment, from NOTE BY OWNER UNTIL FROM QUESTION and PRS
# (newline-separated); each exits 2 naming the first option it needs.
started_body() { printf 'Work started.%s\n' "${NOTE:+ $NOTE}"; }

blocked_body() {
  [[ -n "$BY" ]] || usage "blocked needs --by"
  [[ -n "$OWNER" ]] || usage "blocked needs --owner"
  [[ "$UNTIL" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || usage "blocked needs --until YYYY-MM-DD"
  printf 'Blocked: %s. Owner: %s. Expected: %s.\n' "$BY" "$OWNER" "$UNTIL"
}

unblocked_body() {
  [[ -n "$NOTE" ]] || usage "unblocked needs --note"
  printf 'Unblocked: %s\n' "$NOTE"
}

review_body() {
  [[ -n "$PRS" ]] || usage "review needs --pr"
  printf 'In review:\n'
  printf '%s\n' "$PRS" | sed 's/^/* /'
  [[ -z "$NOTE" ]] || printf '\n%s\n' "$NOTE"
}

input_body() {
  [[ -n "$FROM" ]] || usage "input needs --from"
  [[ -n "$QUESTION" ]] || usage "input needs --question"
  printf 'Input needed from %s: %s\n' "$FROM" "$QUESTION"
}

body() {  # <moment>
  case "$1" in
    started|blocked|unblocked|review|input) "$1_body" ;;
    *) usage "unknown moment '$1' (started, blocked, unblocked, review, input)" ;;
  esac
}

status_value() {  # <moment> -> the value naming the status it moves to, or nothing
  case "$1" in
    started|unblocked) echo jira_status_in_progress ;;
    blocked)           echo jira_status_blocked ;;
  esac
}

# status_for — the status <moment> moves the ticket to, or nothing; a value
# the project lacks returns 1, project_file.sh naming it.
status_for() {  # <moment>
  local value
  value=$(status_value "$1")
  [[ -z "$value" ]] || "$PF" --value "$value"
}

assigns() { [[ "$1" == started ]]; }  # <moment> -> whether it takes the ticket

# self_test_runs — the whole script in a project whose jira-assign.sh,
# jira-transition.sh and jira-comment.sh are fakes that log their arguments.
self_test_runs() {
  local fx me log f
  fx=$(mktemp -d); me="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "$0")"
  log="$fx/calls"
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  mkdir -p "$fx/p/.claude/scripts"
  tap_project "$fx/p"
  for f in jira-assign.sh jira-transition.sh; do
    printf '#!/usr/bin/env bash\necho "%s $*" >> %q\n[[ "$*" != *refuse* ]]\n' "$f" "$log" > "$fx/p/.claude/scripts/$f"
  done
  # shellcheck disable=SC2016  # the fake expands its own $* and $(cat)
  printf '#!/usr/bin/env bash\necho "jira-comment.sh $* $(cat)" >> %q\necho %q\n' "$log" '{"id":"77"}' \
    > "$fx/p/.claude/scripts/jira-comment.sh"
  # The gate passes unless JP_UNDRAFTED is set, and logs the skills it was asked for.
  printf '#!/usr/bin/env bash\n[[ -z "${JP_UNDRAFTED:-}" ]] || { echo "draft_gate.py $*" >> %q; exit 1; }\n' "$log" \
    > "$fx/p/.claude/scripts/draft_gate.py"
  chmod +x "$fx/p/.claude/scripts/"*
  tap_project "$fx/bare"; cp -r "$fx/p/.claude/scripts" "$fx/bare/.claude/"
  echo Doing > "$fx/p/.claude/jira_status_in_progress"
  echo "On Hold" > "$fx/p/.claude/jira_status_blocked"
  run() { (cd "$fx/$1" && "$me" "${@:2}") 2>&1; }  # <project> <args…>
  tap_is "started assigns, moves, then comments" "$(run p XYZ-1 started; cat "$log")" \
    "$(printf '%s\n' 'XYZ-1: started comment 77' 'jira-assign.sh --if-unassigned XYZ-1 me' \
      'jira-transition.sh XYZ-1 Doing' 'jira-comment.sh XYZ-1 Work started.')"
  : > "$log"
  tap_is "review neither assigns nor moves" "$(run p XYZ-1 review --pr u1; cat "$log")" \
    "$(printf '%s\n' 'XYZ-1: review comment 77' 'jira-comment.sh XYZ-1 In review:' '* u1')"
  : > "$log"
  tap_is "a refused move posts nothing, exit 1" "$(run p refuse unblocked --note n; echo "exit $?"; cat "$log")" \
    "$(printf '%s\n' 'exit 1' 'jira-transition.sh refuse Doing')"
  : > "$log"
  tap_is "a refused assign moves nothing, exit 1" "$(run p refuse started; echo "exit $?"; cat "$log")" \
    "$(printf '%s\n' 'exit 1' 'jira-assign.sh --if-unassigned refuse me')"
  : > "$log"
  tap_is "a session that loaded neither draft nor normative changes nothing, exit 1" \
    "$(JP_UNDRAFTED=1 run p XYZ-1 started; echo "exit $?"; cat "$log")" \
    "$(printf '%s\n' 'exit 1' 'draft_gate.py check draft normative')"
  : > "$log"
  tap_is "and its dry run is never refused" "$(JP_UNDRAFTED=1 run p --dry-run XYZ-1 input --from a --question q >/dev/null; echo "exit $?"; cat "$log")" \
    "exit 0"
  : > "$log"
  tap_is "a dry run says what it would do and calls nothing" \
    "$(run p --dry-run XYZ-1 blocked --by b --owner o --until 2026-01-02; cat "$log")" \
    "$(printf '%s\n' 'would move XYZ-1 to: On Hold' 'would comment on XYZ-1:' 'Blocked: b. Owner: o. Expected: 2026-01-02.')"
  tap_is "a dry run of started says it would assign" "$(run p --dry-run XYZ-1 started | head -1)" \
    "would assign XYZ-1 to the token's account, if unassigned"
  : > "$log"
  tap_is "input only comments" "$(run p XYZ-1 input --from a --question q; cat "$log")" \
    "$(printf '%s\n' 'XYZ-1: input comment 77' 'jira-comment.sh XYZ-1 Input needed from a: q')"
  : > "$log"
  tap_like "a project naming no in-progress status stops started before any call" \
    "$(run bare XYZ-1 started; echo "exit $?"; cat "$log")" "*jira_status_in_progress*exit 1"
  tap_like "and stops its dry run too" "$(run bare --dry-run XYZ-1 blocked --by b --owner o --until 2026-01-02; echo "exit $?")" \
    "*jira_status_blocked*exit 1"
  tap_is "a moment that moves nothing needs no status" "$(run bare XYZ-1 input --from a --question q | head -1)" \
    "XYZ-1: input comment 77"
  tap_is "a missing moment is a usage error, naming the usage" "$(run p XYZ-1; echo "exit $?")" \
    "$(printf '%s\n' 'jira-progress: usage: jira-progress.sh [--dry-run] <KEY> <moment> [options]' 'exit 2')"
  tap_is "an unknown option is a usage error" "$(run p XYZ-1 started --bogus >/dev/null; echo $?)" 2
  tap_is "a third word is a usage error" "$(run p XYZ-1 started extra >/dev/null; echo $?)" 2
  rm -rf "$fx"
}

if [[ "${1:-}" == "--self-test" ]]; then
  NOTE="" BY="" OWNER="" UNTIL="" FROM="" QUESTION="" PRS=""
  t() {  # <label> <want> <moment>
    local got; got=$(body "$3" 2>&1) || true
    tap_is "$1" "$got" "$2"
  }
  t "started, bare" "Work started." started
  NOTE="Plan on the ticket." t "started, with a note" "Work started. Plan on the ticket." started
  BY="PSI deploy" OWNER="[~accountid:1]" UNTIL=2026-10-23 \
    t "blocked" "Blocked: PSI deploy. Owner: [~accountid:1]. Expected: 2026-10-23." blocked
  BY="x" OWNER="y" UNTIL="Friday" t "blocked refuses a date that is not a date" \
    "jira-progress: blocked needs --until YYYY-MM-DD" blocked
  BY="x" t "blocked refuses a missing owner" "jira-progress: blocked needs --owner" blocked
  t "unblocked needs what cleared it" "jira-progress: unblocked needs --note" unblocked
  PRS=$'https://g/1\nhttps://g/2' t "review lists every PR" $'In review:\n* https://g/1\n* https://g/2' review
  PRS='https://g/1' NOTE="Two repos." t "review ends with its note" $'In review:\n* https://g/1\n\nTwo repos.' review
  t "review refuses no PR" "jira-progress: review needs --pr" review
  FROM="CS" QUESTION="which office?" t "input" "Input needed from CS: which office?" input
  t "an unknown moment is refused" \
    "jira-progress: unknown moment 'finished' (started, blocked, unblocked, review, input)" finished
  moves=""
  for m in started blocked unblocked review input; do moves+="$m=$(status_value "$m");"; done
  tap_is "started and unblocked name the in-progress status, blocked the blocked one" "$moves" \
    "started=jira_status_in_progress;blocked=jira_status_blocked;unblocked=jira_status_in_progress;review=;input=;"
  takers=""
  for m in started blocked unblocked review input; do ! assigns "$m" || takers+="$m"; done
  tap_is "only started assigns" "$takers" started
  self_test_runs
  tap_end
fi

DRYRUN=0 KEY="" MOMENT=""
NOTE="" BY="" OWNER="" UNTIL="" FROM="" QUESTION="" PRS=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)  DRYRUN=1; shift ;;
    --note)     flag_value "$@"; NOTE="$2"; shift 2 ;;
    --by)       flag_value "$@"; BY="$2"; shift 2 ;;
    --owner)    flag_value "$@"; OWNER="$2"; shift 2 ;;
    --until)    flag_value "$@"; UNTIL="$2"; shift 2 ;;
    --from)     flag_value "$@"; FROM="$2"; shift 2 ;;
    --question) flag_value "$@"; QUESTION="$2"; shift 2 ;;
    --pr)       flag_value "$@"; PRS+="${PRS:+$'\n'}$2"; shift 2 ;;
    -*)         usage "unknown option '$1'" ;;
    *)  if [[ -z "$KEY" ]]; then KEY="$1"; elif [[ -z "$MOMENT" ]]; then MOMENT="$1"
        else usage "unexpected argument '$1'"; fi; shift ;;
  esac
done
[[ -n "$KEY" && -n "$MOMENT" ]] || usage "usage: jira-progress.sh [--dry-run] <KEY> <moment> [options]"

TEXT=$(body "$MOMENT") || exit 2
STATUS=$(status_for "$MOMENT") || exit 1

if [[ $DRYRUN == 1 ]]; then
  ! assigns "$MOMENT" || echo "would assign $KEY to the token's account, if unassigned"
  [[ -z "$STATUS" ]] || echo "would move $KEY to: $STATUS"
  printf 'would comment on %s:\n%s\n' "$KEY" "$TEXT"
  exit 0
fi

ASSIGN=$("$PF" --script jira-assign.sh) || exit 1
TRANSITION=$("$PF" --script jira-transition.sh) || exit 1
COMMENT=$("$PF" --script jira-comment.sh) || exit 1
# jira-comment.sh's own gate, asked before the first write, so a comment it
# would refuse leaves the ticket unassigned and unmoved.
"$("$PF" --script draft_gate.py)" check draft normative || exit 1
if assigns "$MOMENT"; then
  "$ASSIGN" --if-unassigned "$KEY" me >&2 || exit 1
fi
if [[ -n "$STATUS" ]]; then
  "$TRANSITION" "$KEY" "$STATUS" >&2 || exit 1
fi
ID=$(printf '%s\n' "$TEXT" | "$COMMENT" "$KEY" | jq -r .id) || exit 1
echo "$KEY: $MOMENT comment $ID"
