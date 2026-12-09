#!/usr/bin/env bash
# memory_fact.sh — the writer for the memory store. A fact is a file and a pointer
# line in MEMORY.md, and this moves both together so the store is never half-written.
#
# Usage:
#   memory_fact.sh write <name> <pointer hook>   # the whole fact file on stdin
#   memory_fact.sh remove <name>                 # prints the removed fact to stdout
#   memory_fact.sh verify <name>                 # runs its verify:, exits as it did
#   memory_fact.sh --self-test
#
# `write` creates or replaces, and creates the store for a project's first fact
# inside the folder the harness keeps for it, refusing a directory with none;
# the pointer keeps its position when one exists, and lands at the end when it
# does not. `remove` prints what it deleted, because a fact's text survives
# nowhere else once the file is gone. `verify` runs a fact's check as the writer
# and memory_check.sh do (memory_lib.sh, mem_verify), so its exit status is the
# night's verdict.
#
# A fact whose verify checks only presence or a self-test (memory_lib.sh,
# mem_shallow) is written, with a warning on stderr: it holds whatever a live
# system does, and the nightly check counts it apart.
#
# Every call ends in memory_lint.sh. A write the lint rejects is rolled back whole,
# so it leaves the store exactly as it found it and the caller sees the lint's own
# complaint. A removal takes only the fact's file and its own pointer lines, so it
# adds no lint error: one the lint reports then was the store's already, and is
# printed without undoing the removal. memory_check.sh deletes through it, and a
# store that already fails the lint must not keep a contradicted fact.
set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac
SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./memory_lib.sh
. "$SCRIPTS_DIR/memory_lib.sh"

SELF="$SCRIPTS_DIR/$(basename "${BASH_SOURCE[0]}")"
LINT="$SCRIPTS_DIR/memory_lint.sh"

die() { echo "memory_fact: $1" >&2; exit 1; }

# A root keeps no records: a fact is written or removed only in a project.
mf_in_project() {
  [[ "$MEM_NO_PROJECT" -eq 0 ]] || die "no .claude/project at or above $PWD; a fact lives in a project"
}

# mf_pointer NAME HOOK — the one pointer grammar, written in one place.
mf_pointer() { printf -- '- [%s](%s.md) — %s\n' "$1" "$1" "$2"; }

# mf_lint — the shape gate, quiet when it passes.
mf_lint() {
  local out
  out=$("$LINT" "$MEMORY_FILE" 2>&1) && return 0
  printf '%s\n' "$out" >&2
  return 1
}

refuse() { echo "memory_fact: $1" >&2; return 1; }

mf_write() {  # NAME HOOK  (fact file on stdin)
  local name="$1" hook="$2" body tmp idx_bak file_bak="" fresh=""
  [[ "$name" =~ ^[a-z0-9-]+$ ]] || die "a fact name is lowercase letters, digits and dashes, got: $name"
  [[ -n "${hook// }" ]]         || die "a pointer needs a hook — the line that says when this fact matters"
  body=$(cat)
  [[ -n "$body" ]] || die "no fact body on stdin"

  local file="$MEM_DIR/$name.md"
  tmp=$(mktemp); printf '%s\n' "$body" > "$tmp"
  mf_admit "$name" "$tmp" || { rm -f "$tmp"; exit 1; }
  if [[ ! -f "$MEMORY_FILE" ]]; then
    mf_start_store || { rm -f "$tmp"; exit 1; }
    fresh=1
  fi
  idx_bak=$(mktemp); cp "$MEMORY_FILE" "$idx_bak"
  if [[ -f "$file" ]]; then file_bak=$(mktemp); cp "$file" "$file_bak"; fi

  mv "$tmp" "$file"
  mf_point "$name" "$hook" "$idx_bak"
  if ! mf_lint; then
    mf_rollback "$file" "$idx_bak" "$file_bak" "$fresh"
    die "the lint rejected this fact; the store is unchanged"
  fi
  rm -f "$idx_bak" "$file_bak"
  echo "fact written → $name"
}

