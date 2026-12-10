#!/usr/bin/env bash
# Search Jira by JQL and return the shaped issues as a JSON array. This is the
# read counterpart to the write helpers: with it there is a REST path for every
# Jira read, so no read needs an MCP tool.
#
# Usage:
#   jira_search.sh <JQL> [--max N] [--fields a,b,c] [--all] [--raw] [--expand <what>]
#   jira_search.sh --self-test   # shapes a fixture, no network
#
# Example:
#   jira_search.sh 'project = ABC AND status = "In Progress"'
#   jira_search.sh 'key = ABC-90785' | jq -r '.[].summary'
#   jira_search.sh 'assignee = currentUser() ORDER BY updated DESC' --max 20
#
# `/rest/api/3/search` answers 410 Gone — Atlassian removed it (CHANGE-2046) in
# favour of `/rest/api/3/search/jql`, which is what this calls. The new endpoint
# reports neither a total nor a start offset: it pages by opaque `nextPageToken`
# and says `isLast` when there is no next. `--all` follows those tokens, and
# without it one page comes back however many pages exist.
#
# The JQL is sent with --data-urlencode, so it carries quotes, spaces and
# operators unmangled and no caller escapes anything by hand.
#
# Output is a JSON array, `[]` when nothing matched — a search that found
# nothing is an answer, not a failure:
#   [ { "key": "...", "summary": "...", "status": "...",
#       "statusCategory": "new|indeterminate|done", "assignee": "...",
#       "updated": "..." }, ... ]
#
# `statusCategory` is Jira's own key, stable across workflow renames, so a caller
# asking "is this finished" never matches on a name a project is free to change.
# `assignee` is null when unassigned, never the string "null".
#
# --raw returns each issue as Jira sent it, `{key, fields, changelog?, …}`, so a
# caller reads any field --fields names. --expand passes Jira's `expand`, such as
# `changelog`. Search caps an expanded changelog at `maxResults` entries per
# issue and reports the full count in `total`; where `total` is larger, read the
# whole history with jira_changelog.sh.
set -euo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"
# shellcheck source=flag_lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/flag_lib.sh" || exit 1

FIELDS=summary,status,assignee,updated
MAX=50
EXPAND=""
RAW_SHAPE='[ .issues[] ]'

# One shape, used by the live path and the self-test alike, so the fixture proves
# the mapping the real call uses rather than a copy of it.
SHAPE='[ .issues[] | {
  key,
  summary:        .fields.summary,
  status:         .fields.status.name,
  statusCategory: .fields.status.statusCategory.key,
  assignee:       (.fields.assignee.displayName // null),
  updated:        .fields.updated
} ]'

js_self_test() {
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  local got fixture
  fixture='{"isLast":true,"issues":[
    {"key":"ABC-1","fields":{"summary":"first","updated":"2026-09-01T00:00:00.000+0000",
      "status":{"name":"In Progress","statusCategory":{"key":"indeterminate"}},
      "assignee":{"displayName":"Ada"}}},
    {"key":"ABC-2","fields":{"summary":"second","updated":"2026-09-02T00:00:00.000+0000",
      "status":{"name":"Done","statusCategory":{"key":"done"}},
      "assignee":null}}
  ]}'
  got=$(jq -c "$SHAPE" <<<"$fixture")
  tap_is "every issue is shaped, in order" "$(jq -r 'map(.key)|join(",")' <<<"$got")" 'ABC-1,ABC-2'
  tap_is "the workflow name and the stable category both survive" \
    "$(jq -r '.[0] | "\(.status)/\(.statusCategory)"' <<<"$got")" 'In Progress/indeterminate'
  tap_is "an unassigned issue is null, not the string null" "$(jq -r '.[1].assignee == null' <<<"$got")" \
    'true'
  tap_is "no result is an empty array, not an error" "$(jq -c "$SHAPE" <<<'{"isLast":true,"issues":[]}')" \
    '[]'
  # A missing field must not become the string "null": /timelog and friends test
  # for null, and a string is truthy everywhere they look.
  tap_is "an absent assignee key behaves the same as an explicit null" "$(jq -r '.[0].assignee == null' <<<"$(jq -c "$SHAPE" <<<'{"issues":[{"key":"P-1","fields":{"summary":"s","updated":"u","status":{"name":"n","statusCategory":{"key":"new"}}}}]}')")" \
    'true'
  local flag_rc=0
  "$0" --max >/dev/null 2>&1 </dev/null || flag_rc=$?
  tap_is "a leading flag is refused offline with the usage, not sent as JQL" "$flag_rc" 2
  local raw_fixture='{"isLast":true,"issues":[{"key":"ABC-3","fields":{"created":"c","resolutiondate":null},
    "changelog":{"total":71,"maxResults":40,"histories":[]}}]}'
  tap_is "raw keeps a field the shape would drop" \
    "$(jq -r '.[0].fields.created' <<<"$(jq -c "$RAW_SHAPE" <<<"$raw_fixture")")" 'c'
  tap_is "raw keeps the changelog's total beside its cap, so truncation shows" \
    "$(jq -r '.[0].changelog | "\(.total)/\(.maxResults)"' <<<"$(jq -c "$RAW_SHAPE" <<<"$raw_fixture")")" '71/40'
  tap_is "raw of no result is an empty array" "$(jq -c "$RAW_SHAPE" <<<'{"isLast":true,"issues":[]}')" '[]'
  local expand_rc=0
  "$0" 'key = X-1' --expand >/dev/null 2>&1 </dev/null || expand_rc=$?
  tap_is "an --expand with no value is a usage error" "$expand_rc" 2
  tap_is "raw is the shape when asked" "$(shape_for 1)" "$RAW_SHAPE"
  tap_is "the shaped form is the default" "$(shape_for 0)" "$SHAPE"
  tap_is "no expand sends no expand parameter" "$(EXPAND=''; expand_args)" ''
  tap_is "an expand is sent as Jira's parameter" "$(EXPAND=changelog; expand_args | paste -sd ' ')" \
    '--data expand=changelog'
}

