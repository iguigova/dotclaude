#!/usr/bin/env bash
# Answer a Slack thread whose question belongs to a ticket: the full answer as a
# ticket comment first, then the thread reply, which links to that comment.
#
# Usage:
#   thread_answer.sh [--dry-run] <ticket> <comment.wiki> <channel> <reply.md> \
#     (--thread <ts> | --edit-reply <ts>) [--edit-comment <id>]
#   thread_answer.sh --self-test
#
# <comment.wiki> is the body jira-comment.sh takes. <reply.md> is the Markdown
# slack_post.py takes, and holds {{comment_url}} where the link to the comment
# goes: a reply without it is refused, so the thread never carries an answer
# the ticket does not. The comment is posted first, because the reply needs its
# link; the reply goes in the thread at <ts>.
#
# --edit-comment <id> and --edit-reply <ts> replace a comment and a reply
# already posted, in place, so a correction never leaves the answer twice.
# --dry-run passes itself to both writers and sends nothing; the reply then
# holds a placeholder where the link goes. Each writer checks that the draft
# skill was loaded, so this script does too.
#
# Prints on stdout "comment: <url>" and "reply: <permalink>".
#
# Exit: 0 both posted; 1 refused, or a writer failed (stderr names the step, and
# gives the comment's link when only the reply failed); 2 usage error; 3 both
# posted, the reply not as written (slack_post.py's 3), so stdout names both
# and the reply is fixed with --edit-reply, never sent again.

set -uo pipefail
case "${1:-}" in -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 0 ;; esac

PF="$HOME/.claude/scripts/project_file.sh"
# shellcheck source=flag_value.sh
. "$(dirname "${BASH_SOURCE[0]}")/flag_value.sh" || exit 1

TOKEN='{{comment_url}}'
PLACEHOLDER='(the comment link, known once it is posted)'
DRY=0 THREAD="" EDIT_REPLY="" EDIT_COMMENT=""
TICKET="" COMMENT_FILE="" CHANNEL="" REPLY_FILE=""

usage() {  # <reason>
  echo "thread_answer: $1" >&2
  echo "usage: thread_answer.sh [--dry-run] <ticket> <comment.wiki> <channel> <reply.md> (--thread <ts> | --edit-reply <ts>) [--edit-comment <id>]" >&2
  return 2
}

parse() {  # <args…>
  local -a pos=()
  while (($#)); do
    case "$1" in
      --dry-run) DRY=1; shift ;;
      --thread) flag_value "$@"; THREAD="$2"; shift 2 ;;
      --edit-reply) flag_value "$@"; EDIT_REPLY="$2"; shift 2 ;;
      --edit-comment) flag_value "$@"; EDIT_COMMENT="$2"; shift 2 ;;
      -*) usage "unknown option $1"; return ;;
      *) pos+=("$1"); shift ;;
    esac
  done
  [[ "${#pos[@]}" -eq 4 ]] || { usage "four arguments are needed, got ${#pos[@]}"; return; }
  TICKET=${pos[0]} COMMENT_FILE=${pos[1]} CHANNEL=${pos[2]} REPLY_FILE=${pos[3]}
  check_ids
}

check_ids() {
  [[ -n "$THREAD" || -n "$EDIT_REPLY" ]] || { usage "--thread or --edit-reply is needed"; return; }
  [[ -z "$THREAD" || -z "$EDIT_REPLY" ]] || { usage "--thread and --edit-reply cannot be combined"; return; }
  [[ "${THREAD:-$EDIT_REPLY}" =~ ^[0-9]+\.[0-9]+$ ]] \
    || { usage "a Slack ts looks like 1700000000.000100"; return; }
  [[ -z "$EDIT_COMMENT" || "$EDIT_COMMENT" =~ ^[0-9]+$ ]] \
    || { usage "--edit-comment needs a numeric comment id"; return; }
}

# check_files — both texts are read, and the reply carries the link's place.
check_files() {
  [[ -r "$COMMENT_FILE" ]] || { echo "thread_answer: cannot read $COMMENT_FILE" >&2; return 1; }
  [[ -r "$REPLY_FILE" ]] || { echo "thread_answer: cannot read $REPLY_FILE" >&2; return 1; }
  grep -qF -- "$TOKEN" "$REPLY_FILE" \
    || { echo "thread_answer: $REPLY_FILE has no $TOKEN, so the reply would not link the comment" >&2; return 1; }
}

post_comment() {
  local -a args=()
  [[ "$DRY" -eq 0 ]] || args+=(--dry-run)
  [[ -z "$EDIT_COMMENT" ]] || args+=(--edit "$EDIT_COMMENT")
  "$("$PF" --script jira-comment.sh)" "${args[@]}" "$TICKET" "$COMMENT_FILE"
}

