"""Tests for the body-decoupled grounding (BDG) prototype."""

from clingo.control import Control

from aspen.tree import AspenTree
from aspen.utils.testing import AspenTestCase

from .common import clingo_lang, encoding_dir, input_dir, output_dir

bdg_enc = encoding_dir / "bdg" / "bdg.lp"
bdg_inp_dir = input_dir / "bdg"
bdg_out_dir = output_dir / "bdg"


def answer_sets(program: str) -> set[frozenset[str]]:
    """Return the answer sets of the program, restricted to the shown atoms."""
    control = Control(["0", "--warn=none"])
    control.add("base", [], program)
    control.ground([("base", [])])
    models: set[frozenset[str]] = set()
    control.solve(
        on_model=lambda m: models.add(frozenset(str(s) for s in m.symbols(shown=True)))
    )
    return models


def bdg(program: str) -> str:
    """Return the program rewritten by BDG."""
    tree = AspenTree(default_language=clingo_lang)
    source = tree.sources[tree.parse(program)]
    tree.transform(meta_files=[bdg_enc])
    return str(source.source_bytes, encoding=source.encoding)


class TestBDG(AspenTestCase):
    """Test suite for the BDG prototype."""

    maxDiff = None

    def assert_same_answer_sets(self, program: str) -> None:
        """Assert that the BDG rewriting of the program has the same answer
        sets as the program, on the predicates of the program."""
        rewritten = bdg(program)
        expected = answer_sets(program)
        self.assertSetEqual(answer_sets(rewritten), expected)

    def test_example1(self) -> None:
        """Test the rewriting of Example 1 of the paper."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=[bdg_inp_dir / "example1.lp"],
            meta_files=[bdg_enc],
            expected_sources=[bdg_out_dir / "example1.lp"],
        )

    def test_answer_sets(self) -> None:
        """Test that rewritten programs have the same answer sets."""
        for path in ["example1.lp", "triangles.lp", "coloring.lp"]:
            with self.subTest(path=path):
                self.assert_same_answer_sets((bdg_inp_dir / path).read_text())

    def test_answer_sets_small(self) -> None:
        """Test small programs with zero-ary predicates, constants,
        constraints without variables, and no answer sets."""
        programs = [
            "e(1). e(2).\na :- e(X), not b.\nb :- e(X), not a.\n",
            "e(1). e(2).\np(X) :- e(X), not q(X).\nq(X) :- e(X), not p(X).\n"
            ":- p(1).\n:- not q(2).\n",
            "e(1). f(1,2).\np(X,Y) :- f(X,Z), e(Y), not q(Z), X != Y.\n"
            "q(X) :- e(X).\n:- p(X,Y), not e(a), q(Y).\n",
            "e(1).\np(X) :- e(X), X < a.\nq(X) :- p(X), not e(2).\n",
            "e(1).\np(X) :- e(X).\n:- p(1).\n",
        ]
        for program in programs:
            with self.subTest(program=program):
                self.assert_same_answer_sets(program)

    def test_show(self) -> None:
        """Test that show statements of the input are kept, and no show
        statements are added."""
        rewritten = bdg("e(1).\np(X) :- e(X).\n#show p/1.\n")
        self.assertSetEqual(answer_sets(rewritten), {frozenset({"p(1)"})})

    def test_not_tight(self) -> None:
        """Test that non-tight programs are rejected."""
        self.assert_transform_raises(
            message_regex=r"s\(0\):2:0-13: BDG: the program is not tight",
            language=clingo_lang,
            sources=["e(1).\np(X) :- q(X).\nq(X) :- p(X), e(X).\n"],
            meta_files=[bdg_enc],
        )

    def test_unsupported(self) -> None:
        """Test that constructs outside the supported fragment are rejected."""
        cases = {
            "e(1).\np(X) :- e(X), e(_).\n": r"unsupported anonymous variable",
            "e(1).\np(X) | q(X) :- e(X).\n": r"unsupported head",
            "e(1).\np(X) :- e(X), #count{ Y: e(Y) } > 1.\n": r"unsupported body element",
            "e(1).\np(X+1) :- e(X).\n": r"unsupported term",
            "e(1).\np(X,X) :- e(X).\n": r"unsupported repeated head variable",
            "e(1).\np(1).\np(X) :- e(X).\n": r"unsupported fact of a predicate",
            "e(1).\n-p(X) :- e(X).\n": r"unsupported (head|classical negation)",
            "e(1).\np(X) :- not e(X).\n": r"variable X is unsafe",
            "#const n=1.\n": r"unsupported statement",
        }
        for program, message in cases.items():
            with self.subTest(program=program):
                self.assert_transform_raises(
                    message_regex=message,
                    language=clingo_lang,
                    sources=[program],
                    meta_files=[bdg_enc],
                )
