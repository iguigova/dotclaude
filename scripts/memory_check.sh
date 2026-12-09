#!/usr/bin/env bash
# memory_check.sh — re-check every stored fact and act on the evidence.
#
# It checks the store of the project it is run in (memory_lib.sh finds it), or
# with --all every store under ~/.claude/projects, each in a run of its own. A
# store's project is the working directory its sessions record; a store whose
# sessions name none is skipped and said so. --all is what the nightly timer
# runs, which memory_schedule.sh installs.
#
# A fact its `verify:` contradicts is deleted, file and index line, with no
# tombstone: a failing check is evidence a fact is false and never evidence of
# what is true instead, so there is nothing to rewrite it to. Deleting is the
# only thing this script writes. A fact that holds is left exactly as it was, and
# a fact whose check could not run, got no answer, or has no `verify:` for the
# lint to reject, is left alone and reported. The report quotes the last line
# the check wrote to stderr, so a fact left unchecked says why.
#
# It runs unattended, so it says no on anything it is unsure of:
#   * a fact reading a repository is checked only against a ref just fetched,
#     and is left unchecked when the fetch failed — a stale ref answers about
#     a past the claim was never about — with git's reason for the failure.
#     A fetch first waits for its remote's host to resolve, up to five minutes
#     for the whole run, since a missed night runs the moment the machine
#     wakes, before its network is back;
#   * a contradiction must reproduce, because a verdict that does not repeat
#     is not evidence, and the fact it would delete may be true;
#   * a store with no facts is checked no further, and touched not at all.
#     With no index it is not mounted; with an index that names facts, its
#     facts are gone, which exits 1 so --all reports it; with an index that
#     names none, it is empty. --all never sees a store whose folder is a link
#     to an unmounted volume.
#
# A fact whose verify checks only that a file is there or that a script's own
# self-test passes (memory_lib.sh, mem_shallow) holds whatever a live system
# does. It is counted as held and also named, and the summary says how many of
# the held were checked that way.
#
# A run that deletes adds what it deleted to <project>/.claude/memory_check.last
# and the project's journal, the only places the text survives. The report is
# never removed here: the next session start shows it and moves it aside, so a
# night's deletions wait, beside any later night's, until a session has read
# them. A run of --all
# writes ~/.claude/memory_check.last when it skipped a store, left a fact
# unchecked, or a store's run or its own fixtures failed, and removes it when
# none of these happened.
#
# Usage: memory_check.sh [--all] [--dry-run] [--self-test]
#   --all        every store, not only this project's
#   --dry-run    report what would change, delete nothing
#   --self-test  run the fixtures alone and exit
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./memory_lib.sh
. "$SCRIPTS_DIR/memory_lib.sh"
# shellcheck source=tap.sh
. "$SCRIPTS_DIR/tap.sh"

DRY=0; SELFTEST=0; ALL=0
for a in "$@"; do case "$a" in
  --all)       ALL=1 ;;
  --dry-run)   DRY=1 ;;
  --self-test) SELFTEST=1 ;;
  *) echo "memory_check: unknown argument $a" >&2; exit 2 ;;
esac; done

TODAY=$(date -u +%F)
REPORT="$MEM_CLAUDE_DIR/memory_check.last"
ALL_REPORT="$HOME/.claude/memory_check.last"

# --- Evidence ---------------------------------------------------------------

# The longest reason a report line quotes from a verify's stderr.
MC_WHY_MAX=200

# mc_run_one FILE ERRFILE — exit status of one run of the fact's verify command,
# its stderr written to ERRFILE.
mc_run_one() { mem_verify "$(mem_field "$1" verify)" "$2"; }

# mc_why ERRFILE — the last non-blank line a verify wrote to stderr, cut short:
# a verify states there why it learned nothing.
mc_why() {
  local line
  line=$(grep -v '^[[:space:]]*$' "$1" | tail -n 1)
  printf '%s' "${line:0:MC_WHY_MAX}"
}

# mc_said WHY — WHY as the tail of a report line, or nothing when it is empty.
mc_said() { [[ -n "$1" ]] && printf ': %s' "$1"; }

# mc_verify FILE — the verdict on one line and, on the next, what the verify's
# last run said on stderr.
mc_verify() {
  local err verdict
  err=$(mktemp) || { printf 'unrun\nno temporary file for its stderr\n'; return; }
  verdict=$(mc_verdict "$1" "$err")
  printf '%s\n%s\n' "$verdict" "$(mc_why "$err")"
  rm -f "$err"
}

# mc_verdict FILE ERRFILE — ok | unrun | unanswered | flaky | contradicted.
# 126 and 127 mean the shell never reached the command, and 75 means the command
# ran but got no answer about the claim, so none of the three says anything about
# it. Every other non-zero exit does — once it has said so twice, because a
# verdict that does not repeat is not evidence and this run deletes on it.
mc_verdict() {
  local rc
  mc_run_one "$1" "$2"; rc=$?
  case "$rc" in
    0)       echo ok; return ;;
    75)      echo unanswered; return ;;
    126|127) echo unrun; return ;;
  esac
  mc_run_one "$1" "$2"; rc=$?
  case "$rc" in
    0)       echo flaky ;;
    75)      echo unanswered ;;
    126|127) echo unrun ;;
    *)       echo contradicted ;;
  esac
}

