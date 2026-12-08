"""Test that syntax errors are raised as ParseErrors naming the sources
with syntax errors, while the other sources stay in sync with their
facts, so that the sources with syntax errors can be removed."""

from typing import Literal

from clingo.control import Control
from clingo.solving import Model
from clingo.symbol import Function, Number, Symbol

from aspen.tree import AspenTree, ParseError, generic_util_path, id_counter
from aspen.utils.log import TestCaseWithRedirectedLogs

from .common import clingo_lang

S0 = Function("s", [Number(0)])
S1 = Function("s", [Number(1)])

# replace the identifiers X in source S by T
REPLACE = (
    "in(S, R) :- source_root(S, R). in(S, M) :- in(S, N), child(N, M). "
    'aspen(replace(node(N), "{t}")) :- in({s}, N), leaf_text(N, "{x}"), '
    'type(N, "identifier"). '
)


class TestParseErrors(TestCaseWithRedirectedLogs):
    """Test ParseErrors and removing the sources with syntax errors."""

    def assert_facts_match(self, tree: AspenTree, source: Symbol, text: str) -> None:
        """Assert that the facts of a source are isomorphic to those of
        a fresh reification of the given text (with the same source
        identifier, as it is part of the facts, and negative node
        identifiers to tell the nodes apart)."""
        expected = AspenTree(
            default_language=clingo_lang, id_generator=id_counter(start=-1, step=-1)
        )
        expected.parse(text, identifier=source)
        query = Function("isomorphic", [source, source])
        control = Control()
        control.load(str(generic_util_path / "queries" / "isomorphic.lp"))
        with control.backend() as backend:
            for fact in tree.source_facts(source) + expected.facts:
                backend.add_rule([backend.add_atom(fact)])
            aspen_query = Function("aspen", [Function("query", [query])])
            backend.add_rule([backend.add_atom(aspen_query)])
        control.ground()
        answers: list[Symbol] = []

        def on_model(model: Model) -> Literal[False]:
            for symb in model.symbols(shown=True):
                if symb.match("aspen", 1) and symb.arguments[0].match("return", 2):
                    if symb.arguments[0].arguments[0] == query:
                        answers.append(symb.arguments[0].arguments[1])
            return False

        control.solve(on_model=on_model)
        self.assertEqual(answers, [query])

    def test_parse_error_adds_nothing(self) -> None:
        """Test that a source with syntax errors is neither added to the
        sources nor to the facts."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a.")
        facts = tree.facts
        with self.assertRaisesRegex(ParseError, r"^s\(1\):1:2: unexpected ':-'") as cm:
            tree.parse("b :- .")
        self.assertEqual(cm.exception.sources, [S1])
        self.assertEqual(list(tree.sources), [S0])
        self.assertEqual(tree.facts, facts)
        self.assertEqual(tree.parse("c."), S1)

    def test_transform_error_keeps_other_sources_in_sync(self) -> None:
        """Test that when the edits of a transformation introduce syntax
        errors into a source, the other edited sources are re-reified,
        and that after removing the source, the tree can be used."""
        meta_string = REPLACE.format(s="s(0)", x="b", t=":-") + REPLACE.format(
            s="s(1)", x="b", t="d"
        )
        for skip in (False, True):
            with self.subTest(skip_final_re_reify=skip):
                tree = AspenTree(default_language=clingo_lang)
                tree.parse("a :- b.")
                tree.parse("c :- b.")
                with self.assertRaisesRegex(
                    ParseError,
                    r"^The edits of the transformation introduced syntax errors:\n"
                    r"s\(0\):1:2: unexpected ':- :-'",
                ) as cm:
                    tree.transform(meta_string=meta_string, skip_final_re_reify=skip)
                self.assertEqual(cm.exception.sources, [S0])
                tree.remove_source(S0)
                self.assertEqual(list(tree.sources), [S1])
                self.assertEqual(tree.sources[S1].source_bytes, b"c :- d.")
                self.assertEqual(tree.facts, tree.source_facts(S1))
                self.assert_facts_match(tree, S1, "c :- d.")
                tree.transform(meta_string=REPLACE.format(s="s(1)", x="d", t="e"))
                self.assertEqual(tree.sources[S1].source_bytes, b"c :- e.")
                self.assert_facts_match(tree, S1, "c :- e.")

    def test_facts_in_source_order(self) -> None:
        """Test that the facts are those of the sources, in their order,
        and that removing a source removes its facts, so that its nodes
        are no longer found."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a.")
        tree.parse("b.")
        self.assertEqual(tree.facts, tree.source_facts(S0) + tree.source_facts(S1))
        tree.transform(
            meta_string=REPLACE.format(s="s(0)", x="a", t="c")
            + REPLACE.format(s="s(1)", x="b", t="d")
        )
        s0_node = next(f for f in tree.source_facts(S0) if f.match("node", 1))
        tree.remove_source(S0)
        self.assertEqual(tree.facts, tree.source_facts(S1))
        # pylint: disable=protected-access
        self.assertIsNone(tree._locate_node(s0_node))
        s1_node = next(f for f in tree.source_facts(S1) if f.match("node", 1))
        located = tree._locate_node(s1_node)
        assert located is not None
        self.assertIs(located[0], tree.sources[S1])
