# Design note: multi-shot solving in aspen-tree

Dec 10, 2026 · @Amadé

## Summary

Keeping one `clingo.Control` across steps would save at most the cost of adding
facts: 19–30% of a one-step transform and 50% of a ten-step one. Getting that
saving requires two changes that clingo forces on us.

- **Rewriting user encodings.** Clingo cannot ground a base program again over
  changed facts. Each step's derived atoms must therefore be new atoms, made by
  stamping a step argument onto every predicate the encoding derives.
- **Making facts retractable.** Facts of changed subtrees must be retracted,
  which means loading them as externals. The grounder does not simplify over
  externals, so every step's ground program grows.

Recommendation: keep a fresh `Control` per step. A prototype of this design was
3 to 4.6 times slower and ran out of memory on two cases (see Prototype
results), failing the bar of beating the fresh `Control` by more than 25% on
`multi_step` without growing memory per step.

## How a step works today

Every step of `AspenTree.transform` starts from nothing. It runs these phases:

1. Create a fresh `Control` and load the user encodings plus
   `asp/transform/all.lp` (`defined.lp`, `edit.lp`, `show.lp`).
1. Add every fact of every source through the backend
   (`SourceFacts.add_to_backend`).
1. Ground `base`, plus the program part named by the last
   `aspen(next_program(...))`.
1. Solve, then apply the model's edits in `_on_transform_model`.
1. Re-reify the changed subtrees, so that only their facts in `SourceFacts`
   change.

Phase 2 repeats the whole fact base every step, even though phase 5 already
knows the few facts that changed. The table gives its share of total run time,
measured with `benchmarks/transforms.py --sizes 8 --repeat 3` (fastest of
three) on clingo 5.8.2.

| Case               | Steps | Total (s) | Add facts | Ground   | Parse and reify |
| ------------------ | ----- | --------- | --------- | -------- | --------------- |
| `sparse_edit/4000` | 1     | 2.05      | 30.0%     | 2.3%     | 67.1%           |
| `rename_all/4000`  | 1     | 2.40      | 27.8%     | 4.3%     | 61.4%           |
| `templates/4000`   | 1     | 3.80      | 18.9%     | 18.0%    | 39.5%           |
| `multi_step/1600`  | 10    | 5.44      | 49.5%     | under 2% | 9.3%            |

Adding facts is no longer Python's cost. `add_to_backend` already calls
`clingo_backend_add_atom` and `clingo_backend_rule` through cffi on raw
symbols. For the 682,479 facts of `sparse_edit/4000`, the loop alone takes 58
ns per fact and the two C calls 579 ns, and closing the backend adds about 400
ns more. Loading the same facts as aspif costs 1,411 ns per fact, and as
program text 2,714 ns. A faster loader is therefore not available, and only
adding fewer facts helps.

## Goal and non-goals

The goal is that step k+1 hands clingo only the facts that step k changed, and
that every model, edit, log line and exception stays the same as today.

Non-goals:

- Faster first steps. Step 1 must add all facts either way, so one-step
  transforms gain nothing.
- Changing the fact schema (`docs/reference/facts.md`) or asking users to
  rewrite their encodings.
- Reusing ground rules of user encodings across steps. They are re-instantiated
  every step, as today.
- Making parsing or reification faster, which is the larger share of one-step
  runs.

## Proposed design: one Control per transform

`transform` creates one `Control`, loads the encodings once, and runs each step
as a new program part `_aspen_step(k)`:

1. **Facts.** Step 1 declares every fact as an external through the backend and
   assigns it true. Later steps declare only the facts that re-reification
   added, and assign false the facts it removed (see Retracting).
1. **Step guard.** Python declares the external `_aspen_now(k)` and assigns it
   true. It assigns `_aspen_now(k-1)` false and releases it.
1. **Ground.** Ground `_aspen_step(k)`, holding the rewritten encodings (see
   Encodings) with `k` as parameter. Every rewritten rule has `_aspen_now(k)`
   in its body, so atoms of earlier steps are false and `Control.cleanup()` can
   drop them.
1. **Solve.** `_on_transform_model` reads only the atoms stamped with `k` and
   strips the stamp, so it sees the same `aspen(...)` atoms as today.
