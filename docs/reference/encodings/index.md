---
icon: material/file-code
---

# Bundled encodings

aspen-tree ships encodings that meta-encodings can include via the `@aspen/`
prefix, e.g. `#include "@aspen/generic/queries/path_of_node.lp".`
They are organized by language: those under `generic/` work for any
grammar, those under `clingo/` and `aspcore2/` for the respective
grammars.

## Transformations

### Compiling away pools

`@aspen/clingo/compile_pools.lp` compiles away all pools of a clingo
program, such as `p(1;2)`, `(a;b,c)` or `|X;Y|`, including nested pools
and empty pool items, in the same way as clingo itself does when
grounding. It works in a single transformation step, and can be used
on its own or included by other meta-encodings:

```console
$ printf 'a(1;2) :- b(X;Y), { c(3;4) : d }.\n' | aspen transform - -l clingo \
    -s '#include "@aspen/clingo/compile_pools.lp".'
a(1) :- b(X), { c(3) : d; c(4) : d }.
a(2) :- b(X), { c(3) : d; c(4) : d }.
a(1) :- b(Y), { c(3) : d; c(4) : d }.
a(2) :- b(Y), { c(3) : d; c(4) : d }.
```

As in clingo, pools in aggregate, optimize and theory elements are
unpooled within the element, pools in the condition of a conditional
literal create copies of the conditional literal, and all other pools
create copies of the statement. The encoding derives the variants via
[hypothetical edits](../transformations.md#hypothetical-edits).

### Reporting syntax errors

`@aspen/generic/raise_syntax_error.lp` derives an exception for each
`error/1` and `missing/1` node, describing the syntax error. It is
only useful together with `--allow-syntax-errors`, as aspen-tree reports
syntax errors by itself otherwise.

## Queries and derived predicates

The bundled encodings name their predicates with the prefix `aspen_`,
and their helper predicates with `_aspen_`, so that they do not clash
with the predicates of meta-encodings.

Most of them derive answers only for the nodes a meta-encoding asks
about, so that large programs do not pay for answers nobody needs: a
meta-encoding asks by deriving `aspen_Q_for(...)`, and the encoding
answers with `aspen_Q(...)` in the same step. For example, to get the
positions of the arguments of atoms among the named children of their
argument lists:

```
#include "@aspen/clingo/derived_predicates/named_child_index.lp".

aspen_named_child_index_for(A) :-
  type(N, "symbolic_atom"), child(N, M), type(M, "terms"), child(M, A).

argument(N, I, A) :-
  type(N, "symbolic_atom"), child(N, M), type(M, "terms"), child(M, A),
  aspen_named_child_index(A, I).
```

Invalid requests, such as `aspen_path_of_node_for(N)` for a term `N`
that is not a node, raise errors.

### Queries

All queries under `@aspen/generic/queries/` can be included together
via `@aspen/generic/queries/include_all.lp`, except `make_list.lp`.

| Encoding | Request | Answer |
|---|---|---|
| `path_of_node.lp` | `aspen_path_of_node_for(N)` | `aspen_path_of_node(N, (S, P))`: node `N` is in source `S`, and `P` is the list of child indices leading from its root to `N`, e.g. `(s(0), (0, (2, ())))`. |
| `node_at_path.lp` | `aspen_node_at_path_for(S, P)` | `aspen_node_at_path(S, P, N)`: `N` is the node at path `P` (as above) in source `S`. |
| `descendant.lp` | `aspen_descendant_for(N)` | `aspen_descendant(N, M)` for each descendant `M` of `N`, including `N` itself. |
| `delete_subtree.lp` | `aspen_delete_subtree_for(N)` | `aspen_delete_subtree(N, F)` for each fact `F` of the subtree of `N`, including the `child/2` and `next_sibling/2` facts connecting it to its parent and siblings. |
| `isomorphic.lp` | `aspen_isomorphic_for(S1, S2)` | `aspen_isomorphic(S1, S2)` if the trees of sources `S1` and `S2` are isomorphic, and otherwise `aspen_isomorphic_difference(S1, S2, D)` for each difference `D`, such as `missing_path(Root, Path)`. |
| `make_list.lp` | `aspen_make_list_for(Id, E, R)` | `aspen_make_list(Id, L)`: `L` is the list `(E1, (E2, ..., ()))` of the elements `E` given for `Id`, ordered by their (distinct) ranks `R`. |

### Derived predicates

The generic ones can be included together via
`@aspen/generic/derived_predicates/include_all.lp` (or together with
all generic queries via `@aspen/generic/all.lp`), and those of clingo
via `@aspen/clingo/include_all.lp`. All but `aspen_named/1` are derived
for the nodes asked for only.

| Encoding | Request | Answer |
|---|---|---|
| `@aspen/generic/derived_predicates/named.lp` | (none) | `aspen_named(N)` for each named node `N`, i.e. with a type. |
| `@aspen/generic/derived_predicates/child_index.lp` | `aspen_child_index_for(N)` | `aspen_child_index(N, I)`: `N` is the `I`-th child of its parent, counting from 0. |
| `@aspen/generic/derived_predicates/named_child_index.lp` | `aspen_named_child_index_for(N)` | `aspen_named_child_index(N, I)`: `N` is the `I`-th named child of its parent, skipping children whose types `T` are given via `aspen_skip_named_child_index(T)`. |
| `@aspen/generic/derived_predicates/next_named_sibling.lp` | `aspen_next_named_sibling_for(N)` | `aspen_next_named_sibling(N, M)`: `M` is the next named sibling of `N`. |
| `@aspen/clingo/derived_predicates/named_child_index.lp` | `aspen_named_child_index_for(N)` | As above, skipping comments. |
| `@aspen/clingo/derived_predicates/symbol_signature.lp` | `aspen_symbol_signature_for(N)` | `aspen_symbol_signature(N, (Name, Arity))`: atom or function `N` has the given name and arity. It assumes the program has no pools, which can be [compiled away](#compiling-away-pools) first. |
| `@aspen/aspcore2/derived_predicates/named_child_index.lp` | `aspen_named_child_index_for(N)` | As above for ASP-Core-2, skipping comments. |
| `@aspen/aspcore2/derived_predicates/symbol_signature.lp` | `aspen_symbol_signature_for(N)` | As above for ASP-Core-2. |
