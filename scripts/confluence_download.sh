#!/usr/bin/env bash
# confluence_download.sh — download the attachments of a Confluence page or
# comment into a folder.
#
# A comment is content with its own id, so a file attached to a comment is
# reached by the comment's id, not the page's. The REST v2 API lists only a
# page's attachments, so the listing is a CQL search on the container, which
# reaches both; each attachment's v2 record gives its download link.
#
#   0   every asked attachment was written; one path per line on stdout, and
#       none for content with no attachments when no name was asked
#   1   no attachment has the asked name, or a title is not a plain file name
#   2   usage error
#   75  the attachment listing or a download failed
#
# Usage:
#   confluence_download.sh <content-id-or-url> <dir> [<filename>]
#   confluence_download.sh --self-test
#
# Examples:
#   confluence_download.sh 2790162491 /tmp/doc
#   confluence_download.sh 2790162491 /tmp/doc "API Documentation.pdf"
#
# With no <filename> it writes every attachment. A title holding a slash, or
# one that is "." or "..", is refused before anything is written.
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"
PAGE_URL_ID='/pages/([0-9]+)'
NUMERIC_ID='^[0-9]+$'

content_id() {  # <id-or-url>
  if [[ "$1" =~ $PAGE_URL_ID ]]; then printf '%s\n' "${BASH_REMATCH[1]}"
  elif [[ "$1" =~ $NUMERIC_ID ]]; then printf '%s\n' "$1"
  else echo "confluence_download: no content id in: $1" >&2; return 1; fi
}

