"""Command line commands exposing AspenTree's reify and transform
functionality."""

import importlib
import os
import shlex
import sys
from argparse import Namespace
from pathlib import Path
from typing import Optional, Sequence, Union

import tree_sitter as ts
from clingo.symbol import Symbol, SymbolType, parse_term

from aspen.tree import AspenTree, ParseError, SourceInput, TransformError

__all__ = ["cmd_reify", "cmd_transform", "resolve_language"]


def resolve_language(name: str) -> ts.Language:
    """Load a tree-sitter Language by short name: "clingo" loads the
    installed tree_sitter_clingo package, and so on for any other
    installed tree-sitter grammar."""
    module_name = f"tree_sitter_{name}"
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise ValueError(
            f"Could not import grammar package '{module_name}' for language "
            f"'{name}'. Is it installed? (e.g. `pip install tree-sitter-{name}`)"
        ) from exc
    try:
        return ts.Language(module.language())
    except AttributeError as exc:
        raise ValueError(
            f"Module '{module_name}' does not expose a language() function, "
            "so it doesn't look like a tree-sitter grammar package."
        ) from exc


def _read_source(source_arg: str) -> SourceInput:
    """Turn a CLI source argument into something AspenTree.parse
    accepts: a real Path when possible, so that error messages can
    show the actual file name, or raw bytes when reading from stdin
    ("-"), where there is no file name to show."""
    if source_arg == "-":
        return sys.stdin.buffer.read()
    return Path(source_arg)


def _format_facts(facts: list[Symbol]) -> str:
    """Render facts as loadable ASP source, one fact per line."""
    return "\n".join(f"{fact}." for fact in facts)


def _parse_sources(
    tree: AspenTree, specs: Sequence[tuple[str, Optional[str], Optional[Path]]]
) -> list[Symbol]:
    """Parse each given (source, lang, dest) spec in order, returning
    their identifiers: a source's own language (its '@LANG' suffix)
    overrides the tree's default language when given, and its
    destination (its ':DEST' suffix) is recorded on the resulting
    Source for a later AspenTree.write() call. "-" (stdin) can only
    be given once, since the stream can only be read once."""
    if sum(1 for source, _, _ in specs if source == "-") > 1:
        raise ValueError("stdin ('-') can only be given as a source once.")
    return [
        tree.parse(
            _read_source(source),
            language=resolve_language(lang) if lang is not None else None,
            destination=dest,
        )
        for source, lang, dest in specs
    ]


def _is_drive_colon(spec: str, index: int) -> bool:
    """Whether the colon at index of spec belongs to the drive of a
    Windows path, as in C:\\a.lp or C:/a.lp, at the start of a source
    or of a destination."""
    return (
        index >= 1
        and spec[index - 1].isalpha()
        and (index == 1 or spec[index - 2] == ":")
        and spec[index + 1 : index + 2] in ("\\", "/")
    )


def _split_destination(spec: str, windows: bool) -> tuple[str, Optional[str]]:
    """Split a CLI source argument at the colon starting its ':DEST'
    suffix (if any), skipping the colons of Windows drives on
    Windows."""
    index = spec.find(":")
    while index != -1 and windows and _is_drive_colon(spec, index):
        index = spec.find(":", index + 1)
    if index == -1:
        return spec, None
    return spec[:index], spec[index + 1 :]


def _parse_source_spec(
    spec: str, *, allow_dest: bool, windows: bool = os.name == "nt"
) -> tuple[str, Optional[str], Optional[Path]]:
    """Parse a CLI source argument of the form SOURCE[@LANG][:DEST]:
    SOURCE is a path, or '-' for stdin; the optional '@LANG' suffix
    overrides the default language (-l/--language) for just this
    source; the optional ':DEST' suffix (only accepted when
    allow_dest, i.e. for transform) says where this source's
    transformed output goes - a path, or '-' (or omitted entirely)
    for stdout. '@LANG' must come before ':DEST', not after. On
    Windows, the colons of drives (as in C:\\a.lp) do not start a
    ':DEST' suffix."""
    pre, dest_str = _split_destination(spec, windows)
    if dest_str is not None and not allow_dest:
        raise ValueError(
            f"Invalid source '{spec}': a ':DEST' destination is not accepted "
            "here; only an optional '@LANG' suffix is allowed."
        )
    if dest_str is not None and "@" in dest_str:
        raise ValueError(
            f"Invalid source '{spec}': '@LANG' must come before ':DEST', not " "after it."
        )
    source, lang_sep, lang = pre.partition("@")
    dest = None if dest_str is None or dest_str == "-" else Path(dest_str)
    return source, (lang if lang_sep else None), dest


