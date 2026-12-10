#!/usr/bin/env bash
# Create a Confluence page as a child of an existing page, from a body in
# storage format.
#
# Usage:
#   confluence_create.sh --parent <id-or-url> --title "<title>" [--label <name>]... [file]
#   confluence_create.sh --dry-run --parent <id-or-url> --title "<title>" [file]
#   confluence_create.sh --self-test
#
# The body comes from the file, or stdin when no file is given. The page lands
# in the parent's space.
#
# Each --label adds one global label to the new page, in a second call once the
# page exists — a docsys quadrant page joins its section through an
# `engdocs-<slug>-<quadrant>` label. A label name is letters, digits, `-` and
# `_`; Confluence stores it lowercased.
#
# Refused before anything is written:
#   - an empty body
#   - a body that is not well-formed storage XHTML — Confluence rejects it or
#     stores it mangled
#   - a title that already exists in the parent's space — Confluence titles are
#     unique per space, and a retry must never create a second page
#   - a label name with any other character
#
# A Claude session that has loaded neither the draft nor the normative skill
# is refused by draft_gate.py before anything is sent.
#
# --dry-run runs every check, including the read-only parent and title lookups,
# and prints the payload without creating anything.
#
# On success prints the new page id and URL on stdout and exits 0. Prints the
# HTTP status to stderr. When the page is created but the labels are not, the
# id and URL are still printed and the exit is 4: the page exists, so a retry
# is refused on its title, and the labels are added to that page by hand.

set -euo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"
# shellcheck source=flag_lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/flag_lib.sh" || exit 1

well_formed() {
  "$("$PF" --script confluence_markup_check.sh)" "$1"
}

page_id_of() {
  if [[ "$1" =~ /pages/([0-9]+) ]]; then
    echo "${BASH_REMATCH[1]}"
  elif [[ "$1" =~ ^[0-9]+$ ]]; then
    echo "$1"
  else
    echo "Cannot extract page ID from: $1" >&2
    return 1
  fi
}

payload_of() {
  jq -n --arg title "$1" --arg space "$2" --arg parent "$3" \
    --rawfile body "$4" \
    '{type: "page", title: $title, space: {key: $space},
      ancestors: [{id: $parent}],
      body: {storage: {value: $body, representation: "storage"}}}'
}

labels_payload_of() {
  jq -n '$ARGS.positional | map({prefix: "global", name: .})' --args "$@"
}

valid_label() {
  [[ "$1" =~ ^[A-Za-z0-9_-]+$ ]]
}

self_test() {
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  local dir self
  dir=$(mktemp -d)
  trap 'rm -rf "$dir"' RETURN
  self="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"

  printf '%s' '<h2>A &mdash; B</h2><p><ac:link><ri:user ri:account-id="x" /></ac:link> &lt;id&gt; &amp;</p>' \
    > "$dir/good.html"
  tap_run "valid storage with entities and macros is accepted" \
    well_formed "$dir/good.html"

  printf '%s' '<p><strong>unclosed</p>' > "$dir/bad.html"
  tap_fails "malformed storage is refused" well_formed "$dir/bad.html"

  payload_of "T" "PA" "123" "$dir/good.html" > "$dir/payload.json"
  tap_run "the payload names its parent, its space and the storage body" \
    jq -e '.ancestors == [{id: "123"}] and .space.key == "PA"
           and .body.storage.representation == "storage"
           and (.body.storage.value | test("&mdash;"))' "$dir/payload.json"

  tap_run "each label is sent with the global prefix" \
    jq -e '. == [{prefix: "global", name: "engdocs-serverless-topic"},
                 {prefix: "global", name: "x_1"}]' \
    < <(labels_payload_of engdocs-serverless-topic x_1)

  # Every refusal happens before any network call, so they run offline.
  tap_fails "an empty body is refused" \
    "$self" --dry-run --parent 1 --title T < <(printf '')
  tap_fails "a malformed body is refused on the argument path" \
    "$self" --dry-run --parent 1 --title T "$dir/bad.html"
  local st=0 err
  err=$(CLAUDE_CODE_SESSION_ID=st DRAFT_GATE_DIR="$dir" "$self" --parent 1 --title T "$dir/good.html" 2>&1 >/dev/null) || st=$?
  [[ "$st" -eq 1 && "$err" == draft_gate:* ]] \
    && tap_ok "a session that has loaded neither draft nor normative is refused before anything is sent" \
    || tap_not_ok "a session that has loaded neither draft nor normative is refused before anything is sent" "$st $err"
  # A fixture project whose atlassian_lib.sh is a stub, so nothing leaves the machine:
  # page 2 is in space SP, any other page is not found, and a title search answers 500.
  mkdir -p "$dir/p/.claude/scripts"; echo '["normative"]' > "$dir/ok.json"
  tap_project "$dir/p"
  cat > "$dir/p/.claude/scripts/atlassian_lib.sh" <<'STUB'
# shellcheck shell=bash
ATLASSIAN_SITE=https://example.invalid
atlassian_curl() {
  case "${!#}" in
    */content/2\?expand=space) echo '{"space":{"key":"SP"}}' ;;
    */content) echo '{"statusCode":500}' ;;
    *) echo '{}' ;;
  esac
}
atlassian_get() {
  [[ "${!#}" != */content ]] || { echo "atlassian_lib.sh: HTTP 500 for ${!#}" >&2; return 75; }
  atlassian_curl "$@"
}
STUB
  st=0; err=$(cd "$dir/p" && CLAUDE_CODE_SESSION_ID=ok DRAFT_GATE_DIR="$dir" "$self" --parent 1 --title T "$dir/good.html" 2>&1 >/dev/null) || st=$?
  tap_is "a session that loaded normative goes on to look up the parent" "$st $err" "1 Parent page 1 not found"
  st=0; err=$(cd "$dir/p" && "$self" --dry-run --parent 2 --title T "$dir/good.html" 2>&1 >/dev/null) || st=$?
  tap_is "a title search the site refuses stops the create, so no page is made twice" "$st $err" \
    "1 atlassian_lib.sh: HTTP 500 for https://example.invalid/wiki/rest/api/content