1. **Re-reify.** As today, plus recording which raw facts each `SourceFacts`
   added and removed. `_own`, `replace_children` and `_remove_subtrees` already
   know them.

A `ParseError` or `TransformError` discards the `Control`, so the next call
starts fresh, as today.

## Retracting the facts of changed subtrees

Clingo can only retract an atom that was declared external. Facts added as
facts stay true for the life of the `Control`.

| Option                   | How a fact is retracted                                                | Cost                                                                                                                                    | Verdict  |
| ------------------------ | ---------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- | -------- |
| External, assigned false | `assign_external(f, False)`; the atom can be assigned true again later | Externals are not facts to the grounder, so no simplification over them; retracted atoms stay in memory                                 | Chosen   |
| External, released       | `release_external(f)`                                                  | The atom becomes false for good; a fact that comes back, such as `next_sibling(A, C)` after a deletion is undone, cannot be added again | Rejected |
| Guarded by a generation  | `f :- _aspen_gen(g).`, then release `_aspen_gen(g)`                    | Same loss of simplification, and an atom whose generation is released cannot get a new rule                                             | Rejected |
| Stamped with the step    | `node(k, N)`                                                           | Changes the fact schema and re-adds every fact each step, which removes the saving                                                      | Rejected |
| Fresh `Control`          | Not needed                                                             | Today's cost                                                                                                                            | Fallback |

The loss of simplification is real. With `f(1..3).` as facts, clingo grounds 4
atoms, all facts. With `#external f(1..3). [true]`, it grounds 8 atoms and none
are facts. Every rule body over reified facts then stays in the ground program
and reaches the solver.

Redefinition must be avoided. In a test on clingo 5.8.2, giving `d(1)` a second
rule in a later part returned an empty model, without an error or warning. The
design never adds a rule for an atom that an earlier step defined: facts are
declared once and toggled, and derived atoms carry the step.

## Encodings

Aspen rewrites the user encodings and the bundled ones with `clingo.ast` once
per transform, so that users keep writing plain programs.

- **Derived predicates get the step.** Every predicate that occurs in a rule
  head, including `aspen/1` and the `_aspen_*` predicates of `edit.lp`, gets
  `k` as an extra first argument, in heads and bodies. Predicates of the fact
  schema (`node`, `child`, `type`, `leaf_text`, `next_sibling`, `field`,
  `error`, `missing`, …) stay as they are.
- **Every rule gets the guard.** Each rule gets `_aspen_now(k)` in its body, so
  a step's atoms are false once the step is over.
- **Program parts.** `#program base.` and every user part `p(X)` become parts
  with `k` added as a parameter. `aspen(next_program(p, Args))` then grounds
  `base(k)` and `p(k, Args)`.
- **`#show` and `#external`.** Show statements are rewritten to the stamped
  predicate. User externals and `#include` (after `@aspen/` is resolved) are
  rewritten like any rule.
- **Python scripts.** `@symbol_to_string` and user `@` functions see the same
  arguments as today, since only the arities of derived predicates change.

The rewrite decides from the heads which predicates are derived. A user who
derives a predicate named like a fact predicate, for example `node(X) :- ...`,
would change behaviour. Such encodings fall back to a fresh `Control`.

## Compatibility and risks

| Risk                                                    | What users would see                                                                                    | Mitigation                                                                    |
| ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| Lost simplification over externals                      | Larger ground programs and slower solving, possibly more than the saving                                | Measure ground program size and solve time per step; fall back when they grow |
| Retracted facts and old steps stay in memory            | Memory grows with the number of distinct facts ever seen and with steps                                 | `Control.cleanup()` after each step; a fresh `Control` every N steps          |
| Atom order in the model changes                         | `print`, `log` and `exception` output in a different order, as seen when `edit.lp` was ported to Python | Sort these by a stable key before emitting, or accept and document it         |
| Rewrite misses a construct                              | Wrong models (theory atoms, `#heuristic`, `#minimize`, `#project`, aggregates over derived atoms)       | Support a listed subset; fall back on anything else                           |
| Encodings that rely on a fresh `Control`                | Different results, for example `#external` with default values across steps                             | Document; fall back when user encodings declare externals                     |
| `control_options` such as `--opt-mode` or `--enum-mode` | Options act on all steps' atoms in one solver                                                           | Fall back when options are given, at first                                    |