# --- Fetching ---------------------------------------------------------------
# A verify reading a file at `origin/<branch>` reads the local object database,
# so its verdict is only as current as the last fetch. The run fetches every
# repository any fact reads, and a repository it could not reach makes every
# fact reading it unchecked rather than false.

declare -A MC_STALE=()   # repository -> why it was not fetched

# The epoch second after which no fetch waits for the network. --all exports it
# to each store's run, so a night with no network costs one wait, not one per
# store.
MC_NET_WAIT=300
MC_NET_POLL=${MC_NET_POLL:-5}
: "${MC_NET_DEADLINE:=$(( $(date +%s) + MC_NET_WAIT ))}"
export MC_NET_DEADLINE

# mc_remote_host CHECKOUT — the host its origin is fetched from, or nothing for
# an origin on this machine. Reads the URL, scp and path forms git accepts.
mc_remote_host() {
  local url
  url=$(git -C "$1" remote get-url origin 2>/dev/null) || return 0
  [[ "$url" == *://* || "$url" =~ ^[^/]*: ]] || return 0
  url=${url#*://}; url=${url#*@}
  printf '%s' "${url%%[:/]*}"
}

# mc_await_host HOST — wait until HOST resolves; false once the deadline passed.
mc_await_host() {
  until getent hosts "$1" >/dev/null; do
    (( $(date +%s) < MC_NET_DEADLINE )) || return 1
    sleep "$MC_NET_POLL"
  done
}

# mc_repos_of FILE — the repositories this fact's verify reads, one per line:
# the <repo> of `git_fact.sh <repo>` and of `git -C <repo>`.
mc_repos_of() {
  grep -oE '(git_fact\.sh|git -C) [^ ]+' <<<"$(mem_field "$1" verify)" | awk '{ print $NF }'
}

mc_fetch_repos() {
  local f repo path host err fetch
  local -A repos=()
  while IFS= read -r f; do
    [[ -n "$f" ]] || continue
    while read -r repo; do
      [[ -n "$repo" ]] && repos["$repo"]=1
    done < <(mc_repos_of "$f")
  done < <(mem_facts)

  for repo in "${!repos[@]}"; do
    path=$repo; [[ "$path" == /* ]] || path="$MEM_PROJECT_ROOT/$repo"
    if [[ ! -e "$path/.git" ]]; then
      MC_STALE["$repo"]="no checkout at $path"; continue
    fi
    host=$(mc_remote_host "$path")
    [[ -z "$host" ]] || mc_await_host "$host"
    fetch=(timeout 120 git -C "$path" fetch --quiet --prune origin)
    err=$("${fetch[@]}" 2>&1 >/dev/null) \
      || MC_STALE["$repo"]=$(mc_fetch_error "$?" "$err")
  done
}

# mc_fetch_error STATUS STDERR — why a fetch failed, in one line: git's first
# fatal or error line, else its last line, else the exit status. A fetch
# killed by the timeout says nothing, so it is named.
mc_fetch_error() {
  local line
  [[ "$1" -eq 124 ]] && { printf 'timed out after 120s'; return; }
  line=$(grep -m1 -E '^(fatal|error): ' <<<"$2" \
    || grep -v '^[[:space:]]*$' <<<"$2" | tail -1)
  line=${line#fatal: }; line=${line#error: }
  printf '%s' "${line:-git fetch exited $1}"
}

# mc_stale_repo FILE — the name of a repository this fact reads that was not
# fetched, or nothing.
mc_stale_repo() {
  local repo
  while read -r repo; do
    [[ -n "$repo" && -n "${MC_STALE[$repo]:-}" ]] && { printf '%s' "$repo"; return; }
  done < <(mc_repos_of "$1")
}

# mc_store_present — true while the memory directory holds at least one fact.
# An empty store is a missing store: a memory directory can be a link into a
# volume that is not mounted.
mc_store_present() { [[ -n "$(mem_facts)" ]]; }

# mc_delete NAME — remove a contradicted fact through memory_fact.sh, the one
# remover, keeping the whole fact it prints for the report. A removal it refuses
# leaves the fact, counted unchecked, with its reason. A dry run removes nothing.
mc_delete() {
  local err text
  [[ "$DRY" -eq 1 ]] && { mc_gone "$1" ""; return; }
  err=$(mktemp) || { mc_kept "$1" "no temporary file for its stderr"; return; }
  if text=$("$SCRIPTS_DIR/memory_fact.sh" remove "$1" 2>"$err"); then mc_gone "$1" "$text"
  else mc_kept "$1" "$(mc_why "$err")"; fi
  rm -f "$err"
}

mc_gone() {  # NAME TEXT
  echo "  DELETED    $1 — verify contradicted it"
  deleted=$((deleted + 1)); deleted_text+="$2"$'\n\n'
}

mc_kept() {  # NAME WHY
  echo "  unchecked  $1 — verify contradicted it, but its removal was refused$(mc_said "$2")"
  unchecked=$((unchecked + 1))
}

# --- Every store ------------------------------------------------------------

# mc_root_of FOLDER — the project a harness folder belongs to: the working
# directory one of its sessions recorded that encodes to FOLDER. Nothing when no
# session does. Each transcript is read only to its first cwd.
mc_root_of() {
  local r
  while IFS= read -r r; do
    [[ "$(mem_project_folder "$r")" == "$1" ]] && { printf '%s' "$r"; return; }
  done < <(grep -m1 -oh '"cwd":"[^"]*"' "$1"/*.jsonl 2>/dev/null | cut -d'"' -f4 | sort -u)
}

# mc_all_report TEXT — what a run of --all could not do, written where a session
# reads it, or the stale report removed when TEXT is empty. A dry run writes
# nothing.
mc_all_report() {
  [[ "$DRY" -eq 1 ]] && return
  if [[ -n "$1" ]]; then
    printf 'memory_check --all %s\n\n%s' "$TODAY" "$1" > "$ALL_REPORT"
  else
    rm -f "$ALL_REPORT"
  fi
}

# A line of the last report is "unchecked since DATE: NAME in ROOT — REASON". A
# name holds no space, and the root runs to the first " — ", wherever else a
# reason has one. A line of a store's run is "  unchecked  NAME — REASON".
RE_PREV='^unchecked since ([0-9-]+): ([a-z0-9-]+) in (.+)$'
RE_RUN='^  unchecked  ([a-z0-9-]+) — (.*)$'

# mc_all — one run of this script per store, each told its project. Exits
# non-zero when any run did. A fact left unchecked is reported with the night it
# was first left unchecked, carried from the last report, so one that stays
# unchecked night after night reads as such; a store skipped tonight keeps last
# night's lines, since skipping it learned nothing.
mc_all() {
  local folder pfile problems="" rc=0 args=()
  [[ "$DRY" -eq 1 ]] && args+=(--dry-run)
  pfile=$(mktemp) || return 1
  for folder in "$HOME"/.claude/projects/*; do
    mc_all_store "$pfile" "$folder" "${args[@]}" || rc=1
  done
  # read -d '' stops at the end of the file, keeping its last newline.
  IFS= read -r -d '' problems < "$pfile"
  rm -f "$pfile"
  mc_all_report "$problems"
  return $rc
}

# mc_all_store PROBLEMS FOLDER [ARG…] — checks FOLDER's store with this script,
# printing its run and appending what it could not do to the file PROBLEMS.
# Exit 1 when the run did.
mc_all_store() {
  local pfile=$1 folder=$2 mem root out st; shift 2
  # A folder linked into a volume that is not mounted holds no store to see.
  if [[ -L "$folder" && ! -e "$folder" ]]; then
    echo "memory_check: $folder links to $(readlink "$folder"), which is not there; skipped"
    mc_skip "$folder" "its store is not mounted" >> "$pfile"; return 0
  fi
  mem="$folder/memory/MEMORY.md"
  [[ -f "$mem" ]] || return 0
  root=$(mc_root_of "$folder")
  if [[ -z "$root" ]]; then
    echo "memory_check: no session in $folder names its project; skipped"
    mc_skip "$folder" "no session names its project" >> "$pfile"; return 0
  fi
  echo "== $root"
  out=$(MEM_PROJECT_ROOT="$root" MEMORY_FILE="$mem" "$SCRIPTS_DIR/memory_check.sh" "$@" 2>&1)
  st=$?
  printf '%s\n' "$out"
  mc_unchecked "$root" <<<"$out" >> "$pfile"
  [[ "$st" -eq 0 ]] && return 0
  printf 'failed %s — its run exited %s\n' "$root" "$st" >> "$pfile"; return 1
}

# mc_skip FOLDER REASON — the problem lines of a store skipped tonight: the skip,
# then the store's lines from the last report.
mc_skip() {
  printf 'skipped %s — %s\n' "$1" "$2"
  [[ -f "$ALL_REPORT" ]] && mc_lines_of "$1" < "$ALL_REPORT"
}

# mc_lines_of FOLDER — the unchecked lines of a report, on stdin, whose root's
# store is FOLDER.
mc_lines_of() {
  local line
  while IFS= read -r line; do
    [[ "$line" =~ $RE_PREV ]] || continue
    [[ "$(mem_project_folder "${BASH_REMATCH[3]%% — *}")" == "$1" ]] || continue
    printf '%s\n' "$line"
  done
}

# mc_unchecked ROOT — a problem line for each fact a run of ROOT's store, on
# stdin, left unchecked.
mc_unchecked() {
  local line name reason
  while IFS= read -r line; do
    [[ "$line" =~ $RE_RUN ]] || continue
    name=${BASH_REMATCH[1]} reason=${BASH_REMATCH[2]}
    printf 'unchecked since %s: %s in %s — %s\n' "$(mc_since "$1" "$name")" "$name" "$1" "$reason"
  done
}

# mc_since ROOT NAME — the night the last report says NAME in ROOT was first
# left unchecked, else today.
mc_since() {
  local night=""
  [[ -f "$ALL_REPORT" ]] && night=$(mc_night_of "$1" "$2" < "$ALL_REPORT")
  printf '%s\n' "${night:-$TODAY}"
}

# mc_night_of ROOT NAME — the night on the first unchecked line of a report, on
# stdin, for NAME in ROOT.
mc_night_of() {
  local line
  while IFS= read -r line; do
    [[ "$line" =~ $RE_PREV ]] || continue
    [[ "${BASH_REMATCH[3]%% — *}" == "$1" && "${BASH_REMATCH[2]}" == "$2" ]] || continue
    printf '%s\n' "${BASH_REMATCH[1]}"; break
  done
}

# --- The run ----------------------------------------------------------------
# Prints one line per fact that needs saying, and sets the counters. A fact that
# holds says nothing: silence is the good case.

held=0; shallow=0; deleted=0; unchecked=0; deleted_text=""

# mc_held FILE NAME — count a fact that held, and say so when its verify checks
# presence or a self-test only, which holds whatever the claim says.
mc_held() {
  held=$((held + 1))
  if mem_shallow "$(mem_field "$1" verify)"; then
    shallow=$((shallow + 1))
    echo "  shallow    $2 — its verify checks presence or a self-test only, not the claim"
  fi
}

mc_run() {
  held=0; shallow=0; deleted=0; unchecked=0; deleted_text=""
  local f name stale verdict why
  while IFS= read -r f; do
    [[ -n "$f" ]] || continue
    name=$(basename "$f" .md)

    if [[ -z "$(mem_field "$f" verify)" ]]; then
      echo "  unchecked  $name — no verify; memory_lint rejects this fact"
      unchecked=$((unchecked + 1)); continue
    fi

    stale=$(mc_stale_repo "$f")
    if [[ -n "$stale" ]]; then
      echo "  unchecked  $name — $stale was not fetched (${MC_STALE[$stale]}), so its ref answers about a past"
      unchecked=$((unchecked + 1)); continue
    fi

    { IFS= read -r verdict; IFS= read -r why; } < <(mc_verify "$f")
    case "$verdict" in
      ok)    mc_held "$f" "$name" ;;
      unrun) echo "  unchecked  $name — its verify never ran$(mc_said "$why")"
             unchecked=$((unchecked + 1)) ;;
      unanswered) echo "  unchecked  $name — its verify got no answer, so nothing was learned$(mc_said "$why")"
             unchecked=$((unchecked + 1)) ;;
      flaky) echo "  unchecked  $name — its verify failed once and passed once; not evidence"
             unchecked=$((unchecked + 1)) ;;
      contradicted) mc_delete "$name" ;;
    esac
  done < <(mem_facts)
}

# --- Fixtures ---------------------------------------------------------------
# The checker deletes on a verdict it computed, so it proves itself against known
# outcomes before it trusts one. Twice in one session a fault in the runner
# reported every credential fact as contradicted while all were true.

mc_fixture() {  # DIR NAME [VERIFY]
  {
    printf -- '---\nname: %s\ndescription: "fixture %s"\nmetadata:\n  type: reference\n' "$2" "$2"
    [[ -n "${3:-}" ]] && printf '  verify: %s\n' "$3"
    printf -- '---\n\nfixture body\n'
  } > "$1/$2.md"
  echo "- [$2]($2.md) — fixture" >> "$1/MEMORY.md"
}

mc_self_test() {
  local d out why rc=0
  d=$(mktemp -d) || return 2
  echo "# fixtures" > "$d/MEMORY.md"
  mc_fixture "$d" holds        'true'
  mc_fixture "$d" contradicted 'false'
  mc_fixture "$d" unrunnable   'no-such-command-e3f1a'
  mc_fixture "$d" unanswered   'echo no answer zzq >&2; exit 75'
  mc_fixture "$d" silent       'exit 75'
  mc_fixture "$d" noverify
  # Fails, then passes: the verdict that must never delete anything.
  mc_fixture "$d" flaky        "n=\$(cat $d/n 2>/dev/null || echo 0); echo \$((n+1)) > $d/n; [ \$((n%2)) -eq 1 ]"
  mc_fixture "$d" needsfetch   'git -C api/zzq-fixture show origin/main:x'
  mc_fixture "$d" factfetch    'git_fact.sh api/zzq-fixture origin/main x y'
  # A pipeline whose producer is killed once the reader has what it needs.
  mc_fixture "$d" sigpipe      'yes | head -1 | grep -q y'

  # A subshell, so the fixture paths cannot leak into the run over the real
  # store: assignments before a word that is itself an assignment are not a
  # temporary environment, they are permanent.
  # $out is read by the `check` expressions below, which are eval'd strings.
  # shellcheck disable=SC2034
  out=$(
    MEMORY_FILE="$d/MEMORY.md"; MEM_DIR="$d"; DRY=0
    # the fetch this run could not do, and git's reason
    MC_STALE=([api/zzq-fixture]="Could not resolve host: zzq")
    mc_run
    echo "COUNTS $held $deleted $unchecked"
  )

  check() { # DESCRIPTION CONDITION
    if eval "$2"; then tap_ok "$1"; else tap_not_ok "$1"; rc=1; fi
  }
  check "a fact that holds is left alone"        '[[ -f "$d/holds.md" ]]'
  check "a contradicted fact is deleted"         '[[ ! -f "$d/contradicted.md" ]]'
  check "its index line goes with it"            '! grep -q "(contradicted.md)" "$d/MEMORY.md"'
  check "a check that never ran deletes nothing" '[[ -f "$d/unrunnable.md" ]]'
  check "a check that got no answer deletes nothing" '[[ -f "$d/unanswered.md" ]]'
  check "a check that got no answer is not counted as held" 'grep -q "unanswered — its verify got no answer" <<<"$out"'
  check "and its line quotes what the verify said on stderr" \
    'grep -qx "  unchecked  unanswered — its verify got no answer, so nothing was learned: no answer zzq" <<<"$out"'
  check "a verify that said nothing ends its line at the reason" \
    'grep -qx "  unchecked  silent — its verify got no answer, so nothing was learned" <<<"$out"'
  check "a check that never ran quotes the shell" \
    'grep -q "unrunnable — its verify never ran: .*command not found$" <<<"$out"'
  printf 'first\nlast\n\n  \n' > "$d/err"
  check "the reason is the last non-blank line" '[[ "$(mc_why "$d/err")" == last ]]'
  printf "%$((MC_WHY_MAX + 5))s\n" x > "$d/err"
  check "and is cut to its longest" '[[ "$(mc_why "$d/err" | wc -c)" -eq "$MC_WHY_MAX" ]]'
  check "a fact with no verify is never run"     '[[ -f "$d/noverify.md" ]]'
  check "a contradiction that does not repeat deletes nothing" '[[ -f "$d/flaky.md" ]]'
  check "a fact whose repository was not fetched is left alone" '[[ -f "$d/needsfetch.md" ]]'
  check "so is one reading it through git_fact.sh" '[[ -f "$d/factfetch.md" ]] && grep -q "factfetch — api/zzq-fixture was not fetched" <<<"$out"'
  check "an unfetched fact says why the fetch failed" \
    'grep -q "not fetched (Could not resolve host: zzq), so" <<<"$out"'
  why=$(mc_fetch_error 128 $'warning: w\nfatal: f1\nfatal: f2\n\nPlease x')
  check "a failed fetch is named by git's first fatal line" '[[ "$why" == f1 ]]'
  why=$(mc_fetch_error 1 $'a\nb\n\n')
  check "else by its last line" '[[ "$why" == b ]]'
  why=$(mc_fetch_error 1 "")
  check "else by its exit status" '[[ "$why" == "git fetch exited 1" ]]'
  why=$(mc_fetch_error 124 "")
  check "a fetch the timeout killed says so" '[[ "$why" == "timed out after 120s" ]]'
  # A checkout whose origin is not there: the real fetch, failing.
  git init -q "$d/proj/api/zzq-fixture"
  git -C "$d/proj/api/zzq-fixture" remote add origin "$d/nowhere"
  # $why is read by the eval'd `check` below, as $out is above.
  # shellcheck disable=SC2034
  why=$(
    MEM_PROJECT_ROOT="$d/proj"; MEM_DIR="$d"
    mc_fetch_repos; printf '%s' "${MC_STALE[api/zzq-fixture]}"
  )
  check "a fetch that fails records git's reason" \
    '[[ "$why" == "'\''$d/nowhere'\'' does not appear to be a git repository" ]]'
  local u hosts=""
  for u in https://github.com/O/r.git git@github.com:O/r.git \
           ssh://git@gh.example:22/O/r "$d/nowhere" file:///x/r; do
    git -C "$d/proj/api/zzq-fixture" remote set-url origin "$u"
    hosts+="[$(mc_remote_host "$d/proj/api/zzq-fixture")]"
  done
  check "a remote's host is read from each URL form, and a local one has none" \
    '[[ "$hosts" == "[github.com][github.com][gh.example][][]" ]]'
  # getent stands in for DNS: it fails until its count of calls reaches $ok_at.
  mkdir -p "$d/bin"
  printf '#!/usr/bin/env bash\nn=$(( $(cat %s/calls 2>/dev/null || echo 0) + 1 ))\necho $n > %s/calls\n(( n >= ${OK_AT:-1} ))\n' \
    "$d" "$d" > "$d/bin/getent"
  chmod +x "$d/bin/getent"
  # shellcheck disable=SC2034
  why=$(
    PATH="$d/bin:$PATH"; MC_NET_POLL=0
    MC_NET_DEADLINE=$(( $(date +%s) + 60 ))
    rm -f "$d/calls"; OK_AT=1 mc_await_host h && printf 'now%s ' "$(cat "$d/calls")"
    rm -f "$d/calls"; OK_AT=3 mc_await_host h && printf 'later%s ' "$(cat "$d/calls")"
    MC_NET_DEADLINE=$(( $(date +%s) - 1 ))
    rm -f "$d/calls"; OK_AT=99 mc_await_host h || printf 'gaveup%s' "$(cat "$d/calls")"
  )
  check "a host that resolves is not waited for" '[[ "$why" == *"now1 "* ]]'
  check "a host that does not resolve yet is polled until it does" '[[ "$why" == *"later3 "* ]]'
  check "past the deadline the wait gives up at once" '[[ "$why" == *gaveup1 ]]'
  check "both forms name the repository to fetch" \
    '[[ "$(MEM_DIR="$d"; mc_repos_of "$d/factfetch.md") $(MEM_DIR="$d"; mc_repos_of "$d/needsfetch.md")" == "api/zzq-fixture api/zzq-fixture" ]]'
  check "a producer killed by SIGPIPE is not a contradiction" '[[ -f "$d/sigpipe.md" ]]'
  check "an empty store reads as a missing store" '! ( MEM_DIR="$d/none"; mc_store_present )'
  check "the counts are 2 held, 1 deleted, 7 unchecked" 'grep -q "COUNTS 2 1 7" <<<"$out"'

  # The remover refuses: the fact stays, counted unchecked, with its reason.
  mc_fixture "$d" refused 'false'
  mkdir -p "$d/stub"
  printf '#!/usr/bin/env bash\necho "memory_fact: no room" >&2\nexit 1\n' > "$d/stub/memory_fact.sh"
  chmod +x "$d/stub/memory_fact.sh"
  # shellcheck disable=SC2034
  out=$(
    MEMORY_FILE="$d/MEMORY.md"; MEM_DIR="$d"; DRY=0; SCRIPTS_DIR="$d/stub"
    MC_STALE=([api/zzq-fixture]="x")
    mc_run
    echo "COUNTS $held $deleted $unchecked"
  )
  check "a removal the remover refuses keeps the fact" '[[ -f "$d/refused.md" ]]'
  check "and counts it unchecked, quoting the refusal" \
    'grep -qx "  unchecked  refused — verify contradicted it, but its removal was refused: memory_fact: no room" <<<"$out" && grep -q "COUNTS 2 0 8" <<<"$out"'

  rm -rf "$d"
  return $rc
}

# mc_e2e_test — the script itself, run over a store that is only fixtures.
# Separate from mc_self_test because the real run calls that one as its gate, and
# a gate that spawned this would recurse. What it covers is the main path:
# argument handling, --dry-run, and the report that is the deleted text's only
# remaining copy.
mc_e2e_test() {
  local fx out st
  fx=$(mktemp -d) || return 2
  mkdir -p "$fx/proj" "$fx/mem" "$fx/home"
  local self="$SCRIPTS_DIR/memory_check.sh"
  local report="$fx/proj/.claude/memory_check.last"

  # HOME is redirected so the journal call on a deletion cannot reach the real
  # history; the fixture project keeps none, so that call fails, which is said
  # and is not fatal.
  mc() { HOME="$fx/home" MEM_PROJECT_ROOT="$fx/proj" MEMORY_FILE="$fx/mem/MEMORY.md" "$self" "$@"; }
  seed() {
    rm -f "$fx"/mem/*.md
    echo "# fixtures" > "$fx/mem/MEMORY.md"
    mc_fixture "$fx/mem" e2eholds 'true'
    [[ "${1:-}" == with-bad ]] && mc_fixture "$fx/mem" e2egone 'false'
    return 0
  }

  seed with-bad
  out=$(mc --dry-run 2>&1); st=$?
  tap_is "a dry run exits 0" "$st" 0
  tap_is "a dry run deletes nothing" "$([[ -f "$fx/mem/e2egone.md" ]] && echo true || echo false)" 'true'
  tap_is "a dry run leaves the index alone" "$(grep -q '(e2egone.md)' "$fx/mem/MEMORY.md" && echo true || echo false)" \
    'true'
  tap_is "a dry run writes no report" "$([[ ! -f "$report" ]] && echo true || echo false)" 'true'
  tap_is "and it still reports the counts it would apply" "$(grep -q '1 held, 1 deleted, 0 unchecked' <<<"$out" && echo true || echo false)" \
    'true'

  out=$(mc 2>&1); st=$?
  tap_is "a real run exits 0" "$st" 0
  tap_is "the contradicted fact is gone" "$([[ ! -f "$fx/mem/e2egone.md" ]] && echo true || echo false)" 'true'
  tap_is "the fact that holds is untouched" "$([[ -f "$fx/mem/e2eholds.md" ]] && echo true || echo false)" 'true'
  tap_is "the index line goes with it" "$(grep -q '(e2egone.md)' "$fx/mem/MEMORY.md" && echo false || echo true)" \
    'true'
  # The report is the only place a deleted fact's text survives.
  tap_is "the report records what was deleted" "$(grep -q 'e2egone' "$report" 2>/dev/null && echo true || echo false)" \
    'true'
  tap_is "and keeps the deleted fact whole, its body and its verify" \
    "$(grep -c '^fixture body$' "$report" 2>/dev/null) $(grep -c '^  verify: false$' "$report" 2>/dev/null)" "1 1"
  tap_is "a journal copy that failed is said, naming the report that holds the text" \
    "$(grep -c "the journal entry for the deletions failed; $report holds the text" <<<"$out")" 1

  seed
  mc >/dev/null 2>&1
  tap_is "a run that deletes nothing keeps the unread report" "$(grep -c '^memory_check ' "$report" 2>/dev/null)" 1
  seed with-bad; mc >/dev/null 2>&1; mc >/dev/null 2>&1
  tap_is "a second night's deletions are added beside the unread first" "$(grep -c '^memory_check ' "$report" 2>/dev/null)" 2
  tap_is "a blank line parts them, and none leads the report" \
    "$(head -c 12 "$report") $(grep -B1 '^memory_check ' "$report" | sed -n 3p)|" "memory_check |"
  rm -f "$report"

  seed; touch "$fx/proj/marker"; mc_fixture "$fx/mem" e2eshallow 'test -s marker || test -e marker'
  mc_fixture "$fx/mem" e2epresent 'test -e marker && X=1 true --self-test'
  out=$(mc 2>&1)
  tap_is "a presence or self-test check holds, is named, and is counted apart" \
    "$(grep -c '^  shallow    e2epresent — ' <<<"$out") $(grep -c 'e2eshallow' <<<"$out") $(grep -c '3 held, 0 deleted, 0 unchecked; 1 of the held checked by presence or a self-test only' <<<"$out")" "1 0 1"

  rm -f "$fx"/mem/*.md; echo "# empty" > "$fx/mem/MEMORY.md"
  out=$(mc 2>&1); st=$?
  tap_is "an empty store whose index names nothing is not an error, and says it is empty" \
    "$st $(grep -c 'is empty, and its index names no fact' <<<"$out")" "0 1"
  printf -- '- [gone](gone.md) — a fact that was here\n' > "$fx/mem/MEMORY.md"
  out=$(mc 2>&1); st=$?
  tap_is "a store whose index names facts it does not hold exits 1, saying they are gone" \
    "$st $(grep -c 'names facts that .* does not hold' <<<"$out")" "1 1"
  rm -f "$fx/mem/MEMORY.md"
  out=$(mc 2>&1); st=$?
  tap_is "a store with no index is not mounted, which is not an error" "$st $(grep -c 'not mounted' <<<"$out")" "0 1"

  mc --bogus >/dev/null 2>&1; st=$?
  tap_is "an unknown argument is refused" "$st" 2

  # --all finds the store from HOME alone, and its project from a session's cwd.
  local folder; folder="$fx/home/.claude/projects/${fx//[^a-zA-Z0-9]/-}-proj"
  mkdir -p "$folder/memory" "$fx/home/.claude/projects/-orphan/memory" "$fx/home/.claude/projects/-nomem"
  printf '{"cwd":"%s"}\n' "$fx/proj" > "$folder/s.jsonl"
  echo "# fixtures" > "$folder/memory/MEMORY.md"
  mc_fixture "$folder/memory" allheld 'true'
  echo "# none" > "$fx/home/.claude/projects/-orphan/memory/MEMORY.md"
  out=$(HOME="$fx/home" "$self" --all --dry-run 2>&1); st=$?
  tap_is "--all exits 0" "$st" 0
  tap_is "--all checks a store under the project its session names" "$(grep -q "== $fx/proj" <<<"$out" && grep -q '1 held, 0 deleted' <<<"$out" && echo true || echo false)" \
    'true'
  tap_is "--all skips a store no session names, and says so" "$(grep -q 'orphan names its project; skipped' <<<"$out" && echo true || echo false)" \
    'true'
  local all_report="$fx/home/.claude/memory_check.last"
  tap_is "a dry run of --all writes no report" "$([[ ! -f "$all_report" ]] && echo true || echo false)" 'true'
  mkdir -p "$fx/stub"; printf '#!/usr/bin/env bash\nexit 3\n' > "$fx/stub/memory_check.sh"; chmod +x "$fx/stub/memory_check.sh"
  tap_is "a store whose run fails fails --all" \
    "$(DRY=0 ALL_REPORT="$fx/failed.last" SCRIPTS_DIR="$fx/stub" HOME="$fx/home" mc_all >/dev/null 2>&1; echo $?)" 1
  tap_is "and is reported with its exit" "$(grep -c "^failed $fx/proj — its run exited 3" "$fx/failed.last")" 1
  tap_is "--all with no room for its notes fails" "$(DRY=1 TMPDIR="$fx/none" HOME="$fx/home" mc_all >/dev/null 2>&1; echo $?)" 1
  HOME="$fx/home" "$self" --all >/dev/null 2>&1
  tap_is "--all reports the store it skipped where a session reads" "$(grep -q 'skipped .*-orphan — no session names its project' "$all_report" 2>/dev/null && echo true || echo false)" \
    'true'
  rm -rf "$fx/home/.claude/projects/-orphan"
  HOME="$fx/home" "$self" --all >/dev/null 2>&1
  tap_is "an --all run with nothing to say removes the stale report" "$([[ ! -f "$all_report" ]] && echo true || echo false)" \
    'true'

  ln -s "$fx/unmounted/data" "$fx/home/.claude/projects/-unmounted"
  HOME="$fx/home" "$self" --all >/dev/null 2>&1; st=$?
  tap_is "a store skipped as not mounted leaves --all clean" "$st" 0
  tap_is "--all reports a store linked to a volume that is not mounted" "$(grep -q 'skipped .*-unmounted — its store is not mounted' "$all_report" 2>/dev/null && echo true || echo false)" \
    'true'
  rm "$fx/home/.claude/projects/-unmounted"
  mv "$folder" "$fx/store"; ln -s "$fx/store" "$folder"
  out=$(HOME="$fx/home" "$self" --all --dry-run 2>&1)
  tap_is "a store linked to a mounted volume is checked, not skipped" \
    "$(grep -c 'not there; skipped' <<<"$out"):$(grep -c "^== $fx/proj" <<<"$out")" "0:1"
  rm "$folder"; mv "$fx/store" "$folder"

  mc_fixture "$folder/memory" allwait 'exit 75'
  mc_fixture "$folder/memory" allwait2 'exit 75'
  HOME="$fx/home" "$self" --all >/dev/null 2>&1
  tap_is "--all reports an unchecked fact from tonight" "$(grep -q "^unchecked since $(date -u +%F): allwait in $fx/proj — its verify got no answer" "$all_report" 2>/dev/null && echo true || echo false)" \
    'true'
  sed -i 's/^unchecked since [0-9-]*: allwait in/unchecked since 2026-01-01: allwait in/; s/^unchecked since [0-9-]*: allwait2 in/unchecked since 2026-02-02: allwait2 in/' "$all_report"
  HOME="$fx/home" "$self" --all >/dev/null 2>&1
  tap_is "and keeps the night it was first unchecked" "$(grep -q "^unchecked since 2026-01-01: allwait in $fx/proj" "$all_report" 2>/dev/null && echo true || echo false)" \
    'true'
  tap_is "each fact of a store keeps its own night" "$(grep -c "^unchecked since 2026-02-02: allwait2 in $fx/proj" "$all_report")" 1
  sed -i 's/ — .*/ — a reason — with a dash in it/' "$all_report"
  HOME="$fx/home" "$self" --all >/dev/null 2>&1
  tap_is "a reason holding a dash keeps the night too" "$(grep -q "^unchecked since 2026-01-01: allwait in $fx/proj — its verify" "$all_report" 2>/dev/null && echo true || echo false)" \
    'true'
  mv "$folder" "$fx/store"; ln -s "$fx/unmounted/data" "$folder"
  HOME="$fx/home" "$self" --all >/dev/null 2>&1
  tap_is "a store skipped tonight keeps last night's unchecked lines" "$(grep -q "skipped .* — its store is not mounted" "$all_report" && grep -q "^unchecked since 2026-01-01: allwait in $fx/proj" "$all_report" 2>/dev/null && echo true || echo false)" \
    'true'
  rm "$folder"; mv "$fx/store" "$folder"
  rm "$folder/memory/allwait.md" "$folder/memory/allwait2.md"
  sed -i '/(allwait.md)/d; /(allwait2.md)/d' "$folder/memory/MEMORY.md"
  HOME="$fx/home" "$self" --all >/dev/null 2>&1
  tap_is "a fact checked again leaves the report" "$([[ ! -f "$all_report" ]] && echo true || echo false)" \
    'true'

  rm -rf "$fx"
}

# --- Main -------------------------------------------------------------------

if [[ "$SELFTEST" -eq 1 ]]; then
  mc_self_test || :
  mc_e2e_test
  tap_end
fi

# The only gate. The store shares a volume with the facts it checks, so a run
# that reaches here has both or neither. The network needs no gate: a fetch
# waits for its host, a verify asking a live system exits 75 when nobody
# answers, and neither deletes anything.
if ! mc_self_test >/dev/null 2>&1; then
  echo "memory_check: own fixtures failed — refusing to touch the store" >&2
  [[ "$ALL" -eq 1 ]] && mc_all_report "failed — memory_check's own fixtures, so no store was checked"$'\n'
  exit 2
fi

# The nightly run keeps its own log, which systemd appends to, bounded.
if [[ "$ALL" -eq 1 ]]; then "$SCRIPTS_DIR/log_rotate.sh" "$HOME/.claude/memory_check.log"; mc_all; exit $?; fi

if ! mc_store_present; then
  if [[ ! -f "$MEMORY_FILE" ]]; then
    echo "memory_check: no $MEMORY_FILE — the store is not mounted; nothing touched" >&2
  elif grep -qE "$MEM_POINTER_RE" "$MEMORY_FILE"; then
    echo "memory_check: $MEMORY_FILE names facts that $MEM_DIR does not hold — they are gone; nothing touched" >&2
    exit 1
  else
    echo "memory_check: $MEM_DIR is empty, and its index names no fact; nothing to check" >&2
  fi
  exit 0
fi

[[ "$DRY" -eq 1 ]] && echo "memory_check $TODAY (dry run)" || echo "memory_check $TODAY"
mc_fetch_repos
for r in "${!MC_STALE[@]}"; do
  echo "  not fetched $r — ${MC_STALE[$r]}; every fact reading it is left unchecked"
done
mc_run
echo "memory_check: $held held, $deleted deleted, $unchecked unchecked; $shallow of the held checked by presence or a self-test only"

# Only a deletion is worth reporting, because only a deletion changed anything,
# and the deleted text survives nowhere else.
if [[ "$DRY" -eq 0 && "$deleted" -gt 0 ]]; then
  mkdir -p "$MEM_CLAUDE_DIR"
  {
    [[ -s "$REPORT" ]] && echo
    echo "memory_check $TODAY: $deleted deleted, $held held, $unchecked unchecked"
    echo; echo "Deleted:"; echo "$deleted_text"
  } >> "$REPORT"
  # From the project, since the journal writer takes the history nearest its
  # working directory.
  ( cd "$MEM_PROJECT_ROOT" && "$HOME/.claude/scripts/journal.sh" \
    -t "chore: memory_check $TODAY" \
    -b "$deleted facts deleted, $held held, $unchecked unchecked." \
    -b "Deleted, and this is the only remaining copy: ${deleted_text//$'\n'/ }" ) >/dev/null 2>&1 \
    || echo "memory_check: the journal entry for the deletions failed; $REPORT holds the text" >&2
fi
exit 0
