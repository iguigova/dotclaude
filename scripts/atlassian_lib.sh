#!/usr/bin/env bash
# Source this to get ATLASSIAN_SITE, JIRA_USER, JIRA_TOKEN, and the atlassian_curl
# and atlassian_get helpers.
#
# Source it by name, so a project's own copy wins:
#   source "$(~/.claude/scripts/project_file.sh --script atlassian_lib.sh)"
#
# Then call:
#   atlassian_curl "${ATLASSIAN_SITE}/rest/api/3/issue/XYZ-1234"
#
# The function adds basic-auth + Accept: application/json automatically. It
# returns what the site sent whatever the HTTP status, so it serves a caller that
# reads the status itself (-w '%{http_code}'): a write, a read that branches on
# one status, and a download to a file (-f -o), whose bytes a shell variable
# cannot hold.
#
# Every other read uses atlassian_get, which takes the same arguments:
#   body=$(atlassian_get "${ATLASSIAN_SITE}/rest/api/3/issue/XYZ-1234") || exit 75
#
# It prints the body of a 2xx answer. Any other status, or a site it could not
# reach, returns 75 and names the status and the start of the answer on stderr,
# so an error page never reaches the caller as data.
#
# Executed rather than sourced, it takes one argument, --self-test, which sources
# a copy against a fixture site, fixture secrets and a curl that prints its
# arguments, so no network and no real credential is read.

# The guard compares this file with the script being run, so a helper sourcing
# this file with its own `--self-test` in $1 never reaches the branch.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  [[ "${1:-}" == "--self-test" ]] || {
    echo "atlassian_lib.sh: source this file; executed, it takes only --self-test" >&2; exit 2; }
  fx=$(mktemp -d); trap 'rm -rf "$fx"' EXIT
  # shellcheck source=tap.sh
  . "$(dirname "$0")/tap.sh"
  mkdir -p "$fx/.claude/scripts" "$fx/home" "$fx/bin"
  tap_project "$fx"
  cp "$0" "$fx/.claude/scripts/atlassian_lib.sh"
  mkdir -p "$fx/home/.claude/scripts"
  cp "$(dirname "$0")/project_file.sh" "$(dirname "$0")/secret_file.sh" "$fx/home/.claude/scripts/"
  mkdir -p "$fx/.secrets"; : > "$fx/.claude/session_history.md"
  printf 'https://example.invalid\n' > "$fx/.claude/atlassian_site"
  printf 'me@example.invalid\n' > "$fx/.secrets/jira-email"
  printf 'tok\n' > "$fx/.secrets/jira-token"
  printf '#!/bin/sh\nprintf "%%s\\n" "$@"\n' > "$fx/bin/curl"
  chmod +x "$fx/bin/curl"
  # shellcheck disable=SC2016  # expanded by the inner shell, after the source
  probe='source "$1" || exit $?; printf "%s|%s|%s\n" "$ATLASSIAN_SITE" "$JIRA_USER" "$JIRA_TOKEN"; atlassian_curl "$ATLASSIAN_SITE/x" | paste -sd" "'
  mkdir -p "$fx/.claude/sub/dir"
  got=$(cd "$fx/.claude/sub/dir" && HOME="$fx/home" PATH="$fx/bin:$PATH" bash -c "$probe" _ "$fx/.claude/scripts/atlassian_lib.sh")
  rm "$fx/.claude/atlassian_site"
  site_rc=0; (cd "$fx" && HOME="$fx/home" bash -c "$probe" _ "$fx/.claude/scripts/atlassian_lib.sh") \
    >/dev/null 2>"$fx/err" || site_rc=$?
  want='https://example.invalid|me@example.invalid|tok
