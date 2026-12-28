#!/usr/bin/env bash
# page_shots.sh — see a local page as its readers will: wide, on a phone, and
# printed. Headless Chrome renders the three at once.
#
# Writes <folder>/wide.png, narrow.png, print.pdf and print-1.png, one per
# printed sheet, and prints how many sheets it takes.
#
#   0   rendered, on one sheet
#   1   rendered, on more than one sheet
#   2   usage, or no such page
#   75  Chrome or pdftoppm gave no render
#
# Usage:
#   page_shots.sh <page.html> <folder>
#   page_shots.sh --self-test
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

WIDE=1400,1100
NARROW=500,2400   # the narrowest window headless Chrome opens

# chrome — one render, in a profile of its own so three can run at once.
chrome() {  # <profile> <page> <option…>
  local profile=$1 page=$2; shift 2
  timeout 45 google-chrome --headless=new --user-data-dir="$profile" --hide-scrollbars \
    --virtual-time-budget=4000 "$@" "file://$page" >&2
}

render() {  # <page> <folder> <scratch>
  chrome "$3/wide" "$1" --window-size="$WIDE" --screenshot="$2/wide.png" &
  chrome "$3/narrow" "$1" --window-size="$NARROW" --screenshot="$2/narrow.png" &
  chrome "$3/print" "$1" --no-pdf-header-footer --print-to-pdf="$2/print.pdf" &
  wait
}

self_test() {
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  local d self
  self="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
  d=$(mktemp -d); mkdir "$d/bin"
  # Chrome's stand-in writes the file each option names; pdftoppm's writes SHEETS sheets.
  # shellcheck disable=SC2016  # the stand-ins expand these when they run
  printf '%s\n' '#!/usr/bin/env bash' 'echo "$*" >> "$LOG"' '[[ -z "${DEAD:-}" ]] || exit 1' \
    'for a in "$@"; do case "$a" in --screenshot=*|--print-to-pdf=*) echo x > "${a#*=}" ;; esac; done' > "$d/bin/google-chrome"
  # shellcheck disable=SC2016
  printf '%s\n' '#!/usr/bin/env bash' 'for n in $(seq "$SHEETS"); do echo x > "${*: -1}-$n.png"; done' > "$d/bin/pdftoppm"
  chmod +x "$d/bin/"*
  echo '<p>x' > "$d/page.html"
  run() { (cd "$d" && PATH="$d/bin:$PATH" LOG="$d/log" "$self" "$@" 2>/dev/null; echo "exit $?"); }

  tap_is "a page that prints on one sheet passes" "$(SHEETS=1 run page.html out)" $'sheets: 1\nexit 0'
  tap_is "each view is written" "$(cd "$d/out" && echo *)" "narrow.png print-1.png print.pdf wide.png"
  tap_like "a relative page reaches Chrome as a whole path" "$(cat "$d/log")" "*file://$d/page.html*"
  tap_is "a page that runs to two sheets fails" "$(SHEETS=2 run page.html out)" $'sheets: 2\nexit 1'
  tap_is "a sheet left by an earlier run is not counted" "$(SHEETS=1 run page.html out)" $'sheets: 1\nexit 0'
  tap_is "a Chrome that renders nothing is no answer, whatever an earlier run left" \
    "$(SHEETS=1 DEAD=1 run page.html out)" "exit 75"
  tap_is "a PDF with no sheets is no answer" "$(SHEETS=0 run page.html out)" "exit 75"
  tap_is "a page that is not there is a usage error" "$(run none.html out)" "exit 2"
  tap_is "a missing folder argument is a usage error" "$(run page.html)" "exit 2"
  rm -rf "$d"
  tap_end
}
case "${1:-}" in --self-test) self_test ;; esac

[[ $# -eq 2 ]] || { echo "page_shots: a page and a folder, see --help" >&2; exit 2; }
[[ -f "$1" ]] || { echo "page_shots: no page at $1" >&2; exit 2; }
page=$(realpath "$1")
mkdir -p "$2" || exit 2
out=$(realpath "$2")
rm -f "$out"/{wide,narrow}.png "$out"/print.pdf "$out"/print-*.png
scratch=$(mktemp -d) || exit 2; trap 'rm -rf "$scratch"' EXIT

render "$page" "$out" "$scratch"
for view in wide.png narrow.png print.pdf; do
  [[ -s "$out/$view" ]] || { echo "page_shots: Chrome wrote no $view" >&2; exit 75; }
done
pdftoppm -r 110 -png "$out/print.pdf" "$out/print" >&2
sheets=$(find "$out" -name 'print-*.png' | wc -l)
[[ "$sheets" -gt 0 ]] || { echo "page_shots: pdftoppm drew no sheet" >&2; exit 75; }
echo "sheets: $sheets"
[[ "$sheets" -eq 1 ]]
