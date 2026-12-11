"""Unit tests for module aspen.tree"""

import logging
import tempfile
from contextlib import redirect_stdout
from io import BytesIO, StringIO, TextIOWrapper
from pathlib import Path

# pylint: disable=import-error,no-name-in-module
from clingo.symbol import Function, Number, String, parse_term

from aspen.messages import cons_list_symb2py
from aspen.tree import (
    PARSER_LOGGER_NAME,
    AspenTree,
    ParseError,
    TransformError,
    generic_util_path,
)
from aspen.utils.testing import AspenTestCase
from aspen.utils.tree_sitter_utils import get_node_at_path

from .common import clingo_lang, encoding_dir, input_dir, output_dir, spy_re_reify


class TestAspenTree(AspenTestCase):  # pylint: disable=too-many-public-methods
    """Test suite for AspenTree class."""

    def test_conslist2pylist(self) -> None:
        """Test conversion of symbolic cons list to python list"""
        good_path = parse_term("(1, (2, ()))")
        self.assertListEqual(
            cons_list_symb2py(good_path),
            [Number(1), Number(2)],
        )
        inverted_path = parse_term("(((), 2), 1)")
        re_str = r"Expected tuple of arity 2"
        with self.assertRaisesRegex(ValueError, re_str):
            cons_list_symb2py(inverted_path)
        const_cons_list = parse_term("(a, (b, ()))")
        const_py_list = [Function("a", []), Function("b", [])]
        self.assertListEqual(
            cons_list_symb2py(const_cons_list),
            const_py_list,
        )

    def test_locate_node(self) -> None:
        """Test that nodes are located in the trees of their sources via
        the fact index, and that other symbols are not."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a.")
        source_id = parse_term("test(42)")
        tree.parse("b :- c.", identifier=source_id)
        # pylint: disable=protected-access
        leaf_ids = {
            f.arguments[1].string: f.arguments[0]
            for f in tree.source_facts(source_id)
            if f.match("leaf_text", 2)
        }
        located = tree._locate_node(Function("node", [leaf_ids["c"]]))
        assert located is not None
        source, node = located
        self.assertIs(source, tree.sources[source_id])
        expected_node = get_node_at_path(
            tree.sources[source_id].tree, [0, 2, 0, 0, 0], reverse=True
        )
        self.assertEqual(node.text, b"c")
        self.assertEqual(node, expected_node)
        self.assertIsNone(tree._locate_node(Function("node", [Number(999)])))
        self.assertIsNone(tree._locate_node(Function("foo", [Number(0)])))

    def test_parse_strings(self) -> None:
        """Test parsing of input strings."""
        self.assert_parse_equals_file(
            clingo_lang, "a :- b.", output_dir / "ab_reified.txt"
        )

    def test_parse_files(self) -> None:
        """Test parsing of input files."""
        s0 = Function("s", [Number(0)])
        path_fact = Function(
            "source_path",
            [s0, String(str(input_dir / "ab.lp"))],
        )
        self.assert_parse_equals_file(
            clingo_lang,
            input_dir / "ab.lp",
            output_dir / "ab_reified.txt",
            additional_expected_facts=[path_fact],
        )

    def test_reify_error_missing_node(self) -> None:
        """Test reification of error and missing node. Disables the
        default syntax-error-raising behavior, since this test is
        specifically about the reified representation of such nodes."""
        self.assert_parse_equals_file(
            clingo_lang,
            "+a.",
            output_dir / "error_missing_reified.txt",
            raise_syntax_errors=False,
        )

    def test_parse_no_lang(self) -> None:
        """Test that parse method raises ValueError when no language
        is given and no default language is given."""
        tree = AspenTree()
        regex = r"No language specified, and no default language is set."
        with self.assertRaisesRegex(ValueError, regex):
            tree.parse("a.")

    def test_transform_add_vars(self) -> None:
        """Test transformation, adding variables to atoms."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b."],
            meta_files=[encoding_dir / "add_var.lp"],
            initial_program=("add_var_to_atoms", [String("X")]),
            expected_sources=["a(X) :- b(X)."],
        )

    def test_transform_add_vars_include_generic(self) -> None:
        """Test that re-reification after a transformation is not
        affected by the transformation encoding including the generic
        utility encodings."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b."],
            meta_files=[encoding_dir / "add_var.lp"],
            meta_string='#include "@aspen/generic/all.lp".',
            initial_program=("add_var_to_atoms", [String("X")]),
            expected_sources=["a(X) :- b(X)."],
        )

    def test_transform_add_vars_append(self) -> None:
        """Test transformation, adding variables to atoms, using append."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b."],
            meta_files=[encoding_dir / "add_var_append.lp"],
            initial_program=("add_var_to_atoms", [String("X")]),
            expected_sources=["a(X) :- b(X)."],
        )

    def test_transform_join(self) -> None:
        """Test transformation that uses a string join."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a."],
            meta_files=[encoding_dir / "add_body_to_facts.lp"],
            expected_sources=["a :- b; c."],
        )

    def test_transform_join_dependency(self) -> None:
        """Test transformation that uses a string join and dependencies."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a. :- b."],
            meta_files=[encoding_dir / "add_body_to_facts_depend.lp"],
            expected_sources=["a :- d; c. :- d."],
        )

    def test_transform_multiple_edits_same_kind_same_node(self) -> None:
        """Test that transformation raises error when defining
        multiple edits of the same kind for the same node."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("p(1).")
        meta_str = (
            'aspen(replace(node(N),format(S,()))) :- source_root(_,N); S=("a.";"b.").'
        )
        regex_str = (
            r"^s\(0\):1:0-5: Multiple replace edits defined for node, expected at "
            r"most one: replace with 'a\.'; replace with 'b\.'\.\np\(1\)\.\n\^\^\^\^\^$"
        )
        with self.assertRaisesRegex(ValueError, regex_str):
            tree.transform(meta_string=meta_str)
        # edits with templates that cannot be converted to text are
        # described by their template
        meta_str = 'aspen(append(node(N),("a.";foo(1)))) :- source_root(_,N).'
        regex_str = (
            r"Multiple append edits defined for node, expected at most one: "
            r"append 'a\.'; append foo\(1\)\."
        )
        with self.assertRaisesRegex(ValueError, regex_str):
            tree.transform(meta_string=meta_str)

    def test_transform_edits_of_each_kind_same_node(self) -> None:
        """Test that a node may have one edit of each kind, where the
        replacement comes before the prepended and appended text,
        regardless of the order the edits are found in."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["x :- f(1), q."],
            meta_string=(
                'aspen(append(node(N),"+2");prepend(node(N),"3+");replace(node(N),"4")) '
                ':- leaf_text(N, "1").'
            ),
            expected_sources=["x :- f(3+4+2), q."],
        )

    def test_transform_insert_node_with_append(self) -> None:
        """Test that a node inserted by a template includes the text
        appended to it."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a. b."],
            meta_string=(
                'aspen(append(node(A),"(1)")) :- leaf_text(A,"a"). '
                'aspen(replace(node(B),format("{}",(node(A),())))) :- '
                'leaf_text(A,"a"), leaf_text(B,"b").'
            ),
            expected_sources=["a(1). a(1)."],
        )

    def test_transform_insert_node_with_prepend_in_descendant(self) -> None:
        """Test that a node inserted by a template includes the text
        prepended to its descendants."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b. c."],
            meta_string=(
                'head_name(R,X) :- type(R,"rule"), child(R,H), field(H,"head"), '
                "child(H,At), child(At,I), leaf_text(I,X). "
                'aspen(prepend(node(At),"not ")) :- type(At,"symbolic_atom"), '
                'child(At,I), leaf_text(I,"b"), child(L,At), type(L,"body_literal"). '
                'aspen(replace(node(S),format("{}",(node(R),())))) :- '
                'head_name(R,"a"), head_name(S,"c").'
            ),
            expected_sources=["a :- not b. a :- not b."],
        )

    def test_transform_append_inserting_node_with_append(self) -> None:
        """Test that a node inserted by the template of an append
        includes the text appended to it."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a."],
            meta_string=(
                'aspen(append(node(A),"(1)")) :- leaf_text(A,"a"). '
                'aspen(append(node(S),format(" {}.",(node(A),())))) :- '
                'leaf_text(A,"a"), type(S,"rule").'
            ),
            expected_sources=["a(1). a(1)."],
        )

    def test_transform_append_and_prepend_at_same_position(self) -> None:
        """Test that text appended to a node comes before text
        prepended to its next sibling starting where it ends."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a.b."],
            meta_string=(
                'aspen(append(node(N)," c.")) :- type(N,"rule"), next_sibling(N,_). '
                'aspen(prepend(node(N),"d. ")) :- type(N,"rule"), next_sibling(_,N).'
            ),
            expected_sources=["a. c.d. b."],
        )

    def test_transform_append_and_replace_last_descendant(self) -> None:
        """Test that text appended to a node is kept when one of its
        last descendants, which end where the text is appended, is
        replaced."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b."],
            meta_string=(
                'aspen(replace(node(N),"c")) :- leaf_text(N,"b"). '
                'aspen(append(node(N),", d")) :- type(N,"body_literal").'
            ),
            expected_sources=["a :- c, d."],
        )

    def test_transform_prepend_and_replace_previous_sibling(self) -> None:
        """Test that text prepended to a node is kept when its previous
        sibling, which ends where the text is prepended, is replaced."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a.b."],
            meta_string=(
                'aspen(replace(node(N),"x.")) :- type(N,"rule"), next_sibling(N,_). '
                'aspen(prepend(node(N),"y. ")) :- type(N,"rule"), next_sibling(_,N).'
            ),
            expected_sources=["x.y. b."],
        )

    def test_transform_replace_before_prepend_conflicting_with_template(self) -> None:
        """Test that applying a replacement of a node before a prepend
        to its next sibling is left out if the replacement inserts the
        next sibling, which requires the prepend to be applied first."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a.b."],
            meta_string=(
                'aspen(replace(node(N),format("{} ",(node(M),())))) :- '
                'type(N,"rule"), next_sibling(N,M). '
                'aspen(prepend(node(N),"c. ")) :- type(N,"rule"), next_sibling(_,N).'
            ),
            expected_sources=["b. b."],
        )

    def test_transform_spanning_ancestor(self) -> None:
        """Test that transformation succeeds when editing a node which
        has ancestors that span the same byte range."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=[b"a."],
            meta_string='aspen(replace(node(N),"b")) :- leaf_text(N, "a").',
            expected_sources=["b."],
        )

    def test_transform_prepend(self) -> None:
        """Test that transformation succeeds when prepending text before
        a node."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a."],
            meta_string='aspen(prepend(node(N), "x :- y. ")) :- leaf_text(N, "a").',
            expected_sources=["x :- y. a."],
        )

    def test_transform_format_without_inserts(self) -> None:
        """Test that a format template may have an empty list of
        inserts."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a."],
            meta_string='aspen(replace(node(N),format("b",()))) :- leaf_text(N, "a").',
            expected_sources=["b."],
        )

    def test_transform_exception_not_a_node(self) -> None:
        """Test that an exception located at a symbol that is not a
        node identifier is reported along with the symbol."""
        self.assert_transform_raises(
            message_regex=(
                r"^node\(999\): bad\n" r"Expected a node identifier, found 999\.$"
            ),
            language=clingo_lang,
            sources=["a."],
            meta_string='aspen(exception(node(999), "bad")).',
        )

    def test_transform_template_not_a_node(self) -> None:
        """Test that a template inserting a symbol that is not a node
        identifier raises an error."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a.")
        regex = r"Symbol node\(999\) could not be converted to string, as it is not"
        with self.assertRaisesRegex(ValueError, regex):
            tree.transform(meta_string='aspen(print(format("{}", (node(999), ())))).')
        with self.assertRaisesRegex(ValueError, regex):
            tree.transform(meta_string="aspen(print(original(node(999)))).")

    def test_transform_swap_with_original(self) -> None:
        """Test that two nodes can be swapped by inserting their
        original text, which creates no dependencies between edits."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a. b."],
            meta_string=(
                'n(A,B) :- leaf_text(A,"a"), leaf_text(B,"b"). '
                'aspen(replace(node(A),format("{}",(original(node(B)),())))) :- n(A,B). '
                'aspen(replace(node(B),join("",(original(node(A)),())))) :- n(A,B).'
            ),
            expected_sources=["b. a."],
        )

    def test_transform_template_rendered_before_and_after_edit(self) -> None:
        """Test that a template rendered before an edit of its node is
        rendered again after the edit, with the edited text."""
        tree = AspenTree(default_language=clingo_lang)
        source_id = tree.parse("a. b.")
        with redirect_stdout(StringIO()) as buf:
            tree.transform(
                meta_string=(
                    'n(A,B) :- leaf_text(A,"a"), leaf_text(B,"b"). '
                    "aspen(print(mutate(node(B),()))) :- n(A,B). "
                    'aspen(replace(node(B),"c")) :- n(A,B). '
                    "aspen(append(node(A),mutate(node(B),()))) :- n(A,B)."
                )
            )
        self.assertEqual(buf.getvalue(), "b\n")
        self.assertEqual(tree.sources[source_id].current_bytes(), b"ac. c.")

    def test_transform_insert_original_of_node_with_append(self) -> None:
        """Test that the original text of a node inserted by a template
        does not include the text appended to it."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a. b."],
            meta_string=(
                'aspen(append(node(A),"(1)")) :- leaf_text(A,"a"). '
                "aspen(replace(node(B),original(node(A)))) :- "
                'leaf_text(A,"a"), leaf_text(B,"b").'
            ),
            expected_sources=["a(1). a."],
        )

    def test_transform_mutate_compiles_pools(self) -> None:
        """Test that mutate templates allow replacing a rule with
        variants of it that differ in a descendant, here compiling
        away pools."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- p(b;c), d.\nx :- q(1;2;3)."],
            meta_string='#include "@aspen/clingo/compile_pools.lp".',
            expected_sources=[
                "a :- p(b), d.\na :- p(c), d.\nx :- q(1).\nx :- q(2).\nx :- q(3)."
            ],
        )

    def assert_prints_mutated(
        self, edits: str, expected: str, base: str = "node(R)"
    ) -> None:
        """Assert that printing mutate(base, edits) for the source
        x :- f(1), q. prints the expected text, without changing the
        source. The base and edits may refer to the nodes R (the
        rule), H (the head literal), F (the identifier f), O (the
        opening parenthesis), N (the number 1) and D (the final
        dot)."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("x :- f(1), q.")
        meta_str = (
            'n(R, H, F, O, N, D) :- type(R, "rule"), child(R, H), field(H, "head"), '
            'leaf_text(F, "f"), leaf_text(O, "("), leaf_text(N, "1"), '
            'leaf_text(D, "."). '
            f"aspen(print(mutate({base}, {edits}))) :- n(R, H, F, O, N, D)."
        )
        with redirect_stdout(StringIO()) as buf:
            tree.transform(meta_string=meta_str)
        self.assertEqual(buf.getvalue(), expected + "\n")
        source = tree.sources[Function("s", [Number(0)])]
        self.assertEqual(source.source_bytes, b"x :- f(1), q.")

    def test_transform_mutate(self) -> None:
        """Test that mutate templates splice the texts of their edits
        into the text of the node, without changing the source."""
        self.assert_prints_mutated('replace(node(N), "4")', "x :- f(4), q.")
        self.assert_prints_mutated("()", "x :- f(1), q.")
        # all kinds of edits of the same node, in any order
        self.assert_prints_mutated(
            '(append(node(N), "+2"), (replace(node(N), "4"), '
            '(prepend(node(N), "3+"), ())))',
            "x :- f(3+4+2), q.",
        )
        # at the same position, appends come first (inner ones
        # first), then prepends (outer ones first)
        self.assert_prints_mutated(
            '(prepend(node(H), "B"), (prepend(node(R), "A"), '
            '(append(node(F), "1"), (prepend(node(O), "2"), '
            '(append(node(R), "Z"), (append(node(D), "Y"), ()))))))',
            "ABx :- f12(1), q.YZ",
        )

    def test_transform_mutate_original(self) -> None:
        """Test that mutate templates are based on the current text of
        a node, or on its original text if given, and that edited
        nodes of the original text are taken from the original
        source."""
        meta_str = (
            'n(R, A, B, C) :- in(R, B), leaf_text(A, "a"), leaf_text(B, "b"), '
            'in(C, C0), leaf_text(C0, "c"). '
            'in(R, R) :- type(R, "rule"). '
            "in(R, M) :- in(R, N), child(N, M). "
            'aspen(replace(node(B), "d")) :- n(R, A, B, C). '
            'aspen(replace(node(C), mutate({}, replace(node(A), "e")))) :- '
            "n(R, A, B, C)."
        )
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b. c."],
            meta_string=meta_str.format("node(R)"),
            expected_sources=["a :- d. e :- d."],
        )
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b. c."],
            meta_string=meta_str.format("original(node(R))"),
            expected_sources=["a :- d. e :- b."],
        )

    def test_transform_mutate_errors(self) -> None:
        """Test the errors raised by invalid mutate templates."""
        with self.assertRaisesRegex(
            ValueError,
            r"^s\(0\):1:12-13: Target of edit replace\(node\(\d+\),\"\"\) in "
            r"template mutate\(node\(\d+\),replace\(node\(\d+\),\"\"\)\) is "
            r"not inside the mutated node\(\d+\)\.\nx :- f\(1\), q\.\n",
        ):
            self.assert_prints_mutated('replace(node(D), "")', "", base="node(H)")
        with self.assertRaisesRegex(
            ValueError, r"Multiple append edits defined for node in template"
        ):
            self.assert_prints_mutated(
                '(append(node(N), "2"), (append(node(N), "3"), ()))', ""
            )
        with self.assertRaisesRegex(
            ValueError,
            r"s\(0\):1:7-8: Edit of node in template .* is inside node\(\d+\), "
            r"which is replaced",
        ):
            self.assert_prints_mutated(
                '(prepend(node(N), "2"), (replace(node(R), "3"), ()))', ""
            )
        with self.assertRaisesRegex(
            ValueError,
            r"Symbol foo in template .* is not an edit of a node "
            r"\(or for replace, of a span\)\.",
        ):
            self.assert_prints_mutated("foo", "")
        with self.assertRaisesRegex(
            ValueError, r"^Symbol mutate\(foo,\(\)\) could not be converted"
        ):
            self.assert_prints_mutated("()", "", base="foo")

    def test_transform_edit_target_not_a_node(self) -> None:
        """Test that an edit whose target is not wrapped in node(...)
        raises an error."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a.")
        regex = r"Symbol 5 is not a valid node symbol; perhaps you forgot to wrap"
        with self.assertRaisesRegex(ValueError, regex):
            tree.transform(meta_string='aspen(replace(5, "x")).')

    def test_query_node_at_path_broken_path(self) -> None:
        """Test that the node_at_path query raises an error located at
        the node where the path cannot be followed further."""
        self.assert_transform_raises(
            message_regex=(
                r"^s\(0\):1:0-7: No node found at path \(0,\(5,\(\)\)\) of "
                r"source s\(0\): this node has no child with index 5\.\n"
                r"a :- b\.\n\^\^\^\^\^\^\^$"
            ),
            language=clingo_lang,
            sources=["a :- b."],
            meta_string=(
                '#include "@aspen/generic/queries/node_at_path.lp".'
                "aspen_node_at_path_for(s(0),(0,(5,())))."
            ),
        )

    def test_query_node_at_path_unknown_source(self) -> None:
        """Test that the node_at_path query raises an error for an
        unknown source."""
        self.assert_transform_raises(
            message_regex=r"^Source s\(7\) not found\.$",
            language=clingo_lang,
            sources=["a."],
            meta_string=(
                '#include "@aspen/generic/queries/node_at_path.lp".'
                "aspen_node_at_path_for(s(7),(0,()))."
            ),
        )

    def test_queries_not_a_node(self) -> None:
        """Test that queries expecting a node identifier raise an
        error showing the given symbol otherwise."""
        for query in ("descendant", "delete_subtree", "path_of_node"):
            with self.subTest(query=query):
                self.assert_transform_raises(
                    message_regex=(
                        rf"^Expected node identifier for aspen_{query}_for/1, "
                        r"found f\(x\)\.$"
                    ),
                    language=clingo_lang,
                    sources=["a."],
                    meta_string=(
                        f'#include "@aspen/generic/queries/{query}.lp".'
                        f"aspen_{query}_for(f(x))."
                    ),
                )

    def test_transform_bad_replace(self) -> None:
        """Test that tranformation raises error when invalid
        replacement is used in aspen(replace(S,R))."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("p(1).")
        meta_str = "aspen(replace(node(N),foo(1))) :- source_root(_,N)."
        regex_str = r"Symbol foo\(1\) could not be converted to string\."
        with self.assertRaisesRegex(ValueError, regex_str):
            tree.transform(meta_string=meta_str)

    def test_transform_dependencies(self) -> None:
        """Test that edits in transformation are applied in the
        correct order to satisfy implicit dependencies between edits"""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a :- b.")
        meta_str = (
            'aspen(replace(node(N), format("{0}", (node(M), ()))))'
            ' :- leaf_text(N, "a"), leaf_text(M, "b").'
            'aspen(replace(node(M), format("{0}", (node(N), ()))))'
            ' :- leaf_text(N, "a"), leaf_text(M, "b").'
        )
        error_regex = (
            r"Transformation edits define cyclic dependencies\. "
            r"One such cycle:\n"
            r"s\(0\):1:(0-1|5-6): replace with '[ab]'\na :- b\.\n *\^\n"
            r"which must be applied before\n"
            r"s\(0\):1:(0-1|5-6): replace with '[ab]'\na :- b\.\n *\^\n"
            r"which must be applied before\n"
        )
        with self.assertRaisesRegex(ValueError, error_regex):
            tree.transform(meta_string=meta_str)
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a(b)."],
            meta_files=[encoding_dir / "add_var.lp"],
            meta_string=(
                '#program add_var_to_atoms(var). aspen(replace(node(N),"c")) '
                ':- leaf_text(N,"b").'
            ),
            initial_program=("add_var_to_atoms", [String("X")]),
            expected_sources=["a(c,X)."],
        )

    def test_transform_multiple_steps(self) -> None:
        """Test that transformation works as expected when multiple
        steps are defined."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b."],
            meta_files=[
                encoding_dir / "rename_a_to_b.lp",
                encoding_dir / "add_var.lp",
            ],
            initial_program=("rename_x_to_y", [String("a"), String("b")]),
            expected_sources=["b(X) :- b(X)."],
        )

    def test_transform_skip_final_re_reify(self) -> None:
        """Test that when skipping re-reification after the final
        transformation step, the facts are reified anew on access."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a :- b.")
        with spy_re_reify() as re_reify:
            tree.transform(
                meta_files=[encoding_dir / "add_var.lp"],
                initial_program=("add_var_to_atoms", [String("X")]),
                skip_final_re_reify=True,
            )
            re_reify.assert_not_called()
        source = tree.sources[Function("s", [Number(0)])]
        self.assertEqual(source.source_bytes, b"a(X) :- b(X).")
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=["a :- b."],
            meta_files=[encoding_dir / "add_var.lp"],
            initial_program=("add_var_to_atoms", [String("X")]),
            expected_sources=["a(X) :- b(X)."],
            skip_final_re_reify=True,
        )

    def test_transform_skip_final_re_reify_multiple_steps(self) -> None:
        """Test that when skipping re-reification after the final
        transformation step, it is still done after the steps before,
        as the following steps need the facts."""
        with spy_re_reify() as re_reify:
            self.assert_transform_isomorphic(
                language=clingo_lang,
                sources=["a :- b."],
                meta_files=[
                    encoding_dir / "rename_a_to_b.lp",
                    encoding_dir / "add_var.lp",
                ],
                initial_program=("rename_x_to_y", [String("a"), String("b")]),
                expected_sources=["b(X) :- b(X)."],
                skip_final_re_reify=True,
            )
            self.assertEqual(re_reify.call_count, 1)

    def test_transform_syntax_error(self) -> None:
        """Test that syntax errors introduced by the edits of a
        transformation are raised as a ParseError, stating that, both
        when re-reifying and when skipping re-reification."""
        for skip in (False, True):
            with self.subTest(skip=skip):
                self.assert_transform_raises(
                    message_regex=(
                        r"^The edits of the transformation introduced syntax "
                        r"errors:\ns\(0\):2:1: unexpected '\('\nb\(\.\n \^"
                    ),
                    language=clingo_lang,
                    sources=["a.\nb."],
                    meta_string='aspen(replace(node(N), "b(")) :- leaf_text(N, "b").',
                    skip_final_re_reify=skip,
                    exception=ParseError,
                )

    def test_transform_bad_next_step(self) -> None:
        """Test that transformation raises error when multiple next
        programs are derived."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("")
        meta_str = 'aspen(next_program("foo", (,))). aspen(next_program("bar", (,))).'
        error_regex = r"Multiple next_program-s defined, expected one"
        with self.assertRaisesRegex(ValueError, error_regex):
            tree.transform(meta_string=meta_str)
        meta_str = "aspen(next_program(a,b))."
        error_regex = (
            r"First argument of next_program must be a string, "
            r"second must be a tuple, found"
        )
        with self.assertRaisesRegex(ValueError, error_regex):
            tree.transform(meta_string=meta_str)

    def test_transform_multiline(self) -> None:
        """Test transform where multiline replacement occurs."""
        meta_str = """aspen(replace(node(N),format("{0}", (node(M),())))) :-
 leaf_text(N,"a"), type(M,"symbolic_atom"), child(M,L), type(L,"terms")."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=[
                """
