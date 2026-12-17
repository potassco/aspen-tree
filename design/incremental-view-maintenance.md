# Incremental view maintenance across transformation steps

Status: idea, tabled (2026-12-10). Not prototyped.

## Idea

Each transformation step builds a fresh `clingo.Control`, loads all facts and
grounds and solves the whole meta-encoding, even when the edits of the previous
step changed only a small part of the sources. Multi-shot solving with
externals was ruled out (see `multi-shot-solving.md`): externals lose grounder
simplification and clingo cannot retract facts.

Datalog incremental view maintenance, e.g. DRed (delete and rederive), does not
need clingo to delete anything. The maintenance rules compute changes, and they
can be evaluated by a fresh Control per step:

1. After step k, keep the whole model `M` (all derived atoms, not just the
   shown ones) in Python. Re-reification already yields the fact changes `Δ⁻`
   (removed) and `Δ⁺` (added).
1. Rewrite the encoding once (an AST transformation) into delta rules, one per
   body literal of each rule `p :- b1, ..., bn`:
   - over-delete: `del_p :- ..., del_bi, ...` (the other literals over the old
     state);
   - rederive: `red_p :- del_p, <body over the new state>`;
   - insert: `ins_p :- ..., ins_bi, ...` (the other literals over the new
     state).
1. Ground and solve the delta program in a fresh Control, and compute
   `M' = M − (del − red) + ins` in Python.

The meta-encodings are mostly stratified datalog: 40 of 53 files at the level
of predicates, the others by constant arguments (e.g. `aspen(comes_before)` vs
`aspen(replace)`, `scope(V,"local")`). aspen expects one stable model.

## Difficulties

- **Old state.** The delta rules join with old atoms, which clingo must see.
  Loading `F` and `M` as facts costs ~1 µs per atom, and `M` is larger than `F`
  (179k ground atoms in the second metasp step for 80 copies), which would cost
  more than it saves. Possible way out: look old atoms up via `@`-functions
  backed by Python dicts (`(Y) = @old_p(X)`, a function returning several
  values enumerates them), so only matches of delta atoms are fetched. Untested
  whether the per-call overhead is low enough.
- **Negation and aggregates.** Deletions can enable negated literals, and
  aggregates need their affected groups recomputed, so DRed must proceed
  stratum by stratum. The encodings use both heavily (`not next_sibling`,
  `#false:` conditions, `#max` in `symbol_signature`).
- **Cascades.** Recursive positional views propagate changes widely: one
  inserted sibling changes `child_index`, `named_child_index` and
  `indexed_siblings_before` of all later siblings; `descendant` query answers
  change for whole subtrees.
- **Program parts.** Only rules active in consecutive steps can be maintained.
  In metasp, step 2 grounds `metasp_remove_ampersand`, which step 1 did not, so
  those rules are computed from scratch anyway. The approach pays off for
  transforms that iterate the same program to a fixpoint.
- **Node identifiers.** Re-reified subtrees get fresh identifiers, so `Δ`
  covers whole changed subtrees, not only the edited nodes.

## Before prototyping

Measure the ceiling, without new machinery, for the multi-step cases
(`multi_step`, metasp, `compile_pools`):

- the size of `Δ⁺`/`Δ⁻` relative to `F` in steps after the first;
- the share of those steps' time spent grounding and solving base-program
  rules, as opposed to loading facts and the python callbacks.

A prototype is worthwhile if `Δ` is a few percent of `F` and base grounding is
a large share. Correctness can be checked against fresh evaluation with the
existing differential fuzzer.
