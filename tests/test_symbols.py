"""Unit tests for reading the parts of clingo symbols."""

from unittest import TestCase

from clingo.symbol import Function, Number, String, Tuple_

from aspen.fact_index import raw_symbol
from aspen.symbols import SymbolReader


class TestSymbolReader(TestCase):
    """Test that a SymbolReader reads symbols like clingo.Symbol."""

    def test_function(self) -> None:
        """Test reading function symbols, and other symbols."""
        reader = SymbolReader()
        symbol = Function("f", [Number(1), String("a")])
        self.assertEqual(
            reader.function(symbol),
            (b"f", [raw_symbol(Number(1)), raw_symbol(String("a"))]),
        )
        self.assertEqual(reader.function(Function("c")), (b"c", []))
        self.assertEqual(reader.function(Tuple_([])), (b"", []))
        self.assertIsNone(reader.function(Function("f", [Number(1)], False)))
        self.assertIsNone(reader.function(Number(1)))
        self.assertEqual(reader.arguments(symbol), [Number(1), String("a")])

    def test_match(self) -> None:
        """Test matching signatures, which are positive, like
        clingo.Symbol.match."""
        reader = SymbolReader()
        node = Function("node", [Number(1)])
        self.assertTrue(reader.match(node, b"node", 1))
        self.assertFalse(reader.match(node, b"node", 2))
        self.assertFalse(reader.match(node, b"span", 1))
        self.assertFalse(reader.match(Function("node", [Number(1)], False), b"node", 1))
        self.assertEqual(reader.node_id(node), raw_symbol(Number(1)))
        self.assertIsNone(reader.node_id(Function("node", [Number(1), Number(2)])))

    def test_spans_and_targets(self) -> None:
        """Test recognizing references to nodes."""
        reader = SymbolReader()
        node = Function("node", [Number(1)])
        span = Function("span", [node, Function("node", [Number(2)])])
        self.assertTrue(reader.is_span(span))
        self.assertTrue(reader.is_target(span))
        self.assertTrue(reader.is_target(node))
        self.assertFalse(reader.is_span(Function("span", [node, Number(2)])))
        self.assertFalse(reader.is_span(node))
        self.assertFalse(reader.is_target(Number(1)))

    def test_cons_list(self) -> None:
        """Test converting nested tuples to lists."""
        reader = SymbolReader()
        items = [Number(1), String("a")]
        nested = Tuple_([items[0], Tuple_([items[1], Tuple_([])])])
        self.assertEqual(reader.cons_list(nested), items)
        with self.assertRaisesRegex(ValueError, "Expected tuple of arity 2"):
            reader.cons_list(Tuple_([Number(1)]))
        with self.assertRaisesRegex(ValueError, "Expected tuple of arity 2"):
            reader.cons_list(Number(1))

    def test_string(self) -> None:
        """Test reading string symbols, also of non-ASCII text."""
        reader = SymbolReader()
        self.assertEqual(reader.string(String("äb")), "äb")
        self.assertIsNone(reader.string(Number(1)))