shape_for() {  # <raw>
  if [[ "$1" -eq 1 ]]; then printf '%s' "$RAW_SHAPE"
  else printf '%s' "$SHAPE"; fi
}

expand_args() {
  [[ -z "$EXPAND" ]] || printf '%s\n' --data "expand=$EXPAND"
}

# A stubbed atlassian_curl answers one page holding ABC-3, so the live path runs offline.
self_test_live() {
  local fx self out err
  self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  fx=$(mktemp -d) || return 1
  tap_project "$fx"
  mkdir -p "$fx/.claude/scripts"
  cat > "$fx/.claude/scripts/atlassian_lib.sh" <<'STUB'
ATLASSIAN_SITE=https://example.invalid
atlassian_curl() {
  local out=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -o) out="$2"; shift 2 ;;  # flag_value: a stub of curl, whose caller passes each value
      *) shift ;;
    esac
  done
  local page='{"isLast":true,"issues":[{"key":"ABC-3","fields":{"created":"c"}}]}'
  printf '%s' "${JS_STUB_BODY:-$page}" > "$out"; echo "${JS_STUB_CODE:-200}"
}
STUB
  local http_rc=0
  err=$(cd "$fx" && JS_STUB_CODE=400 JS_STUB_BODY='{"errorMessages":["bad"]}' "$self" 'key = ABC-3' 2>&1 >/dev/null) || http_rc=$?
  tap_is "a page Jira answers with an HTTP error fails the search" "$http_rc" 1
  tap_like "and shows the status and the body" "$err" '*HTTP 400 from search/jql: {"errorMessages":?"bad"?}'
  out=$(cd "$fx" && "$self" 'key = ABC-3' --raw 2>/dev/null)
  tap_is "a page read over the API comes back raw" "$(jq -r '.[0].fields.created' <<<"$out")" 'c'
  local bogus_rc=0
  err=$(cd "$fx" && "$self" 'key = ABC-3' --bogus 2>&1 >/dev/null) || bogus_rc=$?
  tap_like "a JQL is accepted and the next unknown flag is what is refused" "$err" '*unknown argument: --bogus*'
  tap_is "an unknown flag is a usage error" "$bogus_rc" 2
  rm -rf "$fx"
}

[[ "${1:-}" == --self-test ]] && { js_self_test; self_test_live; tap_end; }

# A leading flag is never JQL: sent to Jira it comes back as HTTP 400, so it is
# refused here, offline, with the usage.
JQL="${1:-}"
[[ -n "$JQL" && "$JQL" != -* ]] \
  || { echo "usage: jira_search.sh <JQL> [--max N] [--fields a,b] [--all] [--raw] [--expand <what>]" >&2; exit 2; }
shift

ALL=0
RAW=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --max)    flag_value "$@"; MAX="$2"; shift 2 ;;
    --fields) flag_value "$@"; FIELDS="$2"; shift 2 ;;
    --expand) flag_value "$@"; EXPAND="$2"; shift 2 ;;
    --all)    ALL=1; shift ;;
    --raw)    RAW=1; shift ;;
    *) echo "jira_search.sh: unknown argument: $1" >&2; exit 2 ;;
  esac
done

# shellcheck source=./atlassian_lib.sh
. "$("$PF" --script atlassian_lib.sh)"
BASE="${ATLASSIAN_SITE}/rest/api/3/search/jql"

# js_page TOKEN — one page of raw JSON, or a non-zero exit with the body shown.
# A page is captured, never piped: a pipeline's status is the reader's, and a
# failed request would otherwise read as an empty result.
js_page() {
  local body code out
  local -a expand
  out=$(mktemp); trap 'rm -f "$out"' RETURN
  mapfile -t expand < <(expand_args)
  code=$(atlassian_curl -o "$out" -w '%{http_code}' --max-time 60 \
    --get --data-urlencode "jql=$JQL" --data "maxResults=$MAX" --data "fields=$FIELDS" \
    "${expand[@]}" ${1:+--data "nextPageToken=$1"} "$BASE") || code=000
  body=$(cat "$out")
  [[ "$code" == 200 ]] || { echo "jira_search: HTTP $code from search/jql: $body" >&2; return 1; }
  printf '%s' "$body"
}

pages=$(mktemp); trap 'rm -f "$pages"' EXIT
token=""
while :; do
  page=$(js_page "$token") || exit 1
  printf '%s\n' "$page" >> "$pages"
  [[ "$ALL" -eq 1 ]] || break
  [[ "$(jq -r '.isLast' <<<"$page")" == false ]] || break
  token=$(jq -r '.nextPageToken // empty' <<<"$page")
  [[ -n "$token" ]] || break
done

jq -s "map($(shape_for "$RAW")) | add // []" "$pages"
