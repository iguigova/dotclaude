# Clojure/ClojureScript Coding Guidelines

## Core Philosophy

`coding_guidelines.md` states the priorities and general principles, and `style_guidelines.md` the layout.
Both hold here unchanged; this guide adds only what is specific to Clojure and ClojureScript.

Data shapes make invalid states unlikely, and "simple" is meant as Rich Hickey defines it.

---

## Function Design

### Keep Functions Small and Focused

- Each function should do exactly one thing
- Prefer single-argument functions that compose via `comp` and `->>`
- Extract complex expressions into named bindings
- Extract complex operations into named functions even if used once

```clojure
;; Good: small, composable
(defn active-jobs [jobs]
  (filter active? jobs))

(defn sorted-by-number [jobs]
  (sort-by :job/number jobs))

;; Use: (->> jobs active-jobs sorted-by-number)
```

### Invariant Args First

- Place invariant arguments before varying arguments
- This enables composition with `comp` and `partial`
- If invariant args are placed first, the function can be readily
  composed and mapped over

```clojure
;; Good: invariant (centroid) first, varying (summary) last
(defn add-distance [centroid-vec centroid-mag summary]
  ...)

;; Now composable:
(map (partial add-distance centroid-vec centroid-mag) summaries)
```

### Entry Point Naming

- Use `-main` in the core namespace
- Use `main` in all other namespaces

### Build Through Composition

- Functions should build upon each other
- Prefer pipelines of simple functions over complex single functions
- Use `->` for object-centric transforms, `->>` for collection pipelines
- Never nest `->` inside `->>` or vice versa — use `let` or `some->`

```clojure
;; Good: clear pipeline
(defn active-job-list [jobs]
  (->> jobs
       (filter active?)
       (sort-by :job/number)))

;; Bad: nested threading
(->> items
     (map #(-> % :user :name s/lower-case)))

;; Good: extract helper
(defn user-name-lower [item]
  (-> item :user :name s/lower-case))

(->> items (map user-name-lower))
```

---

## Data-Driven Development

### Let Data Guide Implementation

- Use keyword-namespaced maps for domain entities
- Maps can be used as functions for key lookups
- Don't create Records unnecessarily — prefer plain maps
- Don't use overly complex or nested destructuring
- Validate at boundaries, trust data internally
- Use destructuring to document expected data shapes

```clojure
;; Good: namespaced keys, clear shape
{:job/name "Site A"
 :job/number "TST-001"
 :job/archived false
 :job/location {:db/id 123}}

;; Good: destructuring documents shape
(defn unique-email?
  [{:keys [:data/id :user/email]} index]
  (let [idx-user (get index email)]
    (not (and idx-user (not= id (:data/id idx-user))))))
```

### State Predicates

- A predicate about an entity is a plain function whose name ends in `?`
- A parameterized predicate places its invariant args first, so `partial`
  turns it into a filter

```clojure
(defn active? [job]
  (not (:job/archived job)))

(defn in-region? [region job]
  (= region (-> job :job/region :region/name)))

;; Usage: (filter active? jobs)
;; Usage: (filter (partial in-region? "BC") jobs)
```

---

## Naming Conventions

### Be Precise and Concise

- Side-effecting functions end in `!` (e.g., `init-signature-pad!`)
- Side effects include: exceptions, IO, state, randomness, DB access
- Don't include redundant nouns apparent from arguments
- Use brevity when it doesn't reduce clarity

```clojure
;; Bad: redundant noun
(defn order-summaries-by-distance [summaries] ...)

;; Good: context clear from arg
(defn order-by-distance [summaries] ...)
```

### Constants

- Name constants in UPPER_SNAKE_CASE at top of file
- Use `_` not `-` in constant names

```clojure
(def MAX_RETRIES 3)
(def DEFAULT_REGION "BC")
```

---

## Idiomatic Clojure

- Prefer `mapv`/`filterv` over `map`/`filter` when laziness isn't needed
- Use `core.match` over `if`/`cond` for map destructuring
- Prefer pure functions unless it makes the code ugly
- Use Clojure's built-in concurrency primitives over external libs
- Extract regex patterns into named constants at file top

```clojure
;; Good: eager when laziness not needed
(mapv transform items)

;; Good: pattern matching over nested conditionals
(match [msg]
  [{:type :error :code code}] (handle-error code)
  [{:type :success}]         (handle-success msg))

;; Good: regex as named constant
(def PHONE_PATTERN #"\d{3}-\d{3}-\d{4}")
```

---

## Code Organization

### Namespace Structure

- One primary entity per model namespace
- Group constants at namespace top
- Define functions in order they are called/needed
- Keep namespaces under ~300 lines; split when larger
- Label code sections so they can be discussed independently
- Order: data definitions, predicates, transforms, then formatting

