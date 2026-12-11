# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with
code in this repository.

## What this is

aspen-tree (PyPI name `aspen-tree-5`, package `aspen`, CLI `aspen`) parses
programs with a tree-sitter grammar, reifies the syntax tree into ASP facts,
and applies *meta-encodings* (ordinary clingo programs over those facts) that
derive edits of the source text. Untouched text (layout, comments) is
preserved. Mostly used on clingo programs; grammars used in tests are
`tree-sitter-clingo`, `tree-sitter-metasp` and `tree-sitter-aspcore2`.

```console
$ printf 'a :- b.\nb.\n' | aspen transform - -l clingo \
    -s 'aspen(replace(node(N), "c")) :- type(N, "identifier"), leaf_text(N, "b").'
```

## Commands

Development goes through nox (`noxfile.py`); default sessions are
`lint_pylint`, `typecheck`, `test`.

```bash
nox                      # pylint + mypy + tests
nox -Rs test             # tests, reusing the env; requires 100% coverage
nox -Rs lint_pylint      # pylint aspen tests
nox -Rs typecheck        # mypy --strict -p aspen -p tests
nox -s dev               # editable dev env in .nox/dev

# single test (posargs go to unittest; coverage threshold is then skipped)
nox -Rs test -- tests.test_tree.TestAspenTree.test_path2py
# or directly with the existing test env
.nox/test/bin/python -m unittest tests.test_parse_errors -v

mkdocs serve             # docs (pip install .[doc])
python benchmarks/metasp.py --copies 1 20 80 --repeat 3   # performance
python benchmarks/transforms.py --sizes 1 8 --repeat 3    # generated programs
```

Tests use `unittest`, not pytest. Coverage must stay at 100%
(`--fail-under=100`); unreachable/debug code is marked `# nocoverage`, and
lines containing `assert` are excluded. Formatting: black + isort (line length
90), autoflake, mdformat (wrap 79, not under `docs/`) via pre-commit. pylint
limits are in `pyproject.toml` (notably `max-module-lines = 1100`, which
`tree.py` is close to — move helpers out rather than disable the check).

## Architecture

- `src/aspen/tree.py` — `AspenTree`, the core. Holds `sources`
  (`Symbol -> Source`, see `source.py`), the tree-sitter trees, and per-source
  facts (`_source_facts`; `facts` concatenates them in source order). `parse()`
  adds a source; `transform()` runs the meta-encoding loop; `write()` writes
  edited sources to their destinations.
- **Transform loop**: each step builds a fresh `clingo.Control`, loads the user
  meta-encoding(s) plus `asp/transform/all.lp` (`defined.lp`, `edit.lp`,
  `show.lp`), adds current facts as facts via the backend, grounds `base` (and
  the next program part if one was requested), solves, and handles the single
  model in `_on_transform_model`. The model's `aspen(...)` atoms drive
  everything: `replace/append/prepend/delete` edits, `log`, `print`,
  `exception`, and `next_program(...)` which schedules another step. `edit.lp`
  orders edits and checks that referenced nodes exist; Python locates nodes via
  the fact index (`SourceFacts.path_of`, then a walk down the tree); templates
  (`format`, `join`, `original(node(N))`, `mutate(B, E)`, spans
  `span(node(N), node(M))`) are rendered by `messages.NodeFormatter`. Edits are
  applied back to front (a priority-queue topological sort, see
  `edit_order.py`) to each source's `edit_buffer.EditBuffer`, which makes that
  linear; read the bytes of a source being edited via
  `Source.read`/`current_bytes`, not `source_bytes`. The model and edit symbols
  are read via `symbols.SymbolReader` (raw C API calls with reused buffers, one
  reader per tree) rather than `Symbol.name`/`.arguments`/`.match`, which are
  slow.
- **Incremental re-reification**: after edits, sources are reparsed and
  `tree_sitter_utils.get_tree_changes` diffs old/new trees so only changed
  subtrees are re-reified (`_re_reify_changed_subtrees`). Each source's facts
  are a `fact_index.SourceFacts`, which indexes them by node (children, parent,
  next-sibling fact) so the facts of a changed subtree are found by following
  the change's old-tree path. For speed, `SourceFacts` creates and stores facts
  as raw clingo symbols (ints) via clingo's private cffi layer
  (`clingo._internal`), inlines fact creation, and keeps the index in a few
  flat dicts of ints and tuples (no objects per node), so that the cyclic GC
  has little to scan. Node ids come from `id_counter`. `skip_final_re_reify`
  skips re-reifying after the last step.
- **Errors**: `ParseError` (syntax errors, with `.sources` naming the broken
  sources; `remove_source()` makes the tree usable again) and `TransformError`
  (bad edits, cycles, `aspen(exception(...))`). Syntax errors are raised by
  default; with `raise_syntax_errors=False` / `--allow-syntax-errors` they are
  reified as `error/1` and `missing/1` facts instead.
- `src/aspen/asp/` — bundled ASP: `transform/` (internal machinery) and
  `utils/{generic,clingo,aspcore2}/` (derived predicates and queries usable by
  meta-encodings). User encodings include these via
  `#include "@aspen/<lang>/..."`; `utils/include_resolver.py` rewrites
  `@aspen/` to absolute paths (recursively, into a temp cache dir) before
  clingo sees the file.
- `cli.py` / `utils/parser.py` / `__main__.py` — `aspen reify` and
  `aspen transform`; sources are `SOURCE[@LANG][:DEST]` (careful with Windows
  drive letters), languages resolved via installed `tree_sitter_<lang>`
  packages.
- `utils/log.py` — logging; tree-sitter parser logs go to the separate
  `aspen.tree_sitter` logger (enabled by `--log-parser`).
- `utils/testing.py` — `AspenTestCase` with `assert_transform_isomorphic`,
  `assert_transform_logs`, `assert_transform_raises`, etc. Fixture files live
  in `tests/asp/{encodings,inputs,outputs}`; `tests/common.py` defines the
  languages and paths.

The fact schema is documented in `docs/reference/facts.md`; transformation
operators in `docs/reference/transformations.md`. User-facing changes go in
`CHANGES.md`.