# comment_url — the link to the comment jira-comment.sh's JSON describes.
comment_url() {  # <comment-json>
  local self id
  self=$(jq -er .self <<<"$1") || return 1
  id=$(jq -er .id <<<"$1") || return 1
  printf '%s/browse/%s?focusedCommentId=%s\n' "${self%%/rest/*}" "$TICKET" "$id"
}

# linked_reply — the reply text with the comment's link where the token is.
linked_reply() {  # <url> <out-file>
  local text
  text=$(<"$REPLY_FILE")
  printf '%s\n' "${text//"$TOKEN"/"$1"}" > "$2"
}

post_reply() {  # <file>
  local -a args=(post "$CHANNEL" "$1" --thread "$THREAD")
  [[ -z "$EDIT_REPLY" ]] || args=(edit "$CHANNEL" "$EDIT_REPLY" "$1")
  [[ "$DRY" -eq 0 ]] || args+=(--dry-run)
  "$("$PF" --script slack_post.py)" "${args[@]}"
}

# the_comment — posts the comment and prints its link; a dry run prints the
# writer's payload to stderr and the placeholder.
the_comment() {
  local json
  json=$(post_comment) \
    || { echo "thread_answer: the comment was not posted; nothing went to Slack" >&2; return 1; }
  if [[ "$DRY" -eq 1 ]]; then
    printf '%s\n' "$json" >&2
    printf '%s\n' "$PLACEHOLDER"
    return 0
  fi
  comment_url "$json" \
    || { echo "thread_answer: the comment was posted, but its link could not be read from: $json" >&2; return 1; }
}

main() {  # <args…>
  local url tmp permalink st=0
  parse "$@" || return
  check_files || return
  tmp=$(mktemp -d) || return 1
  trap 'rm -rf "$tmp"' RETURN
  url=$(the_comment) || return
  linked_reply "$url" "$tmp/reply.md" || return 1
  permalink=$(post_reply "$tmp/reply.md") || st=$?
  reply_status "$st" "$url" || return 1
  printf 'comment: %s\nreply: %s\n' "$url" "$permalink"
  return "$st"
}

# reply_status — 0 for a reply sent; 1, saying the comment alone is posted, for
# one that was not. slack_post.py's 3 is sent, not as written: fixed in place.
reply_status() {  # <slack_post status> <comment url>
  case "$1" in
    0) ;;
    3) echo "thread_answer: the reply is sent, but not as written; fix it with --edit-reply, never send it again" >&2 ;;
    *) echo "thread_answer: the comment is posted at $2; the reply was not" >&2; return 1 ;;
  esac
}

if [[ "${1:-}" == --self-test ]]; then
  # shellcheck source=tap.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tap.sh"
  me="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
  sfx=$(mktemp -d) || exit 2; trap 'rm -rf "$sfx"' EXIT
  tap_project "$sfx"
  printf 'cause\n' > "$sfx/c.wiki"
  printf 'short summary, details at {{comment_url}}\n' > "$sfx/r.md"
  printf 'no link here\n' > "$sfx/bare.md"
  jira_json='{"self":"https://x.atlassian.net/rest/api/2/issue/9/comment/77","id":"77"}'
  # The two writers are stubs in the fixture project: the Jira one logs and
  # prints a comment's JSON, the Slack one logs and keeps the text it was given.
  stub() { tap_stub "$sfx/.claude/scripts/$1" "$sfx/calls" "${@:2}"; }  # <name> [<status>] [<stdout>]
  slack_stub() {  # <status>
    printf '#!/usr/bin/env bash\necho "slack_post.py $*" >> %q\nfor a in "$@"; do [[ -f "$a" ]] && cat "$a" >> %q; done\necho https://slack/p1\nexit %s\n' \
      "$sfx/calls" "$sfx/seen" "$1" > "$sfx/.claude/scripts/slack_post.py"
    chmod +x "$sfx/.claude/scripts/slack_post.py"
  }
  # run — "<exit> <calls joined by |>", with stdout in $sfx/out and stderr in $sfx/err.
  run() {  # <args…>
    local st=0
    : > "$sfx/calls"; : > "$sfx/seen"
    (cd "$sfx" && "$me" "$@") > "$sfx/out" 2> "$sfx/err" || st=$?
    echo "$st $(paste -sd'|' "$sfx/calls")"
  }
  go() { run XYZ-9 c.wiki C1 r.md --thread 1.2 "$@"; }  # [<flags…>]
  mkdir "$sfx/tmp"
  # jira_locks_tmp — a Jira writer that, as it runs, makes the script's scratch folder read-only.
  jira_locks_tmp() {
    printf '#!/usr/bin/env bash\necho "jira-comment.sh $*" >> %q\nchmod a-w %q/tmp.*\nprintf %%s %q\n' \
      "$sfx/calls" "$sfx/tmp" "$jira_json" > "$sfx/.claude/scripts/jira-comment.sh"
    chmod +x "$sfx/.claude/scripts/jira-comment.sh"
  }
  stub jira-comment.sh 0 "$jira_json"; slack_stub 0

  tap_like "the comment is posted, then the reply in the thread" "$(go)" \
    "0 jira-comment.sh XYZ-9 c.wiki|slack_post.py post C1 * --thread 1.2"
  tap_is "the reply carries the comment's link" "$(cat "$sfx/seen")" \
    "short summary, details at https://x.atlassian.net/browse/XYZ-9?focusedCommentId=77"
  tap_is "stdout names the comment and the reply" "$(cat "$sfx/out")" \
    "comment: https://x.atlassian.net/browse/XYZ-9?focusedCommentId=77