### Imports

- Align requires for readability
- Use `:refer` for frequently-used symbols
- Use `:as` aliases for namespace-qualified access
- Reader conditionals for platform-specific requires

```clojure
(ns app.model.job
  (:require [clojure.string :as s]
            [app.model :as mdl :refer [show]]
            [app.util :as u])
  (:refer-clojure :rename {name core-name}))
```

---

## Style and Formatting

### Line Width

- Find logical break points for long lines
- Don't let one line stick out from a block of shorter lines

### Indentation

- 2-space indentation is standard
- Symmetry is king — if you take an approach, apply it universally
- Short fns should inline their args
- Args on next line if there's a docstring or type hint
- Don't break symmetry between let binding pairs
- Where one binding needs its own line, put every binding's value on
  its own next line — symmetry decides the whole `let`, not each pair
  separately

```clojure
;; Good: symmetrical, consistent breaks
(defn- prepare-params [user-params]
  (merge
    (default-params)
    (select-keys
      user-params
      [:n-neighbors :n-components :min-dist])
    {:metric
     (or (:metric user-params)
         (:metric (default-params)))}))

;; Bad: one line juts out
(when-let [result (prepare-and-cluster normalized-arrays
                                        umap-params
                                        hdbscan-params)]
  ...)

;; Good: reduce line span
(when-let
  [result
   (prepare-and-cluster
     normalized-arrays umap-params hdbscan-params)]
  ...)

;; Bad: constructor args aligned to first arg (jagged)
(HdbscanTrainer. min-cluster-size
                 (.getDistance distance-type)
                 min-points
                 threads)

;; Good: args on separate lines, uniform indent
(HdbscanTrainer.
  min-cluster-size
  (.getDistance distance-type)
  min-points
  threads)

;; Bad: log/info wraps the line
(log/info "No significant clusters found (only noise ...)")

;; Good: break after the fn name
(log/info
  "No significant clusters found (only noise ...)")

;; Bad: breaks symmetry between let bindings
(let [dataset (create-dataset arrays)
      trainer
      (create-hdbscan-trainer
        (:min-cluster-size params)
        (:min-points params))
      model (.train trainer dataset)]
  ...)

;; Good: every value on its next line
(let [dataset
      (create-dataset arrays)
      trainer
      (create-hdbscan-trainer
        (:min-cluster-size params)
        (:min-points params))
      model
      (.train trainer dataset)]
  ...)

;; Bad: long destructuring forms, values jammed alongside
(let [{:keys [noise-count noise-ids cluster-groups]} (extract-noise-info data ids)
      {:keys [num-clusters largest average]}
      (extract-cluster-stats cluster-groups ids)]
  ...)

;; Good: every value on its next line, and a long expression named
(let [{:keys [noise-count noise-ids cluster-groups]}
      (extract-noise-info data ids)
      {:keys [num-clusters largest average]}
      (extract-cluster-stats cluster-groups ids)
      noise-perc
      (if (pos? total-points)
          (* 100.0 (/ noise-count total-points))
          0.0)]
  ...)
```

#### Emacs Indent Config

Every form whose body is really a list of arguments indents to 0, so
its args line up under each other instead of under the first one.

```elisp
(setq clojure-indent-style 'always-indent)

(defun custom-clojure-indents ()
  (interactive)
  (put-clojure-indent '-> 0)
  (put-clojure-indent '->> 0)
  (put-clojure-indent 'as-> 0)
  (put-clojure-indent 'map 0)
  (put-clojure-indent 'mapv 0)
  (put-clojure-indent 'filter 0)
  (put-clojure-indent 'comp 0)
  (put-clojure-indent 'and 0)
  (put-clojure-indent 'or 0)
  (put-clojure-indent '= 0)
  (put-clojure-indent 'not= 0)
  (put-clojure-indent '< 0)
  (put-clojure-indent '> 0)
  (put-clojure-indent 'if 0)
  (put-clojure-indent 'doto 'nil))
```

### Maps

- Single-line when 2 or fewer key-value pairs
- Multi-line with one pair per line when 3+
- Long lines OK if ALL lines in the map are long (symmetry)

```clojure
;; Good: short map inline
{:db/id "1" :job/name "Test"}

;; Good: multi-line, symmetrical
{:min-cluster-size (or (:min-cluster-size p) DEFAULT_SIZE)
 :min-points (or (:min-points p) DEFAULT_POINTS)
 :distance-type distance-type
 :threads (or (:threads p) DEFAULT_THREADS)}
```

---

## Threading and Nesting

### Threading Macros

- `->` for object transforms (map → field → transform)
- `->>` for collection pipelines (coll → filter → map → sort)
- `some->` for nil-safe chains
- `as->` when you need to name the intermediate value
- Never nest one threading form inside another

