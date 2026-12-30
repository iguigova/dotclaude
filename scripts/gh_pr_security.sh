#!/usr/bin/env bash
# Print where the two sources /review:pr's Security section reviews against are:
#
#   incidents: the project's checks drawn from its past incidents, its
#              .claude/incident_checks.md (project_file.sh), or none
#   persona:   the repository's own Teambuild Security persona,
#              .claude/agents/security.md at the PR's head commit, or none
#
# Usage:
#   gh_pr_security.sh <pr-ref>
#   gh_pr_security.sh --self-test
#
# Output, two lines:
#   incidents: <path>   (or: incidents: none — the project has no <file>)
#   persona: <path>     (or: persona: none — <repo> has no <path> at head)
#
# The persona comes through gh_pr_file.sh, so it lands where every other
# head-pinned file does.
#
# Exit 0: both lines are printed; either source may be none.
# Exit 1: the ref is unrecognized, or the call is not one <pr-ref>.
# Exit 2: the persona could not be read for a reason other than its absence
# (auth, network, rate limit): the Security section then says so in the review
# instead of running short.
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"
INCIDENTS=incident_checks.md
PERSONA_PATH=.claude/agents/security.md

incidents_line() {  # -> line
  local path
  if path=$("$PF" "$INCIDENTS" 2>/dev/null); then echo "incidents: $path"
  else echo "incidents: none — the project has no .claude/$INCIDENTS"; fi
}

# gh_pr_file.sh exits 1 for a path absent at head and 2 for a failed fetch.
# Only the first means the repository has no persona.
persona_line() {  # <gh_pr_file rc> <printed path> <repo> -> line, or return 2
  case "$1" in
    0) echo "persona: $2" ;;
    1) echo "persona: none — $3 has no $PERSONA_PATH at head" ;;
    *) return 2 ;;
  esac
}

if [[ "${1:-}" == "--self-test" ]]; then
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  tap_is "a fetched persona is printed as its path" \
    "$(persona_line 0 /w/head/.claude/agents/security.md o/r)" \
    "persona: /w/head/.claude/agents/security.md"
  tap_is "an absent persona is reported as none" \
    "$(persona_line 1 '' o/r)" "persona: none — o/r has no $PERSONA_PATH at head"
  tap_fails "a failed persona fetch is not an answer" persona_line 2 '' o/r
  # The script in a fixture project whose scripts it calls by name are stubs
  # that log: where it stops, and what it called before.
  sfx=$(mktemp -d) || exit 2; trap 'rm -rf "$sfx"' EXIT
  : > "$sfx/calls"
  tap_project "$sfx"
  me="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
  stubbed() {  # <args…> -> "<exit> <call>|<call>…"; stdout kept in $sfx/out
    local st=0
    (cd "$sfx" && "$me" "$@") > "$sfx/out" 2>/dev/null || st=$?
    echo "$st $(paste -sd'|' "$sfx/calls")"; : > "$sfx/calls"
  }
  stub() { tap_stub "$sfx/.claude/scripts/$1" "$sfx/calls" "${@:2}"; }  # <name> [<status>] [<stdout>]
  tap_is "no ref is refused before anything is called" "$(stubbed)" "1 "
  tap_is "two refs are refused before anything is called" "$(stubbed o/r#1 o/r#2)" "1 "
  stub gh_pr_ref.py 1
  tap_is "a ref gh_pr_ref.py refuses reads nothing, exit 1" "$(stubbed o/r#1)" "1 gh_pr_ref.py o/r#1"
  stub gh_pr_ref.py 0 '{"owner":"o"}'
  tap_is "a ref with no repository reads nothing, exit 1" "$(stubbed o/r#1)" "1 gh_pr_ref.py o/r#1"
  stub gh_pr_ref.py 0 '{"repo":"r"}'
  tap_is "a ref with no owner reads nothing, exit 1" "$(stubbed o/r#1)" "1 gh_pr_ref.py o/r#1"
  stub gh_pr_ref.py 0 '{"owner":"o","repo":"r"}'; stub gh_pr_file.sh 1
  tap_is "a repository with no persona is exit 0" "$(stubbed o/r#1)" \
    "0 gh_pr_ref.py o/r#1|gh_pr_file.sh o/r#1 $PERSONA_PATH"
  tap_is "with neither source, both lines say none" "$(cat "$sfx/out")" \
    "incidents: none — the project has no .claude/$INCIDENTS
persona: none — o/r has no $PERSONA_PATH at head"
  : > "$sfx/.claude/$INCIDENTS"; stub gh_pr_file.sh 0 /w/persona.md; stubbed o/r#1 >/dev/null
  tap_like "a project's incident checks are printed as their path" "$(cat "$sfx/out")" \
    "incidents: */.claude/$INCIDENTS
persona: /w/persona.md"
  stub gh_pr_file.sh 2
  tap_is "a persona that could not be read is exit 2" "$(stubbed o/r#1)" \
    "2 gh_pr_ref.py o/r#1|gh_pr_file.sh o/r#1 $PERSONA_PATH"
  tap_end
fi

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <pr-ref> | --self-test" >&2
  exit 1
fi
REF="$1"

REFJSON=$("$("$PF" --script gh_pr_ref.py)" "$REF") || exit 1
OWNER=$(jq -er .owner <<<"$REFJSON") || exit 1
REPO=$(jq -er .repo <<<"$REFJSON") || exit 1

incidents_line

rc=0
out=$("$("$PF" --script gh_pr_file.sh)" "$REF" "$PERSONA_PATH" 2>/dev/null) || rc=$?
persona_line "$rc" "$out" "$OWNER/$REPO" || {
  echo "gh_pr_security: the fetch of $PERSONA_PATH at head failed; re-run, or review without it and say so" >&2
  exit 2
}