def _parse_control_options(options: Optional[str]) -> list[str]:
    """Split the '-c/--control-options' string into the individual
    tokens clingo.Control expects, the same way a shell would split a
    command line (so a value containing spaces can be quoted)."""
    return shlex.split(options) if options else []


def _parse_program(program_arg: str) -> tuple[str, tuple[Symbol, ...]]:
    """Parse a CLI program specifier such as "acid(42,d)" (or a bare
    name like "base") into the (name, args) pair AspenTree.transform
    expects, by parsing it as a clingo term and splitting it into its
    function name and arguments."""
    try:
        symbol = parse_term(program_arg)
    except RuntimeError as exc:
        raise ValueError(f"Invalid --program term '{program_arg}': {exc}") from exc
    if symbol.type is not SymbolType.Function:
        raise ValueError(
            f"Invalid --program term '{program_arg}': expected a program name "
            "optionally followed by arguments in parentheses, e.g. 'base' or "
            "'acid(42,d)'."
        )
    return symbol.name, tuple(symbol.arguments)


def _reify_unnamed(args: Namespace) -> Union[bool, list[str]]:
    """The reify_unnamed option of AspenTree given by the
    '--unnamed-nodes' and '--unnamed-node' arguments."""
    if args.unnamed_node:
        if args.unnamed_nodes == "all":
            raise ValueError(
                "--unnamed-node cannot be combined with '--unnamed-nodes all', "
                "which reifies all unnamed nodes."
            )
        return list(args.unnamed_node)
    return bool(args.unnamed_nodes != "none")


def cmd_reify(args: Namespace) -> None:
    """Run the `aspen reify` subcommand: parse one or more
    `SOURCE[@LANG]` sources and print their combined reified ASP fact
    representation to stdout."""
    default_language = resolve_language(args.language) if args.language else None
    tree = AspenTree(
        default_language=default_language,
        default_encoding=args.encoding,
        raise_syntax_errors=not args.allow_syntax_errors,
        reify_unnamed=_reify_unnamed(args),
        reify_fields=not args.no_fields,
    )
    specs = [_parse_source_spec(spec, allow_dest=False) for spec in args.source]
    _parse_sources(tree, specs)
    print(_format_facts(tree.facts))


def cmd_transform(args: Namespace) -> None:
    """Run the `aspen transform` subcommand: parse one or more
    `SOURCE[@LANG][:DEST]` sources, apply a transformation
    meta-encoding to them, and either write out each source's
    transformed text to its own DEST (the default, via
    AspenTree.write()) or print the combined fact base to stdout
    (--facts)."""
    if not args.meta_file and not args.meta_string:
        raise ValueError(
            "transform requires at least one of --meta-file or --meta-string."
        )
    specs = [_parse_source_spec(spec, allow_dest=True) for spec in args.source]
    if args.facts and any(dest is not None for _, _, dest in specs):
        raise ValueError(
            "transform does not accept a ':DEST' output destination on any "
            "source when --facts is given: the combined fact base is always "
            "printed to stdout."
        )
    default_language = resolve_language(args.language) if args.language else None
    tree = AspenTree(
        default_language=default_language,
        default_encoding=args.encoding,
        raise_syntax_errors=not args.allow_syntax_errors,
        reify_unnamed=_reify_unnamed(args),
        reify_fields=not args.no_fields,
    )
    _parse_sources(tree, specs)
    tree.transform(
        meta_files=args.meta_file,
        # the strings of all -s/--meta-string options, in order
        meta_string="\n".join(args.meta_string) if args.meta_string else None,
        initial_program=_parse_program(args.program),
        control_options=_parse_control_options(args.control_options),
        # the facts are only needed after the transformation if they
        # are printed
        skip_final_re_reify=not args.facts,
    )
    if args.facts:
        print(_format_facts(tree.facts))
        return
    tree.write()


# the broad except in main() relies on this to tell genuine usage
# errors apart from bugs - keep it in sync with what cmd_reify/
# cmd_transform (and what they call) can actually raise for bad input,
# which includes the RuntimeError clingo raises for meta-encodings that
# fail to parse or ground (after logging the reason)
CLI_ERRORS = (ValueError, OSError, RuntimeError, ParseError, TransformError)