# mf_admit NAME FILE — the fact in FILE may enter the store: it names itself
# NAME, every frontmatter value is one line, and its verify: passes now.
mf_admit() {
  local name="$1" tmp="$2" blocks vrc vcmd
  # Validated against the file that will be written, not against the arguments,
  # so a body disagreeing with its own name is caught before either file moves.
  [[ "$(mem_field "$tmp" name)" == "$name" ]] || refuse "the body's name: is not $name" || return
  # Named before the emptiness check below, which a block scalar would otherwise
  # trip while reporting a missing field rather than an unreadable one.
  blocks=$(mem_block_fields "$tmp" | tr '\n' ' ')
  [[ -z "${blocks// }" ]] || refuse "a frontmatter value is a single line; these are block scalars: ${blocks% }" || return
  vcmd=$(mem_field "$tmp" verify)
  [[ -n "$vcmd" ]] || refuse "the body carries no verify:" || return
  # A fact is admitted because its check passes now, not because it has one.
  # Anything but 0 refuses, 75 included: a claim nobody could confirm is an item
  # still open, not a fact. The command is quoted back because the fault may be
  # the frontmatter's reading of it rather than the claim itself.
  mem_verify "$vcmd"
  vrc=$?
  [[ "$vrc" -eq 0 ]] || refuse "its verify: exited $vrc, so the claim is not confirmed; leave it open in the queue
  verify: $vcmd" || return
  if mem_shallow "$vcmd"; then
    echo "memory_fact.sh: $name's verify checks presence or a self-test only, so the nightly check cannot see the claim change; a verify that reads the source would" >&2
  fi
}

# A project's first fact starts its store, and a rollback takes the store back.
# Only inside the folder the harness keeps for the project: with none, no
# session ever started at $MEM_PROJECT_ROOT, so the working directory is not a
# project — a store made there is one no session reads.
mf_start_store() {
  [[ -d "$(dirname "$MEM_DIR")" ]] \
    || refuse "no session has started at $MEM_PROJECT_ROOT, so it has no store to start; run from the project's root" || return
  mkdir -p "$MEM_DIR"; : > "$MEMORY_FILE"
}

# mf_point NAME HOOK INDEX — writes NAME's pointer into MEMORY.md from the
# index as it was, INDEX: in place of its old pointer, else at the end.
mf_point() {
  local name="$1" hook="$2" idx="$3" new
  new=$(mf_pointer "$name" "$hook")
  if grep -q "^- \[$name\](" "$idx"; then
    awk -v n="- [$name](" -v line="$new" \
      'index($0, n) == 1 { print line; next } { print }' "$idx" > "$MEMORY_FILE"
  else
    printf '%s\n' "$new" >> "$MEMORY_FILE"
  fi
}

# mf_rollback FILE INDEX FILE_BAK FRESH — puts the store back as it was.
mf_rollback() {
  local file="$1" idx_bak="$2" file_bak="$3" fresh="$4"
  cp "$idx_bak" "$MEMORY_FILE"
  if [[ -n "$file_bak" ]]; then cp "$file_bak" "$file"; else rm -f "$file"; fi
  if [[ -n "$fresh" ]]; then rm -f "$MEMORY_FILE"; rmdir "$MEM_DIR" 2>/dev/null; fi
  rm -f "$idx_bak" "$file_bak"
}

# mf_remove NAME — the fact file and every pointer line naming it. Taking
# exactly those, a removal adds no lint error, so one the lint
# reports afterwards was the store's already: it is printed, and the removal
# stands.
mf_remove() {  # NAME
  local name="$1" file="$MEM_DIR/$1.md"
  [[ -f "$file" ]] || die "no fact named $name"
  awk -v p="- [$name](" 'index($0, p) != 1' "$MEMORY_FILE" > "$MEMORY_FILE.tmp" \
    || { rm -f "$MEMORY_FILE.tmp"; die "cannot read $MEMORY_FILE; the store is unchanged"; }

  printf -- '--- removed fact: %s ---\n' "$name"
  cat "$file"
  mv "$MEMORY_FILE.tmp" "$MEMORY_FILE" && rm -f "$file" || die "could not remove $name"
  mf_lint || echo "memory_fact: the store fails the lint above; removing $name added none of it" >&2
  echo "fact removed → $name" >&2
}

mf_verify() {  # NAME
  local file="$MEM_DIR/$1.md" rc
  [[ -f "$file" ]] || die "no fact named $1"
  mem_verify "$(mem_field "$file" verify)"; rc=$?
  echo "verify: $1 exited $rc"
  return "$rc"
}

# ---------------------------------------------------------------- self-test

