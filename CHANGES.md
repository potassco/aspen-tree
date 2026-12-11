# Changes

## Unreleased

- add `--unnamed-nodes {all,none}` and `--unnamed-node KIND` (the
  `reify_unnamed` option of `AspenTree`) to leave all unnamed nodes, or all but
  those of the given kinds, out of the facts, which makes reification and
  transformations faster for encodings that do not need them
- add `--no-fields` (the `reify_fields` option of `AspenTree`) to leave fields
  (`field/2`) out of the facts; they are reified by default
- speed up re-reification after edits, by locating the changed subtrees via an
  index of the facts of each source instead of a clingo query
- speed up reification and loading facts into clingo, by creating the facts via
  the C API of clingo directly
- require clingo `>=5.5,<6`, as facts are created via the internal cffi layer
  of its python API
- speed up transformations by locating the nodes referenced by edits, templates
  and messages via the fact index instead of `path_of_node` queries, and by
  ordering edits without child indices
- the transformation no longer includes `child_index/2` implicitly: encodings
  using it must include `@aspen/generic/derived_predicates/child_index.lp`
- the predicates of the bundled encodings are prefixed with `aspen_` (their
  helpers with `_aspen_`), and queries no longer nest in `aspen/1`: a query
  `aspen(query(q(X)))` with answers `aspen(return(..., Y))` is now asked by
  `aspen_q_for(X)` and answered by `aspen_q(X, Y)`, which is faster to ground
- the derived predicates `child_index`, `named_child_index`,
  `next_named_sibling` and `symbol_signature` are derived only for the nodes
  asked for via `aspen_child_index_for/1` and so on, instead of for all nodes,
  which made grounding slow for large programs; `named/1` is now
  `aspen_named/1`, and `skip_named_child_index/1` is
  `aspen_skip_named_child_index/1`; `named_child_index.lp` no longer includes
  `child_index.lp` and `named.lp`, and `symbol_signature.lp` no longer derives
  `symbol/1`
- speed up messages about nodes (logs, exceptions), whose cost grew with the
  size of the source, and processing the results of transformation steps
- speed up applying edits, whose cost grew quadratically with the size of the
  source, by applying them from the end of the source towards its start to an
  edit buffer
- edits without dependencies between them are applied in a fixed order: a
  replacement of a node overwrites the replacements of nodes inside it also if
  they start at the same position, and text appended to a node comes before
  text prepended to its next sibling, as in `mutate` templates (both depended
  on the order the edits were found in before)
- fix text appended to a node being lost when one of its last descendants was
  replaced, and text prepended to a node being lost when its previous sibling
  was replaced without whitespace in between
- speed up processing the results of transformation steps, by reading the parts
  of symbols via the C API of clingo
- speed up rendering templates that repeat parts, such as the `mutate`
  templates of `compile_pools.lp`, by locating and rendering each part once
- speed up applying many edits, by locating the target of each edit once unless
  the edits applied before it changed its nodes
- a replacement of a node overwrites the replacement of a node spanning the
  same text inside it, such as its only child, which depended on the order of
  the edits in the model before
- references to symbols that are not nodes are reported as "Expected a node
  identifier, found ..."

## v0.2.0

- add the `aspen` command line interface, with the subcommands `reify` and
  `transform`, sources of the form `SOURCE[@LANG][:DEST]`, and the options
  `--log` and `--log-parser`
- rename the edit operator `aspen(edit(...))` to `aspen(replace(...))`, and add
  the operators `append`, `prepend` and `delete`; a node may have one edit of
  each kind
- add the templates `original(node(N))`, to insert the text of a node before
  any edits, and `mutate(B, E)`, to insert the text of a node with hypothetical
  edits applied
- add spans of sibling nodes, `span(node(N), node(M))`, as targets of
  replacements and as templates
- order edits automatically, so that inserted nodes include the edits of their
  descendants, and report cyclic orders
- show the location and text of nodes in messages located at them, and report
  syntax errors with descriptive messages while parsing, by default
- add the `@aspen/` prefix to include bundled encodings, and the bundled
  encoding `@aspen/clingo/compile_pools.lp`, which compiles away the pools of
  clingo programs
- improve performance, e.g. by re-reifying only changed parts of sources, and
  only when needed
- add documentation
- fix include paths, CLI sources and written line endings on Windows

## v0.1.0

- create project
