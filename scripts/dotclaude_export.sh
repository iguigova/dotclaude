#!/usr/bin/env bash
# Export the publishable part of ~/.claude into a clone of the public dotclaude
# repo, and commit it there. ~/.claude itself stays private: its history, session
# histories and memory are never exported.
#
# Usage:
#   dotclaude_export.sh [-m "<message>"] <target-clone>
#   dotclaude_export.sh --scan [<source>]
#   dotclaude_export.sh --self-test
#
# The copy is the allowlist below as committed at the source's HEAD, read with
# `git archive`, so another session's uncommitted work is never exported. It
# holds what only the public repo has too: index.html, the page GitHub Pages
# serves, README.md, LICENSE, and .github, the workflow that runs the
# self-tests on every push and publishes the page with what they printed. The
# target must be clean, so a refusal can restore it exactly. It keeps only its
# .git and .claude, the clone's own session history, which the clone's
# .git/info/exclude ignores, so it is never read and never published; every
# other file is replaced by the copy, so a file removed from the source is
# removed from the target too.
#
# A plugin installs from its own folder alone, so the scripts plugin/ runs are
# copied into the export's plugin/scripts/ from its scripts/. The source holds
# each once, and the copy's selftest runs the bundled ones too.
#
# The copy is refused, and nothing is committed, when any of these hit:
#   - a line of the denylist: one extended regex per line, matched without
#     case. It lives in the source as dotclaude_denylist.txt and is not on the
#     allowlist, because it names exactly what must not be published.
#   - a token shape: GitHub, Slack, AWS, Google OAuth, Anthropic keys, or a
#     private key block. AWS's documented example key is a fixture and passes.
#   - a Slack user, channel or group id, which names a real person or room.
#     An id of all zeros after its letter, such as U00000000, is a fixture.
#   - an email address outside the example domains, the top-level domains
#     reserved for examples (.example, .invalid, .test, .localhost) and the
#     commit trailer's. The tail of a name@x@y chain, such as lizard's
#     function@lines@file, is no address; a handle like @a@host.example is.
#   - a binary file, which the checks above read as text and cannot see into.
# A hit is reported as path:line and its reason, never the line, since the hit
# may be the secret itself. The copy's own `scripts/selftest.sh --copy` must
# then pass on it; a refusal there prints the copy's FAIL and `not ok` lines.
#
# --scan runs the same scan on the allowlist as committed at the source's
# HEAD, with no target, and exits 1 on any hit. tooling_commit.sh runs it
# after each commit in the source, so the session that made a hit sees it.
#
# The commit message names the source commit. This script never pushes.
#
# DOTCLAUDE_SRC overrides the source repo (default ~/.claude).
# Exit 0 committed, nothing to commit or a clean scan, 1 refused or a hit, 2 usage.
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

ALLOW=(CLAUDE.md credo.md ARCHITECTURE.md architecture '*_guidelines.md' statusline.sh settings.json keybindings.json skill_triggers.json shell skills scripts
       voices index.html pages README.md LICENSE .github .claude-plugin plugin)
PLUGIN_SCRIPTS=(ask_gate.py block_gate.py hook_lib.py tap.py)
KEEP=(.git .claude)
TOKENS='gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|GOCSPX-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----'
TOKEN_OK='^AKIAIOSFODNN7EXAMPLE$'  # AWS's documented example key, used as a fixture
SLACK_ID='\b[UWCGD]0[0-9A-Z]{7,10}\b'
SLACK_OK='^[UWCGD]0+$'
EMAIL='[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
CHAIN="([A-Za-z0-9._%+-]+@)?$EMAIL"  # a match holding two @ is the tail of a chain
EMAIL_OK='@(example\.(com|org|net)|test\.com|([A-Za-z0-9-]+\.)*(example|invalid|test|localhost))$|^git@github\.com$|^noreply@anthropic\.com$'

die()   { echo "dotclaude_export.sh: $*" >&2; exit 1; }
usage() { echo "usage: dotclaude_export.sh [-m <message>] <target-clone> | --scan [<source>]" >&2; exit 2; }

# files <dir> — every file `git add -A` would leave in the commit, as a path
# under <dir>: tracked or untracked, never ignored. The scan reads exactly
# these, so the clone's own ignored .claude is never read and never refuses,
# and a kept README or a new file the clone forgot to ignore is still read.
files() { git -C "$1" ls-files -co --exclude-standard | sed "s|^|$1/|"; }