### Nesting

- Prefer 1 level of nesting where possible
- Only nest within simple constructs: `when`, `let`, `if`
- Use `some->` when each step needs the one before it to be non-nil
- Instead of deep nesting, extract helper fns and compose

```clojure
;; Bad: deep nesting
(defn process [data]
  (when data
    (if (valid? data)
      (let [result (transform data)]
        (when result
          (save! result)))
      (log/warn "invalid"))))

;; Good: flat, composed
(defn process [data]
  (cond
    (nil? data) nil
    (valid? data) (some-> data transform save!)
    :else (log/warn "invalid")))
```

---

## Anonymous Functions

- Prefer named helper functions over anonymous functions
- If anonymous, use `(fn [x] ...)` not `#(...)`
- Anonymous fns must be dead simple — one expression max
- Extract and define a helper fn for anything more complex

```clojure
;; Bad: complex anonymous function
(map #(let [n (:name %)] (str (s/upper-case n) "-" (:id %))) items)

;; Good: named helper
(defn format-item [{:keys [name id]}]
  (str (s/upper-case name) "-" id))

(map format-item items)
```

---

## Error Handling

- Use `nil` for absence (Clojure idiom)
- Use `ex-info` + `ex-data` for errors with context
- Validate at system boundaries (user input, API responses)
- Trust internal data — don't validate between pure functions
- Don't add error handling for scenarios that can't happen

---

## Re-frame Conventions

- `reg-event-db` for a pure db transform, `reg-event-fx` for a handler with
  effects, which it returns as data
- A handler's body is a named function, so it is tested without re-frame
- Layer-2 subscriptions only look a key up in the db; layer-3 ones compute
  from other subscriptions, never from the db
- Code that bridges to another UI layer only dispatches events

---

## Anti-Patterns to Avoid

### Code Smells

- Long `let` bindings with many steps — extract helper fns
- Deeply nested `if`/`when` branches — use `cond` or `case`
- `println` for debugging — use proper logging or remove
- Atoms and state management when simpler constructs will do
- Java interop, or a Java library, where a pure Clojure solution exists

### Style Smells

- One line jutting out from a symmetrical block
- Mixing `->` and `->>` in the same expression
- Complex `#()` reader macros — use `(fn [x] ...)`
- Unnecessary let bindings when threading works

---

## Comments

What a comment may say is governed by `coding_guidelines.md` →
**Comments**, the single source for those rules. Clojure adds no
mechanics of its own.

---

## Testing Conventions

### Test Organization

- Test namespace mirrors source: `app.model.user` → `app.model.user-test`
- One `deftest` per function or logical group
- `testing` blocks for sub-cases within a `deftest`
- Test file naming: `*_test.cljc` for model, `*_test.cljs` for re-frame

### Assertion Style

- Use `match?` from matcher-combinators for data structure comparison
- Subset matching by default — only assert what matters
- `is` + `match?` for flexible assertions
- Plain `is` + `=` for exact equality when needed

```clojure
(deftest active-job-list-test
  (testing "filters archived jobs"
    (let [jobs [{:job/name "A" :job/archived false}
                {:job/name "B" :job/archived true}]]
      (is (match? [{:job/name "A"}]
                  (active-job-list jobs))))))
```

### Re-frame Testing

- `run-test-sync` for synchronous event dispatch
- Seed db via `dispatch [:initialize-db]` then `swap! app-db`
- Test event handlers as pure functions when possible
- Require the namespaces that register events and subscriptions, or
  nothing is registered when the test runs

---

## Complexity and mutation

> *Source: [Verification](coding_guidelines.md#verification), [lizard](https://github.com/terryyin/lizard)*

`~/.claude/scripts/change_gate.py` holds a change to the mutation bar.

- **Complexity is held in review.** lizard, the gate's counter, reads no
  Clojure, so the cap of 10 paths per function is a review finding, not a
  measured one.
- **Every mutant on a changed line is killed.** The gate's mutator rewrites
  the head of a form: `(<`/`(<=`/`(>`/`(>=`, `(=`/`(not=`, `(and`/`(or`,
  `(if`/`(if-not`, `(when`/`(when-not`, `(inc`/`(dec`, and `true`/`false`,
  never in a string or after a `;`. It runs the `--test clojure` command for
  each mutant: `--test 'clojure=clojure -M:test'`. With no command, a
  Clojure change fails the gate. Test files (`*_test.clj[cs]`, and those
  under a test folder) are
  not mutated.
- **An equivalent mutant is marked on its line:**
  `; mutation: equivalent — <reason>`.

## LLM Interaction Guidelines

How to take direction, change code and work a problem is governed by
`coding_guidelines.md` → **Communication and Problem-Solving**, the
single source for those rules. Clojure adds nothing to them.
