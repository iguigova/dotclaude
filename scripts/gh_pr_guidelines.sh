#!/usr/bin/env bash
# Emit the coding-guideline files relevant to a PR's changed files, so
# /review:pr Reads exactly the right ones. Reads the gh_pr_fetch.sh JSON on
# stdin (uses .meta.files[].path) and prints one absolute guideline path per
# line. Which file needs which guideline is guideline_gate.py's `needs`, the
# same list that holds an edit until its guidelines are read, so a review and
# an edit never go by different ones.
#
# Usage:
#   gh_pr_fetch.sh <ref> > "$D/pr.json"
#   gh_pr_guidelines.sh < "$D/pr.json"
#   gh_pr_guidelines.sh --self-test
#
# Output: newline-separated absolute paths (Read each silently before reviewing).
#
# Exit 0: printed. Exit 1: stdin is not a fetch blob, or the list could not be
# made; nothing is printed, since a short list reads as a PR that needs no more.
#
# GUIDELINES_DIR overrides the directory the paths are resolved in (the
# self-test uses it; leave it unset in normal use).
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd) || exit 1

if [[ "${1:-}" == "--self-test" ]]; then
  # shellcheck source=tap.sh
  . "$HERE/tap.sh"
  tmp=$(mktemp -d) || exit 2; trap 'rm -rf "$tmp"' EXIT
  for g in coding style python_coding ruby_coding accessibility; do : > "$tmp/${g}_guidelines.md"; done
  me="$HERE/$(basename "${BASH_SOURCE[0]}")"
  listed() {  # <stdin> -> the basenames printed, then the exit status
    local out st=0
    out=$(GUIDELINES_DIR="$tmp" "$me" <<<"$1" 2>/dev/null) || st=$?
    echo "$(sed "s#^$tmp/##" <<<"$out" | paste -sd' ') $st"
  }
  blob() { jq -nc '{meta: {files: [$ARGS.positional[] | {path: .}]}}' --args "$@"; }  # <path>…
  tap_is "a non-code change gets the two shared files" "$(listed "$(blob README.md)")" \
    "coding_guidelines.md style_guidelines.md 0"
  tap_is "a mixed PR gets every guideline its files need" \
    "$(listed "$(blob app/models/user.rb app/views/x.html.haml lib/y.py)")" \
    "accessibility_guidelines.md coding_guidelines.md python_coding_guidelines.md ruby_coding_guidelines.md style_guidelines.md 0"
  tap_is "input that is not a fetch blob prints nothing, exit 1" "$(listed '[]')" " 1"
  tap_is "input that is not JSON prints nothing, exit 1" "$(listed 'no')" " 1"
  for g in "$HERE"/../*_guidelines.md; do
    tap_run "${g##*/} is a file a review can read" test -s "$g"
  done
  tap_end
fi

# Stdin is read whole before anything is printed, so a broken fetch never
# looks like a PR that needs only the shared files.
paths=$(jq -r '.meta.files[].path' 2>/dev/null) || {
  echo "gh_pr_guidelines: expected gh_pr_fetch.sh JSON on stdin (.meta.files[].path)" >&2
  exit 1
}
"$HERE/guideline_gate.py" needs <<<"$paths" || exit 1
