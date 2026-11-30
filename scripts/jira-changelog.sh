#!/usr/bin/env bash
# Read one Jira issue's whole change history as a JSON array, oldest first.
# Search expands a changelog only up to a cap per issue; this pages the issue's
# own changelog endpoint until Jira says it is the last page, so every entry is
# there.
#
#   0   the history was read whole
#   1   Jira refused a page; its status and body are on stderr
#   2   usage error
#
# Usage:
#   jira-changelog.sh <issue-key>
#   jira-changelog.sh --self-test   # pages a stubbed API, no network
#
# Example:
#   jira-changelog.sh ABC-90785 | jq '[.[] | .items[] | select(.field == "assignee")] | length'
#
# Output: [ { "id", "author": {…}, "created", "items": [ { "field", "fromString",
# "toString", … } ] }, … ], as Jira sends each entry. An issue with no history
# is `[]`.
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"
PAGE=100
KEY_PATTERN='^[A-Z][A-Z0-9_]+-[0-9]+$'

# next_start — the offset of the following page, or nothing when this is the last.
next_start() {  # <page-json>
  jq -r 'if .isLast then empty else (.startAt + (.values | length)) end' <<<"$1"
}

# The paging is the contract, so the test runs this script against a stubbed
# atlassian_curl: three entries over two pages, and a key the stub answers 404.
if [[ "${1:-}" == --self-test ]]; then
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  run() { "$self" "$@" >/dev/null 2>&1 </dev/null; echo $?; }
  tap_is "a page that is not the last points past its own entries" \
    "$(next_start '{"startAt":0,"isLast":false,"values":[{},{},{}]}')" 3
  tap_is "a later page counts from its own start" \
    "$(next_start '{"startAt":100,"isLast":false,"values":[{}]}')" 101
  tap_is "the last page has no next" "$(next_start '{"startAt":0,"isLast":true,"values":[{}]}')" ''
  tap_is "no key is a usage error" "$(run)" 2
  tap_is "a key outside Jira's shape is refused offline" "$(run 'ABC-1 OR 1=1')" 2
  tap_is "a lower-case key is refused" "$(run abc-1)" 2
  fx=$(mktemp -d) || exit 2; trap 'rm -rf "$fx"' EXIT
  tap_project "$fx"
  mkdir -p "$fx/.claude/scripts"
  cat > "$fx/.claude/scripts/atlassian-auth.sh" <<'STUB'
ATLASSIAN_SITE=https://example.invalid
atlassian_curl() {
  local out="" start="" url=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -o) out="$2"; shift 2 ;;  # flag_value: a stub of curl, whose caller passes each value
      --data) [[ "$2" == startAt=* ]] && start="${2#startAt=}"; shift 2 ;;  # flag_value: the same stub
      -*) shift ;;
      *) url="$1"; shift ;;
    esac
  done
  case "$url:$start" in
    */ABC-9/*) printf '%s' '{"errorMessages":["Issue does not exist"]}' > "$out"; echo 404 ;;
    *:0) printf '%s' '{"startAt":0,"isLast":false,"values":[{"id":"1"},{"id":"2"}]}' > "$out"; echo 200 ;;
    *:2) printf '%s' '{"startAt":2,"isLast":true,"values":[{"id":"3"}]}' > "$out"; echo 200 ;;
  esac
}
STUB
  all=$(cd "$fx" && "$self" ABC-1 2>/dev/null | jq -c 'map(.id)')
  tap_is "every page is read, in order" "$all" '["1","2","3"]'
  missing_rc=0
  missing=$(cd "$fx" && "$self" ABC-9 2>&1 >/dev/null) || missing_rc=$?
  tap_is "a refused page exits 1" "$missing_rc" 1
  tap_like "a refused page names its status and Jira's message" "$missing" '*HTTP 404*Issue does not exist*'
  tap_end
fi

KEY="${1:-}"
[[ "$KEY" =~ $KEY_PATTERN ]] || { echo "usage: jira-changelog.sh <issue-key>" >&2; exit 2; }

# shellcheck source=./atlassian-auth.sh
. "$("$PF" --script atlassian-auth.sh)" || exit 1
BASE="${ATLASSIAN_SITE}/rest/api/3/issue/${KEY}/changelog"
WORK=$(mktemp -d) || exit 1; trap 'rm -rf "$WORK"' EXIT

# page — one page of raw JSON, or a non-zero exit with the body shown.
page() {  # <start>
  local code
  code=$(atlassian_curl -o "$WORK/page" -w '%{http_code}' --max-time 60 \
    --get --data "startAt=$1" --data "maxResults=$PAGE" "$BASE") || code=000
  [[ "$code" == 200 ]] || { echo "jira-changelog: HTTP $code for $KEY: $(cat "$WORK/page")" >&2; return 1; }
  cat "$WORK/page"
}

start=0
while [[ -n "$start" ]]; do
  body=$(page "$start") || exit 1
  printf '%s\n' "$body" >> "$WORK/pages"
  start=$(next_start "$body") || exit 1
done

jq -s 'map(.values) | add // []' "$WORK/pages"
