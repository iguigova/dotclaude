#!/usr/bin/env bash
# Commit named paths in a tooling repo, gated by that repo's selftest. This is
# the one way agent tooling is committed without asking: a session calls it at
# the end of each verified change, an unattended /notes run included, and
# journal.sh calls it for the session history on every write.
#
# Usage:
#   tooling_commit.sh -m "<message>" -- <path>…
#   tooling_commit.sh -m "<message>" --patch <file> -- <path>…
#   tooling_commit.sh --help
#   tooling_commit.sh --self-test
#
# A tooling repo is a local-only repo — no remote — that carries a selftest at
# scripts/selftest.sh or .claude/scripts/selftest.sh. Nothing it holds is
# published, so a commit there is a backup point and needs no approval. A repo
# with a remote is refused: a commit there reaches a team, and stays the user's.
# The user lifts that for one clone with `git config tooling.commit true`. The
# commit stays local, since this script never pushes.
#
# One call is one commit, so every path must be in the same repo. Paths are
# resolved through symlinks first, so a path reached through a link is committed
# in the repo that holds the file. A relative path resolves against the cwd, and
# one that is neither on disk nor tracked in its repo is refused, since it names
# a file that repo never had. The gate runs before anything is staged, on a
# scratch clone of HEAD holding only the named paths as they are now, so
# another session's uncommitted work neither reddens it nor passes through it;
# a red gate commits nothing. A commit of the session history alone is not
# gated: the gate checks code, and no check reads the history, so it could
# neither pass nor fail on it — gating it would only hold the audit trail back
# behind an unrelated red script. Only the named paths are staged and committed
# (--only), so another session's staged or dirty work is left as it was. A
# deleted path is committed as its deletion. A named path that changes while
# the gate runs is refused, nothing committed, since what the gate passed is
# then not what would be committed: each path's size, modification time, mode,
# type and link target, and those of everything under a folder, are read
# before the gate and again after it.
#
# A named path another live session claims, by claim_gate.py's account, is
# refused before the gate, naming that session: it is still editing the file,
# so the uncommitted work there may be its own. The calling session is
# CLAUDE_CODE_SESSION_ID, whose own claims never refuse. --patch commits past
# a claim, since it carries only the hunks its caller cut out.
#
# With --patch, the commit is HEAD plus that patch rather than the named paths
# as they are now, so one session's hunks commit alone from a file another
# session is also editing. The patch is `git diff HEAD -- <path>` with the other
# hunks cut out; -U0 output, which keeps hunks apart, is accepted. It must touch
# exactly the named paths, be present in the working tree, and apply to the
# index. The gate runs on HEAD plus the patch, the commit is built in a scratch
# index, and the patch is then applied to the real index, so the working tree is
# never touched and whatever another session staged stays staged.
#
# A commit that changes a skill's or command's description, or its trigger cases,
# also passes those cases through skill_trigger_test.py, whose header states them;
# a description with no cases is refused. The cases read the named files on disk,
# with --patch too.
#
# The message's subject, its first line, takes one of two forms: Conventional
# Commits, `type(scope)!: summary` with the scope and the `!` optional and the
# type one of TYPES, or ticket-first, `KEY-123: summary`. A subject in neither
# form is refused before the gate runs, so a guessed form never lands.
#
# A commit in the source of the public dotclaude export, ~/.claude or
# DOTCLAUDE_SRC, is followed by `dotclaude_export.sh --scan`. Its hits print
# on stderr as a warning, so the session that made them sees them before the
# export refuses at session end. The commit stands either way.
#
# A red gate's whole output is kept in TOOLING_COMMIT_LOGS, by default
# ~/.claude/state/gate_red, one file per refusal, named in the refusal, so a red
# run that does not repeat can still be read. Every gated run deletes the logs
# there older than KEEP_DAYS, 7.
#
# Prints the new commit's short sha on stdout. Exit 0 committed, 1 refused, 2
# usage. Every refusal names its reason on stderr.
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

# shellcheck source=flag_value.sh
. "$(dirname "${BASH_SOURCE[0]}")/flag_value.sh" || exit 1

GATES=(scripts/selftest.sh .claude/scripts/selftest.sh)
TYPES=(build chore ci docs feat fix perf refactor revert style test)
UNGATED=.claude/session_history.md
SELF=$(realpath -- "${BASH_SOURCE[0]}")

warn()  { echo "tooling_commit.sh: $*" >&2; }
die()   { warn "$@"; exit 1; }
usage() { echo "usage: tooling_commit.sh -m <message> [--patch <file>] -- <path>…" >&2; exit 2; }

# ---------------------------------------------------------------- resolve

# nearest_dir PATH — PATH if it is a directory, else its closest existing
# ancestor, so a deleted file still resolves to the repo that tracked it.
nearest_dir() {
  local d="$1"
  while [[ ! -d "$d" ]]; do d=$(dirname "$d"); done
  printf '%s\n' "$d"
}

repo_of() { git -C "$(nearest_dir "$1")" rev-parse --show-toplevel 2>/dev/null; }

# gates_of TOP — every selftest TOP carries, one per line.
gates_of() {
  local g
  for g in "${GATES[@]}"; do [[ -x "$1/$g" ]] && printf '%s\n' "$1/$g"; done
}

