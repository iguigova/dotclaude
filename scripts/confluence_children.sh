#!/usr/bin/env bash
# List the children of a Confluence page. Optionally recurse and/or fetch each
# child's body in one shot, in place of listing and then fetching each page.
#
# Usage:
#   confluence_children.sh <parent-id-or-url> [--recurse] [--with-body]
#   confluence_children.sh --self-test   # walks a fixture tree, no network
#
# Output JSON: an array of { id, title, parent_id, body? } objects.
# Without --with-body, just {id, title, parent_id} — cheap inventory.
# With --with-body, each entry also includes the `storage` representation.
#
# Exit 75, printing nothing, when the site does not answer a listing or a body.
#
# Examples:
#   confluence_children.sh 2338029587                       # Tickets hub, one level
#   confluence_children.sh 2338029587 --recurse             # full tree, no bodies
#   confluence_children.sh 2338029587 --recurse --with-body # full tree, with bodies (slow)

set -euo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"

# The walk is the contract, so the test runs this script against a stubbed
# read, which refuses any URL matching $STUB_REFUSE: a two-level tree whose bodies are each over 128 KiB, the
# kernel's cap on one argument, so a body passed to jq as an argument fails it.
if [[ "${1:-}" == "--self-test" ]]; then
  fx=$(mktemp -d); trap 'rm -rf "$fx"' EXIT
  self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  # shellcheck source=tap.sh
  . "$(dirname "$self")/tap.sh"
  mkdir -p "$fx/.claude/scripts"
  tap_project "$fx"
  head -c 200000 /dev/zero | tr '\0' x > "$fx/body"
  cat > "$fx/.claude/scripts/atlassian_lib.sh" <<'STUB'
ATLASSIAN_SITE=https://example.invalid
atlassian_curl() {
  case "$1" in
    */1/children\?limit=250) echo '{"results":[{"id":"2","title":"a"}],"_links":{"next":"/wiki/api/v2/pages/1/children?cursor=x"}}' ;;
    */1/children\?cursor=x) echo '{"results":[{"id":"3","title":"b\tc"}],"_links":{}}' ;;
    */2/children*) echo '{"results":[{"id":"4","title":"d"}]}' ;;
    */children*)   echo '{"results":[]}' ;;
    *body-format=storage) jq -Rs '{body: {storage: {value: .}}}' < "$PWD/body" ;;
  esac
}
atlassian_get() {
  # shellcheck disable=SC2053  # the refusal is a glob on purpose
  [[ -z "${STUB_REFUSE:-}" || "$1" != $STUB_REFUSE ]] || { echo "atlassian_lib.sh: HTTP 500 for $1" >&2; return 75; }
  atlassian_curl "$@"
}
STUB
  cd "$fx" || exit 2
  flat=$("$self" 1 | jq -c 'map([.id, .parent_id])')
  tree=$("$self" 1 --recurse | jq -c 'map([.id, .parent_id])')
  bodies=$("$self" 1 --recurse --with-body \
    | jq -c 'map([.id, .title, (.body | length)])') || bodies="exit $?"
  refused() {  # <pattern> <arg…> → "<exit>|<stdout>"
    local out rc=0
    out=$(STUB_REFUSE=$1 "$self" "${@:2}" 2>/dev/null) || rc=$?
    printf '%s|%s' "$rc" "$out"
  }
  want_flat='[["2","1"],["3","1"]]'
  want_tree='[["2","1"],["3","1"],["4","2"]]'
  want_bodies='[["2","a",200000],["3","b\tc",200000],["4","d",200000]]'
  tap_is "one level lists each child beside its parent, across every page of the listing" "$flat" "$want_flat"
  tap_is "--recurse lists the children's children" "$tree" "$want_tree"
  tap_is "each body over 128 KiB is inlined, and a tab in a title is kept" \
    "$bodies" "$want_bodies"
  tap_is "a body the site refuses is no answer, never an empty body" \
    "$(refused '*/3?body-format=storage' 1 --recurse --with-body)" '75|'
  tap_is "a listing the site refuses is no answer" "$(refused '*/2/children*' 1 --recurse)" '75|'
  tap_is "a later page of a listing the site refuses is no answer" "$(refused '*cursor=x' 1)" '75|'
  tap_end
fi

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <parent-id-or-url> [--recurse] [--with-body]" >&2
  exit 1
fi

REF="$1"; shift
RECURSE=0; WITH_BODY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --recurse)   RECURSE=1; shift ;;
    --with-body) WITH_BODY=1; shift ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

if [[ "$REF" =~ /pages/([0-9]+) ]]; then
  ROOT="${BASH_REMATCH[1]}"
elif [[ "$REF" =~ ^[0-9]+$ ]]; then
  ROOT="$REF"
else
  echo "Cannot extract page ID from: $REF" >&2
  exit 1
fi

# shellcheck disable=SC1091
# shellcheck source=atlassian_lib.sh
source "$("$PF" --script atlassian_lib.sh)"

BASE="${ATLASSIAN_SITE}/wiki/api/v2/pages"

# One JSON object per line for each child of the page. Pages travel between
# steps as lines on a pipe and are assembled once at the end: a page list or a
# body passed back to jq as an argument fails past the kernel's 128 KiB cap.
list_children () {  # <page id>
  local pid="$1" url="${BASE}/$1/children?limit=250" listing
  while [[ -n "$url" ]]; do
    listing=$(atlassian_get "$url") || return 75
    jq -c --arg pid "$pid" '.results[] | {id: .id, title: .title, parent_id: $pid}' <<<"$listing"
    url=$(next_url "$listing")
  done
}

# The site URL of a listing's next page, or nothing on its last.
next_url() {  # <listing>
  jq -r --arg site "$ATLASSIAN_SITE" '._links.next // empty | $site + .' <<<"$1"
}

# Each page line on stdin with its storage body added, or 75 at the first body
# the site does not answer.
with_bodies() {
  local page view
  while IFS= read -r page; do
    view=$(atlassian_get "${BASE}/$(jq -r '.id' <<<"$page")?body-format=storage") || return 75
    jq -c --argjson page "$page" '$page + {body: (.body.storage.value // "")}' <<<"$view"
  done
}

# BFS; every child page is one line of $pages.
pages="$(mktemp)"
trap 'rm -f "$pages"' EXIT
visited=" "
queue=("$ROOT")

while [[ ${#queue[@]} -gt 0 ]]; do
  current="${queue[0]}"
  queue=("${queue[@]:1}")
  [[ "$visited" == *" $current "* ]] && continue
  visited+="$current "

  children=$(list_children "$current") || exit 75
  [[ -n "$children" ]] || continue
  printf '%s\n' "$children" >> "$pages"

  if [[ "$RECURSE" -eq 1 ]]; then
    while IFS= read -r cid; do queue+=("$cid"); done < <(jq -r '.id' <<<"$children")
  fi
done

if [[ "$WITH_BODY" -eq 1 ]]; then
  bodies=$(with_bodies < "$pages") || exit 75
  jq -s '.' <<<"$bodies"
else
  jq -s '.' "$pages"
fi
