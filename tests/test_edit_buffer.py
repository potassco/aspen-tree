"""Unit tests for the edit buffer of sources."""

import random
from unittest import TestCase

from clingo.symbol import Function
from tree_sitter import Parser

from aspen.edit_buffer import EditBuffer
from aspen.source import Source

from .common import clingo_lang


class TestEditBuffer(TestCase):
    """Test that edits applied to an EditBuffer have the same result
    as edits applied to bytes."""

    def check_random_edits(self, seed: int, descending: bool) -> None:
        """Apply random edits and reads at random positions, or mostly
        at descending positions, and compare with bytes."""
        rand = random.Random(seed)
        expected = bytes(rand.choice(b"abc\n") for _ in range(rand.randint(0, 40)))
        buffer = EditBuffer(expected)
        position = len(expected)
        for _ in range(60):
            if descending and rand.random() < 0.8:
                start = rand.randint(0, min(position, len(expected)))
                end = rand.randint(start, min(len(expected), start + 5))
                position = start
            else:
                start = rand.randint(0, len(expected))
                end = rand.randint(start, len(expected))
            if rand.random() < 0.5:
                data = bytes(rand.choice(b"XYZ") for _ in range(rand.randint(0, 4)))
                buffer.replace(start, end, data)
                expected = expected[:start] + data + expected[end:]
            else:
                self.assertEqual(buffer.read(start, end), expected[start:end])
            self.assertEqual(buffer.getvalue(), expected)

    def test_random_edits(self) -> None:
        """Test edits and reads at random positions."""
        for seed in range(200):
            self.check_random_edits(seed, descending=False)

    def test_descending_edits(self) -> None:
        """Test edits and reads at mostly descending positions."""
        for seed in range(200):
            self.check_random_edits(seed, descending=True)

    def test_examples(self) -> None:
        """Test edits behind, across and in front of the frontier."""
        buffer = EditBuffer(b"0123456789")
        buffer.replace(6, 8, b"ab")
        self.assertEqual(buffer.getvalue(), b"012345ab89")
        # across the frontier (6)
        buffer.replace(4, 7, b"c")
        self.assertEqual(buffer.getvalue(), b"0123cb89")
        # behind the frontier (4)
        buffer.replace(6, 6, b"d")
        self.assertEqual(buffer.getvalue(), b"0123cbd89")
        self.assertEqual(buffer.read(2, 7), b"23cbd")
        self.assertEqual(buffer.read(5, 8), b"bd8")


class TestSourceEdits(TestCase):
    """Test editing the bytes of a source."""

    def test_source_edits(self) -> None:
        """Test that edits are applied when the bytes are requested."""
        parser = Parser(clingo_lang)
        text = b"a :- b.\n"
        source = Source(Function("s", []), text, None, "utf8", parser, parser.parse(text))
        self.assertEqual(source.read(0, 1), b"a")
        source.edit(5, 6, b"c")
        self.assertEqual(source.read(5, 6), b"c")
        self.assertEqual(source.source_bytes, text)
        self.assertEqual(source.current_bytes(), b"a :- c.\n")
        self.assertEqual(source.source_bytes, b"a :- c.\n")
        self.assertIsNone(source.edits)
