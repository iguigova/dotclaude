# shellcheck shell=bash
# memcap.sh — memory guardrails for interactive shells
# Added 2026-07-16. A runaway process (e.g. a leaking pytest suite) used to fill
# all RAM; systemd-oomd then killed the browser and the desktop crashed. These
# wrappers run claude/python/pytest inside a transient systemd scope with a hard
# MemoryMax, so a runaway is OOM-killed *inside its own cgroup* and the desktop
# is never touched. Nested calls (e.g. pytest spawned by claude) are not
# re-scoped — the outermost cap covers the whole process tree.
# Remove by deleting this file and its `source` line in ~/.bashrc.
#
# Usage:
#   . ~/.claude/shell/memcap.sh        # from ~/.bashrc
#   bash memcap.sh --self-test

if [[ "${BASH_SOURCE[0]}" == "$0" ]] && [[ "${1:-}" == --self-test ]]; then
  # shellcheck source=../scripts/tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/../scripts/tap.sh"
  self=$(cd "$(dirname "$0")" && pwd)/${0##*/}
  fx=$(mktemp -d) || exit 2; trap 'rm -rf "$fx"' EXIT
  mkdir -p "$fx/bin" "$fx/home/.claude/scripts"
  # Stand-ins that print how they were called: systemd-run sets each -E and runs what it was given.
  cat > "$fx/bin/systemd-run" <<'STUB'
#!/usr/bin/env bash
echo "systemd-run $*"
while [[ "$1" == -* ]]; do case "$1" in -E) export "$2"; shift ;; -p) shift ;; esac; shift; done
exec "$@"
STUB
  cat > "$fx/bin/claude" <<'STUB'
#!/usr/bin/env bash
echo "claude cfg=${CLAUDE_CONFIG_DIR:-none} capped=${MEMCAP_ACTIVE:-no} $*"
STUB
  cat > "$fx/home/.claude/scripts/claude_account.sh" <<'STUB'
#!/usr/bin/env bash
printf '%s' "${ACCOUNT_DIR:-}"
STUB
  chmod +x "$fx/bin/"* "$fx/home/.claude/scripts/claude_account.sh"
  # MEMCAP is what the shell starts with as MEMCAP_ACTIVE, and DIRS its PATH: none, and the
  # stand-ins before the system's, unless a case sets them.
  shell() {  # <flags> <command> — what a shell with memcap sourced prints, the stand-ins first on PATH
    env -u CLAUDE_CONFIG_DIR -u CLAUDE_DEFAULT_ACCOUNT HOME="$fx/home" MEMCAP_ACTIVE="${MEMCAP:-}" PATH="${DIRS:-$fx/bin:/usr/bin:/bin}" \
      "$BASH" --norc --noprofile "$1" -c ". '$self'; $2" 2>/dev/null
  }
  tap_is "a non-interactive shell gets no wrappers" "$(shell -c 'type -t claude')" "file"
  tap_is "an interactive one wraps claude, pytest and python" "$(shell -ic 'type -t claude pytest python python3')" \
    $'function\nfunction\nfunction\nfunction'
  tap_like "claude runs in a scope capped at 12G, marked as capped" "$(shell -ic 'claude hi')" \
    "systemd-run --user --scope --quiet --collect -p MemoryMax=12G -p MemorySwapMax=2G -E MEMCAP_ACTIVE=1 $fx/bin/claude hi*claude cfg=none capped=1 hi"
  tap_like "claude runs under the account its project names" "$(ACCOUNT_DIR=/acct shell -ic 'claude')" \
    "*claude cfg=/acct capped=1 "
  tap_like "claude-me runs capped with no config dir, not the project's account" "$(ACCOUNT_DIR=/acct shell -ic 'claude-me hi')" \
    "*claude cfg=none capped=1 hi"
  tap_is "a call already inside a cap is not capped again" "$(MEMCAP=1 shell -ic 'claude hi')" \
    "claude cfg=none capped=1 hi"
  tap_is "a command not installed runs no scope" "$(shell -ic '_memcap no-such-command 8G 1G; true')" ""
  tap_like "python is capped at 8G" "$(shell -ic 'python3 -c pass')" "*-p MemoryMax=8G -p MemorySwapMax=1G *"
  rm "$fx/bin/systemd-run"
  tap_is "with no systemd-run, there are no wrappers" "$(DIRS="$fx/bin" shell -ic 'type -t claude')" "file"
  tap_end
  exit
fi

case $- in *i*) ;; *) return ;; esac        # interactive shells only
command -v systemd-run >/dev/null 2>&1 || return

_memcap() {                                  # _memcap <name> <MemoryMax> <MemorySwapMax> [args...]
    local name=$1 max=$2 swap=$3; shift 3
    local bin; bin=$(type -P "$name")        # real executable, ignoring this function
    if [ -z "$bin" ] || [ -n "$MEMCAP_ACTIVE" ]; then
        command "$name" "$@"; return         # already capped by an outer scope, or not found
    fi
    systemd-run --user --scope --quiet --collect \
        -p MemoryMax="$max" -p MemorySwapMax="$swap" \
        -E MEMCAP_ACTIVE=1 "$bin" "$@"
}

# claude also runs under the account its project names in `.claude/config_dir`
# (~/.claude/scripts/claude_account.sh); with none, the default ~/.claude.
claude() {
    local cfg=
    [ -n "${CLAUDE_DEFAULT_ACCOUNT:-}" ] || cfg=$(~/.claude/scripts/claude_account.sh dir)
    if [ -n "$cfg" ]; then CLAUDE_CONFIG_DIR=$cfg _memcap claude 12G 2G "$@"
    else _memcap claude 12G 2G "$@"; fi
}
# claude-me runs claude under the default account, whatever the project names.
# CLAUDE_CONFIG_DIR stays unset: Claude Code keeps the default account's state in
# ~/.claude.json, and setting the variable to ~/.claude moves it to ~/.claude/.claude.json.
claude-me() { CLAUDE_DEFAULT_ACCOUNT=1 claude "$@"; }
pytest() { _memcap pytest   8G 1G "$@"; }
python()  { _memcap python   8G 1G "$@"; }
python3() { _memcap python3  8G 1G "$@"; }
