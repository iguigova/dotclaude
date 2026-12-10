# Building the tooling

How a part of the tooling is built. `ARCHITECTURE.md` states the layers and
the parts.

## Names

Two rules hold for every script:

1. A script's name is `lower_snake_case` with its extension, in shell and
   Python alike: Python imports a module only by an identifier, so this is
   the one style both languages can use.
2. A name ending in `_lib` marks a file that is only sourced or imported,
   never run as a command, so git does not mark it executable, such as
   `atlassian_lib.sh` and `flag_lib.sh`. A
   library may go without the suffix: `tap.sh` and `resolve.py` keep their
   names.

`scripts/script_map.py --check` holds both.

A name is chosen by these conventions:

- The family comes first, then what the script does: `jira_comment.sh`,
  `gh_pr_fetch.sh`. Related scripts then sort together.
- `_gate` refuses an action, `_lint` checks files, and `_test` tests a
  model's behaviour.
- The name says what the script does now. A script whose job changes is
  renamed, with every caller, in one commit.
