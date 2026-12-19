#!/usr/bin/env bash
# backup_receive.sh — the one command the laptop's backup key may run on the
# machine that stores the large folders. It works below the folder it sits in.
#
# sshd runs it as the key's forced command and hands the request over in
# SSH_ORIGINAL_COMMAND, `<verb> <root>`, where <root> is personal/<name> or
# work/<name>. Names on stdin and stdout end in a NUL.
#
#   list  each file's size, modification time and path
#   put   unpack the tar on stdin into <root>
#   get   pack the files named on stdin
#   sums  the sha256 of each file named on stdin
#   drop  delete the files named on stdin, in a sessions root only
#
#   0   done
#   1   refused, or a tool failed; the reason is on stderr
#
# Usage:
#   SSH_ORIGINAL_COMMAND='list personal/Pictures' backup_receive.sh
#   backup_receive.sh --self-test
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

ROOT_RE='^(personal|work)/[A-Za-z0-9_-]+$'
SESSIONS_RE='^(personal|work)/sessions$'
# 1 MB in tar's units of 512 bytes: Windows sends small writes over ssh at a
# tenth of the speed.
BLOCKS=2048
# A name that leaves <root>: absolute, or with .. as one of its folders.
OUTSIDE_RE='(^|/)\.\.(/|$)|^/'

refuse() { echo "backup_receive.sh: $*" >&2; exit 1; }

# names — stdin's names again, once every one of them stays below <root>.
names() {
  local n
  local -a all=()
  mapfile -d '' -t all
  for n in "${all[@]}"; do
    [[ ! "$n" =~ $OUTSIDE_RE ]] || { echo "backup_receive.sh: $n leaves its folder" >&2; return 1; }
  done
  printf '%s\0' "${all[@]}"
}

open_root() {  # <root>
  [[ "$1" =~ $ROOT_RE ]] || refuse "no such folder: $1"
  mkdir -p "$BASE/$1" || refuse "cannot make $1"
  cd "$BASE/$1" || refuse "cannot open $1"
}

# named — run a command on the names from stdin, or not at all when one is bad.
named() {  # <command…>
  LIST=$(mktemp) || refuse "no temporary file"
  trap 'rm -f "$LIST"' EXIT
  names > "$LIST" || exit 1
  "$@" < "$LIST"
}

drop() {  # <root>
  [[ "$1" =~ $SESSIONS_RE ]] || refuse "only sessions expire, not $1"
  named xargs -0 -r rm -f --
}

serve() {  # <verb> <root>
  open_root "$2"
  case "$1" in
    list) find . -type f -printf '%s %T@ %P\0' ;;
    put)  tar -xf - ;;
    get)  named tar --null -T - -b "$BLOCKS" -cf - ;;
    sums) named xargs -0 -r sha256sum -z -b -- ;;
    drop) drop "$2" ;;
    *)    refuse "unknown request: $1" ;;
  esac
}

self_test() {
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  local self; self=$(cd "$(dirname "$0")" && pwd)/${0##*/}
  FX=$(mktemp -d) || exit 2; trap 'rm -rf "$FX"' EXIT
  mkdir -p "$FX/box" "$FX/src/d"; cp "$self" "$FX/box/r.sh"
  printf 'one' > "$FX/src/a b.txt"; printf 'two' > "$FX/src/d/é.txt"
  touch -d '2026-01-02 03:04:05 UTC' "$FX/src/a b.txt"
  ask() { SSH_ORIGINAL_COMMAND="$1" bash "$FX/box/r.sh"; }  # <request>
  no() { ask "$1" >/dev/null 2>&1 </dev/null; echo $?; }    # <request>
  tar -C "$FX/src" -cf - . | ask 'put personal/P'
  tap_is "put unpacks, and names keep spaces and accents" "$(cat "$FX/box/personal/P/a b.txt" "$FX/box/personal/P/d/é.txt")" onetwo
  tap_like "list gives size, time and path" "$(ask 'list personal/P' | tr '\0' '\n')" "*3 1767323045.0000000000 a b.txt*"
  tap_is "sums hashes the named files" "$(printf 'a b.txt\0' | ask 'sums personal/P' | tr '\0' '\n' | cut -d' ' -f1)" \
    "$(printf one | sha256sum | cut -d' ' -f1)"
  tap_is "get packs the named files" "$(printf 'd/é.txt\0' | ask 'get personal/P' | tar -xOf -)" two
  tap_is "get writes whole blocks of 1 MB" "$(printf 'd/é.txt\0' | ask 'get personal/P' | wc -c)" 1048576
  tap_is "a name leaving the folder is refused" "$(printf '../x\0' | ask 'sums personal/P' 2>/dev/null; echo $?)" 1
  tap_is "so is an absolute one" "$(printf '/etc/hostname\0' | ask 'get personal/P' 2>/dev/null | wc -c)" 0
  tap_is "two dots inside a name are a name" "$(printf 'no..pe\0' | ask 'drop personal/sessions'; echo $?)" 0
  printf x > "$FX/box/personal/sessions/s.zst"; printf y > "$FX/box/personal/sessions/t.zst"
  printf 's.zst\0' | ask 'drop personal/sessions'
  tap_is "drop deletes the named session alone" "$(ls "$FX/box/personal/sessions")" t.zst
  printf 't.zst\0../P/a b.txt\0' | ask 'drop personal/sessions' 2>/dev/null
  tap_is "one bad name among good ones deletes nothing" "$(ls "$FX/box/personal/sessions")" t.zst
  tap_is "drop refuses every other folder" "$(printf 'a b.txt\0' | ask 'drop personal/P' 2>/dev/null; echo $?)" 1
  tap_run "and deletes nothing there" test -f "$FX/box/personal/P/a b.txt"
  tap_is "a folder outside the two groups is refused" "$(no 'list other/P')$(no 'list personal/../x')$(no 'list')" 111
  tap_is "an unknown verb is refused" "$(no 'rm personal/P')" 1
  tap_is "an empty folder lists nothing" "$(ask 'list work/New' | wc -c)" 0
}

[[ "${1:-}" == --self-test ]] && { self_test; tap_end; exit; }
BASE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd) || refuse "no folder of its own"
read -r verb root <<<"${SSH_ORIGINAL_COMMAND:-}"
serve "${verb:-}" "${root:-}"