The fresh `Control` path stays as it is and is the fallback for every case
above. A `multi_shot` option of `transform` and `--multi-shot` on the CLI
choose the new path, off by default.

## Plan

Each stage ends at a go or no-go decision, and stage 1 needs no rewrite of
encodings.

1. **Measure the cost of externals.** Hand-write a stamped copy of the
   `multi_step` encoding and run it on a persistent `Control` with externals.
   Record per step: time to add facts, ground and solve, ground program size,
   and memory. Stop if the total is not at least 25% below today's 5.44 s.
1. **Rewrite with `clingo.ast`.** Add a module, kept out of `tree.py` (near its
   1,100-line limit), that rewrites encodings and reports constructs it cannot
   handle. Unit-test it on the bundled encodings and on every fixture in
   `tests/asp/encodings`.
1. **Track added and removed facts.** Make `SourceFacts` record them during
   re-reification, and test that applying them to the previous fact set gives
   the new one.
1. **Wire it in behind `multi_shot`.** Run the whole test suite twice, once per
   path, and require identical outputs, logs and exceptions. Run
   `.nox/scratch/difffuzz.py` and `fuzz.py` against the fresh path.
1. **Benchmark and decide.** Run `benchmarks/transforms.py` and
   `benchmarks/metasp.py` on both paths. Make it the default only if no case
   gets slower.

Coverage stays at 100%, and `CHANGES.md` gets an entry when stage 4 lands.

## Prototype results

The prototype failed stage 1: multi-shot is 3 to 4.6 times slower than a fresh
`Control` on every case measured, and two cases run out of memory. The design
is not pursued further.

The prototype is a subclass of `AspenTree` outside the repository. It
implements the design above: encodings rewritten with `clingo.ast`, facts as
externals toggled per step, and a `_aspen_now(k)` guard released after each
step, followed by `Control.cleanup()`.

| Case (size 8, fastest of 3) | Fresh `Control` | Multi-shot            | Change | Output    |
| --------------------------- | --------------- | --------------------- | ------ | --------- |
| `multi_step`                | 4.13 s          | 15.06 s               | +264%  | identical |
| `sparse_edit`               | 2.15 s          | 9.92 s                | +362%  | identical |
| `rename_all`                | 2.68 s          | 10.89 s               | +306%  | identical |
| `templates`                 | —               | out of memory at 8 GB | —      | —         |

With the prototype in place of every `AspenTree`, 231 of the 233 tests pass.

- `test_compile_pools` runs out of memory.
- `test_aspcore2_safety_unsafe1` gets the right three messages in a different
  order, the atom-order risk listed above.

Why it is slower:

- **Externals stop simplification.** Grounding `compile_pools` over the 6,978
  facts of `tests/asp/inputs/pools.lp` takes 0.03 s as facts and exceeds 6 GB
  as externals.
- **The ground program grows every step.** In `multi_step` it gains about
  81,000 rules per step despite `cleanup()`, reaching 777,675 rules at step 10.
  Grounding alone takes 7.0 s, more than the whole fresh run.
- **The saving is small next to that.** Declaring the changed facts as text
  took 1.05 s over ten steps.

A probable clingo bug forced a workaround. On clingo 5.8.2, externals declared
through the backend before grounding give a wrong model for part of the metasp
encodings. The same externals written as `#external` statements give the right
one, and so do the facts added as backend rules. Declaring them free and
assigning them true, or guarding backend rules with one external, does not
help. A reduction to 14 rules and 42 facts reproduces it, and removing any one
of them makes the difference disappear. The prototype therefore declares new
facts as `#external` text, which costs about 2.7 µs per fact against 1 µs
through the backend.

## Open questions

- [ ] How many steps do real users run? The gain depends entirely on it, and
  one-step runs gain nothing.
- [ ] Is an order of `print`, `log` and `exception` output that may change
  across versions acceptable, or should aspen sort them on both paths first?
- [ ] Should the rewrite of encodings be public, so that users can see what
  clingo grounds when they debug?
- [ ] Does multi-shot change the case for moving `edit.lp` to Python? In this
  design `edit.lp` is still ground in full every step, so the port's measured
  result (neutral overall, `compile_pools` 15–21% slower) still holds.
