"""Benchmark typical transformations of generated clingo programs.

Complements metasp.py, whose cases all exercise the same pipeline, by
varying what the costs of a transformation depend on: the number of
edits relative to the size of the program, the number of steps, the
shape of the tree, the number of sources, and the operators used.

- sparse_edit: a single edit in a large program;
- rename_all: replace an identifier occurring in every rule;
- multi_step: ten steps, each replacing an identifier of every rule;
- logs_only: log a message for every rule, without edits;
- templates: format templates inserting original and edited nodes;
- spans: swap the first two body literals of every rule via a span;
- delete_half: delete every other rule;
- deep_terms: rename the variables of rules with deeply nested terms;
- many_sources: rename_all on many small sources;
- compile_pools: the bundled pool compilation, which mutates rules.

Each case is run at the sizes given via --sizes, as multiples of its
base size. Besides the total time, the time spent in the phases of a
run is reported, as by metasp.py (see --min-share).

Example:

    python benchmarks/transforms.py --sizes 1 8 --repeat 3
    python benchmarks/transforms.py --cases 'templates*' --sizes 8
"""

import argparse
import hashlib
import logging
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fnmatch import fnmatch

import tree_sitter_clingo as ts_clingo
from metasp import PhaseTimer, instrument
from tree_sitter import Language

from aspen.tree import AspenTree
from aspen.utils.log import configure_logging

clingo_lang = Language(ts_clingo.language())


@dataclass
class Case:
    """The sources, encoding and initial program of a transformation."""

    sources: list[str]
    encoding: str
    initial_program: tuple[str, tuple[()]] = ("base", ())


def rules(n: int, head: Callable[[int], str] = lambda k: f"p{k}") -> str:
    """A program of n rules, with a comment every ten rules."""
    lines = []
    for k in range(n):
        if k % 10 == 0:
            lines.append(f"% comment {k}")
        lines.append(f"{head(k)}(X,Y) :- qa(X), r{k % 30}(X,Y), not s0(Y).")
    return "\n".join(lines) + "\n"


RENAME_QA = 'aspen(replace(node(N),"qb")) :- leaf_text(N,"qa").'
HEAD_IDENT = (
    'head_ident(I) :- type(R,"rule"), child(R,H), type(H,"literal"),'
    ' child(H,A), child(A,I), type(I,"identifier").\n'
)


