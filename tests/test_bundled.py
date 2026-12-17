"""Tests of the bundled encodings."""

from unittest import TestCase

from clingo.control import Control

from aspen.tree import AspenTree, bundled_utils_path

from .common import clingo_lang


class TestBundledEncodings(TestCase):
    """Tests of the bundled encodings."""

    def test_named_child_index_demand_depending_on_indices(self) -> None:
        """Test that asking for named child indices and signatures
        depending on named child indices keeps the program stratified,
        so that grounding derives the answers as facts."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a(1,2). b :- a(X,Y), c(X).")
        control = Control()
        control.load(
            str(bundled_utils_path / "clingo/derived_predicates/symbol_signature.lp")
        )
        control.add(
            "base",
            [],
            "aspen_named_child_index_for(S) :- source_root(_,R), child(R,S).\n"
            "statement(S) :- aspen_named_child_index(S,_).\n"
            "inside(S,S) :- statement(S).\n"
            "inside(S,N') :- inside(S,N), child(N,N').\n"
            'aspen_symbol_signature_for(N) :- inside(_,N), type(N,"symbolic_atom").',
        )
        with control.backend() as backend:
            for fact in tree.facts:
                backend.add_rule([backend.add_atom(fact)])
        control.ground([("base", [])])
        for name, num in (("aspen_named_child_index", 2), ("aspen_symbol_signature", 2)):
            atoms = list(control.symbolic_atoms.by_signature(name, num))
            self.assertTrue(atoms)
            self.assertTrue(all(atom.is_fact for atom in atoms), name)