-s -u me@example.invalid:tok -H Accept: application/json https://example.invalid/x'
  tap_is "the site is read from the project's .claude/atlassian_site" \
    "$(sed -n 1p <<<"$got" | cut -d'|' -f1)" "https://example.invalid"
  tap_is "credentials come from the project's .secrets/, newlines trimmed" \
    "$(sed -n 1p <<<"$got")" "$(sed -n 1p <<<"$want")"
  tap_is "atlassian_curl sends them as basic auth with the JSON Accept header" \
    "$(sed -n 2p <<<"$got")" "$(sed -n 2p <<<"$want")"
  tap_is "a missing site fails the source" "$site_rc" 1
  tap_run "and says where it looked" \
    grep -qF "no $fx/.claude/atlassian_site" "$fx/err"
  : > "$fx/.claude/atlassian_site"
  site_rc=0; (cd "$fx" && HOME="$fx/home" bash -c "$probe" _ "$fx/.claude/scripts/atlassian_lib.sh") \
    >/dev/null 2>"$fx/err" || site_rc=$?
  tap_is "an empty site file fails the source" "$site_rc" 1
  tap_run "and says the file holds no site" grep -qF "no site in $fx/.claude/atlassian_site" "$fx/err"
  printf 'https://example.invalid\n' > "$fx/.claude/atlassian_site"
  for secret in jira-token jira-email; do
    rm "$fx/.secrets/$secret"
    rc=0; (cd "$fx" && HOME="$fx/home" bash -c "$probe" _ "$fx/.claude/scripts/atlassian_lib.sh") \
      >/dev/null 2>&1 || rc=$?
    tap_is "a missing $secret fails the source" "$rc" 1
  done
  printf 'https://example.invalid\n' > "$fx/.claude/atlassian_site"
  printf 'me@example.invalid\n' > "$fx/.secrets/jira-email"
  printf 'tok\n' > "$fx/.secrets/jira-token"
  # A curl that answers $AG_BODY with status $AG_CODE and exits $AG_EXIT.
  mkdir -p "$fx/get"
  printf '#!/bin/sh\nprintf "%%s\\n%%s" "$AG_BODY" "$AG_CODE"\nexit "${AG_EXIT:-0}"\n' > "$fx/get/curl"
  chmod +x "$fx/get/curl"
  # shellcheck disable=SC2016  # expanded by the inner shell, after the source
  get='source "$1" || exit 9; atlassian_get "$ATLASSIAN_SITE/x"'
  ag() {  # <body> <code> <curl exit> → "<exit>|<stdout>", stderr in $fx/err
    local out rc=0
    out=$(cd "$fx" && AG_BODY=$1 AG_CODE=$2 AG_EXIT=$3 HOME="$fx/home" PATH="$fx/get:$PATH" \
      bash -c "$get" _ "$fx/.claude/scripts/atlassian_lib.sh" 2>"$fx/err") || rc=$?
    printf '%s|%s' "$rc" "$out"
  }
  tap_is "atlassian_get prints the body of a 200" "$(ag '{"a":1}' 200 0)" '0|{"a":1}'
  tap_is "and of any other 2xx" "$(ag '' 204 0)" '0|'
  tap_is "a 404 is no answer, and nothing reaches stdout" "$(ag '{"errorMessages":["gone"]}' 404 0)" '75|'
  tap_run "and stderr names the status and what the site said" \
    grep -qF 'HTTP 404 for https://example.invalid/x: {"errorMessages":["gone"]}' "$fx/err"
  tap_is "a redirect is no answer" "$(ag 'moved' 302 0)" '75|'
  tap_is "a site it could not reach is no answer" "$(ag '' 000 7)" '75|'
  tap_run "and stderr says it was not reached" \
    grep -qF 'could not reach https://example.invalid/x' "$fx/err"
  tap_end
fi

# The site is the one line in the project's .claude/atlassian_site, so each project
# names its own site.
ATLASSIAN_SITE_FILE=$("$HOME/.claude/scripts/project_file.sh" atlassian_site) || return 1
[[ -s "$ATLASSIAN_SITE_FILE" ]] || {
  echo "atlassian_lib.sh: no site in $ATLASSIAN_SITE_FILE" >&2; return 1; }
ATLASSIAN_SITE=$(tr -d '\n' < "$ATLASSIAN_SITE_FILE")
export ATLASSIAN_SITE

# The credential is the project's .secrets/jira-email and .secrets/jira-token
# (secret_file.sh), and nowhere else; a missing one fails here, naming it.
_email=$("$HOME/.claude/scripts/secret_file.sh" jira-email) || return 1
_token=$("$HOME/.claude/scripts/secret_file.sh" jira-token) || return 1
JIRA_USER=$(tr -d '\n' < "$_email")
JIRA_TOKEN=$(tr -d '\n' < "$_token")
unset _email _token
export JIRA_USER JIRA_TOKEN

atlassian_curl() {
  curl -s -u "${JIRA_USER}:${JIRA_TOKEN}" -H "Accept: application/json" "$@"
}

# atlassian_get — the body of a GET answered 2xx; otherwise 75, naming the
# status and the start of the answer on stderr.
atlassian_get() {  # <curl args…>
  local out code
  out=$(atlassian_curl -w '\n%{http_code}' "$@") \
    || { echo "atlassian_lib.sh: could not reach ${*: -1}" >&2; return 75; }
  code=${out##*$'\n'} out=${out%$'\n'*}
  [[ "$code" == 2?? ]] \
    || { echo "atlassian_lib.sh: HTTP $code for ${*: -1}: ${out:0:500}" >&2; return 75; }
  printf '%s\n' "$out"
}