a.
p(1
,
2)."""
            ],
            meta_string=meta_str,
            expected_sources=[
                """
p(1
,
2).
p(1
,
2)."""
            ],
        )

    def test_transform_logs_info(self) -> None:
        """Test that tranformation logs messages as expected."""
        source_path = encoding_dir / "multiline.lp"
        loc_log_str = str(source_path).replace("\\", "\\\\")
        loc_log_str += r":1:0-3:0: This is a log for a node"
        self.assert_transform_logs(
            log_level="INFO",
            message2num_matches={
                loc_log_str: 1,
                r" This is a log without location.": 1,
            },
            language=clingo_lang,
            source=source_path,
            meta_files=[encoding_dir / "log_info.lp"],
        )

    def test_transform_logs_warn(self) -> None:
        """Test that tranformation logs messages as expected."""
        source_path = input_dir / "a.lp"
        loc_log_str = str(source_path).replace("\\", "\\\\")
        loc_log_str += r":1:0-2: This is a log for node 'a.'."
        self.assert_transform_logs(
            log_level="WARNING",
            message2num_matches={
                loc_log_str: 1,
                r" This is a log without location.": 1,
            },
            language=clingo_lang,
            source=source_path,
            meta_files=[encoding_dir / "log_warning.lp"],
        )

    def test_transform_logs_show_node_span(self) -> None:
        """Test that a log message attached to a node shows that
        node's text span underlined right after it, in the same
        caret style as syntax errors - rather than just the bare
        location prefix."""
        source_path = input_dir / "a.lp"
        loc_log_str = str(source_path).replace("\\", "\\\\")
        loc_log_str += r":1:0-2: This is a log for node 'a\.'\.\na\.\n\^\^"
        self.assert_transform_logs(
            log_level="WARNING",
            message2num_matches={loc_log_str: 1},
            language=clingo_lang,
            source=source_path,
            meta_files=[encoding_dir / "log_warning.lp"],
        )

    def test_transform_raises(self) -> None:
        """Test that transformation raises error as expected."""
        self.assert_transform_raises(
            message_regex=r"s\(0\):1:0-1: This is an error for node 'a'.",
            language=clingo_lang,
            sources=["a."],
            meta_files=[encoding_dir / "raise_error.lp"],
        )

    def test_transform_raises_shows_node_span(self) -> None:
        """Test that an exception attached to a node shows that
        node's text span underlined right after it, in the same caret
        style as syntax errors - rather than just the bare location
        prefix."""
        self.assert_transform_raises(
            message_regex=r"s\(0\):1:0-1: This is an error for node 'a'\.\na\.\n\^",
            language=clingo_lang,
            sources=["a."],
            meta_files=[encoding_dir / "raise_error.lp"],
        )

    def test_transform_raises_no_loc(self) -> None:
        """Test that transformation raises error as expected."""
        self.assert_transform_raises(
            message_regex=r"This is an error with no location.",
            language=clingo_lang,
            sources=["a."],
            meta_files=[encoding_dir / "raise_error_no_loc.lp"],
        )

    def test_parse_raises_syntax_error_missing(self) -> None:
        """Test that a missing-token syntax error is raised
        immediately after parsing (the default), reporting its
        location, the offending source line with a caret, and the
        missing token - but no "expected" hint, since node.type
        already is the answer."""
        tree = AspenTree(default_language=clingo_lang)
        with self.assertRaisesRegex(
            ParseError,
            r"s\(0\):1:6: missing '\.'\na :- b\n      \^",
        ):
            tree.parse("a :- b")

    def test_parse_raises_syntax_error_with_hint(self) -> None:
        """Test that an ERROR node whose lookahead set is short and
        specific gets an "expected one of: ..." hint appended - the
        parser consumed the valid keyword '#sum' and stranded the
        typo'd trailing 'a' right before the '{' it wanted. Raised
        immediately after parsing, like any other syntax error."""
        tree = AspenTree(default_language=clingo_lang)
        with self.assertRaisesRegex(
            ParseError,
            (
                r"s\(0\):1:9: unexpected 'a', expected one of: \{\n"
                r"a :- #suma\{X : b\(X\)\} = 2\.\n"
                r"         \^"
            ),
        ):
            tree.parse("a :- #suma{X : b(X)} = 2.")

    def test_parse_raises_syntax_error_without_hint(self) -> None:
        """Test that an ERROR node whose lookahead set is long (a
        generic, heavily-reused continuation point, not a specific
        expectation) gets no "expected" hint - a long list would just
        be noise, not a pointer to the mistake."""
        tree = AspenTree(default_language=clingo_lang)
        with self.assertRaisesRegex(
            ParseError,
            r"s\(0\):1:3: unexpected ','\na\(1,,2\)\.\n   \^",
        ) as ctx:
            tree.parse("a(1,,2).")
        self.assertNotIn("expected one of", str(ctx.exception))

    def test_parse_raises_multiple_syntax_errors_sorted_by_position(self) -> None:
        """Test that several syntax errors found while reifying one
        source are all collected and raised together, in document
        order - not whatever order the subtree walk happened to visit
        them in."""
        tree = AspenTree(default_language=clingo_lang)
        with self.assertRaisesRegex(
            ParseError,
            (
                r"s\(0\):1:9: unexpected 'a', expected one of: \{\n"
                r"a :- #suma\{X : b\(X\)\} = 2\.\n"
                r"         \^\n"
                r"s\(0\):2:6: missing '\.'\nc :- d\n      \^"
            ),
        ):
            tree.parse("a :- #suma{X : b(X)} = 2.\nc :- d")

    def test_parse_syntax_errors_can_be_disabled(self) -> None:
        """Test that raise_syntax_errors=False lets parse() succeed
        even with syntax errors in the source, leaving the usual
        error(Node)/missing(Node) facts for the caller to inspect or
        act on instead."""
        tree = AspenTree(default_language=clingo_lang, raise_syntax_errors=False)
        tree.parse("a :- b")
        self.assertTrue(any(f.match("missing", 1) for f in tree.facts))

    def test_transform_raise_syntax_error_lp_still_works_when_disabled(self) -> None:
        """Test that the older, explicit raise_syntax_error.lp
        transform-time mechanism remains usable by anyone who disables
        the automatic parse-time check - it derives the same
        exception from the same error(Node)/missing(Node) facts."""
        tree = AspenTree(default_language=clingo_lang, raise_syntax_errors=False)
        tree.parse("a :- b")
        with self.assertRaisesRegex(
            TransformError,
            r"s\(0\):1:6: missing '\.'\na :- b\n      \^",
        ):
            tree.transform(meta_files=[generic_util_path / "raise_syntax_error.lp"])

    def test_transform_meta_encoding_aspen_include(self) -> None:
        """Test that a user-authored meta-encoding can #include
        "@aspen/..." to reach aspen's own bundled ASP utility library,
        without needing to know where aspen itself is installed."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a(1,2).")
        meta_str = (
            '#include "@aspen/clingo/derived_predicates/named_child_index.lp".\n'
            '#include "@aspen/clingo/derived_predicates/symbol_signature.lp".\n'
            "aspen_symbol_signature_for(N) :- node(N).\n"
            'aspen(print(format("{0}", (Name, ())))) :- '
            "aspen_symbol_signature(N, (Name, Arity))."
        )
        with redirect_stdout(StringIO()) as buf:
            tree.transform(meta_string=meta_str)
            self.assertEqual(buf.getvalue(), "a\n")

    def test_transform_meta_encoding_file_with_aspen_include(self) -> None:
        """Test that the '@aspen/' convention also works from a
        meta-encoding file on disk (meta_files), including when it is
        itself #include-d (via a normal local, relative path) from a
        second user-authored file."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            helpers_path = tmp_path / "helpers.lp"
            helpers_path.write_text(
                '#include "@aspen/clingo/derived_predicates/named_child_index.lp".\n'
                '#include "@aspen/clingo/derived_predicates/symbol_signature.lp".\n'
            )
            main_path = tmp_path / "main.lp"
            main_path.write_text(
                '#include "./helpers.lp".\n'
                "aspen_symbol_signature_for(N) :- node(N).\n"
                'aspen(print(format("{0}", (Name, ())))) :- '
                "aspen_symbol_signature(N, (Name, Arity))."
            )
            tree = AspenTree(default_language=clingo_lang)
            tree.parse("a(1,2).")
            with redirect_stdout(StringIO()) as buf:
                tree.transform(meta_files=[main_path])
                self.assertEqual(buf.getvalue(), "a\n")

    def test_transform_clingo_symbol_signature(self) -> None:
        """Test that the bundled symbol_signature.lp of clingo computes
        the signatures of atoms and functions with and without
        arguments, both on its own and via include_all.lp."""
        for include in [
            "@aspen/clingo/derived_predicates/symbol_signature.lp",
            "@aspen/clingo/include_all.lp",
        ]:
            with self.subTest(include=include):
                tree = AspenTree(default_language=clingo_lang)
                tree.parse("a(X,f(Y)) :- b, c(1).")
                meta_str = (
                    f'#include "{include}".\n'
                    '#include "@aspen/clingo/derived_predicates/show_all.lp".\n'
                    'aspen(print(format("{}/{}", (Name, (@symbol_to_string(A), ())))))'
                    " :- aspen_symbol_signature(N, (Name, A)).\n"
                    "aspen_symbol_signature_for(N) :- node(N)."
                )
                with redirect_stdout(StringIO()) as buf:
                    tree.transform(meta_string=meta_str)
                self.assertListEqual(
                    sorted(buf.getvalue().splitlines()), ["a/2", "b/0", "c/1", "f/1"]
                )

    def test_transform_print(self) -> None:
        """Test that aspen(print(String)) symbols derived during
        transformation prints String to stdout."""
        tree = AspenTree(default_language=clingo_lang)
        with redirect_stdout(StringIO()) as buf:
            tree.transform(meta_string='aspen(print(format("Hello {}", ("World", ())))).')
            printed_text = buf.getvalue()
            self.assertEqual(printed_text, "Hello World\n")

    def test_transform_print_to_io(self) -> None:
        """Test that aspen(print(String)) symbols derived during
        transformation prints String to stdout."""
        tree = AspenTree(default_language=clingo_lang)
        with StringIO() as buf:
            tree.textio_symbols[Function("io", [])] = buf
            tree.transform(
                meta_string='aspen(print(format("Hello {}", ("World", ())), io)).'
            )
            printed_text = buf.getvalue()
            self.assertEqual(printed_text, "Hello World\n")

    def test_transform_print_to_source(self) -> None:
        """Test that if Source is a valid source symbol, then
        aspen(print(String, Source)) symbols derived during
        transformation append String to the given Source."""
        self.assert_transform_isomorphic(
            language=clingo_lang,
            sources=[""],
            meta_string='aspen(print("a.", s(0))).',
            expected_sources=["a.\n"],
        )

    def test_parser_logging(self) -> None:
        """Test that the actions of the tree-sitter parser and lexer are
        logged if the level of their logger is set to DEBUG, and not by
        default."""
        parser_logger = logging.getLogger(PARSER_LOGGER_NAME)
        self.assertFalse(parser_logger.isEnabledFor(logging.DEBUG))
        level = parser_logger.level
        self.addCleanup(parser_logger.setLevel, level)
        parser_logger.setLevel(logging.DEBUG)
        tree = AspenTree(default_language=clingo_lang)
        with self.assertLogs(PARSER_LOGGER_NAME, level=logging.DEBUG) as logs:
            tree.parse("a.")
        self.assertTrue(any("tree-sitter parser" in m for m in logs.output))
        self.assertTrue(any("tree-sitter lexer" in m for m in logs.output))

    def test_edit_logging(self) -> None:
        """Test that the order of the edits and the text of the sources
        before and after each edit are logged at the debug and info
        levels (which the tests do not enable by default)."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a :- b.")
        with self.assertLogs("aspen.tree", level=logging.DEBUG) as logs:
            tree.transform(meta_string='aspen(replace(node(N),"c")) :- leaf_text(N,"b").')
        messages = "\n".join(logs.output)
        self.assertIn("Topological ordering found for edit symbols", messages)
        self.assertIn("before applying edit: 'a :- b.'", messages)
        self.assertIn("after applying edit: 'a :- c.'", messages)

    def test_write_default_destination_prints_to_stdout(self) -> None:
        """Test that a source parsed with no destination (the
        default) is printed to stdout by write()."""
        tree = AspenTree(default_language=clingo_lang)
        tree.parse("a :- b.")
        with redirect_stdout(StringIO()) as buf:
            tree.write()
            self.assertEqual(buf.getvalue(), "a :- b.\n")

    def test_write_to_file_destination(self) -> None:
        """Test that a source parsed with a destination path has its
        text written there instead of printed."""
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "out.lp"
            tree = AspenTree(default_language=clingo_lang)
            tree.parse("a :- b.", destination=out_path)
            with redirect_stdout(StringIO()) as buf:
                tree.write()
                self.assertEqual(buf.getvalue(), "")
            self.assertEqual(out_path.read_text(), "a :- b.\n")

    def test_write_multiple_sources_in_parse_order(self) -> None:
        """Test that write() handles every source, in the order they
        were parsed, each according to its own destination."""
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "out.lp"
            tree = AspenTree(default_language=clingo_lang)
            tree.parse("a.", destination=out_path)
            tree.parse("b.")
            tree.parse("c.")
            with redirect_stdout(StringIO()) as buf:
                tree.write()
                self.assertEqual(buf.getvalue(), "b.\nc.\n")
            self.assertEqual(out_path.read_text(), "a.\n")

    def test_write_keeps_final_newline(self) -> None:
        """Test that write() adds no newline to text already ending
        with one, both when printing and when writing to a file."""
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "out.lp"
            tree = AspenTree(default_language=clingo_lang)
            tree.parse("a.\n", destination=out_path)
            tree.parse("b.\n\n")
            with redirect_stdout(StringIO()) as buf:
                tree.write()
                self.assertEqual(buf.getvalue(), "b.\n\n")
            self.assertEqual(out_path.read_text(), "a.\n")

    def test_write_keeps_line_endings(self) -> None:
        """Test that write() writes \\r\\n line endings as they are,
        also to streams translating newlines as text streams do on
        Windows, where text mode would turn them into \\r\\r\\n, and
        keeps the order of output written to stdout before."""
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "out.lp"
            tree = AspenTree(default_language=clingo_lang)
            tree.parse("a.\r\nb.\r\n", destination=out_path)
            tree.parse("c.\r\n")
            output = BytesIO()
            stdout = TextIOWrapper(output, encoding="utf-8", newline="\r\n")
            with redirect_stdout(stdout):
                print("x")
                tree.write()
            stdout.flush()
            self.assertEqual(output.getvalue(), b"x\r\nc.\r\n")
            self.assertEqual(out_path.read_bytes(), b"a.\r\nb.\r\n")

    def test_write_after_transform_writes_transformed_text(self) -> None:
        """Test that write() reflects a source's current, possibly
        transformed text, not its text at parse time."""
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "out.lp"
            tree = AspenTree(default_language=clingo_lang)
            tree.parse("a :- b.", destination=out_path)
            tree.transform(
                meta_files=[encoding_dir / "add_var.lp"],
                initial_program=("add_var_to_atoms", [String("X")]),
            )
            tree.write()
            self.assertEqual(out_path.read_text(), "a(X) :- b(X).\n")
