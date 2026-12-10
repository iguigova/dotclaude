#!/usr/bin/env bash
# Fetch a single Confluence page by ID or URL. Normalizes URL→ID extraction
# so callers don't have to.
#
# Usage:
#   confluence_page.sh <id-or-url> [--expand <fields>]
#   confluence_page.sh <id-or-url> --to <dir>
#   confluence_page.sh --self-test   # runs against a stubbed API, no network
#
# Examples:
#   confluence_page.sh 2415788040
#   confluence_page.sh 2415788040 --expand body.storage,version,space
#   confluence_page.sh "https://acme.atlassian.net/wiki/spaces/X/pages/2415788040/Foo"
#
# Default expand: body.storage,version,space,ancestors.
# Output is the raw Confluence REST v1 page JSON.
#
# `--to <dir>` fetches the page for editing: it writes the storage body to
# <dir>/<id>.storage.html and the version that body is at to <dir>/<id>.version,
# then prints the body's path. `confluence_safe_update.sh --from` writes that
# file back against that version. Exit 1, writing nothing, when the response
# lacks either.
#
# Exit 75, printing and writing nothing, when the site does not answer the page.

set -euo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"
# shellcheck source=flag_lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/flag_lib.sh" || exit 1

# The id taken from a reference and the URL asked are the contract, so the test
# runs this script in a fixture project whose read prints its URL, or refuses
# while STUB_REFUSE is set.
if [[ "${1:-}" == "--self-test" ]]; then
  fx=$(mktemp -d); trap 'rm -rf "$fx"' EXIT
  self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  # shellcheck source=tap.sh
  . "$(dirname "$self")/tap.sh"
  mkdir -p "$fx/.claude/scripts"
  tap_project "$fx"
  cat > "$fx/.claude/scripts/atlassian_lib.sh" <<'STUB'
ATLASSIAN_SITE=https://example.invalid
atlassian_curl() {
  if [[ -n "${STUB_PAGE:-}" ]]; then printf '%s\n' "$*" > "$STUB_LOG"; cat "$STUB_PAGE"
  else printf '%s\n' "$*"; fi
}
atlassian_get() { [[ -z "${STUB_REFUSE:-}" ]] || { echo "atlassian_lib.sh: HTTP 404" >&2; return 75; }; atlassian_curl "$@"; }
STUB
  cd "$fx" || exit 2
  base=https://example.invalid/wiki/rest/api/content
  by_id=$(bash "$self" 2415788040)
  by_url=$(bash "$self" "https://x.atlassian.net/wiki/spaces/X/pages/2415788040/Foo")
  expand=$(bash "$self" 7 --expand body.storage)
  word_rc=0; bash "$self" Foo >/dev/null 2>&1 || word_rc=$?
  arg_rc=0; bash "$self" 7 --bogus >/dev/null 2>&1 || arg_rc=$?
  refused_rc=0; refused=$(STUB_REFUSE=1 bash "$self" 7 2>/dev/null) || refused_rc=$?
  to_refused_rc=0; STUB_REFUSE=1 bash "$self" 7 --to "$fx/refused" >/dev/null 2>&1 || to_refused_rc=$?
  # --to: the body lands byte for byte, with no newline added, beside its version.
  export STUB_LOG="$fx/asked" STUB_PAGE="$fx/page.json"
  jq -n '{version: {number: 12}, body: {storage: {value: "<p>a &amp; b</p>\n<p>c</p>"}}}' > "$STUB_PAGE"
  to_out=$(bash "$self" 7 --to "$fx/out")
  to_body=$(od -An -c "$fx/out/7.storage.html" | tr -s ' ' | tr -d '\n')
  to_ver=$(cat "$fx/out/7.version"); to_asked=$(cat "$STUB_LOG")
  both_rc=0; bash "$self" 7 --to "$fx/out" --expand version >/dev/null 2>&1 || both_rc=$?
  jq -n '{body: {storage: {value: "<p>x</p>"}}}' > "$STUB_PAGE"
  nover_rc=0; bash "$self" 8 --to "$fx/out" >/dev/null 2>&1 || nover_rc=$?
  jq -n '{version: {number: 3}}' > "$STUB_PAGE"
  nobody_rc=0; bash "$self" 9 --to "$fx/out" >/dev/null 2>&1 || nobody_rc=$?
  left=$(cd "$fx/out" && ls | paste -sd' ')
  unset STUB_PAGE
  want_body=' < p > a & a m p ; b < / p > \n < p > c < / p >'
  tap_is "an id asks for the page with its default expansion" \
    "$by_id" "$base/2415788040?expand=body.storage,version,space,ancestors"
  tap_is "a page URL asks for the same page as its id" "$by_url" "$by_id"
  tap_is "a given --expand replaces the default" "$expand" "$base/7?expand=body.storage"
  tap_is "a reference with no id is refused" "$word_rc" 1
  tap_is "an unknown argument is refused" "$arg_rc" 1
  tap_is "a page the site will not show is no answer, and prints nothing" "$refused_rc|$refused" "75|"
  tap_is "nor does --to write anything for it" "$to_refused_rc|$(ls "$fx/refused" 2>/dev/null)" "75|"
  tap_is "--to prints the path of the body it wrote" "$to_out" "$fx/out/7.storage.html"
  tap_is "--to writes the body verbatim" "$to_body" "$want_body"
  tap_is "--to writes the version beside the body" "$to_ver" 12
  tap_is "--to asks for the body and the version" \
    "$to_asked" "$base/7?expand=body.storage,version"
  tap_is "--to refuses --expand" "$both_rc" 1
  tap_is "a response with no version is refused" "$nover_rc" 1
  tap_is "a response with no body is refused" "$nobody_rc" 1
  tap_is "a refused response writes nothing" "$left" "7.storage.html 7.version"
  tap_end
