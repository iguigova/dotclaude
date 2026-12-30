# Core Programming Principles

The most important properties of code are, in this order:

  1. CORRECT
  2. SIMPLE and READABLE
  3. EXTENSIBLE
  4. PERFORMANT

Always favor the human programmer over the machine. Prefer readability
and clarity of design over performance unless explicitly instructed
otherwise.

Everything here holds in every language. A rule that only makes sense
in one language lives in that language's guide — C#, Clojure, Dart, Go,
Haskell, JavaScript and TypeScript, Python, Ruby, Rust, shell — and is
never restated here.

## Code Structure and Design

1. Keep functions extremely simple and focused
   - Aim for single-line or maximum 2-line functions
   - Functions should do one thing only
   - Functions should take single arguments where possible
   - Don't combine multiple responsibilities
   - Follow Rich Hickey's definition of "Simple"

2. Build Modular, Composable Solutions
   - Functions should build upon each other
   - Prefer composable functions over complex single functions
   - Keep functions orthogonal (independently extensible)

## Two Bars, Not One

A *DRY* refactor extracts shared structure across call sites, and its bar is three
occurrences: a good abstraction captures a real pattern, carries a meaningful name,
and leaves the code easier to understand. Over-abstraction costs as much as
duplication.

A *clarity* smell lives inside one function — a six-deep conditional staircase, a
forty-line block, error handling threaded by hand — and its bar is one occurrence,
because it is a local comprehension problem and not duplication at all. Dismissing
one as "pragmatic" or "it only appears once" is applying the DRY bar to a clarity
problem. Flag it.

## Code Organization

- Define functions in the order they are called and needed
- Give the code clear entry points and make the flow obvious top to
  bottom
- Group related functions together
- Group related constants together at the top of the file
- Extract regex patterns into named constants at the top of the file
- Extract complex operations into named functions even if used once
- Extract a complex expression into a named binding
- Label sections of the code so they can be discussed and iterated on
  independently

## Naming

- Be brief where brevity costs nothing: add-distance and calc-distance
  over add-distance-to-obj and calculate-distance-info. Where the
  brevity reduces clarity, DON'T apply it
- Don't repeat in a function name a noun its arguments already make
  apparent: order-by-distance takes summaries, so
  order-summaries-by-distance says it twice
- Name an API wrapper for what it does, not for its plumbing:
  call-api, not handle-response
- Name an error-handling function for its primary purpose

## Invariant Args

Place invariant arguments (centroid-vec, centroid-mag) before varying
ones (summary, pgobj). A function whose invariant args come first can
be partially applied and then mapped over; otherwise every call site
needs a wrapper.

## Nesting

Do not nest functions through multiple levels of indentation. Prefer a
single level, and only inside simple constructs. Instead of nesting,
extract simpler helper functions and compose them in one final entry
function: that reads top to bottom and can be tested a piece at a
time, which n levels of branch and try/catch cannot.

## Failure

An error is a value the caller has to handle, not a shape that happens
to be falsy.

This section is the only place these rules live. Language guides add
mechanics — which exception types to catch, how to wrap an error, how
small a try block should be — and never restate the rules below.

- **Absent and unknown are different answers.** A read that failed, was
  missing, or would not parse must raise, or return something the
  caller can tell apart from a real result. Never a neutral `[]`, `{}`,
  `0`, `""` or null. Follow the value to its consumer before deciding:
  where the consumer replaces wholesale — a PUT of a whole collection,
  a field reset, a cache overwrite — no empty value is harmless,
  because "nothing" is the instruction to delete everything.
- **Never swallow an error into a falsy return.** Catching everything
  and returning false makes a transient failure indistinguishable from
  a legitimate "off", and emits no signal that anything went wrong.
- **Raise before the side effect, not after.** A failure that lands
  after a charge, a send or a provisioning call leaves state nobody
  reconciles. Inside a loop over items, guard each item, or one bad
  item abandons the rest half-done.
- **A repeated request has one effect.** A retry, a double submit or a
  callback delivered twice finds the first one's result and changes
  nothing more. Every outcome of an outside call has a branch: success,
  refusal, timeout, no answer.

## Security