# ---------------------------------------------------------------- checks

subject_ok() {  # MESSAGE — its first line is Conventional Commits or ticket-first
  local subject="${1%%$'\n'*}" types
  types=$(IFS='|'; printf '%s' "${TYPES[*]}")
  [[ "$subject" =~ ^($types)(\([^\)]+\))?!?:\ [^[:space:]] \
     || "$subject" =~ ^[A-Z][A-Z0-9]+-[0-9]+:\ [^[:space:]] ]] \
    || die "subject '$subject' is neither Conventional Commits (${TYPES[*]}) nor ticket-first (KEY-123: …)"
}

one_repo() {  # ABS… — the single repo holding every path, or a refusal
  local top p t
  for p in "$@"; do
    t=$(repo_of "$p") || die "$p is not in a git repo"
    [[ -z "${top:-}" || "$t" == "$top" ]] || die "paths span $top and $t; one call is one repo"
    top="$t"
  done
  printf '%s\n' "$top"
}

permitted() {  # TOP — no remote, or a clone the user opted in
  [[ -z "$(git -C "$1" remote)" ]] && return
  [[ "$(git -C "$1" config --bool tooling.commit)" == true ]] \
    || die "$1 has a remote; its commits are the user's (git config tooling.commit true opts it in)"
}

known() {  # TOP REL — on disk, or tracked at HEAD or in the index
  [[ -e "$1/$2" ]] \
    || git -C "$1" cat-file -e "HEAD:$2" 2>/dev/null \
    || git -C "$1" ls-files --error-unmatch -- "$2" >/dev/null 2>&1
}

# all_known TOP REL… — a relative path resolves against the caller's cwd, so
# one named from the wrong directory lands on a path the repo never had.
all_known() {
  local top="$1" p; shift
  for p in "$@"; do
    known "$top" "$p" \
      || die "$top/$p is neither on disk nor tracked; check the directory a relative path was named from"
  done
}

has_changes() {  # TOP REL…
  local top="$1"; shift
  [[ -n "$(git -C "$top" status --porcelain --untracked-files=all -- "$@")" ]] \
    || die "nothing changed in the named paths in $top"
}

# unclaimed ABS… — no other live session is still editing a named path.
unclaimed() {
  local out st=0
  out=$("$(dirname "$SELF")/claim_gate.py" --who "${CLAUDE_CODE_SESSION_ID:-}" "$@") || st=$?
  [[ "$st" -eq 0 ]] || die "claim_gate.py exited $st, so whether another session is editing these paths is unknown"
  [[ -z "$out" ]] || claimed "$out"
}

claimed() {  # CLAIMS — refuse, naming the sessions that hold them
  warn "another live session is still editing (path, session, name, pid):"
  printf '  %s\n' "$1" >&2
  die "leave the file to that session, or commit your own hunks with --patch"
}

# patch_fits TOP PATCH REL… — PATCH touches exactly the named paths, is in the
# working tree, and applies to the index, so the commit can neither carry text
# that is not on disk nor leave the index reverting it.
patch_fits() {
  local top="$1" patch="$2" got want; shift 2
  got=$(git -C "$top" apply --numstat -- "$patch" | cut -f3 | sort -u) \
    || die "$patch is not a patch git can read"
  want=$(printf '%s\n' "$@" | sort -u)
  [[ "$got" == "$want" ]] || die "$patch touches $(paste -sd' ' <<<"$got"), not the named paths"
  git -C "$top" apply --check --reverse --unidiff-zero -- "$patch" 2>/dev/null \
    || die "$patch is not in the working tree of $top"
  git -C "$top" apply --check --cached --unidiff-zero -- "$patch" 2>/dev/null \
    || die "$patch does not apply to the index of $top; is part of it staged already?"
}

# gated REL… — 0 unless every path is the session history.
gated() {
  local p
  for p in "$@"; do [[ "$p" == "$UNGATED" ]] || return 0; done
  return 1
}

