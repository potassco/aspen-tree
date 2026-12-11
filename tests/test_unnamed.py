"""Tests of leaving unnamed nodes out of the facts (the reify_unnamed
option of AspenTree)."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional, Union, cast

import tree_sitter as ts
from clingo.symbol import Number, Symbol, SymbolType

from aspen.fact_index import SourceFacts, raw_node_id
from aspen.tree import AspenTree, id_counter
from aspen.utils.log import TestCaseWithRedirectedLogs

from .common import clingo_lang


def canonical_facts(tree: AspenTree, source: Symbol) -> set[str]:
    """The facts of a source, with node identifiers replaced by the
    paths of the nodes, so that the facts of trees reified in
    different ways can be compared."""
    tree.facts  # pylint: disable=pointless-statement
    index = tree._source_facts[source]  # pylint: disable=protected-access

    def term(arg: Symbol) -> str:
        if arg.type == SymbolType.Number and index.has_node(raw_node_id(arg)):
            return str(index.path_of(raw_node_id(arg)))
        return str(arg)

    return {
        f"{fact.name}({', '.join(term(arg) for arg in fact.arguments)})"
        for fact in tree.source_facts(source)
    }


def leaf_texts(tree: AspenTree) -> set[str]:
    """The texts of the leaf_text/2 facts of the tree."""
    return {fact.arguments[1].string for fact in tree.facts if fact.name == "leaf_text"}


class TestReifyUnnamed(TestCaseWithRedirectedLogs):
    """Test the reify_unnamed option of AspenTree."""

    program = "a :- b, c.\n"

    def tree(self, reify_unnamed: Union[bool, Iterable[str]]) -> AspenTree:
        """A tree of the test program, reifying the given unnamed nodes."""
        tree = AspenTree(default_language=clingo_lang, reify_unnamed=reify_unnamed)
        tree.parse(self.program)
        return tree

    def test_all(self) -> None:
        """Test that all unnamed nodes are reified by default."""
        tree = self.tree(True)
        self.assertEqual(leaf_texts(tree), {"a", ":-", "b", ",", "c", "."})
        self.assertIs(tree.reify_unnamed, True)

    def test_none(self) -> None:
        """Test that no unnamed node has facts if reify_unnamed is
        False, and that next_sibling/2 skips them."""
        tree = self.tree(False)
        self.assertEqual(leaf_texts(tree), {"a", "b", "c"})
        self.assertIs(tree.reify_unnamed, False)
        typed = {fact.arguments[0] for fact in tree.facts if fact.name == "type"}
        nodes = {fact.arguments[0] for fact in tree.facts if fact.name == "node"}
        self.assertEqual(nodes, typed)
        children = {fact.arguments[1] for fact in tree.facts if fact.name == "child"}
        self.assertLessEqual(children, typed)
        for fact in tree.facts:
            if fact.name == "next_sibling":
                self.assertLessEqual(set(fact.arguments), typed)
        # the literals b and c of the body are siblings, separated by a
        # comma that is not reified
        body = AspenTree(default_language=clingo_lang)
        body.parse(self.program)
        self.assertEqual(
            sum(fact.name == "next_sibling" for fact in body.facts)
            - sum(fact.name == "next_sibling" for fact in tree.facts),
            3,
        )

    def test_kinds(self) -> None:
        """Test that only the unnamed nodes of the given kinds are
        reified."""
        tree = self.tree([",", "."])
        self.assertEqual(leaf_texts(tree), {"a", "b", ",", "c", "."})
        self.assertEqual(tree.reify_unnamed, frozenset({",", "."}))

    def test_change(self) -> None:
        """Test that changing the option reifies the sources anew, and
        that setting it to its value does not."""
        tree = self.tree(True)
        before = tree.facts
        tree.reify_unnamed = True
        self.assertEqual(tree.facts, before)
        tree.reify_unnamed = []
        self.assertIs(tree.reify_unnamed, False)
        self.assertEqual(leaf_texts(tree), {"a", "b", "c"})
        tree.reify_unnamed = {":-"}
        self.assertEqual(leaf_texts(tree), {"a", ":-", "b", "c"})

    def test_transform(self) -> None:
        """Test that the facts maintained over the steps of a
        transformation are those of the transformed program."""
        program = "a :- b, c, d.\ne :- f.\ng.\n"
        encoding = """
        #program one.
        aspen(replace(node(N), "x, y")) :- leaf_text(N, "b").
        aspen(replace(node(N), "d(1)")) :- leaf_text(N, "d").
        aspen(replace(node(N), "h :- i")) :- leaf_text(N, "g").
        aspen(next_program("two", ())).
        #program two.
        aspen(replace(node(N), "z")) :- leaf_text(N, "x").
        aspen(delete(node(S))) :- type(S, "statement"), child(S, H),
          type(H, "head"), child(H, A), child(A, I), leaf_text(I, "e").
        """
        for setting in (False, [","], [":-", "."], ["("]):
            with self.subTest(setting=setting):
                tree = AspenTree(default_language=clingo_lang, reify_unnamed=setting)
                source = tree.parse(program)
                tree.transform(meta_string=encoding, initial_program=("one", ()))
                text = tree.sources[source].current_bytes().decode()
                fresh = AspenTree(default_language=clingo_lang, reify_unnamed=setting)
                fresh_source = fresh.parse(text)
                self.assertEqual(
                    canonical_facts(tree, source), canonical_facts(fresh, fresh_source)
                )


class TestReifyFields(TestCaseWithRedirectedLogs):
    """Test the reify_fields option of AspenTree."""

    def test_fields(self) -> None:
        """Test that fields are reified by default, and not if
        reify_fields is False, also after changing the option and in a
        transformation."""
        program = "a :- b.\n"
        tree = AspenTree(default_language=clingo_lang)
        tree.parse(program)
        self.assertTrue(tree.reify_fields)
        with_fields = {str(fact) for fact in tree.facts}
        self.assertTrue(any(fact.startswith("field(") for fact in with_fields))
        tree.reify_fields = True
        self.assertEqual({str(fact) for fact in tree.facts}, with_fields)
        tree.reify_fields = False
        self.assertFalse(tree.reify_fields)
        self.assertFalse(any(fact.name == "field" for fact in tree.facts))
        tree = AspenTree(default_language=clingo_lang, reify_fields=False)
        source = tree.parse(program)
        tree.transform(
            meta_string='aspen(replace(node(N), "c(1)")) :- leaf_text(N, "b").'
        )
        self.assertFalse(any(fact.name == "field" for fact in tree.facts))
        fresh = AspenTree(default_language=clingo_lang, reify_fields=False)
        fresh_source = fresh.parse("a :- c(1).\n")
        self.assertEqual(
            canonical_facts(tree, source), canonical_facts(fresh, fresh_source)
        )


@dataclass
class StubNode:
    """A node of a tree, with the attributes of tree-sitter nodes that
    reification reads, so that trees no grammar of the tests produces
    can be reified: unnamed nodes with children."""

    type: str
    children: list["StubNode"] = field(default_factory=list)
    is_named: bool = True
    fields: Sequence[Optional[str]] = ()
    is_error = False
    is_missing = False
    is_extra = False

    @property
    def text(self) -> bytes:
        """The text of the node."""
        return self.type.encode()

    def field_name_for_child(self, idx: int) -> Optional[str]:
        """The field name of the child with the given index."""
        return self.fields[idx] if idx < len(self.fields) else None


def ts_node(node: StubNode) -> ts.Node:
    """The stub, typed as a tree-sitter node."""
    return cast(ts.Node, cast(Any, node))


class TestUnnamedWithChildren(TestCaseWithRedirectedLogs):
    """Test that the descendants of unnamed nodes left out have no
    facts either."""

    def test_reify(self) -> None:
        """Test reifying a tree with an unnamed node with children, and
        replacing children of that node."""
        inner = StubNode("(", [StubNode("x"), StubNode("y", is_named=False)], False)
        root = StubNode("root", [StubNode("a"), inner, StubNode("b")], fields=["f"])
        facts = SourceFacts(frozenset())
        ids = id_counter()
        facts.root = facts.reify_subtree(
            ts_node(root), next(ids), ids, "utf8", is_tree_root=True
        )
        texts = {str(fact) for fact in facts if fact.name == "leaf_text"}
        self.assertEqual(texts, {'leaf_text(1,"a")', 'leaf_text(3,"b")'})
        self.assertIn("next_sibling(1,3)", {str(fact) for fact in facts})
        self.assertIn('field(1,"f")', {str(fact) for fact in facts})
        count = len(facts)
        facts.replace_children(
            raw_node_id(Number(2)),
            0,
            1,
            [(ts_node(StubNode("z")), None)],
            ids=ids,
            encoding="utf8",
        )
        self.assertEqual(len(facts), count)
        self.assertEqual(facts.path_of(facts.node_at_path([1, 0])), [1, 0])
