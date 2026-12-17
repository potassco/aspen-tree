"""
Test cases for main application functionality.
"""

import logging
import sys
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from aspen.__main__ import main
from aspen.cli import cmd_reify, cmd_transform
from aspen.tree import PARSER_LOGGER_NAME
from aspen.utils.log import TestCaseWithRedirectedLogs, configure_logging, get_logger
from aspen.utils.parser import get_parser


class TestMain(TestCaseWithRedirectedLogs):
    """
    Test cases for main application functionality.
    """

    def test_logger(self) -> None:
        """
        Test the logger.
        """
        sio = StringIO()
        configure_logging(sio, logging.INFO, True)
        log = get_logger("main")
        with self.assertLogs("main", level=logging.INFO):
            log.info("test123")

    def test_parser(self) -> None:
        """
        Test the parser.
        """
        parser = get_parser()
        ret = parser.parse_args(["--log", "info"])
        self.assertEqual(ret.log, logging.INFO)

    def test_parser_no_command(self) -> None:
        """Test that no subcommand leaves func unset, rather than
        argparse requiring one - main() checks for this itself."""
        parser = get_parser()
        ret = parser.parse_args([])
        self.assertFalse(hasattr(ret, "func"))

    def test_parser_reify_subcommand(self) -> None:
        """Test that the reify subcommand's arguments parse as
        expected, with their documented defaults."""
        parser = get_parser()
        ret = parser.parse_args(["reify", "foo.lp", "-l", "clingo"])
        self.assertEqual(ret.command, "reify")
        self.assertEqual(ret.source, ["foo.lp"])
        self.assertEqual(ret.language, "clingo")
        self.assertEqual(ret.encoding, "utf8")
        self.assertFalse(ret.allow_syntax_errors)
        self.assertIs(ret.func, cmd_reify)

    def test_parser_reify_allow_syntax_errors_flag(self) -> None:
        """Test that --allow-syntax-errors is available on reify too,
        since it's shared with transform via source arguments."""
        parser = get_parser()
        ret = parser.parse_args(
            ["reify", "foo.lp", "-l", "clingo", "--allow-syntax-errors"]
        )
        self.assertTrue(ret.allow_syntax_errors)

    def test_parser_unnamed_nodes(self) -> None:
        """Test the arguments choosing the unnamed nodes to reify, which
        both subcommands share."""
        parser = get_parser()
        ret = parser.parse_args(["transform", "foo.lp"])
        self.assertIsNone(ret.unnamed_nodes)
        self.assertEqual(ret.unnamed_node, [])
        ret = parser.parse_args(
            ["reify", "foo.lp", "--unnamed-nodes", "none", "--unnamed-node", ";"]
            + ["--unnamed-node", ","]
        )
        self.assertEqual(ret.unnamed_nodes, "none")
        self.assertEqual(ret.unnamed_node, [";", ","])
        self.assertFalse(ret.no_fields)
        ret = parser.parse_args(["transform", "foo.lp", "--no-fields"])
        self.assertTrue(ret.no_fields)

    def test_parser_reify_language_defaults_to_none(self) -> None:
        """Test that -l/--language is optional: with every source
        giving its own '@LANG', no default is required."""
        parser = get_parser()
        ret = parser.parse_args(["reify", "foo.lp@clingo"])
        self.assertIsNone(ret.language)
        self.assertEqual(ret.source, ["foo.lp@clingo"])

    def test_parser_reify_multiple_sources(self) -> None:
        """Test that reify accepts multiple source positionals."""
        parser = get_parser()
        ret = parser.parse_args(["reify", "foo.lp", "bar.lp", "-l", "clingo"])
        self.assertEqual(ret.source, ["foo.lp", "bar.lp"])

    def test_parser_reify_encoding_short_flag(self) -> None:
        """Test that -e is the short form of --encoding for reify."""
        parser = get_parser()
        ret = parser.parse_args(["reify", "foo.lp", "-l", "clingo", "-e", "utf16"])
        self.assertEqual(ret.encoding, "utf16")

    def test_parser_transform_subcommand(self) -> None:
        """Test that the transform subcommand's arguments - including
        the ones specific to it - parse as expected, using their
        short flags."""
        parser = get_parser()
        ret = parser.parse_args(
            [
                "transform",
                "foo.lp@clingo:foo.out.lp",
                "bar.lp:-",
                "-l",
                "clingo",
                "-e",
                "utf16",
                "-f",
                "a.lp",
                "-f",
                "b.lp",
                "-s",
                'aspen(print("hi")).',
                "-p",
                'my_program("X")',
                "-c",
                "-n 0 --stats",
                "--facts",
                "--allow-syntax-errors",
            ]
        )
        self.assertEqual(ret.command, "transform")
        self.assertEqual(ret.source, ["foo.lp@clingo:foo.out.lp", "bar.lp:-"])
        self.assertEqual(ret.encoding, "utf16")
        self.assertEqual(ret.meta_file, [Path("a.lp"), Path("b.lp")])
        self.assertEqual(ret.meta_string, ['aspen(print("hi")).'])
        self.assertEqual(ret.program, 'my_program("X")')
        self.assertEqual(ret.control_options, "-n 0 --stats")
        self.assertTrue(ret.facts)
        self.assertTrue(ret.allow_syntax_errors)
        self.assertIs(ret.func, cmd_transform)

    def test_parser_transform_facts_defaults_false(self) -> None:
        """Test that --facts defaults to off, i.e. the transformed
        source text is written out by default."""
        parser = get_parser()
        ret = parser.parse_args(["transform", "foo.lp", "-l", "clingo"])
        self.assertFalse(ret.facts)

    def test_main_reports_syntax_error_and_exits(self) -> None:
        """Test that a syntax error raised during parsing (the
        default) is reported on stderr like any other CLI error,
        not as a raw traceback."""
        out_buf = StringIO()
        err_buf = StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "in.lp"
            source_path.write_text("a :- b")
            with (
                patch.object(
                    sys, "argv", ["aspen", "reify", str(source_path), "-l", "clingo"]
                ),
                patch.object(sys, "stdout", out_buf),
                patch.object(sys, "stderr", err_buf),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("error:", err_buf.getvalue())
        self.assertIn("missing '.'", err_buf.getvalue())

    def test_main_runs_reify(self) -> None:
        """Test that main() dispatches to the reify command and
        prints its output."""
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "in.lp"
            source_path.write_text("a.")
            buf = StringIO()
            with (
                patch.object(
                    sys, "argv", ["aspen", "reify", str(source_path), "-l", "clingo"]
                ),
                patch.object(sys, "stdout", buf),
            ):
                main()
        self.assertIn('language(s(0),"clingo").', buf.getvalue())

    def test_main_no_command_shows_help_and_exits(self) -> None:
        """Test that running with no subcommand prints help and exits
        with a non-zero status, rather than silently doing nothing."""
        buf = StringIO()
        with patch.object(sys, "argv", ["aspen"]), patch.object(sys, "stdout", buf):
            with self.assertRaises(SystemExit) as ctx:
                main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("usage:", buf.getvalue())

    def test_main_reports_errors_and_exits(self) -> None:
        """Test that an error raised by the dispatched command (here:
        an unknown grammar) is reported on stderr, not as a raw
        traceback, and exits with a non-zero status."""
        out_buf = StringIO()
        err_buf = StringIO()
        with (
            patch.object(
                sys, "argv", ["aspen", "reify", "foo.lp", "-l", "no_such_grammar"]
            ),
            patch.object(sys, "stdout", out_buf),
            patch.object(sys, "stderr", err_buf),
        ):
            with self.assertRaises(SystemExit) as ctx:
                main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("error:", err_buf.getvalue())
        self.assertIn("tree_sitter_no_such_grammar", err_buf.getvalue())

    def test_main_reports_clingo_errors_and_exits(self) -> None:
        """Test that a meta-encoding clingo fails to ground is reported
        on stderr, not as a raw traceback, and exits with a non-zero
        status."""
        err_buf = StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "in.lp"
            source_path.write_text("a.")
            argv = ["aspen", "transform", str(source_path), "-l", "clingo"]
            with (
                patch.object(sys, "argv", argv + ["-s", "aspen(X) :- not a."]),
                patch.object(sys, "stdout", StringIO()),
                patch.object(sys, "stderr", err_buf),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("error: grounding stopped because of errors", err_buf.getvalue())
        self.assertNotIn("Traceback", err_buf.getvalue())

    def test_main_log_parser(self) -> None:
        """Test that the messages of the tree-sitter parser are only
        logged with --log-parser, and not with --log debug alone."""
        parser_logger = logging.getLogger(PARSER_LOGGER_NAME)
        level = parser_logger.level
        self.addCleanup(parser_logger.setLevel, level)
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "in.lp"
            source_path.write_text("a.")
            for options, expected in [([], False), (["--log-parser"], True)]:
                with self.subTest(options=options):
                    argv = ["aspen", "--log", "debug", *options]
                    argv += ["reify", str(source_path), "-l", "clingo"]
                    with (
                        patch.object(sys, "argv", argv),
                        patch.object(sys, "stdout", StringIO()),
                        self.assertLogs(level=logging.DEBUG) as logs,
                    ):
                        main()
                    logged = any("tree-sitter parser" in m for m in logs.output)
                    self.assertEqual(logged, expected)

    def test_main_reports_traceback_on_debug(self) -> None:
        """Test that with --log debug, an error raised by the
        dispatched command is reported with its traceback."""
        err_buf = StringIO()
        with (
            patch.object(
                sys,
                "argv",
                ["aspen", "--log", "debug", "reify", "foo.lp", "-l", "no_such_grammar"],
            ),
            patch.object(sys, "stdout", StringIO()),
            patch.object(sys, "stderr", err_buf),
        ):
            with self.assertRaises(SystemExit) as ctx:
                main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("Traceback (most recent call last):", err_buf.getvalue())
        self.assertIn("tree_sitter_no_such_grammar", err_buf.getvalue())
