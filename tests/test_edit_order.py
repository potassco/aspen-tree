"""Tests for the order in which the edits of a transformation step are
applied."""

from aspen.tree import AspenTree
from aspen.utils.testing import AspenTestCase

from .common import clingo_lang
from .test_span import LITS


class TestEditOrder(AspenTestCase):
    """Test the dependencies between edits."""

    def test_transform_comes_before_cycle(self) -> None:
        """Test that the order given by aspen(comes_before(E1, E2)) is
        combined with the order of edits inserting edited nodes."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a :- b.")
        with self.assertRaisesRegex(ValueError, r"cyclic dependencies"):
            tree.transform(
                meta_string=(
                    'n(A,B) :- leaf_text(A,"a"), leaf_text(B,"b"). '
                    "aspen(replace(node(A),node(B))) :- n(A,B). "
                    'aspen(replace(node(B),"c")) :- n(A,B). '
                    "aspen(comes_before(replace(node(A),node(B)), "
                    'replace(node(B),"c"))) :- n(A,B).'
                )
            )

    def test_transform_insert_node_of_other_source(self) -> None:
        """Test that a template may insert a node of a source without
        edits."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a.", "b."],
            meta_string=(
                'aspen(replace(node(A),node(B))) :- leaf_text(A,"a"), leaf_text(B,"b").'
            ),
            expected_sources=["b.", "b."],
        )

    def test_transform_replace_node_and_only_child(self) -> None:
        """Test that the replacement of a node overwrites the one of its
        only child, which spans the same text, in any order of the
        edits in the model."""
        for first, second in [("atom", "identifier"), ("identifier", "atom")]:
            edits = {
                "atom": (
                    'aspen(replace(node(N),format("{}x",(original(node(N)),())))) '
                    ':- type(N,"symbolic_atom"). '
                ),
                "identifier": 'aspen(replace(node(N),"z")) :- leaf_text(N,"a"). ',
            }
            with self.subTest(first=first):
                self.assert_transform_isomorphic(
                    language=clingo_lang,
                    sources=["a. b :- a."],
                    meta_string=edits[first] + edits[second],
                    expected_sources=["ax. bx :- ax."],
                )

    def test_transform_insert_invalid_span(self) -> None:
        """Test that a template inserting a span whose last node is not
        a later sibling of its first node raises an error."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a :- b, c.")
        with self.assertRaisesRegex(ValueError, r"Invalid span"):
            tree.transform(
                meta_string=(
                    LITS + "aspen(replace(node(A),span(node(C),node(B)))) "
                    ':- leaf_text(A,"a"), lit("b",B), lit("c",C).'
                )
            )
