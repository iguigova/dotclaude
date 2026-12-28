# gates

Two hooks for Claude Code, taken from
[dotclaude](https://iguigova.github.io/dotclaude/). They hold the assistant
to two rules it tends to forget in a long session.

- **The question gate.** When a reply asks you something in prose, such as
  "Done. Shall I commit?", it is sent back once, and the assistant asks
  again in the question dialog, where you choose an answer.
- **The block gate.** When auto mode blocks a command, every other step is
  refused until you reply, so the assistant can't look for a way around it.

## Use it

It needs `python3`. In a Claude Code session:

```
/plugin install gates --marketplace iguigova/dotclaude
```

It runs beside your own hooks and leaves your hook settings alone. To remove
it, with what it stored:

```
/plugin uninstall gates
/plugin marketplace remove dotclaude
```

## Edges

- The question gate goes by the question mark. A rhetorical question is sent
  back too, and a request with no question mark passes.
- It sends a reply back once. If the next reply still asks in prose, the turn
  ends.
- When auto mode's reviewer is unavailable, the block gate lets the identical
  command through once more, for auto mode to review again.
- A command you run with `!` doesn't release the block gate. Your next message
  does.
- The block gate sees only what auto mode blocks, not a deny rule or a
  sandbox refusal.
- The question dialog needs an interactive session, so leave the plugin out
  of `claude -p` runs.

## Licence

MIT.