reply: https://slack/p1"

  tap_like "an edit replaces the comment and the reply in place" \
    "$(run XYZ-9 c.wiki C1 r.md --edit-reply 1.9 --edit-comment 77)" \
    "0 jira-comment.sh --edit 77 XYZ-9 c.wiki|slack_post.py edit C1 1.9 *"
  tap_like "a dry run is passed to both writers" "$(go --dry-run)" \
    "0 jira-comment.sh --dry-run XYZ-9 c.wiki|slack_post.py post C1 * --thread 1.2 --dry-run"
  tap_like "a dry run shows a placeholder where the link goes" "$(cat "$sfx/seen")" \
    "short summary, details at (the comment link*"

  tap_is "a reply without the link is refused before anything is sent" \
    "$(run XYZ-9 c.wiki C1 bare.md --thread 1.2)" "1 "
  tap_is "an unreadable reply is refused before anything is sent" \
    "$(run XYZ-9 c.wiki C1 absent.md --thread 1.2)" "1 "
  tap_is "an unreadable comment is refused before anything is sent" \
    "$(run XYZ-9 absent.wiki C1 r.md --thread 1.2)" "1 "

  stub jira-comment.sh 1
  tap_is "a comment that was not posted sends nothing to Slack" "$(go)" "1 jira-comment.sh XYZ-9 c.wiki"
  tap_like "and says so" "$(cat "$sfx/err")" "*the comment was not posted; nothing went to Slack*"
  stub jira-comment.sh 0 '{"self":"https://x.atlassian.net/rest/api/2/issue/9/comment/77"}'
  tap_like "a comment with no id sends nothing to Slack" "$(go)" "1 jira-comment.sh XYZ-9 c.wiki"
  stub jira-comment.sh 0 'not json'
  tap_like "a comment whose link cannot be read sends nothing to Slack" "$(go)" "1 jira-comment.sh XYZ-9 c.wiki"
  stub jira-comment.sh 0 "$jira_json"; slack_stub 1
  tap_like "a failed reply says the comment is posted, with its link" "$(go)" "1 *slack_post.py post*"
  tap_like "and names the comment" "$(cat "$sfx/err")" "*the comment is posted at https://x.atlassian.net/browse/XYZ-9?focusedCommentId=77; the reply was not*"
  tap_is "and prints no reply on stdout" "$(cat "$sfx/out")" ""
  slack_stub 3
  tap_like "a reply sent but not as written exits 3, never 1" "$(go)" "3 *slack_post.py post*"
  tap_is "and names both, the reply as sent" "$(cat "$sfx/out")" \
    "comment: https://x.atlassian.net/browse/XYZ-9?focusedCommentId=77
reply: https://slack/p1"
  tap_like "and says to fix it in place" "$(cat "$sfx/err")" "*the reply is sent, but not as written*--edit-reply*"
  slack_stub 0

  tap_is "a scratch folder that cannot be made stops before the comment is posted" \
    "$(TMPDIR="$sfx/absent" go)" "1 "
  jira_locks_tmp
  if [[ "$(id -u)" -eq 0 ]]; then
    tap_skip "a reply that cannot be written is never posted" "root writes to a read-only folder"
  else
    tap_like "a reply that cannot be written is never posted" "$(TMPDIR="$sfx/tmp" go)" "1 jira-comment.sh XYZ-9 c.wiki"
  fi
  stub jira-comment.sh 0 "$jira_json"

  tap_is "no way to say which message is the reply's is a usage error" \
    "$(run XYZ-9 c.wiki C1 r.md)" "2 "
  tap_is "a thread and an edited reply together are a usage error" "$(go --edit-reply 1.9)" "2 "
  tap_is "a ts that is not a ts is a usage error" "$(run XYZ-9 c.wiki C1 r.md --thread abc)" "2 "
  tap_is "a comment id that is not a number is a usage error" "$(go --edit-comment x)" "2 "
  tap_is "a missing argument is a usage error" "$(run XYZ-9 c.wiki C1 --thread 1.2)" "2 "
  tap_is "an unknown option is a usage error" "$(go --nope)" "2 "
  tap_end
fi

main "$@"