# report <dir> <reason> <grep flags>… — print each matching line as
# path:line [reason], never the line itself, since a hit may be a secret.
# Status 1 on any hit. Each file is grepped alone, so a colon in a path such as
# skills/review:bot cannot be mistaken for the line-number separator.
report() {
  local dir=$1 reason=$2 hit=0 f n; shift 2
  while IFS= read -r f; do
    while IFS= read -r n; do
      printf '%s:%s [%s]\n' "${f#"$dir/"}" "$n" "$reason"; hit=1
    done < <(grep -nI "$@" "$f" | cut -d: -f1)
  done < <(files "$dir" | xargs -r -d '\n' grep -slI "$@")
  return "$hit"
}

# scan <dir> <denylist> — print every hit as path:line [reason]; status 1 on any.
scan() {
  local dir=$1 deny=$2 hits=0
  scan_binary "$dir" || hits=1
  scan_denylist "$dir" "$deny" || hits=1
  scan_shape "$dir" "$TOKENS" "$TOKEN_OK" "token shape" || hits=1
  scan_shape "$dir" "$SLACK_ID" "$SLACK_OK" "slack id" || hits=1
  scan_emails "$dir" || hits=1
  return "$hits"
}

# scan_binary <dir> — a NUL byte is what grep takes for binary, and binary is
# what -I skips, so each such file is a hit of its own.
scan_binary() {
  local dir=$1 f hits=0
  while IFS= read -r f; do
    printf '%s [binary]\n' "${f#"$dir/"}"; hits=1
  done < <(files "$dir" | xargs -r -d '\n' grep -slaP '\x00')
  return "$hits"
}