plain_name() {  # <title>
  [[ "$1" != */* && "$1" != "." && "$1" != ".." && -n "$1" ]]
}

# One "<title>\t<download path>" line per attachment, or exit 75.
attachments() {  # <id>
  local listing ids att
  listing=$(atlassian_get -G --data-urlencode "cql=type=attachment AND container=$1" \
    --data-urlencode "limit=200" "${ATLASSIAN_SITE}/wiki/rest/api/content/search") \
    || { echo "confluence_download: listing the attachments of $1 failed" >&2; return 75; }
  jq -e '.results | type == "array"' <<<"$listing" >/dev/null 2>&1 \
    || { echo "confluence_download: no attachment listing for $1:" >&2; head -3 <<<"$listing" >&2; return 75; }
  ids=$(jq -r '.results[].id' <<<"$listing")
  while IFS= read -r att; do
    attachment_line "$att" || return 75
  done < <(lines_of "$ids")
}

# The "<title>\t<download path>" line of one attachment, from its v2 record.
attachment_line() {  # <attachment id>
  local record
  record=$(atlassian_get "${ATLASSIAN_SITE}/wiki/api/v2/attachments/$1") \
    || { echo "confluence_download: reading attachment $1 failed" >&2; return 75; }
  jq -er '[.title, .downloadLink] | @tsv' <<<"$record" 2>/dev/null \
    || { echo "confluence_download: no title and link for attachment $1" >&2; return 75; }
}

# The lines of a list, and none for an empty one: a here-string always feeds one.
lines_of() { [[ -z "$1" ]] || printf '%s\n' "$1"; }  # <list>

fetch() {  # <dir> <title> <download path>
  atlassian_curl -f -L -o "$1/$2" "${ATLASSIAN_SITE}/wiki$3" \
    || { echo "confluence_download: downloading $2 failed" >&2; rm -f "$1/$2"; return 75; }
  printf '%s\n' "$1/$2"
}

check_titles() {  # <list>
  local title path
  while IFS=$'\t' read -r title path; do
    plain_name "$title" || { echo "confluence_download: refusing title: $title" >&2; return 1; }
  done < <(lines_of "$1")
}

# Every title is checked before the first download, so a bad one writes nothing.
download() {  # <id> <dir> [<filename>]
  local id=$1 dir=$2 want=${3:-} list title path found=0
  list=$(attachments "$id") || return $?
  check_titles "$list" || return 1
  mkdir -p "$dir" || return 2
  while IFS=$'\t' read -r title path; do
    [[ -z "$want" || "$title" == "$want" ]] || continue
    fetch "$dir" "$title" "$path" || return $?
    found=1
  done < <(lines_of "$list")
  [[ "$found" -eq 1 || -z "$want" ]] || { echo "confluence_download: $id has no attachment named: $want" >&2; return 1; }
}

if [[ "${1:-}" == "--self-test" ]]; then
  fx=$(mktemp -d) || exit 2; trap 'rm -rf "$fx"' EXIT
  self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  # shellcheck source=tap.sh
  . "$(dirname "$self")/tap.sh"
  mkdir -p "$fx/.claude/scripts"
  tap_project "$fx"
  # The stub serves $STUB_LIST for the search, each attachment's record from
  # $STUB_RECORDS, refusing one it has no file for, and writes the URL it was
  # asked into the -o file for a download, failing a URL that holds "broken";
  # a search of content 404 answers that status.
  cat > "$fx/.claude/scripts/atlassian_lib.sh" <<'STUB'
ATLASSIAN_SITE=https://example.invalid
atlassian_curl() {
  local out="" url
  for url in "$@"; do :; done
  while [[ $# -gt 0 ]]; do [[ "$1" == -o ]] && out=$2; shift; done
  [[ "$url" == *broken* ]] && return 22
  if [[ -n "$out" ]]; then printf '%s' "$url" > "$out"
  elif [[ "$url" == */attachments/* ]]; then cat "$STUB_RECORDS/${url##*/}.json"
  else cat "$STUB_LIST"; fi
}
atlassian_get() {
  [[ "$*" != *container=404* ]] || { echo "atlassian_lib.sh: HTTP 404 for ${!#}" >&2; return 75; }
  [[ "${!#}" != */attachments/* || -f "$STUB_RECORDS/${!###*/}.json" ]] \
    || { echo "atlassian_lib.sh: HTTP 404 for ${!#}" >&2; return 75; }
  atlassian_curl "$@"
}
STUB
  cd "$fx" || exit 2
  export STUB_LIST="$fx/list.json" STUB_RECORDS="$fx/records"
  run() { bash "$self" "$@" >/dev/null 2>&1; echo $?; }
  # listing — the search finds one attachment per record, each with its v2 record.
  listing() {  # <records json>
    local i n
    rm -rf "$STUB_RECORDS"; mkdir -p "$STUB_RECORDS"
    n=$(jq length <<<"$1")
    jq -n --argjson n "$n" '{results: [range($n) | {id: "att\(.)"}]}' > "$STUB_LIST"
    for ((i = 0; i < n; i++)); do jq ".[$i]" <<<"$1" > "$STUB_RECORDS/att$i.json"; done
  }
  two='[{"title":"a b (1).pdf","downloadLink":"/download/a.pdf"},
        {"title":"c.txt","downloadLink":"/download/c.txt"}]'
  listing "$two"
  all=$(bash "$self" 7 "$fx/all")
  one=$(bash "$self" "https://x.atlassian.net/wiki/spaces/X/pages/7/Foo" "$fx/one" c.txt)
  tap_is "with no name every attachment is written, one path a line" \
    "$all" "$fx/all/a b (1).pdf
$fx/all/c.txt"
  tap_is "a download asks the site's wiki path for the file" \
    "$(cat "$fx/all/a b (1).pdf")" "https://example.invalid/wiki/download/a.pdf"
  tap_is "a page URL reaches the same content, and a name writes only that file" \
    "$one" "$fx/one/c.txt"
  tap_is "only the named file lands" "$(ls "$fx/one")" "c.txt"
  tap_is "a run that writes what was asked exits 0" "$(run 7 "$fx/ok" c.txt)" 0
  tap_is "a listing the site refuses is no answer" "$(run 404 "$fx/gone")" 75
  tap_is "a name no attachment has is refused" "$(run 7 "$fx/none" nope.pdf)" 1
  tap_is "a reference with no id is a usage error" "$(run Foo "$fx/x")" 2
  tap_is "a missing folder is a usage error" "$(run 7)" 2
  rm "$STUB_RECORDS/att1.json"
  tap_is "an attachment record the site refuses is no answer" "$(run 7 "$fx/norecord")" 75
  listing '[]'
  tap_is "content with no attachments writes nothing, and exits 0 with no name asked" \
    "$(bash "$self" 7 "$fx/empty"; echo "exit $?")" "exit 0"
  tap_is "content with no attachments has no attachment by any name" "$(run 7 "$fx/empty" a.pdf)" 1
  listing '[{"title":"../evil","downloadLink":"/download/e"},
            {"title":"ok.txt","downloadLink":"/download/ok"}]'
  tap_is "a title with a slash is refused" "$(run 7 "$fx/bad")" 1
  tap_is "a refused title writes nothing" "$(ls "$fx/bad" 2>/dev/null)" ""
  listing '[{"title":"..","downloadLink":"/download/d"}]'
  tap_is "a title of two dots is refused" "$(run 7 "$fx/dots")" 1
  listing '[{"title":".","downloadLink":"/download/d"}]'
  tap_is "a title of one dot is refused" "$(run 7 "$fx/dot")" 1
  listing '[{"title":"x.pdf","downloadLink":"/download/broken"}]'
  tap_is "a failed download is no answer" "$(run 7 "$fx/fail")" 75
  tap_is "a failed download leaves no partial file" "$(ls "$fx/fail")" ""
  printf 'not json' > "$STUB_LIST"
  tap_is "a listing that is not JSON is no answer" "$(run 7 "$fx/nojson")" 75
  tap_is "plain_name accepts a name with spaces" "$(plain_name "a b.pdf"; echo $?)" 0
  tap_is "plain_name refuses an empty title" "$(plain_name ""; echo $?)" 1
  tap_end
fi

[[ $# -ge 2 && $# -le 3 ]] || { echo "Usage: confluence_download.sh <content-id-or-url> <dir> [<filename>]" >&2; exit 2; }
ID=$(content_id "$1") || exit 2
# shellcheck disable=SC1091
# shellcheck source=atlassian_lib.sh
source "$("$PF" --script atlassian_lib.sh)" || exit 75
download "$ID" "$2" "${3:-}"