def sparse_edit(n: int) -> Case:
    """See the module docstring."""
    src = rules(n // 2) + "special(X) :- target(X).\n" + rules(n - n // 2)
    return Case([src], 'aspen(replace(node(N),"found")) :- leaf_text(N,"target").')


def rename_all(n: int) -> Case:
    """See the module docstring."""
    return Case([rules(n)], RENAME_QA)


def multi_step(n: int, steps: int = 10) -> Case:
    """See the module docstring."""
    enc = ""
    for i in range(steps):
        enc += f'#program s{i}.\naspen(replace(node(N),"s{i + 1}")) :- leaf_text(N,"s{i}").\n'
        if i + 1 < steps:
            enc += f'aspen(next_program("s{i + 1}",())).\n'
    return Case([rules(n)], enc, ("s0", ()))


def logs_only(n: int) -> Case:
    """See the module docstring."""
    return Case([rules(n)], 'aspen(log(node(N),"debug","seen")) :- leaf_text(N,"qa").')


def templates(n: int) -> Case:
    """See the module docstring."""
    enc = HEAD_IDENT + (
        'neg(B) :- child(B,D), type(D,"default_negation").\n'
        'aspen(replace(node(B), format("not not {}", (original(node(A)),())))) :-'
        ' type(B,"body_literal"), child(B,A), type(A,"symbolic_atom"), not neg(B).\n'
        'aspen(append(node(R), format(" % head: {}", (node(H),())))) :-'
        ' type(R,"rule"), child(R,H), type(H,"literal").\n'
        'aspen(replace(node(I),"h")) :- head_ident(I).\n'
    )
    return Case([rules(n)], enc)


def spans(n: int) -> Case:
    """See the module docstring."""
    enc = (
        'first(B) :- type(Body,"body"), child(Body,B), not next_sibling(_,B).\n'
        "aspen(replace(span(node(B1),node(B2)),"
        ' format("{}, {}", (node(B2),(node(B1),()))))) :-'
        ' first(B1), next_sibling(B1,C), next_sibling(C,B2), type(B2,"body_literal").\n'
    )
    return Case([rules(n)], enc)


def delete_half(n: int) -> Case:
    """See the module docstring."""
    enc = HEAD_IDENT + (
        'aspen(delete(node(R))) :- head_ident(I), leaf_text(I,"x"),'
        " child(A,I), child(H,A), child(R,H).\n"
    )
    return Case([rules(n, head=lambda k: "x" if k % 2 == 0 else f"p{k}")], enc)


def deep_terms(n: int, depth: int = 40) -> Case:
    """See the module docstring."""
    term = "X"
    for _ in range(depth):
        term = f"f({term})"
    src = "".join(f"p{k}(X) :- q({term}), r{k % 30}(X).\n" for k in range(n))
    return Case(
        [src], 'aspen(replace(node(N),"Y")) :- leaf_text(N,"X"), type(N,"variable").'
    )


def many_sources(n: int) -> Case:
    """See the module docstring."""
    return Case([rules(20) for _ in range(n)], RENAME_QA)


def compile_pools(n: int) -> Case:
    """See the module docstring."""
    src = "".join(f"p{k}(1;2;3) :- q{k % 30}(X;Y), r(X;Y).\n" for k in range(n))
    return Case([src], '#include "@aspen/clingo/compile_pools.lp".')


# the cases with their base sizes
CASES: dict[str, tuple[Callable[[int], Case], int]] = {
    "sparse_edit": (sparse_edit, 500),
    "rename_all": (rename_all, 500),
    "multi_step": (multi_step, 200),
    "logs_only": (logs_only, 500),
    "templates": (templates, 500),
    "spans": (spans, 500),
    "delete_half": (delete_half, 500),
    "deep_terms": (deep_terms, 100),
    "many_sources": (many_sources, 25),
    "compile_pools": (compile_pools, 50),
}


def run(case: Case) -> tuple[float, PhaseTimer, str]:
    """Parse and transform the sources of the given case, returning the
    total time, the times of the phases, and a hash of the results."""
    timer = PhaseTimer()
    with instrument(timer):
        start = time.perf_counter()
        tree = AspenTree(default_language=clingo_lang)
        ids = [tree.parse(source) for source in case.sources]
        tree.transform(
            meta_string=case.encoding,
            initial_program=case.initial_program,
            skip_final_re_reify=True,
        )
        total = time.perf_counter() - start
    results = b"\0".join(tree.sources[i].source_bytes for i in ids)
    return total, timer, hashlib.sha256(results).hexdigest()[:12]


def main(argv: Sequence[str] | None = None) -> None:
    """Run the benchmark."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--cases",
        nargs="+",
        default=["*"],
        metavar="PATTERN",
        help="glob patterns selecting the cases to run (default: all)",
    )
    parser.add_argument(
        "--sizes",
        type=int,
        nargs="+",
        default=[1, 8],
        help="sizes, as multiples of the base size of each case (default: 1 8)",
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help="number of runs per case; the fastest is reported",
    )
    parser.add_argument(
        "--min-share",
        type=float,
        default=5.0,
        metavar="PERCENT",
        help="hide phases taking less than this share of the total (default: 5)",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="print one line per case: total time and a hash of the results",
    )
    args = parser.parse_args(argv)
    configure_logging(sys.stderr, logging.WARNING, sys.stderr.isatty())

    for name, (make_case, base_size) in CASES.items():
        if not any(fnmatch(name, p) for p in args.cases):
            continue
        for scale in args.sizes:
            size = base_size * scale
            case = make_case(size)
            total, timer, digest = min(
                (run(case) for _ in range(args.repeat)), key=lambda r: r[0]
            )
            if args.summary:
                print(f"{name}/{size} {total:.4f} {digest}")
                continue
            print(f"{name}/{size}: total {total:.3f}s")
            for line in timer.report(total, args.min_share / 100):
                print(line)


if __name__ == "__main__":
    main()