# scan_denylist <dir> <denylist> — each regex line of the denylist; a blank or
# # line is none.
scan_denylist() {
  local dir=$1 deny=$2 re hits=0
  [[ -s "$deny" ]] || return 0
  while IFS= read -r re; do
    [[ -z "$re" || "$re" == \#* ]] && continue
    report "$dir" denylist -iE -e "$re" || hits=1
  done < "$deny"
  return "$hits"
}

# scan_shape <dir> <regex> <fixture-regex> <reason> — every match of the shape
# but one the fixture regex takes whole.
scan_shape() {
  local dir=$1 re=$2 ok=$3 reason=$4 f n e hits=0
  while IFS= read -r f; do
    while IFS=: read -r n e; do
      [[ "$e" =~ $ok ]] && continue
      printf '%s:%s [%s]\n' "${f#"$dir/"}" "$n" "$reason"; hits=1
    done < <(grep -noIE -e "$re" "$f")
  done < <(files "$dir" | xargs -r -d '\n' grep -slIE -e "$re")
  return "$hits"
}

# scan_emails <dir> — every address but an example one or the tail of a chain.
scan_emails() {
  local dir=$1 f n e hits=0
  while IFS= read -r f; do
    while IFS=: read -r n e; do
      [[ "$e" == *@*@* ]] && continue
      grep -qE "$EMAIL_OK" <<<"$e" && continue
      printf '%s:%s [email]\n' "${f#"$dir/"}" "$n"; hits=1
    done < <(grep -noIE -e "$CHAIN" "$f")
  done < <(files "$dir" | xargs -r -d '\n' grep -slIE -e "$EMAIL")
  return "$hits"
}

# present_allowed <src> — each top-level name at <src>'s HEAD that an ALLOW
# entry matches. The allowlist says what may be published, so an entry the
# source does not hold is left out rather than refused.
present_allowed() {
  local name entry
  while IFS= read -r name; do
    for entry in "${ALLOW[@]}"; do
      # shellcheck disable=SC2053  # an entry may be a glob on purpose
      [[ "$name" == $entry ]] && { printf '%s\n' "$name"; break; }
    done
  done < <(git -C "$1" ls-tree --name-only HEAD)
}

# archive_allowed <src> — a tar of the allowlisted part of <src>'s HEAD. With
# no names, git archive would take the whole tree, so that is refused.
archive_allowed() {
  local -a names
  mapfile -t names < <(present_allowed "$1")
  [[ "${#names[@]}" -gt 0 ]] || { echo "dotclaude_export.sh: $1 holds nothing on the allowlist" >&2; return 1; }
  git -C "$1" archive HEAD -- "${names[@]}"
}

# scan_head <src> — scan the allowlist as committed at <src>'s HEAD, in a
# scratch repo so files() lists it as the export would.
scan_head() {
  local src=$1 tmp st
  git -C "$src" rev-parse --verify -q HEAD >/dev/null || die "$src is not a git repo with a commit"
  tmp=$(mktemp -d); git init -q "$tmp"
  archive_allowed "$src" | tar -x -C "$tmp" || { rm -rf "$tmp"; die "git archive of $src failed"; }
  scan "$tmp" "$src/dotclaude_denylist.txt"; st=$?
  rm -rf "$tmp"; return "$st"
}

# refuse <target> <reason> — put the clean target back as it was, index
# included, then exit 1.
refuse() {
  git -C "$1" reset -q --hard; git -C "$1" clean -qfd
  die "refused: $2; the target is restored"
}

# check_ends <src> <target> — die unless the source has a commit and the target
# is the clean root of a clone.
check_ends() {
  local src=$1 dst=$2
  git -C "$src" rev-parse --verify -q HEAD >/dev/null || die "$src is not a git repo with a commit"
  git -C "$dst" rev-parse --git-dir >/dev/null 2>&1 || die "$dst is not a git clone"
  [[ "$(git -C "$dst" rev-parse --show-toplevel)" == "$(realpath "$dst")" ]] || die "$dst is not the root of its clone"
  [[ -z "$(git -C "$dst" status --porcelain)" ]] || die "$dst has uncommitted changes; commit or remove them first"
}

# clear_target <target> — remove every file but what KEEP names.
clear_target() {
  local f k
  for f in "$1"/* "$1"/.[!.]*; do
    [[ -e "$f" ]] || continue
    for k in "${KEEP[@]}"; do [[ "$(basename "$f")" == "$k" ]] && continue 2; done
    rm -rf -- "$f"
  done
}

# bundle_plugin <target> — copy the scripts the plugin's hooks run into it.
bundle_plugin() {
  local f
  [[ -d "$1/plugin" ]] || return 0
  mkdir -p "$1/plugin/scripts"
  for f in "${PLUGIN_SCRIPTS[@]}"; do cp -p -- "$1/scripts/$f" "$1/plugin/scripts/$f" || return 1; done
}

export_to() {  # <src> <target> <message>
  local src=$1 dst=$2 msg=$3 sha log
  check_ends "$src" "$dst"
  sha=$(git -C "$src" rev-parse --short HEAD)
  clear_target "$dst"
  archive_allowed "$src" | tar -x -C "$dst" || die "git archive of $src failed"
  bundle_plugin "$dst" || refuse "$dst" "the plugin runs a script the copy does not hold"

  scan "$dst" "$src/dotclaude_denylist.txt" >&2 || refuse "$dst" "the copy holds the hits above"
  [[ -x "$dst/scripts/selftest.sh" ]] || refuse "$dst" "the copy has no executable scripts/selftest.sh"
  # Staged before the selftest runs, so what the selftest leaves in the tree,
  # bytecode or a scratch file, is put back out and never committed.
  git -C "$dst" add -A
  # The copy is scanned already, so its failing checks are safe to show.
  log=$("$dst/scripts/selftest.sh" --copy 2>&1) \
    || { grep -E 'FAIL|not ok' <<<"$log" >&2; refuse "$dst" "scripts/selftest.sh fails on the copy, at the checks above"; }
  git -C "$dst" checkout -q -- .; git -C "$dst" clean -qfd

  git -C "$dst" diff --cached --quiet && { echo "nothing to commit: the target matches $sha"; return 0; }
  git -C "$dst" commit -q -m "${msg:-Export from ~/.claude}" -m "Source commit: $sha" || die "commit failed"
  git -C "$dst" rev-parse --short HEAD
}

self_test() {
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  local out head f
  FX=$(mktemp -d); trap 'rm -rf "$FX"' EXIT
  local fx=$FX
  g() { git -C "$1" -c user.name=t -c user.email=t@example.com "${@:2}"; }

  mkdir -p "$fx/src/scripts" "$fx/src/skills/a" "$fx/src/commands" "$fx/src/projects"
  for f in credo.md statusline.sh settings.json commands/c.md; do echo "$f" > "$fx/src/$f"; done
  # It leaves bytecode behind, as a Python selftest does.
  printf '%s\n' '#!/usr/bin/env bash' 'mkdir -p "${0%/*}/__pycache__"; : > "${0%/*}/__pycache__/x.pyc"' \
    > "$fx/src/scripts/selftest.sh"
  chmod +x "$fx/src/scripts/selftest.sh"
  echo "rules" > "$fx/src/CLAUDE.md"; echo "go" > "$fx/src/go_coding_guidelines.md"
  echo "skill" > "$fx/src/skills/a/SKILL.md"; echo "private" > "$fx/src/projects/history.md"
  printf 'secret-co\n\n# a comment\n' > "$fx/src/dotclaude_denylist.txt"
  echo "page" > "$fx/src/index.html"; echo "readme" > "$fx/src/README.md"; echo "mit" > "$fx/src/LICENSE"
  mkdir -p "$fx/src/.github/workflows"; echo "on: push" > "$fx/src/.github/workflows/selftest.yml"
  g "$fx/src" init -q; g "$fx/src" add -A; g "$fx/src" commit -qm one
  g "$fx" init -q dst; echo "stale" > "$fx/dst/old.md"; echo "stale" > "$fx/dst/.gitignore"
  g "$fx/dst" add -A; g "$fx/dst" commit -qm init
  mkdir "$fx/dst/.claude"; echo "history" > "$fx/dst/.claude/session_history.md"
  echo ".claude/" >> "$fx/dst/.git/info/exclude"

  run() { (export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
           export_to "$fx/src" "$fx/dst" "$1") 2>&1; }

  out=$(run "first export") && tap_ok "a clean export succeeds" || tap_not_ok "a clean export succeeds" "$out"
  [[ -f "$fx/dst/CLAUDE.md" && -f "$fx/dst/go_coding_guidelines.md" && -f "$fx/dst/skills/a/SKILL.md" ]] && tap_ok "the allowlist is copied" || tap_not_ok "the allowlist is copied" "allowlist missing"
  [[ -f "$fx/dst/index.html" && -f "$fx/dst/README.md" && -f "$fx/dst/.github/workflows/selftest.yml" ]] \
    && tap_ok "the page, the README and the workflow are copied from the source" || tap_not_ok "the page, the README and the workflow are copied from the source" "public files missing"
  [[ ! -e "$fx/dst/projects" && ! -e "$fx/dst/dotclaude_denylist.txt" ]] && tap_ok "paths off the allowlist stay behind" || tap_not_ok "paths off the allowlist stay behind" "an unlisted path was exported"
  [[ ! -e "$fx/dst/old.md" && ! -e "$fx/dst/.gitignore" ]] && tap_ok "a file the source does not hold is removed, dotfiles too" || tap_not_ok "a file the source does not hold is removed, dotfiles too" "a stale file survived"
  [[ -f "$fx/dst/.claude/session_history.md" && -z "$(git -C "$fx/dst" ls-files .claude)" ]] \
    && tap_ok "the clone's ignored .claude is kept and not committed" || tap_not_ok "the clone's ignored .claude is kept and not committed" ".claude removed or committed"
  [[ -z "$(git -C "$fx/dst" ls-files scripts/__pycache__)" && -z "$(git -C "$fx/dst" status --porcelain)" ]] \
    && tap_ok "what the selftest leaves behind is neither committed nor left" || tap_not_ok "what the selftest leaves behind is neither committed nor left" "selftest leftovers reached the target"
  grep -q "Source commit: $(git -C "$fx/src" rev-parse --short HEAD)" <<<"$(g "$fx/dst" log -1 --format=%B)" && tap_ok "the commit names the source commit" || tap_not_ok "the commit names the source commit" "no source commit in message"

  out=$(scan_head "$fx/src") && tap_ok "--scan passes a clean HEAD" || tap_not_ok "--scan passes a clean HEAD" "$out"
  scan_denylist "$fx/src" "$fx/no-denylist"; tap_is "a missing denylist denies nothing" "$?" 0
  [[ ! -e "$fx/dst/ARCHITECTURE.md" ]] && tap_ok "an allowlisted path the source lacks is left out, not refused" \
    || tap_not_ok "an allowlisted path the source lacks is left out, not refused" "a path the source lacks appeared"
  mkdir "$fx/bare"; echo "x" > "$fx/bare/private.md"; g "$fx/bare" init -q; g "$fx/bare" add -A; g "$fx/bare" commit -qm one
  tap_fails "a source holding nothing on the allowlist is refused" archive_allowed "$fx/bare"
  echo "works at Secret-Co" > "$fx/src/scripts/s.sh"
  out=$(scan_head "$fx/src") && tap_ok "--scan reads HEAD, not the working tree" || tap_not_ok "--scan reads HEAD, not the working tree" "$out"
  g "$fx/src" add -A; g "$fx/src" commit -qm scan
  out=$(scan_head "$fx/src") && tap_not_ok "--scan reports a committed hit" "no hit" \
    || { grep -qx "scripts/s.sh:1 \[denylist\]" <<<"$out" && tap_ok "--scan reports a committed hit" || tap_not_ok "--scan reports a committed hit" "$out"; }
  g "$fx/src" rm -q scripts/s.sh; g "$fx/src" commit -qm "undo scan"
  local self; self=$(realpath "${BASH_SOURCE[0]}")
  "$self" --scan "$fx/src" >/dev/null 2>&1; tap_is "--scan <source> exits 0 on a clean HEAD" "$?" 0
  "$self" --scan "$fx/src" extra >/dev/null 2>&1; tap_is "--scan with two arguments is a usage error" "$?" 2

  out=$(run "again"); [[ "$out" == nothing\ to\ commit* ]] && tap_ok "a second export with no change commits nothing" || tap_not_ok "a second export with no change commits nothing" "rerun: $out"

  head=$(git -C "$fx/dst" rev-parse HEAD)
  expect_refusal() {  # <file> <content> <reason> <case, as it prints>
    mkdir -p "$(dirname "$fx/src/$1")"; echo "$2" > "$fx/src/$1"; g "$fx/src" add -A; g "$fx/src" commit -qm "$4"
    out=$(run "$4") && tap_not_ok "$4" "$4: it exported" || { grep -q "$3" <<<"$out" && tap_ok "$4" || tap_not_ok "$4" "$4: $out"; }
    [[ "$(git -C "$fx/dst" rev-parse HEAD)" == "$head" && -z "$(git -C "$fx/dst" status --porcelain)" ]] \
      && tap_ok "$4, and the target is left as it was" || tap_not_ok "$4, and the target is left as it was"
    g "$fx/src" rm -q "$1"; g "$fx/src" commit -qm "undo $4"
  }
  expect_refusal scripts/a.sh "works at Secret-Co" "scripts/a.sh:1 \[denylist\]" "a denylist name is refused"
  grep -q "Secret-Co" <<<"$out" && tap_not_ok "a denylist hit prints its place, not its line" || tap_ok "a denylist hit prints its place, not its line"
  expect_refusal "skills/review:bot/x.md" $'one\nsecret-co' "skills/review:bot/x.md:2 \[denylist\]" "a hit in a path with a colon is refused"
  tok="ghp_$(printf 'a%.0s' {1..36})"
  expect_refusal scripts/b.sh "t=$tok" "scripts/b.sh:1 \[token shape\]" "a GitHub token is refused"
  grep -q "$tok" <<<"$out" && tap_not_ok "a token hit never prints the token" || tap_ok "a token hit never prints the token"
  expect_refusal scripts/s.py "tag <@U0$(printf 8)ABCDEFGH> here" "scripts/s.py:1 \[slack id\]" "a Slack user id is refused"
  expect_refusal scripts/c.sh "mail me@realmail$(printf .)org" "scripts/c.sh:1 \[email\]" "a real email is refused"
  grep -q "realmail" <<<"$out" && tap_not_ok "an email hit never prints the address" || tap_ok "an email hit never prints the address"
  expect_refusal scripts/h.sh "follow @me@realmail$(printf .)social" "scripts/h.sh:1 \[email\]" "a handle with an address in it is refused"
  echo "fixtures use alice@example.com, ssh://git@gh.example, f@1-4@a.js AKIAIOSFODNN7EXAMPLE, <@U00000000> and C0000000000" > "$fx/src/scripts/d.sh"; g "$fx/src" add -A; g "$fx/src" commit -qm d
  printf 'a\0b' > "$fx/src/scripts/e.bin"; g "$fx/src" add -A; g "$fx/src" commit -qm bin
  out=$(run "binary") && tap_not_ok "a binary file is refused" "a binary file exported" || { grep -q "scripts/e.bin \[binary\]" <<<"$out" && tap_ok "a binary file is refused" || tap_not_ok "a binary file is refused" "binary: $out"; }
  g "$fx/src" rm -q scripts/e.bin; g "$fx/src" commit -qm "undo bin"
  out=$(run "example email") && tap_ok "an example domain, a reserved TLD, an @-chain's tail, AWS's example key and an all-zero Slack id pass" || tap_not_ok "an example domain, a reserved TLD, an @-chain's tail, AWS's example key and an all-zero Slack id pass" "examples refused: $out"
  echo "secret-co" >> "$fx/dst/.claude/session_history.md"
  out=$(run "ignored hit") && tap_ok "a hit in the clone's ignored .claude is never read" || tap_not_ok "a hit in the clone's ignored .claude is never read" "ignored .claude refused: $out"
  echo "draft" > "$fx/dst/NOTES.md"; echo "edited" >> "$fx/dst/README.md"
  out=$(run "dirty") && tap_not_ok "a dirty target is refused" "a dirty target was exported into" || { grep -q "uncommitted changes" <<<"$out" && tap_ok "a dirty target is refused" || tap_not_ok "a dirty target is refused" "dirty: $out"; }
  [[ -f "$fx/dst/NOTES.md" && "$(tail -1 "$fx/dst/README.md")" == edited ]] && tap_ok "and its uncommitted work is untouched" || tap_not_ok "and its uncommitted work is untouched" "dirty: work lost"
  rm "$fx/dst/NOTES.md"; g "$fx/dst" checkout -q -- README.md

  [[ ! -e "$fx/dst/plugin" ]] && tap_ok "a source with no plugin exports none" || tap_not_ok "a source with no plugin exports none"
  mkdir -p "$fx/src/plugin/hooks"; echo '{}' > "$fx/src/plugin/hooks/hooks.json"
  for f in "${PLUGIN_SCRIPTS[@]:1}"; do echo "# $f" > "$fx/src/scripts/$f"; done
  g "$fx/src" add -A; g "$fx/src" commit -qm "part plugin"
  out=$(run "part plugin") && tap_not_ok "a plugin whose script is missing is refused" "it exported" \
    || { grep -q "the plugin runs a script" <<<"$out" && tap_ok "a plugin whose script is missing is refused" || tap_not_ok "a plugin whose script is missing is refused" "$out"; }
  echo "# ask" > "$fx/src/scripts/${PLUGIN_SCRIPTS[0]}"; g "$fx/src" add -A; g "$fx/src" commit -qm plugin
  out=$(run "plugin")
  tap_is "the plugin's scripts are bundled and committed" "$(git -C "$fx/dst" ls-files plugin/scripts | xargs -r -n1 basename | sort)" "$(printf '%s\n' "${PLUGIN_SCRIPTS[@]}" | sort)"
  tap_run "a bundled script is the one in scripts/" cmp "$fx/dst/scripts/ask_gate.py" "$fx/dst/plugin/scripts/ask_gate.py"

  printf '#!/usr/bin/env bash\necho "  ok  fine.sh"; echo "  FAIL scripts/red.sh --self-test"; exit 1\n' > "$fx/src/scripts/selftest.sh"; g "$fx/src" commit -qam red
  head=$(git -C "$fx/dst" rev-parse HEAD)
  out=$(run "red") && tap_not_ok "a failing selftest is refused" "a failing selftest exported" || { grep -q "selftest.sh fails" <<<"$out" && tap_ok "a failing selftest is refused" || tap_not_ok "a failing selftest is refused" "red: $out"; }
  grep -q "FAIL scripts/red.sh" <<<"$out" && ! grep -q "fine.sh" <<<"$out" \
    && tap_ok "the refusal names only the failing checks" || tap_not_ok "the refusal names only the failing checks" "red: $out"
  [[ "$(git -C "$fx/dst" rev-parse HEAD)" == "$head" ]] && tap_ok "a failing selftest commits nothing" || tap_not_ok "a failing selftest commits nothing"
  [[ -z "$(git -C "$fx/dst" status --porcelain)" ]] && tap_ok "a refusal after staging leaves nothing staged" || tap_not_ok "a refusal after staging leaves nothing staged" "red: the copy is left staged"
}

[[ "${1:-}" == "--self-test" ]] && { self_test; tap_end; }
if [[ "${1:-}" == "--scan" ]]; then
  [[ $# -le 2 ]] || usage
  scan_head "${2:-${DOTCLAUDE_SRC:-$HOME/.claude}}"; exit
fi
msg=""
while getopts "m:" o; do case $o in m) msg=$OPTARG ;; *) usage ;; esac; done
shift $((OPTIND - 1))
[[ $# -eq 1 ]] || usage
export_to "${DOTCLAUDE_SRC:-$HOME/.claude}" "$1" "$msg"