# link_ignored TREE TOP — link in each top-level entry TOP's .gitignore ignores
# (nested repos, venvs, secrets): it is the environment the tracked scripts run
# in, not anyone's work. An untracked entry that is not ignored stays out, since
# it may be.
link_ignored() {
  local e
  while IFS= read -r e; do
    e=${e%/}
    [[ "$e" == */* || -e "$1/$e" ]] || ln -s -- "$2/$e" "$1/$e"
  done < <(git -C "$2" ls-files --others --ignored --exclude-standard --directory)
}

lay_paths() {  # TREE TOP REL… — the named paths as they are now, a deleted one deleted
  local tree="$1" top="$2" p; shift 2
  for p in "$@"; do
    rm -rf -- "${tree:?}/$p"
    [[ -e "$top/$p" || -L "$top/$p" ]] || continue
    mkdir -p "$(dirname "$tree/$p")"; cp -a -- "$top/$p" "$tree/$p"
  done
}

# fingerprint TOP REL… — one line per path, and per entry under a folder:
# its size, modification time, mode, type and link target. An absent path
# has no line.
fingerprint() {
  local top=$1; shift
  (cd "$top" && find "$@" -printf '%p\t%s\t%T@\t%m\t%y\t%l\n' 2>/dev/null | sort)
}

lay_patch() {  # TREE PATCH
  git -C "$1" apply --unidiff-zero -- "$2" 2>/dev/null || { warn "$2 does not apply to HEAD"; return 1; }
}

# gate_tree SCRATCH TOP PATCH REL… — clone TOP's HEAD into SCRATCH/tree and lay
# over it the change to commit: PATCH when one is given, else the named paths.
gate_tree() {
  local tree="$1/tree" top="$2" patch="$3"; shift 3
  git clone -q --shared "$top" "$tree" 2>/dev/null || die "could not clone $top to gate it"
  link_ignored "$tree" "$top"
  if [[ -n "$patch" ]]; then lay_patch "$tree" "$patch"; else lay_paths "$tree" "$top" "$@"; fi
}

# red_output OUTPUT — what a red gate said: every FAIL and `not ok` line, which
# a long run puts far from its end, then the last 20 lines.
red_output() {
  local fails
  fails=$(grep -E '^[[:space:]]*(FAIL|not ok)' <<<"$1")
  [[ -n "$fails" ]] && printf 'Its failures:\n%s\n\nThe end of its output:\n' "$fails"
  printf '%s\n' "$1" | tail -20
}

KEEP_DAYS=7
LOGS=${TOOLING_COMMIT_LOGS:-$HOME/.claude/state/gate_red}

# prune_logs — the red logs older than KEEP_DAYS go.
prune_logs() {
  [[ -d "$LOGS" ]] || return 0
  find "$LOGS" -maxdepth 1 -name '*.log' -mmin +$((KEEP_DAYS * 24 * 60)) -delete
}

# keep_red TOP OUTPUT — the red gate's whole output, in a new log; prints its path.
keep_red() {
  local log
  mkdir -p "$LOGS" && log=$(mktemp "$LOGS/$(date -u +%Y%m%dT%H%M%SZ)-${1##*/}-XXXX.log") \
    && printf '%s\n' "$2" > "$log" && echo "$log"
}

# refuse_red TOP OUTPUT GATE — show the red gate's failures, keep its log, and stop.
refuse_red() {
  local log
  red_output "$2" >&2
  log=$(keep_red "$1" "$2") || log="nowhere: $LOGS could not be written"
  die "gate $3 is red; nothing committed; its whole output is kept in $log"
}

run_gates() {  # TOP PATCH REL…
  local -a gates; local g out scratch st=0
  prune_logs || warn "could not delete the red logs older than $KEEP_DAYS days in $LOGS"
  mapfile -t gates < <(gates_of "$1")
  [[ ${#gates[@]} -gt 0 ]] || die "$1 carries no selftest, so nothing gates the commit"
  scratch=$(mktemp -d) || die "no scratch folder to gate in"
  gate_tree "$scratch" "$@" || { rm -rf "$scratch"; die "nothing committed"; }
  for g in "${gates[@]}"; do
    g="$scratch/tree/${g#"$1"/}"
    # MEM_PROJECT_ROOT (memory_lib.sh) is the repo, so a gate finds its memory store.
    out=$(cd "$scratch/tree" && MEM_PROJECT_ROOT="$1" "$g" 2>&1) || { st=1; break; }
  done
  rm -rf "$scratch"
  [[ "$st" -eq 0 ]] || refuse_red "$1" "$out" "${g#"$scratch/tree/"}"
}

run_trigger_cases() {  # ABS…
  "$(dirname "$SELF")/skill_trigger_test.py" --changed "$@" >&2 \
    || die "trigger cases did not pass; nothing committed"
}

# ---------------------------------------------------------------- commit

warn_export() {  # TOP — print what the dotclaude export would refuse at HEAD
  local out
  if [[ "$1" == "$(realpath -m -- "${DOTCLAUDE_SRC:-$HOME/.claude}")" ]] \
     && ! out=$("$(dirname "$SELF")/dotclaude_export.sh" --scan "$1" 2>&1); then
    printf '%s\n' "$out" >&2
    echo "tooling_commit.sh: warning: the dotclaude export will refuse this HEAD for the hits above; the commit stands" >&2
  fi
}

commit() {  # TOP MESSAGE REL…
  local top="$1" msg="$2"; shift 2
  # A path git mv or git rm took out of the index matches nothing for
  # git add, and commit --only drops its staged deletion; restoring its
  # index entry from HEAD lets add -A stage the deletion again.
  local p
  for p in "$@"; do
    [[ -e "$top/$p" ]] || git -C "$top" ls-files --error-unmatch -- "$p" >/dev/null 2>&1 \
      || git -C "$top" reset -q -- "$p" 2>/dev/null || true
  done
  git -C "$top" add -A -- "$@" || die "git add refused in $top"
  git -C "$top" commit -q --only -F - -- "$@" <<<"$msg" || die "git commit refused in $top"
  git -C "$top" rev-parse --short HEAD
}

# scratch_commit TOP MESSAGE PATCH INDEX — commit HEAD plus PATCH through the
# scratch INDEX, so the real index and the working tree are not read.
scratch_commit() {
  GIT_INDEX_FILE="$4" git -C "$1" read-tree HEAD \
    && GIT_INDEX_FILE="$4" git -C "$1" apply --cached --unidiff-zero -- "$3" \
    && GIT_INDEX_FILE="$4" git -C "$1" commit -q -F - <<<"$2"
}

# commit_patch TOP MESSAGE PATCH — then apply PATCH to the real index too, so
# it shows what another session staged and not the commit reversed.
commit_patch() {
  local top="$1" dir st=0
  dir=$(mktemp -d) || die "no scratch folder for the index"
  scratch_commit "$top" "$2" "$3" "$dir/index" || st=1
  rm -rf "$dir"
  [[ "$st" -eq 0 ]] || die "could not commit $3 onto HEAD in $top; nothing committed"
  git -C "$top" apply --cached --unidiff-zero -- "$3" \
    || die "committed, but the index of $top did not take $3; it shows the commit reversed as staged"
  git -C "$top" rev-parse --short HEAD
}

# parse_args ARG… — set MSG, PATCH and PATHS from
# `-m <message> [--patch <file>] -- <path>…`.
parse_args() {
  MSG="" PATCH=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -m) flag_value "$@"; MSG="$2"; shift 2 ;;
      --patch) flag_value "$@"; [[ -f "$2" ]] || usage; PATCH=$(realpath -- "$2"); shift 2 ;;
      --) shift; break ;;
      *)  usage ;;
    esac
  done
  [[ -n "$MSG" && $# -gt 0 ]] || usage
  PATHS=("$@")
}

main() {
  local MSG PATCH; local -a PATHS
  parse_args "$@"
  local msg=$MSG patch=$PATCH
  subject_ok "$msg"

  local -a abs=() rel=(); local p top
  for p in "${PATHS[@]}"; do abs+=("$(realpath -m -- "$p")"); done
  top=$(one_repo "${abs[@]}") || exit 1
  for p in "${abs[@]}"; do rel+=("${p#"$top"/}"); done

  permitted "$top"
  all_known "$top" "${rel[@]}"
  has_changes "$top" "${rel[@]}"
  if [[ -n "$patch" ]]; then patch_fits "$top" "$patch" "${rel[@]}"; else unclaimed "${abs[@]}"; fi
  local before; before=$(fingerprint "$top" "${rel[@]}")
  if gated "${rel[@]}"; then run_gates "$top" "$patch" "${rel[@]}"; run_trigger_cases "${abs[@]}"
  else warn "the session history alone; no gate reads it"; fi
  [[ -n "$patch" || "$(fingerprint "$top" "${rel[@]}")" == "$before" ]] \
    || die "a named path changed while the gate ran, so the gate did not pass what would be committed; nothing committed"
  if [[ -n "$patch" ]]; then commit_patch "$top" "$msg" "$patch"; else commit "$top" "$msg" "${rel[@]}"; fi
  if gated "${rel[@]}"; then warn_export "$top"; fi
}

# ---------------------------------------------------------------- self-test

self_test() {
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  local tmp out
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' RETURN
  export TOOLING_COMMIT_LOGS="$tmp/logs"
  mkrepo() {  # DIR [GATE] — a repo with one commit, gated by GATE when given
    mkdir -p "$1"; git -C "$1" init -q
    git -C "$1" config user.email t@t; git -C "$1" config user.name t
    if [[ -n "${2:-}" ]]; then
      mkdir -p "$1/$(dirname "$2")"
      printf '#!/usr/bin/env bash\n[[ ! -e "$(dirname "$0")/RED" ]] || { echo "  FAIL early"; seq 30; exit 1; }\n' > "$1/$2"
      chmod +x "$1/$2"
    fi
    echo base > "$1/base.txt"; git -C "$1" add -A; git -C "$1" commit -qm base
  }
  tc()      { "$SELF" "$@" 2>&1; }
  head_of() { git -C "$1" rev-parse --short HEAD; }
  files_of_head() { git -C "$1" show --no-renames --name-only --format= HEAD | sed '/^$/d' | sort; }

  local r="$tmp/tools"; mkrepo "$r" .claude/scripts/selftest.sh
  "$SELF" -m >/dev/null 2>&1; tap_is "-m with no message is a usage error" "$?" 2
  "$SELF" -m "chore: x" -- >/dev/null 2>&1; tap_is "a message with no path is a usage error" "$?" 2

  echo a > "$r/a.txt"; echo theirs > "$r/theirs.txt"
  echo staged > "$r/staged.txt"; git -C "$r" add staged.txt
  out=$(tc -m "chore: a" -- "$r/a.txt")
  tap_is "prints the sha of the commit it made" "$out" "$(head_of "$r")"
  tap_is "commits the named path alone" "$(files_of_head "$r")" "a.txt"
  local racy="$tmp/racy" racy_head; mkrepo "$racy" .claude/scripts/selftest.sh
  # This gate writes to the live file it is gating, as another session would mid-gate.
  printf '#!/usr/bin/env bash\necho more >> "$MEM_PROJECT_ROOT/a.txt"\n' > "$racy/.claude/scripts/selftest.sh"
  git -C "$racy" commit -qam "racy gate"; racy_head=$(head_of "$racy")
  echo a > "$racy/a.txt"
  out=$(tc -m "chore: a" -- "$racy/a.txt")
  tap_is "a named path that changes while the gate runs is refused, nothing committed" \
    "$(grep -c 'changed while the gate ran' <<<"$out") $(head_of "$racy")" "1 $racy_head"
  tap_is "leaves another session's staged path staged" "$(git -C "$r" status --porcelain -- staged.txt)" \
    "A  staged.txt"
  tap_is "leaves another session's untracked path untracked" "$(git -C "$r" status --porcelain -- theirs.txt)" \
    "?? theirs.txt"
  tap_is "the message is the one given" "$(git -C "$r" log -1 --format=%B)" "chore: a"

  git -C "$r" rm -q --cached staged.txt; rm "$r/staged.txt"
  (cd "$r" && rm base.txt && echo "c d" > "c d.txt" && "$SELF" -m "chore: del" -- base.txt "c d.txt" >/dev/null)
  tap_is "a relative path, a deletion and a space are committed whole" "$(files_of_head "$r")" "base.txt
c d.txt"

  git -C "$r" mv "c d.txt" moved.txt
  tc -m "chore: mv" -- "$r/c d.txt" "$r/moved.txt" >/dev/null
  tap_is "a git mv commits both its paths" "$(files_of_head "$r")" "c d.txt
moved.txt"

  local h; h=$(head_of "$r")
  echo b > "$r/b.txt"; touch "$r/.claude/scripts/RED"
  out=$(tc -m "chore: red" -- "$r/b.txt" "$r/.claude/scripts/RED")
  tap_is "a red gate commits nothing" "$(head_of "$r")" "$h"
  tap_is "and says the gate was red" "$(grep -c 'is red; nothing committed' <<<"$out")" "1"
  tap_is "and names the gate as the repo holds it" "$(grep -c 'gate .claude/scripts/selftest.sh is red' <<<"$out")" "1"
  tap_is "and shows a failure line its last 20 lines would cut" \
    "$(grep -c '^Its failures:$' <<<"$out") $(grep -c '^  FAIL early$' <<<"$out") $(grep -c '^30$' <<<"$out")" "1 1 1"
  local log; log=$(sed -n 's/.*its whole output is kept in \(.*\.log\)$/\1/p' <<<"$out")
  tap_is "and keeps the gate's whole output in a log under TOOLING_COMMIT_LOGS, named in the refusal" \
    "$(dirname "${log:-none}") $(head -1 "${log:-/dev/null}") $(grep -c . "${log:-/dev/null}")" "$tmp/logs   FAIL early 31"
  touch -d '8 days ago' "$tmp/logs/old.log"; touch -d '6 days ago' "$tmp/logs/young.log"
  out=$(tc -m "chore: red again" -- "$r/b.txt" "$r/.claude/scripts/RED")
  tap_is "a gated run deletes the logs older than seven days and keeps the younger" \
    "$([[ -e "$tmp/logs/old.log" ]] && echo old) $([[ -e "$tmp/logs/young.log" ]] && echo young)" " young"
  tap_is "each red run keeps its own log" "$(find "$tmp/logs" -name '2*.log' | grep -c .)" "2"
  mv "$tmp/logs" "$tmp/logs.d"; echo file > "$tmp/logs"
  out=$(tc -m "chore: red, nowhere to log" -- "$r/b.txt" "$r/.claude/scripts/RED")
  tap_is "a log that cannot be written is said, and the refusal stands" \
    "$(grep -c 'kept in nowhere: .* could not be written' <<<"$out") $(head_of "$r")" "1 $h"
  rm "$tmp/logs"; rm -r "$tmp/logs.d"
  out=$(tc -m "chore: b" -- "$r/b.txt")
  tap_is "a green run with no log folder says nothing about the logs" "$(grep -c 'red logs' <<<"$out")" "0"
  tap_is "another session's uncommitted file does not redden the gate" "$(files_of_head "$r")" "b.txt"
  rm "$r/.claude/scripts/RED"
  h=$(head_of "$r"); echo gone > "$r/.claude/scripts/RED"; git -C "$r" add .claude/scripts/RED
  git -C "$r" commit -qm "red at HEAD"; rm "$r/.claude/scripts/RED"; echo e > "$r/e.txt"
  tc -m "chore: un-red" -- "$r/.claude/scripts/RED" "$r/e.txt" >/dev/null
  tap_is "a named deletion is gated deleted" "$(files_of_head "$r")" ".claude/scripts/RED
e.txt"
  h=$(head_of "$r")

  local v="$tmp/env"; mkrepo "$v" scripts/selftest.sh
  # shellcheck disable=SC2016  # the gate's own text, expanded when it runs
  printf '#!/usr/bin/env bash\nls -A "$(dirname "$0")/.." > "$GATE_LOG"; ls -A "$(dirname "$0")" > "$GATE_LOG.scripts"; echo "$MEM_PROJECT_ROOT" >> "$GATE_LOG"\n' \
    > "$v/scripts/selftest.sh"
  printf 'nested/\n.venv\nscripts/cache/\n' > "$v/.gitignore"; git -C "$v" add -A; git -C "$v" commit -qm gate
  mkdir -p "$v/nested/inner" "$v/.venv" "$v/scripts/cache"; echo wip > "$v/wip.txt"; echo f > "$v/f.txt"
  GATE_LOG="$tmp/gate.log" tc -m "chore: env" -- "$v/f.txt" >/dev/null
  tap_is "the gate sees the repo's ignored entries and not its untracked work" \
    "$(grep -vx "$v" "$tmp/gate.log" | grep -v '^\.git$' | LC_ALL=C sort | paste -sd' ')" ".gitignore .venv base.txt f.txt nested scripts"
  tap_is "the gate's memory store is the repo's" "$(tail -1 "$tmp/gate.log")" "$v"
  tap_is "an ignored entry below the top level is not linked" "$(paste -sd' ' "$tmp/gate.log.scripts")" "selftest.sh"

  mkdir -p "$r/.claude"; echo "## entry" > "$r/.claude/session_history.md"
  touch "$r/.claude/scripts/RED"
  out=$(tc -m "chore: hist" -- "$r/.claude/session_history.md")
  tap_is "the session history alone commits past a red gate" "$(files_of_head "$r")" \
    ".claude/session_history.md"
  tap_is "and says no gate reads it" "$(grep -c 'no gate reads it' <<<"$out")" "1"
  echo "## more" >> "$r/.claude/session_history.md"; echo c > "$r/code.sh"
  h=$(head_of "$r")
  tc -m "chore: mixed" -- "$r/.claude/session_history.md" "$r/code.sh" "$r/.claude/scripts/RED" >/dev/null
  tap_is "the history beside any other path is gated" "$(head_of "$r")" "$h"
  git -C "$r" checkout -q -- .claude/session_history.md; rm "$r/code.sh" "$r/.claude/scripts/RED"

  local ng2="$tmp/nogate-hist"; mkrepo "$ng2"; mkdir -p "$ng2/.claude"
  echo "## e" > "$ng2/.claude/session_history.md"
  tc -m "chore: h" -- "$ng2/.claude/session_history.md" >/dev/null
  tap_is "a history-only commit needs no selftest" "$(files_of_head "$ng2")" \
    ".claude/session_history.md"

  local g="$tmp/global"; mkrepo "$g" scripts/selftest.sh
  echo x > "$g/x.txt"
  out=$(tc -m "chore: x" -- "$g/x.txt")
  tap_is "a gate at scripts/selftest.sh is found too" "$out" "$(head_of "$g")"

  ln -s "$g" "$tmp/link"; echo y > "$g/y.txt"
  tc -m "chore: y" -- "$tmp/link/y.txt" >/dev/null
  tap_is "a path through a symlink commits in the repo holding the file" "$(files_of_head "$g")" "y.txt"

  local rm_="$tmp/remote"; mkrepo "$rm_" scripts/selftest.sh
  # A remote a push would reach, so a push the script made would show there.
  git init -q --bare "$tmp/origin.git"
  git -C "$rm_" remote add origin "$tmp/origin.git"; echo z > "$rm_/z.txt"
  out=$(tc -m "chore: z" -- "$rm_/z.txt")
  tap_is "a repo with a remote is refused" "$(grep -c 'has a remote' <<<"$out")" "1"
  git -C "$rm_" config tooling.commit true
  out=$(tc -m "chore: z" -- "$rm_/z.txt")
  tap_is "a repo with a remote commits once the clone opts in" "$out" "$(head_of "$rm_")"
  tap_is "and the commit is never pushed" "$(git -C "$tmp/origin.git" for-each-ref)" ""

  local d="$tmp/dotsrc"
  mkrepo "$d" scripts/selftest.sh; echo "secret-co" > "$d/dotclaude_denylist.txt"
  echo ok > "$d/scripts/ok.sh"
  out=$(DOTCLAUDE_SRC="$d" "$SELF" -m "chore: ok" -- "$d/scripts/ok.sh" 2>&1)
  tap_is "a clean commit in the export's source warns of nothing" "$out" "$(head_of "$d")"
  echo "works at Secret-Co" > "$d/scripts/hit.sh"
  out=$(DOTCLAUDE_SRC="$d" "$SELF" -m "chore: hit" -- "$d/scripts/hit.sh" 2>/dev/null)
  tap_is "a hit in the export's source still commits" "$out" "$(head_of "$d")"
  echo again >> "$d/scripts/hit.sh"
  out=$(DOTCLAUDE_SRC="$d" "$SELF" -m "chore: hit2" -- "$d/scripts/hit.sh" 2>&1 >/dev/null)
  tap_is "and warns with the hit's place" "$(grep -c '^scripts/hit.sh:1 \[denylist\]$' <<<"$out")" "1"
  tap_is "and says the export will refuse it" "$(grep -c 'export will refuse' <<<"$out")" "1"

  local ng="$tmp/nogate"; mkrepo "$ng"; echo z > "$ng/z.txt"
  out=$(tc -m "chore: z" -- "$ng/z.txt")
  tap_is "a repo with no selftest is refused" "$(grep -c 'carries no selftest' <<<"$out")" "1"

  echo p > "$r/p.txt"; echo q > "$g/q.txt"
  out=$(tc -m "chore: pq" -- "$r/p.txt" "$g/q.txt")
  tap_is "paths in two repos are refused" "$(grep -c 'one call is one repo' <<<"$out")" "1"

  out=$(tc -m "chore: none" -- "$r/a.txt")
  tap_is "an unchanged path is refused, not an empty commit, naming the repo it checked" \
    "$(grep -cF "nothing changed in the named paths in $r" <<<"$out")" "1"

  echo w > "$g/scripts/w.sh"
  out=$(cd "$r" && "$SELF" -m "chore: w" -- scripts/w.sh 2>&1)
  tap_is "a path named from the wrong directory is refused as unknown" "$(grep -c 'neither on disk nor tracked' <<<"$out")" \
    "1"
  rm "$g/scripts/w.sh"

  echo n > "$r/n.txt"; h=$(head_of "$r")
  out=$(tc -m "Update the notes" -- "$r/n.txt")
  tap_is "a subject in neither form commits nothing" "$(head_of "$r")" "$h"
  tap_is "and says which forms it takes" "$(grep -c 'neither Conventional Commits' <<<"$out")" "1"
  out=$(tc -m "credo: n" -- "$r/n.txt")
  tap_is "a type outside TYPES is refused" "$(grep -c 'neither Conventional Commits' <<<"$out")" "1"
  out=$(tc -m "chore:n" -- "$r/n.txt")
  tap_is "a subject with no space after the colon is refused" "$(grep -c 'neither Conventional Commits' <<<"$out")" \
    "1"
  tc -m "XYZ-7: n" -- "$r/n.txt" >/dev/null
  tap_is "a ticket-first subject commits" "$(git -C "$r" log -1 --format=%s)" "XYZ-7: n"
  echo m > "$r/n.txt"
  tc -m $'feat(tc)!: n\n\nthe body is free' -- "$r/n.txt" >/dev/null
  tap_is "a scoped breaking subject commits, and only the first line is judged" \
    "$(git -C "$r" log -1 --format=%s)" "feat(tc)!: n"

  mkdir -p "$r/skills/s"
  printf -- '---\ndescription: old\n---\nbody\n' > "$r/skills/s/SKILL.md"
  h=$(head_of "$r")
  out=$(tc -m "chore: s" -- "$r/skills/s/SKILL.md")
  tap_is "a new description with no trigger cases commits nothing" "$(head_of "$r")" "$h"
  tap_is "and names the file its cases belong in" "$(grep -c 'skill_triggers.json' <<<"$out")" "1"
  mkdir -p "$r/skills/t"; printf 'no frontmatter\n' > "$r/skills/t/SKILL.md"
  out=$(tc -m "chore: t" -- "$r/skills/t/SKILL.md")
  tap_is "a change that leaves no description commits" "$out" "$(head_of "$r")"
  printf 'still none\n' >> "$r/skills/t/SKILL.md"
  out=$(tc -m "chore: t body" -- "$r/skills/t/SKILL.md")
  tap_is "a body edit runs no trigger cases" "$out" "$(head_of "$r")"

  "$SELF" -- "$r/p.txt" >/dev/null 2>&1
  tap_is "no message is a usage error" "$?" "2"
  "$SELF" -m "chore: x" --patch "$tmp/absent.patch" -- "$r/p.txt" >/dev/null 2>&1
  tap_is "a --patch that is no file is a usage error" "$?" "2"

  # Red when scripts/RED exists or f.txt holds another session's line.
  local pr="$tmp/patch"; mkrepo "$pr" scripts/selftest.sh
  # shellcheck disable=SC2016  # the gate's own text, expanded when it runs
  printf '#!/usr/bin/env bash\nd=$(dirname "$0")\n[[ ! -e "$d/RED" ]] && ! grep -q theirs "$d/../f.txt"\n' \
    > "$pr/scripts/selftest.sh"
  seq 1 30 > "$pr/f.txt"; git -C "$pr" add -A; git -C "$pr" commit -qm f
  sed -i '28s/.*/theirs/' "$pr/f.txt"; git -C "$pr" add f.txt
  sed -i '2s/.*/mine/' "$pr/f.txt"; git -C "$pr" diff > "$tmp/mine.patch"
  out=$(tc -m "chore: mine" --patch "$tmp/mine.patch" -- "$pr/f.txt")
  tap_is "a patch commits its hunk alone, gated without another session's" \
    "$(git -C "$pr" show HEAD:f.txt | sed -n '2p;28p' | paste -sd' ')" "mine 28"
  tap_is "and prints the sha of the commit it made" "$out" "$(head_of "$pr")"
  tap_is "another session's staged hunk stays staged" \
    "$(git -C "$pr" diff --cached -U0 | grep '^[-+][^-+]' | paste -sd' ')" "-28 +theirs"
  tap_is "and the working tree is untouched" "$(sed -n '2p;28p' "$pr/f.txt" | paste -sd' ')" "mine theirs"

  git -C "$pr" reset -q -- f.txt; sed -i '5s/.*/five/' "$pr/f.txt"
  git -C "$pr" diff -U0 HEAD -- f.txt | awk '/^@@/ { hunk = 1; keep = /^@@ -5 / } !hunk || keep' > "$tmp/five.patch"
  tc -m "chore: five" --patch "$tmp/five.patch" -- "$pr/f.txt" >/dev/null
  tap_is "a -U0 patch beside an unstaged hunk leaves the index at the new HEAD" "$(git -C "$pr" diff --cached --stat)" ""
  tap_is "and only that hunk uncommitted" "$(git -C "$pr" diff -U0 HEAD | grep '^[-+][^-+]' | paste -sd' ')" \
    "-28 +theirs"

  h=$(head_of "$pr")
  out=$(tc -m "chore: again" --patch "$tmp/five.patch" -- "$pr/f.txt")
  tap_is "a patch the index already holds commits nothing" "$(head_of "$pr")" "$h"
  tap_is "and says it does not apply to the index" "$(grep -c 'does not apply to the index' <<<"$out")" "1"
  sed 's/^+five$/+six/' "$tmp/five.patch" > "$tmp/six.patch"
  out=$(tc -m "chore: six" --patch "$tmp/six.patch" -- "$pr/f.txt")
  tap_is "a patch not in the working tree is refused" "$(grep -c 'is not in the working tree' <<<"$out")" "1"
  echo more >> "$pr/base.txt"
  out=$(tc -m "chore: base" --patch "$tmp/five.patch" -- "$pr/base.txt")
  tap_is "a patch touching paths other than the named ones is refused" \
    "$(grep -c 'touches f.txt, not the named paths' <<<"$out")" "1"
  git -C "$pr" checkout -q -- base.txt
  echo red > "$pr/scripts/RED"; git -C "$pr" add scripts/RED
  git -C "$pr" diff --cached -- scripts/RED > "$tmp/red.patch"; git -C "$pr" reset -q -- scripts/RED
  out=$(tc -m "chore: red" --patch "$tmp/red.patch" -- "$pr/scripts/RED")
  tap_is "a red patch commits nothing" "$(head_of "$pr")" "$h"
  tap_is "and says its gate was red" "$(grep -c 'is red; nothing committed' <<<"$out")" "1"
  rm "$pr/scripts/RED"
  sed -i '10s/.*/staged/' "$pr/f.txt"; git -C "$pr" add f.txt
  sed -i '10s/.*/onto/' "$pr/f.txt"; git -C "$pr" diff > "$tmp/onto.patch"
  out=$(tc -m "chore: onto" --patch "$tmp/onto.patch" -- "$pr/f.txt")
  tap_is "a patch built on another session's staged hunk commits nothing" "$(head_of "$pr")" "$h"
  tap_is "and says it does not apply to HEAD" "$(grep -c 'does not apply to HEAD' <<<"$out")" "1"
  tap_is "and stops before any gate runs on HEAD without it" "$(tail -1 <<<"$out")" \
    "tooling_commit.sh: nothing committed"
  self_test_claims
}

# self_test_claims — 'them', a live session as this process is, claims base.txt.
self_test_claims() {
  local cl="$tmp/claimed" start h out
  mkrepo "$cl" scripts/selftest.sh
  export CLAIM_GATE_DIR="$tmp/claims" CLAUDE_SESSIONS_DIR="$tmp/sessions" CLAUDE_CODE_SESSION_ID=me
  mkdir -p "$CLAIM_GATE_DIR" "$CLAUDE_SESSIONS_DIR"
  start=$(cut -d')' -f2- "/proc/$$/stat" | awk '{ print $20 }')
  them() {  # PROC_START — 'them' claims base.txt as it is now, and started at PROC_START
    printf '{"pid": %s, "sessionId": "them", "name": "theirs-1", "procStart": "%s"}\n' "$$" "$1" \
      > "$CLAUDE_SESSIONS_DIR/them.json"
    printf '{"%s": "%s"}\n' "$(realpath "$cl/base.txt")" "$(git hash-object "$cl/base.txt")" \
      > "$CLAIM_GATE_DIR/them.json"
  }
  echo theirs > "$cl/base.txt"; them "$start"; h=$(head_of "$cl")
  out=$(tc -m "chore: swept" -- "$cl/base.txt")
  tap_is "a path another live session claims commits nothing" "$(head_of "$cl")" "$h"
  tap_is "and names that session" "$(grep -c $'\tthem\ttheirs-1\t' <<<"$out")" "1"
  tap_is "and says how to commit around it" "$(grep -c 'with --patch' <<<"$out")" "1"
  out=$(CLAUDE_CODE_SESSION_ID=them tc -m "chore: own" -- "$cl/base.txt")
  tap_is "the claiming session commits its own path" "$out" "$(head_of "$cl")"
  echo dead > "$cl/base.txt"; them 1
  out=$(tc -m "chore: dead" -- "$cl/base.txt")
  tap_is "a claim whose session is gone does not refuse" "$out" "$(head_of "$cl")"
  echo patched > "$cl/base.txt"; them "$start"; git -C "$cl" diff > "$tmp/claimed.patch"
  out=$(tc -m "chore: patched" --patch "$tmp/claimed.patch" -- "$cl/base.txt")
  tap_is "a patch commits past a claim" "$out" "$(head_of "$cl")"
  echo unknown > "$cl/base.txt"; h=$(head_of "$cl")
  out=$(PYTHONSAFEPATH=1 tc -m "chore: unknown" -- "$cl/base.txt")
  tap_is "a claim check that fails commits nothing" "$(head_of "$cl")" "$h"
  tap_is "and says it cannot tell who is editing" "$(grep -c 'is unknown' <<<"$out")" "1"
}

[[ "${1:-}" == --self-test ]] && { self_test; tap_end; }
main "$@"