# The fixture is a whole store, because a pointer and a fact file are only
# correct relative to each other.
self_test() {
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  local d out st
  d=$(mktemp -d); trap 'rm -rf "$d"' RETURN
  printf '# F\n\n' > "$d/MEMORY.md"
  printf -- '- [keep](keep.md) — an existing fact\n' >> "$d/MEMORY.md"
  printf -- '---\nname: keep\ndescription: "d"\nmetadata:\n  type: reference\n  verify: true\n---\n\nbody\n' > "$d/keep.md"

  run() { MEMORY_FILE="$d/MEMORY.md" "$SELF" "$@"; }
  fact() {  # NAME VERIFY
    printf -- '---\nname: %s\ndescription: "d"\nmetadata:\n  type: reference\n  verify: %s\n---\n\nbody\n' "$1" "$2"
  }

  fact new true | run write new "when it matters" >/dev/null
  tap_run "a new fact writes its file"    test -f "$d/new.md"
  tap_run "and its pointer lands last"    \
    eval '[[ "$(tail -n1 "$d/MEMORY.md")" == "- [new](new.md) — when it matters" ]]'

  out=$(fact new 'test -e .' | run write new "a better hook" 2>&1 >/dev/null)
  tap_is "a presence-only verify is written, with a warning that names it" \
    "$(grep -c "new's verify checks presence or a self-test only" <<<"$out") $(grep -c 'test -e' "$d/new.md")" "1 1"
  tap_is "a verify that reads a source draws no warning" \
    "$(fact other2 'test -e . && true' | run write other2 "h" 2>&1 >/dev/null | grep -c 'presence')" 0
  tap_run "and it is written" test -f "$d/other2.md"
  run remove other2 >/dev/null
  tap_run "a rewrite replaces the pointer in place, not a second one" \
    eval '[[ $(grep -c "^- \[new\](" "$d/MEMORY.md") -eq 1 ]]'
  tap_run "and keeps the store at two pointers" \
    eval '[[ $(grep -c "^- \[" "$d/MEMORY.md") -eq 2 ]]'

  tap_run "a body whose name disagrees is refused" \
    eval '! fact other true | run write new "hook" >/dev/null 2>&1'
  tap_run "a fact whose verify does not pass is refused" \
    eval '! fact failing false | run write failing "hook" >/dev/null 2>&1'
  tap_run "and it leaves no file behind"  test ! -e "$d/failing.md"
  tap_run "a fact whose verify cannot tell (75) is refused too" \
    eval '! fact tempfail "exit 75" | run write tempfail "hook" >/dev/null 2>&1'
  tap_run "a body with no verify is refused" \
    eval '! printf -- "---\nname: v\ndescription: \"d\"\nmetadata:\n  type: reference\n---\n\nb\n" | run write v "hook" >/dev/null 2>&1'
  tap_run "a pointer with no hook is refused" \
    eval '! fact h true | run write h "" >/dev/null 2>&1'
  tap_run "a refused write leaves no file behind" test ! -e "$d/v.md"

  # The lint rejects an unknown type, so this exercises the rollback path itself.
  printf -- '---\nname: bad\ndescription: "d"\nmetadata:\n  type: nonsense\n  verify: true\n---\n\nb\n' \
    | run write bad "hook" >/dev/null 2>&1
  tap_run "a write the lint rejects is rolled back whole" \
    eval '[[ ! -e "$d/bad.md" && $(grep -c "^- \[" "$d/MEMORY.md") -eq 2 ]]'

  # A project with no store yet: the first fact creates it, and a first fact
  # the lint rejects leaves no store behind.
  local e="$d/empty/memory"
  mkdir -p "$d/empty" "$d/none"
  fact first true | MEMORY_FILE="$e/MEMORY.md" "$SELF" write first "hook" >/dev/null
  tap_run "a first fact creates the store, its file and its pointer" \
    eval '[[ -f "$e/first.md" && "$(cat "$e/MEMORY.md")" == "- [first](first.md) — hook" ]]'
  printf -- '---\nname: bad\ndescription: "d"\nmetadata:\n  type: nonsense\n  verify: true\n---\n\nb\n' \
    | MEMORY_FILE="$d/none/memory/MEMORY.md" "$SELF" write bad "hook" >/dev/null 2>&1
  tap_run "a rejected first fact leaves no store" test ! -e "$d/none/memory"
  # A store's own folder as the working directory is how this one was misplaced.
  tap_run "a first fact outside any project folder is refused" \
    eval '! fact stray true | MEMORY_FILE="$d/noproject/memory/MEMORY.md" "$SELF" write stray "hook" >/dev/null 2>&1'
  tap_run "and creates nothing" test ! -e "$d/noproject"

  out=$(run remove new 2>/dev/null)
  tap_run "a removal prints the fact it deleted" \
    eval '[[ "$out" == *"removed fact: new"* && "$out" == *"body"* ]]'
  tap_run "and takes the file and the pointer together" \
    eval '[[ ! -e "$d/new.md" && $(grep -c "^- \[" "$d/MEMORY.md") -eq 1 ]]'
  tap_run "removing what is not there is refused" \
    eval '! run remove nothing >/dev/null 2>&1'
  fact axb true | run write axb "plain" >/dev/null
  # A store the lint already rejects: a fact file with no pointer.
  printf -- '---\nname: loose\ndescription: "d"\nmetadata:\n  type: reference\n  verify: true\n---\n\nb\n' > "$d/loose.md"
  out=$(run remove axb 2>&1 >/dev/null); st=$?
  tap_is "a removal from a store the lint already rejects stands, and says the fault is not its own" \
    "$st $([[ -e "$d/axb.md" ]] && echo kept || echo gone) $(grep -c 'removing axb added none of it' <<<"$out")" "0 gone 1"
  rm -f "$d/loose.md"
  tap_run "verify runs a fact's check and exits as it did" \
    eval '[[ "$(run verify keep)" == "verify: keep exited 0" ]]'
  tap_run "verifying what is not there is refused" \
    eval '! run verify nothing >/dev/null 2>&1'

  # mem_field reads one scalar: the document's own field or metadata's, with
  # each quoting style's escaping undone and an unquoted one left alone.
  # Outside the store, which the lint sweeps for pointers on every write.
  mkdir -p "$d/fixture"
  printf -- '---\nname: n\ndescription: "say \\"hi\\""\nhook: \047it\047\047s\047\nother:\n  verify: wrong\nmetadata:\n  type: reference\n  verify: test -n "a\\"b"\n---\n\nb\n' > "$d/fixture/f.md"
  field() { mem_field "$d/fixture/f.md" "$1"; }
  tap_run "a top-level field is read"           eval '[[ "$(field name)" == "n" ]]'
  tap_run "a metadata field is read"            eval '[[ "$(field type)" == "reference" ]]'
  tap_run "a field under any other block is not" \
    eval '[[ "$(field verify)" != "wrong" ]]'
  tap_run "an unquoted scalar keeps its backslashes" \
    eval '[[ "$(field verify)" == '\''test -n "a\"b"'\'' ]]'
  tap_run "a double-quoted scalar unescapes its quotes" \
    eval '[[ "$(field description)" == '\''say "hi"'\'' ]]'
  tap_run "a single-quoted scalar undoubles its quotes" \
    eval '[[ "$(field hook)" == "it'\''s" ]]'
  tap_run "a single-line value is not a block scalar" \
    eval '[[ -z "$(mem_block_fields "$d/fixture/f.md")" ]]'

  # Unrefused, this fact stores the indicator itself as its description: a
  # non-empty value every other check accepts, and the text below it is lost.
  printf -- '---\nname: blk\ndescription: |\n  a description over\n  two lines\nmetadata:\n  type: reference\n  verify: true\n---\n\nb\n' \
    | run write blk "hook" >/dev/null 2>&1
  tap_run "a block scalar is refused, not read as its indicator" \
    eval '[[ ! -e "$d/blk.md" ]]'

  # The writer evals what it read, so the shape that broke it is tested whole.
  fact esc 'test -n "a\"b"' | run write esc "hook" >/dev/null 2>&1
  tap_run "a fact whose verify carries escaped quotes is written" test -f "$d/esc.md"

  local at_root
  at_root=$(cd "$d" && fact r true | env -u MEMORY_FILE -u MEM_PROJECT_ROOT "$SELF" write r "hook" 2>&1)
  tap_is "a fact is refused at a folder in no project" "$? $at_root" \
    "1 memory_fact: no .claude/project at or above $d; a fact lives in a project"
}

# ---------------------------------------------------------------- main

case "${1:-}" in
  --self-test) self_test; tap_end ;;
  write)  mf_in_project; [[ $# -eq 3 ]] || die "usage: memory_fact.sh write <name> <pointer hook>  (fact on stdin)"
          mf_write "$2" "$3" ;;
  remove) mf_in_project; [[ $# -eq 2 ]] || die "usage: memory_fact.sh remove <name>"
          mf_remove "$2" ;;
  verify) [[ $# -eq 2 ]] || die "usage: memory_fact.sh verify <name>"
          mf_verify "$2" ;;
  *) echo "usage: memory_fact.sh write <name> <hook> | remove <name> | verify <name> | --self-test" >&2; exit 2 ;;
esac