Could not check SP for a page titled \"T\""
  local bad
  for bad in "two words" "a:b" ""; do
    tap_fails "the label '$bad' is refused" \
      "$self" --dry-run --parent 1 --title T --label "$bad" "$dir/good.html"
  done
}

DRY_RUN=0
PARENT=""
TITLE=""
LABELS=()
while [[ "${1:-}" == --* ]]; do
  case "$1" in
    --self-test) self_test; tap_end ;;
    --dry-run) DRY_RUN=1; shift ;;
    --parent) flag_value "$@"; PARENT="$2"; shift 2 ;;
    --title) flag_value "$@"; TITLE="$2"; shift 2 ;;
    --label) flag_value "$@"; LABELS+=("$2"); shift 2 ;;
    *) echo "Unknown flag: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$PARENT" || -z "$TITLE" ]]; then
  echo "Usage: $0 [--dry-run] --parent <id-or-url> --title \"<title>\" [--label <name>]... [file]" >&2
  exit 1
fi
for label in "${LABELS[@]}"; do
  valid_label "$label" \
    || { echo "Refusing label \"$label\": use letters, digits, - and _ only" >&2; exit 1; }
done

# Body and payload go through files, never argv — page bodies routinely exceed
# ARG_MAX.
BODY_FILE=$(mktemp)
PAYLOAD_FILE=$(mktemp)
RESP_FILE=$(mktemp)
trap 'rm -f "$BODY_FILE" "$PAYLOAD_FILE" "$RESP_FILE"' EXIT

if [[ -n "${1:-}" ]]; then
  [[ -r "$1" ]] || { echo "Cannot read $1" >&2; exit 1; }
  cat "$1" > "$BODY_FILE"
else
  cat > "$BODY_FILE"
fi

[[ -s "$BODY_FILE" ]] || { echo "Refusing to create a page with an empty body" >&2; exit 1; }
well_formed "$BODY_FILE" || exit 1

PARENT_ID=$(page_id_of "$PARENT")
[[ "$DRY_RUN" -eq 1 ]] || "$("$PF" --script draft_gate.py)" check draft normative || exit 1

# shellcheck disable=SC1091
# shellcheck source=atlassian_lib.sh
source "$("$PF" --script atlassian_lib.sh)"
BASE="${ATLASSIAN_SITE}/wiki"

PARENT_JSON=$(atlassian_get "${BASE}/rest/api/content/${PARENT_ID}?expand=space") \
  || { echo "Could not read parent page ${PARENT_ID}" >&2; exit 1; }
SPACE_KEY=$(jq -r '.space.key // empty' <<<"$PARENT_JSON")
[[ -n "$SPACE_KEY" ]] || { echo "Parent page ${PARENT_ID} not found" >&2; exit 1; }

FOUND=$(atlassian_get -G --data-urlencode "spaceKey=${SPACE_KEY}" --data-urlencode "title=${TITLE}" \
  "${BASE}/rest/api/content") \
  || { echo "Could not check ${SPACE_KEY} for a page titled \"${TITLE}\"" >&2; exit 1; }
EXISTING=$(jq -r '.results[0].id // empty' <<<"$FOUND")
if [[ -n "$EXISTING" ]]; then
  echo "A page titled \"${TITLE}\" already exists in ${SPACE_KEY}: ${BASE}/pages/viewpage.action?pageId=${EXISTING}" >&2
  exit 1
fi

payload_of "$TITLE" "$SPACE_KEY" "$PARENT_ID" "$BODY_FILE" > "$PAYLOAD_FILE"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "POST /rest/api/content  (space ${SPACE_KEY}, parent ${PARENT_ID})"
  jq '.body.storage.value |= "<\(length) chars of storage>"' "$PAYLOAD_FILE"
  if [[ ${#LABELS[@]} -gt 0 ]]; then
    echo "POST /rest/api/content/<new id>/label"
    labels_payload_of "${LABELS[@]}"
  fi
  exit 0
fi

HTTP_CODE=$(curl -s -o "$RESP_FILE" -w "%{http_code}" \
  -X POST "${BASE}/rest/api/content" \
  -u "${JIRA_USER}:${JIRA_TOKEN}" \
  -H "Content-Type: application/json" \
  -d @"$PAYLOAD_FILE")

echo "HTTP $HTTP_CODE" >&2
if [[ "$HTTP_CODE" != "200" ]]; then
  cat "$RESP_FILE" >&2
  exit 1
fi
jq -r '"\(.id)\n\(._links.base)\(._links.webui)"' "$RESP_FILE"

[[ ${#LABELS[@]} -gt 0 ]] || exit 0
PAGE_ID=$(jq -r '.id' "$RESP_FILE")
labels_payload_of "${LABELS[@]}" > "$PAYLOAD_FILE"
HTTP_CODE=$(curl -s -o "$RESP_FILE" -w "%{http_code}" \
  -X POST "${BASE}/rest/api/content/${PAGE_ID}/label" \
  -u "${JIRA_USER}:${JIRA_TOKEN}" \
  -H "Content-Type: application/json" \
  -d @"$PAYLOAD_FILE")
echo "HTTP $HTTP_CODE (labels)" >&2
if [[ "$HTTP_CODE" != "200" ]]; then
  echo "Page ${PAGE_ID} was created, but its labels were not added:" >&2
  cat "$RESP_FILE" >&2
  exit 4
fi