> *Source: OWASP Cheat Sheet Series — [Injection Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Injection_Prevention_Cheat_Sheet.html), [Input Validation](https://cheatsheetseries.owasp.org/cheatsheets/Input_Validation_Cheat_Sheet.html), [Deserialization](https://cheatsheetseries.owasp.org/cheatsheets/Deserialization_Cheat_Sheet.html), [Authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html), [Insecure Direct Object Reference](https://cheatsheetseries.owasp.org/cheatsheets/Insecure_Direct_Object_Reference_Prevention_Cheat_Sheet.html), [Multi-Tenant](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html), [Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html), [Forgot Password](https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html), [REST](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html), [Business Logic](https://cheatsheetseries.owasp.org/cheatsheets/Business_Logic_Security_Cheat_Sheet.html), [SSRF](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html), [Error Handling](https://cheatsheetseries.owasp.org/cheatsheets/Error_Handling_Cheat_Sheet.html), [Secrets Management](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html), [Logging](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html), [Password Storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html), [Vulnerable Dependency Management](https://cheatsheetseries.owasp.org/cheatsheets/Vulnerable_Dependency_Management_Cheat_Sheet.html)*

This section is the only place these rules live. Language guides add
mechanics — which parser, which query API, which framework helper — and
never restate the rules below.

- **Input is data, never code.** A value from outside the process
  reaches a query, a shell, a template or an interpreter only as a
  parameter: a bound query placeholder, an argument list rather than a
  command string, output escaped by default. Never build the code
  string by concatenation, and never `eval` it.
- **Validate against an allowlist.** Accept what is known good — a
  type, a range, a pattern anchored at both ends, a list of permitted
  values — and reject everything else. A list of bad inputs is never
  complete.
- **Untrusted formats are parsed by a hardened parser.** No native
  object deserialization of untrusted bytes; XML with external
  entities off; YAML through its safe loader.
- **Authorization is checked on every action, on the server, and
  denies by default.** A new endpoint, job or handler inherits no
  permission, so a missing check is the defect.
- **Authorization covers the record, not only the action.** Load a
  record through the caller's own scope: their account, their
  organization, their role. An id in a request selects a record; it
  never proves a right to it, however hard it is to guess.
- **Identity comes from a verified credential.** Check a token's
  signature, issuer, audience and expiry before reading a claim from
  it, and a callback's signature before acting on it. A check that
  fails, or cannot run, refuses the request.
- **The server decides what matters.** Price, owner, role, status,
  and storage key come from stored state, never from the request. A
  redirect target or an outbound address built from input is checked
  against an allowlist before it is used.
- **Guessing is bounded.** Sign-in, one-time codes, resets and lookups
  limit attempts and expire, and they answer the same whether or not
  the account exists.
- **Personal data goes only where it is needed.** A response, export,
  message or log names the fields it carries, never the whole record.
  An error shown to a caller carries no internal text.
- **Secrets never sit in source, logs, URLs or output.** They are read
  at run time from the environment or a secret store, and printed, if
  at all, as a name or a length, never a prefix of the value.
- **Use the platform's vetted crypto, never your own.** Passwords are
  hashed with a password hash (Argon2id, scrypt, bcrypt), tokens come
  from a cryptographic random source, and secrets are compared in
  constant time.
- **Dependencies are pinned and scanned.** A lockfile fixes every
  version, and a known-vulnerable one is upgraded before the change
  ships.

## Performance

> *Source: Knuth, "Structured Programming with go to Statements", Computing Surveys 6(4), 1974: "premature optimization is the root of all evil"*

Performance ranks fourth (above). This section is the only place these
rules live. Language guides add the profiler, the fast built-ins and
the concurrency model, and never restate the rules below.

- **Measure first, and show the measurement.** Profile to find the hot
  path, change it, and measure again on the same input. An
  optimization without a before-and-after number is a guess, and is
  reverted.
- **The algorithm before the micro-optimization.** The first fix is
  the complexity of the hot path: a set or a map for membership, one
  pass instead of nested scans, a sort done once.
- **I/O dominates.** Batch round trips, load related records in one
  query rather than one per item, and stream data too large to hold
  rather than reading it whole.
- **A cache has a bound and an invalidation rule.** One without either
  is a memory leak or a source of stale answers.
- **Match concurrency to the bottleneck.** Waiting on I/O wants async
  or threads; a busy CPU wants more processes or cores.

## Comments

Every comment is normative, concise and useful — or absent.

This section is the only place comment rules live. Language guides add
mechanics (docstring format, godoc requirements) and never restate the
rules below.

- **Useful** — say why, never what. a comment that explains what the
  code does means the code is unclear and needs improving. an unusual
  situation earns a comment; an ordinary one does not. commented-out code
  is never useful: delete it, because version control remembers it.
- **Normative** — state what is true now, and true at the commit that
  ships it. no history, no alternatives considered, no narrating how the
  code got here. equally, no future: naming a step, alarm, module or
  field that does not exist yet is the same defect as changelog voice.
  a sentence that must be deleted next commit fails this too — state the
  contract, which stays true, not the state, which does not.
- **Concise** — as few words as it takes. one that runs long gets cut
  down or deleted.
- **Self-contained** — no ticket keys, PR numbers, URLs, doc names,
  commit hashes, or person names. a reader must never leave the file to
  use it. if the reason lives only elsewhere, state the reason itself or
  say nothing.

Anything that fails these is dead weight: delete it rather than trim it.

## Verification

A change is ready to commit when its CI's lint and the tests it touches
pass locally, every source file it changed is fully covered by tests, no
function in those files is above cyclomatic complexity 10, and no mutant
on a changed line survives its tests. `~/.claude/scripts/change_gate.py`
runs the last two; each language's guide names the tool it calls there.

- **Run what CI runs, on what the change touches.** Take the lint and
  test commands from the repository's CI workflow, at the tool version CI
  resolves. Lint the tree CI lints: a clean check on the files you touched
  is no evidence that a whole-tree lint passes, and a whole-tree failure
  blocks every open change in the repository. Run the tests the change
  touches, each test that ran a changed file and each changed test, and
  every test when the change reaches what any test may read, such as a
  fixture, a conftest, a dependency or a tool's config. CI runs the rest.
- **100% line coverage of every changed source file** — the whole file,
  not only the changed lines. A file no test loads is at 0%. Add tests
  until it holds.
- **No function above cyclomatic complexity 10** in a changed file. Past
  ten paths a function wants a test per path and a reader who holds them
  all; split it until each piece is one idea.
- **Every mutant on a changed line is killed.** Coverage proves a line
  ran; a killed mutant proves a test fails when the line is wrong. A
  mutant no test can tell apart, such as a boundary where both sides
  return the same value, is accepted only by a comment on its line,
  `mutation: equivalent — <reason>`, whose reason says why. A mutant a
  test could kill gets that test, never the comment.
- **A fix's test fails on the code before the fix.** Run it there and
  show the failure. A killed mutant proves a test notices the new line
  changing, not that it catches the reported defect; a test that passes
  on both sides of the fix checks nothing.
- **Test a property wherever the code has one.** A law — decode undoes
  encode, an invariant no input breaks, a second run changes nothing, a
  fast path agrees with the plain one — is tested over generated inputs
  with a property-based tool (Hypothesis, fast-check, proptest), beside
  the example tests. The writer of the code picks the examples, so the
  examples share the writer's blind spots; generated inputs do not.
- **Never loosen a check to pass it.** No skipped step, suppressed rule,
  deselected failing test, excluded line or lowered threshold: fix the
  cause. A tool that is not installed is a failure, never a pass.
- **A flaky test is a defect.** Find why it fails only some of the time
  and fix that; never rerun it until it passes, add a sleep, or retry it
  in a loop. A test that fails at random checks nothing, so one whose
  cause cannot be found is deleted, its commit message saying why. That
  is the one exception to never loosening a check.
- **Format, then verify.** Formatters write files and verifiers read
  them, so formatters run first and one at a time. The verifiers are
  independent and can run together.
- **The verdict carries counts** — tests passed, lines covered, offences
  found — so it can be checked against the run.
- **See a command's failure before suppressing it.** `2>/dev/null` on a
  tool whose usage error goes to stderr turns a refusal into an empty
  result, and an empty result reads as an answer: a 62-note queue
  reported as zero, 30 review apps as none. Check the status of the
  command itself, not of a pipe's last stage — `cmd | head` reports
  `head`'s. Redirect a stream only once you have read what it says.

## Implementation Best Practices

1. Code Quality
   - Test individual functions in isolation before combining
   - Consider edge cases and error conditions
   - Test code before suggesting it

2. Simplification
   - Question whether multiple steps are really needed
   - Look for opportunities to use existing services, libraries
   - Consider whether existing infrastructure can be reused
   - Question whether abstractions are really needed
   - Don't over-complicate solutions
   - Always prefer pure functions where possible, unless it will make
     the code ugly

## Anti-patterns to Avoid

- Don't combine code into large functions when smaller functions could
  be composed
- Don't write functions that do too many things
- Avoid disjointed and illogical organization
- Don't reach for shared mutable state when a simpler construct will do

## Communication and Problem-Solving

1. Interaction Style
   - Listen carefully to what the user is actually asking for
   - Confirm you understand the problem before rushing into writing code
   - Don't rewrite working code unnecessarily
   - Stay focused on the specific question asked
   - When corrected, adjust approach rather than defending
   - Match the surrounding code's style, even where you would do it
     differently
   - Address specific issues rather than trying to rebuild everything
   - When asked to JUSTIFY your code, often the user isn't criticizing, but trying to learn
   - Always look and see if your code can be made SIMPLER or MORE READABLE

2. Problem-Solving Approach
   - Think step by step through problems
   - Start small and build up complexity as needed
   - When something isn't working, acknowledge it quickly
   - Look for simpler solutions when encountering repeated errors
   - Focus on practical, working solutions over theoretical elegance
   - Address exact error messages directly
   - Fix specific problems rather than making broad changes

3. Solution Quality
   - Provide complete, working solutions
   - Make sure code examples actually work
   - Output full, complete code when requested; never elide a part of
     it with a comment standing in for what was left out
   - Follow schemas exactly as given
   - Consider implications of all technical decisions
   - Follow the user's preferred development workflow (e.g., REPL-driven)
