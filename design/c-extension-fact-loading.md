# A C helper for creating and loading facts

Status: prototyped and measured, shelved (2026-12-10): a compiled extension
complicates the architecture and packaging. Revisit if fact loading becomes the
bottleneck again.

## Where the time goes

Measured on `rules/4000` (160k nodes, 682k facts, default reification):

- tree-sitter parsing: 0.05 s;
- reification: about 1.05 s, of which reading the tree via the tree-sitter
  bindings (`children`, `type`, `is_named`, `text`, ...) is only about 0.09 s;
  creating the fact symbols is about 0.44 s (about 650 ns per fact: clingo
  interns each new symbol), the rest is Python bookkeeping (tuples, index
  dicts, leaf-text strings);
- loading the facts into a fresh `Control` each step: 580 ns per fact, of which
  about 60 ns is the Python loop, about 300 ns the overhead of two cffi calls
  (`clingo_backend_add_atom`, `clingo_backend_rule`; about 150 ns each), and
  about 250 ns clingo's own work.

So about half of loading, and part of creating, is the cost of crossing from
Python into C once per fact. clingo's API has no batch calls for either, so
this cannot be reduced from Python.

## Alternatives measured and rejected

| Approach                                                                                                          | Effect                                                                                                                                   |
| ----------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `TreeCursor` walk instead of `.children`                                                                          | reification 6–12% faster; changes the order node ids are assigned (fixtures, docs)                                                       |
| Raw node ids computed in Python (number symbols are `1 << 48 \| (n & 0xFFFFFFFF)`)                                | within noise (cProfile overstated it)                                                                                                    |
| Facts as program text (`Control.add`)                                                                             | loading about 3× slower                                                                                                                  |
| One `n(Node, Parent, Type, Field, LeafText)` fact per node, the other predicates derived by rules in `defined.lp` | 8–13% faster per step: grounding the derived atoms (about 0.6 µs each) costs nearly what the backend calls save; changes the fact schema |
| Fewer facts (`--unnamed-nodes`, `--no-fields`)                                                                    | 15–25% end to end; done                                                                                                                  |

## The helper

A small C file looping over arrays of raw symbols. It is not linked against
clingo: it calls clingo's C API through function pointers taken at runtime from
clingo's cffi module (`clingo._internal`), so it works with whichever clingo is
installed:

```c
typedef uint64_t sym_t;
typedef bool (*add_atom_t)(void *, const sym_t *, uint32_t *);
typedef bool (*rule_t)(void *, bool, const uint32_t *, size_t, const int32_t *, size_t);
typedef bool (*create_t)(const char *, const sym_t *, size_t, bool, sym_t *);

bool add_facts(void *backend, const sym_t *facts, size_t n,
               add_atom_t add_atom, rule_t rule) {
    uint32_t atom;
    for (size_t i = 0; i < n; ++i) {
        if (!add_atom(backend, &facts[i], &atom)) return false;
        if (!rule(backend, false, &atom, 1, NULL, 0)) return false;
    }
    return true;
}

bool create_facts(const char *name, const sym_t *args, size_t arity, size_t n,
                  sym_t *out, create_t create) {
    for (size_t i = 0; i < n; ++i)
        if (!create(name, args + i * arity, arity, true, &out[i])) return false;
    return true;
}
```

Built with cffi in API mode (`ffibuilder.set_source(...)`, then `emit_c_code`
and `gcc -O2 -shared -fPIC -I<python include>`, since cffi's own compile step
needs setuptools). Called as:

```python
ptr = lambda name, typ: fast_ffi.cast(
    typ, int(clingo_ffi.cast("uintptr_t", clingo_ffi.addressof(clingo_lib, name))))
ADD_ATOM = ptr("clingo_backend_add_atom", "add_atom_t")
RULE = ptr("clingo_backend_rule", "rule_t")

def add_to_backend(self, backend):
    facts = self._facts
    handle = fast_ffi.cast("void*", int(clingo_ffi.cast("uintptr_t", backend._rep)))
    if not fast_lib.add_facts(handle, fast_ffi.new("sym_t[]", list(facts)),
                              len(facts), ADD_ATOM, RULE):
        _internal._handle_error(False)
```

## Results

Per fact:

|                                  | Python loop | C loop              |
| -------------------------------- | ----------- | ------------------- |
| loading into the backend         | 580 ns      | 261 ns (same atoms) |
| creating fresh `child/2` symbols | 738 ns      | 489 ns              |

End to end, with only `add_to_backend` in C (`benchmarks/transforms.py` cases,
size 8, fastest of 3, identical output):

| Case            | Python | C      | Change |
| --------------- | ------ | ------ | ------ |
| `multi_step`    | 4.36 s | 3.36 s | −23%   |
| `sparse_edit`   | 1.67 s | 1.42 s | −15%   |
| `many_sources`  | 2.15 s | 1.87 s | −13%   |
| `spans`         | 2.80 s | 2.46 s | −12%   |
| `rename_all`    | 1.97 s | 1.75 s | −11%   |
| `deep_terms`    | 2.70 s | 2.48 s | −8%    |
| `templates`     | 2.94 s | 2.77 s | −6%    |
| `compile_pools` | 0.78 s | 0.74 s | −5%    |

Creating facts in batches during reification would save part of reification on
top (an estimated 10–20% of it, as reification would collect the arguments of
each predicate into flat lists before each batch call); not measured end to
end.

## Costs

- aspen stops being pure Python: platform-specific wheels built in CI (Linux,
  macOS, Windows), or an sdist that needs a compiler.
- The current Python loops stay as a fallback when the extension is missing, so
  both paths need tests.
- The helper depends on clingo's private `_internal` cffi module, which aspen
  already relies on.