fi

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <id-or-url> [--expand <fields> | --to <dir>]" >&2
  exit 1
fi

REF="$1"; shift
EXPAND=""
TO=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --expand) flag_value "$@"; EXPAND="$2"; shift 2 ;;
    --to)     flag_value "$@"; TO="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done
[[ -n "$TO" && -n "$EXPAND" ]] && {
  echo "confluence_page: --to fetches the body and version itself; drop --expand" >&2; exit 1; }

# Pull the ID out of a URL like .../pages/<id>/... or use the literal if numeric.
if [[ "$REF" =~ /pages/([0-9]+) ]]; then
  PAGE_ID="${BASH_REMATCH[1]}"
elif [[ "$REF" =~ ^[0-9]+$ ]]; then
  PAGE_ID="$REF"
else
  echo "Cannot extract page ID from: $REF" >&2
  exit 1
fi

# shellcheck disable=SC1091
# shellcheck source=atlassian_lib.sh
source "$("$PF" --script atlassian_lib.sh)"

if [[ -z "$TO" ]]; then
  atlassian_get "${ATLASSIAN_SITE}/wiki/rest/api/content/${PAGE_ID}?expand=${EXPAND:-body.storage,version,space,ancestors}"
  exit
fi

PAGE=$(atlassian_get "${ATLASSIAN_SITE}/wiki/rest/api/content/${PAGE_ID}?expand=body.storage,version") || exit 75
VERSION=$(jq -r '.version.number // empty' <<<"$PAGE" 2>/dev/null || true)
if [[ ! "$VERSION" =~ ^[0-9]+$ ]] \
     || ! jq -e '.body.storage.value | type == "string"' <<<"$PAGE" >/dev/null 2>&1; then
  echo "confluence_page: no storage body and version for page $PAGE_ID:" >&2
  head -5 <<<"$PAGE" >&2
  exit 1
fi
# Both land through temporaries, body first: a run cut off between the two moves
# leaves an older version beside a newer body, which the write refuses, never a
# newer version beside an older body, which it would accept.
mkdir -p "$TO"
BODY="$TO/$PAGE_ID.storage.html"
jq -j '.body.storage.value' <<<"$PAGE" > "$BODY.tmp"
printf '%s\n' "$VERSION" > "$TO/$PAGE_ID.version.tmp"
mv "$BODY.tmp" "$BODY"
mv "$TO/$PAGE_ID.version.tmp" "$TO/$PAGE_ID.version"
printf '%s\n' "$BODY"
