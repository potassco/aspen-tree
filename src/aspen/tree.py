"""Module defining the AspenTree class."""

import dataclasses
import logging
import sys
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from io import TextIOBase
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable, Generator, List, Literal, Optional, Sequence

import tree_sitter as ts
from clingo.control import Control
from clingo.script import enable_python
from clingo.solving import Model
from clingo.symbol import Function, Number, String, Symbol, SymbolType, Tuple_

import aspen
from aspen.messages import SPAN_EDIT_KINDS, NodeFormatter, cons_list_symb2py, is_span
from aspen.source import Source, StringEncoding, source_str
from aspen.utils.include_resolver import resolve_meta_encoding_file, rewrite_includes
from aspen.utils.log import get_clingo_logger, get_logger, get_ts_logger
from aspen.utils.tree_sitter_utils import (
    Change,
    calc_edit_range,
    calc_node_append_range,
    calc_node_prepend_range,
    edit_tree,
    format_syntax_error,
    get_path_of_node,
    get_tree_changes,
)

enable_python()

logger = get_logger(__name__)
clingo_logger = get_clingo_logger(logger)

# The messages of tree-sitter about each action of its parser and lexer
# are logged at level DEBUG by a separate logger, which only logs them
# if its level is set to DEBUG explicitly (e.g. via --log-parser), so
# that they do not clutter the debug output of aspen.
PARSER_LOGGER_NAME = "aspen.tree_sitter"
parser_logger = get_logger(PARSER_LOGGER_NAME)
parser_logger.setLevel(logging.INFO)
ts_logger = get_ts_logger(parser_logger)


def _set_parser_logger(parser: ts.Parser) -> None:
    """Set the logger of a tree-sitter parser before parsing.

    tree-sitter calls the logger for every action of the parser, which
    takes a significant share of the parsing time even if the messages
    are discarded, so it is only set if they are logged.
    """
    if parser_logger.isEnabledFor(logging.DEBUG):
        parser.logger = ts_logger
    else:
        del parser.logger


Id = int
Bytes = tuple[int, int]
StringName = str
RelatedNodes = tuple[
    Optional[Symbol],
    Optional[Symbol],
    Optional[Symbol],
    Optional[Symbol],
    Optional[Symbol],
]

SourceInput = bytes | str | Path

log_lvl_strs = {"debug", "info", "warning"}
log_lvl_str2int = {"debug": 10, "info": 20, "warning": 30}

base_program = ("base", ())

aspen_init_path = Path(aspen.__file__)
encoding_path = (aspen_init_path / ".." / "asp").resolve()
bundled_utils_path = encoding_path / "utils"
generic_util_path = bundled_utils_path / "generic"


class TransformError(Exception):
    """Exception raised when a transformation meta-encoding derives an
    error."""


class ParseError(Exception):
    """Exception raised when a source has syntax errors, when it is
    parsed, or after the edits of a transformation."""


def id_counter(start: int = 0, step: int = 1) -> Generator[Symbol, None, None]:
    """Simple infinite generator that yields clingo Numbers, starting
    from start, with increment given by step."""
    n = start
    while True:
        yield Number(n)
        n += step


class AspenTree:  # pylint: disable=too-many-instance-attributes
    """A tree that wraps a tree-sitter tree and it's representation as
    a set ASP facts.

    The class further defined various transformation operations on
    both representations, and syncs the two in case of
    changes. Transformations to the tree-sitter tree can be made via
    the wrapped tree's API, while trasformations on the ASP fact
    reperesentation can be defined via a logic program, which deriving
    special transformation predicates in it's answer sets with the
    fact representation of the tree as input.

    """

    def __init__(
        self,
        default_language: Optional[ts.Language] = None,
        default_encoding: StringEncoding = "utf8",
        id_generator: Optional[Generator[Symbol, None, None]] = None,
        textio_symbols: Optional[dict[Symbol, TextIOBase]] = None,
        raise_syntax_errors: bool = True,
    ):
        self.sources: dict[Symbol, Source] = {}
        self.default_language = default_language
        self.default_encoding = default_encoding
        self.raise_syntax_errors = raise_syntax_errors
        self._facts: List[Symbol] = []
        self._facts_outdated = False
        self.next_transform_program: Optional[tuple[str, Sequence[Symbol]]] = None
        self.textio_symbols = {} if textio_symbols is None else textio_symbols
        self._id_generator = id_counter() if id_generator is None else id_generator
        self._node_id2source_path: dict[Symbol, Symbol] = {}
        self._pending_source_changes: dict[Symbol, list[Change]] = {}
        self._skip_final_re_reify = False
        # the sources as they were at the start of the current
        # transformation step, for templates inserting original text
        self._original_sources: dict[Symbol, Source] = {}
        self._formatter = NodeFormatter(self._locate_node, self._locate_original_node)

    @property
    def facts(self) -> List[Symbol]:
        """The fact representation of the sources.

        If re-reification was skipped after the last step of a
        transformation (see the skip_final_re_reify option of
        transform()), the sources are reified anew on first access.
        """
        if self._facts_outdated:
            logger.info("Reifying all sources, as their facts are outdated.")
            self._node_id2source_path = {}
            self._facts = []
            for source in self.sources.values():
                self._facts.extend(self._reify_source(source))
            self._facts_outdated = False
        return self._facts

    @facts.setter
    def facts(self, facts: List[Symbol]) -> None:
        self._facts = facts
        self._facts_outdated = False

    def _path_symb2py(self, path_symb: Symbol) -> list[int]:
        """Convert path expression from symbolic to list form."""
        try:
            indices = cons_list_symb2py(path_symb)
        except ValueError as exc:
            raise ValueError(f"Malformed path symbol: {path_symb}.") from exc
        if any(idx.type != SymbolType.Number for idx in indices):
            raise ValueError(f"Malformed path symbol: {path_symb}.")
        return [idx.number for idx in indices]

    def _node2path_symb(self, node: ts.Node) -> Symbol:
        """Given a tree-sitter node, calculate the corresponding path symbol."""
        path = get_path_of_node(node)
        path_symb = Tuple_([])
        for idx in path:
            path_symb = Tuple_([Number(idx), path_symb])
        return path_symb

    def _source_path_symb2ts(
        self,
        source_path_symb: Symbol,
        sources: Optional[dict[Symbol, Source]] = None,
    ) -> tuple[Source, ts.Node]:
        """Retrieve tree-sitter node from node identifier symbol, from
        the given sources (by default, the current ones)."""
        source_symb, path_symb = (
            source_path_symb.arguments[0],
            source_path_symb.arguments[1],
        )
        logger.debug(
            "Retrieving node from tree of source %s at path %s.", source_symb, path_symb
        )
        path_list = self._path_symb2py(path_symb)
        if sources is None:
            sources = self.sources
        try:
            source = sources[source_symb]
        except KeyError as exc:
            raise ValueError(f"Unknown source symbol: {source_symb}.") from exc
        tree = source.tree
        node = tree.root_node
        for idx in path_list:
            try:
                tmp_node = node.child(idx)
                if tmp_node is None:  # nocoverage
                    raise ValueError(f"No node found in tree at path: {path_symb}.")
            except IndexError as exc:
                raise ValueError(f"No node found in tree at path: {path_symb}.") from exc
            node = tmp_node
        return source, node

    def _locate_node(self, node_symb: Symbol) -> Optional[tuple[Source, ts.Node]]:
        """Retrieve source and tree-sitter node of a node(Id) symbol,
        or None if it is not the identifier of a node."""
        source_path = self._node_id2source_path.get(node_symb)
        if source_path is None:
            return None
        return self._source_path_symb2ts(source_path)

    def _locate_original_node(
        self, node_symb: Symbol
    ) -> Optional[tuple[Source, ts.Node]]:
        """Like _locate_node, but retrieves the node from the sources
        as they were at the start of the current transformation step."""
        source_path = self._node_id2source_path.get(node_symb)
        if source_path is None:
            return None
        return self._source_path_symb2ts(source_path, self._original_sources)

    def parse(
        self,
        /,
        source: SourceInput,
        *,
        language: Optional[ts.Language] = None,
        encoding: Optional[StringEncoding] = None,
        included_ranges: Optional[Sequence[ts.Range]] = None,
        identifier: Optional[Symbol] = None,
        destination: Optional[Path] = None,
    ) -> Symbol:
        """Parse input strings, and generate fact representation.

        destination associates this source with where its text
        should be written by a later call to write(): a path, or
        None (the default) for stdout.
        """
        language = language if language is not None else self.default_language
        if language is None:
            raise ValueError("No language specified, and no default language is set.")
        encoding = encoding if encoding is not None else self.default_encoding
        parser = ts.Parser(language, included_ranges=included_ranges)
        path: Optional[Path] = None
        if isinstance(source, bytes):
            source_bytes = source
        elif isinstance(source, str):
            source_bytes = bytes(source, encoding)
        elif isinstance(source, Path):
            path = source.resolve()
            if not path.is_file():  # nocoverage
                raise IOError(f"File {path} not found.")
            source_bytes = path.read_bytes()
        else:  # nocoverage
            raise TypeError(
                f"Argument 'source' must be of type {SourceInput}, got: {type(source)}."
            )
        if identifier is None:
            identifier = Function("s", [Number(len(self.sources))])
        if logger.isEnabledFor(logging.INFO):
            logger.info(
                "Assigning identifier %s to new source with contents: '%s'",
                identifier,
                source_bytes.decode(encoding).replace("\n", "\\n"),
            )
            logger.info(
                "Parsing source %s with language set to %s and encoding set to %s.",
                identifier,
                language.name,
                encoding,
            )
        _set_parser_logger(parser)
        tree = parser.parse(source_bytes, encoding=encoding)
        processed_source = Source(
            identifier, source_bytes, path, encoding, parser, tree, destination
        )
        self.sources[identifier] = processed_source
        self.facts.extend(self._reify_source(processed_source))
        return identifier

    def _reify_source(self, source: Source) -> list[Symbol]:
        """Reify the current parse tree of a source, along with its path."""
        facts = self._reify_ts_tree(source.tree, source)
        if source.path is not None:
            facts.append(Function("source_path", [source.id, String(str(source.path))]))
        return facts

    def write(self) -> None:
        """Write every source's current text to its associated
        destination, in the order they were parsed: a source with no
        destination (the default) is printed to stdout. A newline is
        added to text not ending with one.

        The text is written as is, without translating newlines (in
        text mode, Python would write the \\r\\n line endings of a source
        as \\r\\r\\n on Windows): files are written in the encoding of
        the source, and stdout is written to via its binary buffer, if
        it has one."""
        for source in self.sources.values():
            text = source.source_bytes.decode(source.encoding)
            if not text.endswith("\n"):
                text += "\n"
            if source.destination is not None:
                source.destination.write_bytes(text.encode(source.encoding))
                continue
            buffer = getattr(sys.stdout, "buffer", None)
            if buffer is None:
                sys.stdout.write(text)
            else:
                sys.stdout.flush()
                buffer.write(text.encode(sys.stdout.encoding or "utf-8"))
                buffer.flush()

    def _reify_node_attrs(
        self, node: ts.Node, node_id: Symbol, encoding: StringEncoding
    ) -> list[Symbol]:
        """Reify a tree-sitter node and it's attributes into a (set of) fact(s)."""
        facts: list[Symbol] = []
        facts.append(Function("node", [node_id]))
        # we don't reify the type of error nodes as we mark them via
        # error(Node), making the fact type(Node, "ERROR") redundant.
        if node.is_named and not node.is_error:
            facts.append(Function("type", [node_id, String(node.type)]))
        if node.is_error:
            facts.append(Function("error", [node_id]))
        if node.is_missing:
            facts.append(Function("missing", [node_id]))
        if node.is_extra:  # nocoverage
            facts.append(Function("extra", [node_id]))
        if node.child_count == 0 and node.text is not None and node.parent is not None:
            facts.append(
                Function(
                    "leaf_text",
                    [node_id, String(node.text.decode(encoding))],
                )
            )
        return facts

    def _reify_ts_subtree(
        self,
        subtree_root_node: ts.Node,
        source: Source,
        edited: bool = False,
    ) -> list[Symbol]:
        """Reify tree-sitter subtree with input root node into a list of facts.

        The first element of this list is guarenteed to be the node/1
        fact corresponding to the root of the subtree.

        Collects any ERROR/MISSING nodes found while walking the
        subtree, and - when self.raise_syntax_errors is set (the
        default) - raises a ParseError for them immediately after
        reification, rather than waiting for a transformation to
        query for them (see _raise_syntax_errors for edited).
        """
        subtree_root_id = next(self._id_generator)
        stack: list[tuple[Symbol, ts.Node]] = [(subtree_root_id, subtree_root_node)]
        facts: list[Symbol] = []
        syntax_error_nodes: list[ts.Node] = []
        while len(stack) > 0:
            parent_id, parent = stack.pop()
            facts.extend(self._reify_node_attrs(parent, parent_id, source.encoding))
            if parent.is_error or parent.is_missing:
                syntax_error_nodes.append(parent)
            prev_child_id: Optional[Symbol] = None
            for idx, child in enumerate(parent.children):
                child_id = next(self._id_generator)
                if idx != 0:
                    facts.append(
                        Function(
                            "next_sibling", [prev_child_id, child_id]  # type: ignore
                        )
                    )
                facts.append(Function("child", [parent_id, child_id]))
                field_name = parent.field_name_for_child(idx)
                if field_name is not None:
                    facts.append(Function("field", [child_id, String(field_name)]))
                prev_child_id = child_id
                stack.append((child_id, child))
        if self.raise_syntax_errors and syntax_error_nodes:
            self._raise_syntax_errors(source, syntax_error_nodes, edited)
        return facts

    def _raise_syntax_errors(
        self,
        source: Source,
        syntax_error_nodes: list[ts.Node],
        edited: bool,
    ) -> None:
        """Raise a ParseError describing the given ERROR/MISSING nodes
        of a source, sorted by position, stating that they were
        introduced by the edits of a transformation if edited is set."""
        language = source.parser.language
        assert language is not None
        syntax_error_nodes.sort(
            key=lambda node: (node.start_point.row, node.start_point.column)
        )
        source_name = source_str(source)
        messages = [
            format_syntax_error(
                node, source.source_bytes, source.encoding, language, source_name
            )
            for node in syntax_error_nodes
        ]
        if edited:
            messages.insert(
                0, "The edits of the transformation introduced syntax errors:"
            )
        raise ParseError("\n".join(messages))

    def _check_syntax_errors(self, source: Source) -> None:
        """Raise a ParseError if the current parse tree of the
        source contains ERROR/MISSING nodes, and raise_syntax_errors
        is set. Only descends into subtrees containing errors."""
        if not self.raise_syntax_errors:
            return
        syntax_error_nodes: list[ts.Node] = []
        stack = [source.tree.root_node]
        while stack:
            node = stack.pop()
            if node.is_error or node.is_missing:
                syntax_error_nodes.append(node)
            if node.has_error:
                stack.extend(node.children)
        if syntax_error_nodes:
            self._raise_syntax_errors(source, syntax_error_nodes, edited=True)

    def _reify_ts_tree(self, tree: ts.Tree, source: Source) -> list[Symbol]:
        """Reify tree-sitter tree into a set of facts."""
        logger.info("Reifying parse tree of source %s.", source.id)
        facts: list[Symbol] = []
        root_node = tree.root_node
        if source.parser.language is None:  # nocoverage
            raise ValueError(f"Parser of source should not be None: {source}.")
        lang_name = source.parser.language.name
        if lang_name is None:  # nocoverage
            raise ValueError(f"Language of parser of source cannot be None: {source}.")
        lang_fact = Function(
            "language",
            [
                source.id,
                String(source.parser.language.name),  # type: ignore
            ],
        )
        facts.append(lang_fact)
        tree_facts = self._reify_ts_subtree(root_node, source)
        root_id = tree_facts[0].arguments[0]
        facts.append(Function("source_root", [source.id, root_id]))
        facts.extend(tree_facts)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "Resulting facts from reifying source %s: %s",
                source.id,
                " ".join([str(s) + "." for s in facts]),
            )
        return facts

    def transform(
        self,
        *,
        meta_files: Optional[Sequence[Path]] = None,
        meta_string: Optional[str] = None,
        initial_program: tuple[str, Sequence[Symbol]] = ("base", ()),
        control_options: Optional[Sequence[str]] = None,
        skip_final_re_reify: bool = False,
    ) -> None:
        """Transform fact base via a meta-encoding.

        If skip_final_re_reify is set, the sources edited in the last
        step of the transformation (the one not deriving
        aspen(next_program(...))) are re-parsed, but not re-reified,
        which saves time when the resulting facts are not needed.
        Syntax errors introduced by the edits are still detected. If
        the facts are accessed afterwards, all sources are reified
        anew.
        """
        self._skip_final_re_reify = skip_final_re_reify
        options = control_options if control_options is not None else []
        if meta_files is not None:  # nocoverage
            for f in meta_files:
                if not f.is_file():
                    raise IOError(f"File {f} not found.")
        base_encodings = [encoding_path / "transform" / "all.lp"]
        self.next_transform_program = initial_program
        parts: Sequence[tuple[str, Sequence[Symbol]]]
        with TemporaryDirectory() as cache_dir:
            cache_root = Path(cache_dir)
            resolved_meta_files = [
                resolve_meta_encoding_file(f, cache_root, bundled_utils_path)
                for f in (meta_files or [])
            ]
            resolved_base_encodings = [
                resolve_meta_encoding_file(f, cache_root, bundled_utils_path)
                for f in base_encodings
            ]
            encoding_files = [str(p) for p in resolved_meta_files] + [
                str(p) for p in resolved_base_encodings
            ]
            resolved_meta_string = (
                rewrite_includes(meta_string, bundled_utils_path)
                if meta_string is not None
                else None
            )
            while self.next_transform_program is not None:
                logger.debug("Initializing clingo.Control with options %s.", options)
                control = Control(arguments=options, logger=clingo_logger)
                parts = (
                    [base_program]
                    if self.next_transform_program == base_program
                    else [base_program, self.next_transform_program]
                )
                logger.info(
                    (
                        "Grounding and solving program parts "
                        "%s of transformation meta-encoding files %s and string '%s'."
                    ),
                    parts,
                    encoding_files,
                    meta_string,
                )
                for fi in encoding_files:
                    control.load(fi)
                if resolved_meta_string is not None:
                    control.add(resolved_meta_string)
                with control.backend() as backend:
                    for fact in self.facts:
                        atom = backend.add_atom(fact)
                        backend.add_rule([atom])
                control.ground(parts=parts)
                self.next_transform_program = None
                control.solve(on_model=self._on_transform_model)
                if self._pending_source_changes:
                    self._re_reify_changed_subtrees(self._pending_source_changes, control)
                    self._pending_source_changes = {}

    def _on_transform_model(  # pylint: disable=too-many-branches,too-many-statements
        self, model: Model
    ) -> Literal[False]:
        """Model callback for transformation. Returns False as we only
        expect one model."""
        if logger.isEnabledFor(logging.DEBUG):  # nocoverage
            logger.debug(
                ("Found stable model with shown atoms: %s"),
                " ".join([str(s) + "." for s in model.symbols(shown=True)]),
            )
        # copying a tree is cheap, as the copy shares its nodes with
        # the original until either is edited
        self._original_sources = {
            symb: dataclasses.replace(source, tree=source.tree.copy())
            for symb, source in self.sources.items()
        }
        edit_symbols: list[Symbol] = []
        next_transform_symbols: list[Symbol] = []
        deps: defaultdict[Symbol, list[Symbol]] = defaultdict(list)
        error_msgs: list[str] = []
        edited_sources: set[Symbol] = set()

        def _emit_log(
            symb: Symbol, log_level_symb: Symbol, loc_prefix: str, text: str
        ) -> None:
            if (
                log_level_symb.type == SymbolType.String
                and log_level_symb.string in log_lvl_strs
            ):
                log_lvl_str = log_level_symb.string
                log_lvl = log_lvl_str2int[log_lvl_str]
            else:  # nocoverage
                raise ValueError(
                    f"Level of log symbol {symb} must be" f" one of {log_lvl_strs}."
                )
            log_msg = f"{loc_prefix}{text}"
            logger.debug(
                "Log level and text of symbol after processing: %s, %s", log_lvl, log_msg
            )
            logger.log(log_lvl, log_msg)

        def _process_log_no_loc(symb: Symbol) -> None:
            logger.debug("Processing log symbol %s.", symb)
            log_level_symb, text_symb = symb.arguments
            _emit_log(
                symb, log_level_symb, " ", self._formatter.template_symb2str(text_symb)
            )

        def _process_log_with_loc(symb: Symbol) -> None:
            logger.debug("Processing log symbol %s.", symb)
            node_symb, log_level_symb, text_symb = symb.arguments
            text = self._formatter.template_symb2str(text_symb)
            _emit_log(
                symb, log_level_symb, "", self._formatter.node_message(node_symb, text)
            )

        def _print_direct(symb: Symbol) -> None:
            logger.info("Processing print symbol %s.", symb)
            print(self._formatter.template_symb2str(symb.arguments[0]))

        def _print_to_target(symb: Symbol) -> None:
            logger.info("Processing print symbol %s.", symb)
            text = self._formatter.template_symb2str(symb.arguments[0])
            textio_symb = symb.arguments[1]
            try:
                source = self.sources[textio_symb]
                encoding = source.encoding
                bytes_to_add = text.encode(encoding=encoding) + "\n".encode(encoding)
                root = source.tree.root_node
                end_byte, end_point = root.end_byte, root.end_point
                edit_range = calc_edit_range(
                    start_byte=end_byte,
                    old_end_byte=end_byte,
                    start_point=end_point,
                    old_end_point=end_point,
                    replacement=bytes_to_add,
                )
                logger.info("Source before printing to it: %s", source.source_bytes)
                source.source_bytes = edit_tree(
                    source.tree,
                    edit_range,
                    bytes_to_add,
                    source.source_bytes,
                )
                logger.info("Source after printing to it: %s", source.source_bytes)
                edited_sources.add(textio_symb)
            except KeyError:
                try:
                    textio = self.textio_symbols[textio_symb]
                    print(text, file=textio)
                except KeyError as e:  # nocoverage
                    msg = (
                        f"Error processing print symbol {symb}: "
                        f"second argument {textio_symb} does not "
                        "correspond to any source or textio symbol "
                        "associated with AspenTree instance."
                    )
                    raise KeyError(msg) from e

        def _process_exception_no_loc(symb: Symbol) -> None:
            logger.debug("Processing exception symbol %s.", symb)
            error_msgs.append(self._formatter.template_symb2str(symb.arguments[0]))

        def _process_exception_with_loc(symb: Symbol) -> None:
            logger.debug("Processing exception symbol %s.", symb)
            node_symb, text_symb = symb.arguments
            text = self._formatter.template_symb2str(text_symb)
            error_msgs.append(self._formatter.node_message(node_symb, text))

        # Logs, prints and exceptions may refer to nodes, so they are
        # processed (in order) after the paths of all nodes are recorded.
        deferred: list[tuple[Callable[[Symbol], None], Symbol]] = []
        for symb in model.symbols(terms=True):
            # accessing the attributes of a symbol is costly (relatively
            # speaking), so each is accessed once
            if (
                symb.type != SymbolType.Function
                or not symb.positive
                or symb.name != "aspen"
            ):  # nocoverage
                continue
            symb_args = symb.arguments
            if len(symb_args) != 1:  # nocoverage
                continue
            arg = symb_args[0]
            if arg.type != SymbolType.Function or not arg.positive:  # nocoverage
                continue
            arg_name = arg.name
            arg_args = arg.arguments
            arg_arity = len(arg_args)
            if arg_arity == 2 and arg_name in ("replace", "append", "prepend"):
                edit_symbols.append(arg)
            elif arg_arity == 2 and arg_name == "comes_before":
                deps[arg_args[1]].append(arg_args[0])
            elif arg_arity == 2 and arg_name == "next_program":
                next_transform_symbols.append(arg)
            elif arg_arity == 2 and arg_name == "log":
                deferred.append((_process_log_no_loc, arg))
            elif arg_arity == 3 and arg_name == "log":
                deferred.append((_process_log_with_loc, arg))
            elif arg_arity == 1 and arg_name == "print":
                deferred.append((_print_direct, arg))
            elif arg_arity == 2 and arg_name == "print":
                deferred.append((_print_to_target, arg))
            elif arg_arity == 1 and arg_name == "exception":
                deferred.append((_process_exception_no_loc, arg))
            elif arg_arity == 2 and arg_name == "exception":
                deferred.append((_process_exception_with_loc, arg))
            elif arg_arity == 2 and arg_name == "return":
                query = arg_args[0]
                if query.match("path_of_node", 1):
                    node_symb = Function("node", query.arguments)
                    self._node_id2source_path[node_symb] = arg_args[1]
        for action, symb in deferred:
            action(symb)
        if len(next_transform_symbols) > 1:
            raise ValueError(
                (
                    "Multiple next_program-s defined, expected one: "
                    f"{next_transform_symbols}."
                )
            )
        if len(next_transform_symbols) > 0:
            next_symb = next_transform_symbols[0]
            if (
                next_symb.arguments[0].type != SymbolType.String
                or next_symb.arguments[1].type != SymbolType.Function
                or next_symb.arguments[1].name != ""
            ):
                raise ValueError(
                    "First argument of next_program must be a string, "
                    f"second must be a tuple, found: {next_symb}."
                )
            prog_name = next_symb.arguments[0].string
            prog_params = next_symb.arguments[1].arguments
            logger.info(
                "Setting next transformation program to (%s, %s)",
                prog_name,
                [str(s) for s in prog_params],
            )
            self.next_transform_program = (prog_name, prog_params)

        if len(error_msgs) > 0:
            raise TransformError("\n".join(error_msgs))

        sorted_edit_symbols = self._topological_sort_edits(edit_symbols, deps)
        edited_sources.update(self._edit_sources_from_symbs(sorted_edit_symbols))
        if self._skip_final_re_reify and self.next_transform_program is None:
            self._reparse_sources(edited_sources, compute_changes=False)
            for source_symb in edited_sources:
                self._check_syntax_errors(self.sources[source_symb])
            if edited_sources:
                self._facts_outdated = True
        else:
            self._pending_source_changes = self._reparse_sources(edited_sources)
        return False

    def _topological_sort_edits(
        self, edit_symbols: Sequence[Symbol], deps: dict[Symbol, List[Symbol]]
    ) -> Sequence[Symbol]:
        """Toplogically sort edits, so they are processed in correct
        order. We edit (children of) replacement nodes before the
        target node of any given derived edit fact.

        """
        self._check_edits(edit_symbols)
        for s in edit_symbols:
            if s not in deps.keys():
                deps[s] = []
        tsorter = TopologicalSorter(deps)
        try:
            edit_symbols = list(tsorter.static_order())
        except CycleError as exc:
            # each edit of the cycle must be applied before the next one
            cycle_str = "\nwhich must be applied before\n".join(
                self._formatter.node_message(
                    edit.arguments[0], self._formatter.describe_edit(edit)
                )
                for edit in exc.args[1]
            )
            msg = (
                "Transformation edits define cyclic dependencies. "
                f"One such cycle:\n{cycle_str}"
            )
            raise ValueError(msg) from exc
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "Topological ordering found for edit symbols: %s",
                " -> ".join([str(s) for s in edit_symbols]),
            )
        return edit_symbols

    def _check_edits(self, edit_symbols: Sequence[Symbol]) -> None:
        """Check that the edits are applicable together, raising a
        ValueError describing every problem otherwise: each node may
        have at most one edit of each kind (where a replacement of a
        span counts as one of each of its nodes), and a node in a
        replaced span may only be prepended to if it is the first
        one, and appended to if it is the last one."""
        targets: dict[Symbol, list[ts.Node]] = {}
        for edit in edit_symbols:
            target = edit.arguments[0]
            if is_span(target) and edit.name not in SPAN_EDIT_KINDS:
                raise ValueError(
                    f"Error processing edit symbol {edit}: only replace edits "
                    "(and delete) may have a span as target."
                )
            if not target.match("node", 1) and not is_span(target):
                raise ValueError(
                    f"Error processing edit symbol {edit}. "
                    f"Symbol {target} is not a valid node symbol; "
                    "perhaps you forgot to wrap it in node(...)?"
                )
            targets[target] = self._formatter.locate_target(target)[1]
        # the edits of each kind of each node, by the node
        node_edits: defaultdict[tuple[ts.Node, str], list[Symbol]] = defaultdict(list)
        for edit in edit_symbols:
            for node in targets[edit.arguments[0]]:
                node_edits[(node, edit.name)].append(edit)
        conflicts = {frozenset(edits) for edits in node_edits.values() if len(edits) > 1}
        messages = [self._conflict_message(edits) for edits in conflicts]
        for edit in edit_symbols:
            if edit.name == "replace":
                continue
            node = targets[edit.arguments[0]][0]
            for replace in node_edits.get((node, "replace"), []):
                replaced = targets[replace.arguments[0]]
                end = replaced[0] if edit.name == "prepend" else replaced[-1]
                if node != end:
                    messages.append(
                        (
                            self._formatter.node_position(edit.arguments[0]),
                            self._formatter.node_message(
                                edit.arguments[0],
                                f"Cannot {edit.name} to a node inside the "
                                f"replaced span {replace.arguments[0]}, only "
                                "to its first node (prepend) or last node "
                                f"(append): {self._formatter.describe_edit(edit)}.",
                            ),
                        )
                    )
        if messages:
            raise ValueError("\n".join(message for _, message in sorted(messages)))

    def _conflict_message(self, edits: frozenset[Symbol]) -> tuple[tuple[str, int], str]:
        """Message describing edits of the same kind of a node, with a
        key to sort it by position."""
        kind = next(iter(edits)).name
        targets = sorted(
            {edit.arguments[0] for edit in edits}, key=self._formatter.node_position
        )
        position = self._formatter.node_position(targets[0])
        if len(targets) == 1:
            descriptions = sorted(self._formatter.describe_edit(e) for e in edits)
            return position, self._formatter.node_message(
                targets[0],
                f"Multiple {kind} edits defined for node, expected at most one: "
                + "; ".join(descriptions)
                + ".",
            )
        located = sorted(
            (self._formatter.node_position(e.arguments[0]), str(e), e) for e in edits
        )
        return position, "\n".join(
            [f"{kind.capitalize()} edits of overlapping nodes, expected at most one:"]
            + [
                self._formatter.node_message(
                    e.arguments[0], self._formatter.describe_edit(e)
                )
                for _, _, e in located
            ]
        )

    def _edit_sources_from_symbs(self, edit_symbols: Sequence[Symbol]) -> set[Symbol]:
        """Apply edits to tree according to operations given in
        edit_symbols, and return dictionary who's keys are source
        symbols that have been edited, and the values are a set of
        additional changed ranges that will not (necessarily) be
        detected by tree-sitter when re-parsing after the edit.

        The edited symbols must first be sorted via
        _topological_sort_edits.

        """
        edited_sources: set[Symbol] = set()
        for symb in edit_symbols:
            logger.info("Processing edit symbol: %s.", symb)
            template_symb = symb.arguments[1]
            target_source, target_nodes = self._formatter.locate_target(symb.arguments[0])
            insert_text = self._formatter.template_symb2str(template_symb)
            logger.debug("Evaluted template of edit symbol: '%s'", insert_text)
            insert_bytes = bytes(insert_text, target_source.encoding)
            if logger.isEnabledFor(logging.INFO):
                logger.info(
                    "Text of source %s before applying edit: '%s'",
                    target_source.id,
                    str(
                        target_source.source_bytes, encoding=target_source.encoding
                    ).replace("\n", "\\n"),
                )
            first, last = target_nodes[0], target_nodes[-1]
            if symb.match("replace", 2):
                edit_range = calc_edit_range(
                    first.start_byte,
                    last.end_byte,
                    first.start_point,
                    last.end_point,
                    insert_bytes,
                )
            elif symb.match("append", 2):
                edit_range = calc_node_append_range(last, insert_bytes)
            elif symb.match("prepend", 2):
                edit_range = calc_node_prepend_range(first, insert_bytes)
            else:  # nocoverage
                raise RuntimeError("Code should be unreachable.")
            target_source.source_bytes = edit_tree(
                target_source.tree,
                edit_range,
                insert_bytes,
                target_source.source_bytes,
            )
            if logger.isEnabledFor(logging.INFO):
                logger.info(
                    "Text of source %s after applying edit: '%s'",
                    target_source.id,
                    str(
                        target_source.source_bytes, encoding=target_source.encoding
                    ).replace("\n", "\\n"),
                )
            edited_sources.add(target_source.id)
        return edited_sources

    def _reparse_sources(
        self, edited_sources: set[Symbol], compute_changes: bool = True
    ) -> dict[Symbol, list[Change]]:
        """Re-parse sources that have been edited, and return the
        changes found for each, to be re-reified by the caller (if
        compute_changes is set, otherwise no changes are returned).
        """
        source_changes: dict[Symbol, list[Change]] = {}
        for source_symb in edited_sources:
            try:
                source = self.sources[source_symb]
            except KeyError as exc:  # nocoverage
                raise ValueError(f"Unknown source symbol: {source_symb}.") from exc
            logger.info("Reparsing source %s after edit.", source_symb)
            old_tree = source.tree
            _set_parser_logger(source.parser)
            new_tree = source.parser.parse(
                source.source_bytes, old_tree, encoding=source.encoding
            )
            source.tree = new_tree
            if compute_changes:
                source_changes[source_symb] = get_tree_changes(old_tree, new_tree)
        return source_changes

    def _log_change(self, change: Change) -> None:  # nocoverage
        """Log change that was detected in parse tree after re-parsing via tree-sitter."""
        old_range: tuple[Optional[ts.Point], Optional[ts.Point]]
        new_range: tuple[Optional[ts.Point], Optional[ts.Point]]
        old_siblings, new_siblings = change
        if len(old_siblings) > 0:
            old_range = (
                old_siblings[0].start_point,
                old_siblings[-1].end_point,
            )
        else:
            old_range = (None, None)
        if len(new_siblings) > 0:
            new_range = (
                new_siblings[0].start_point,
                new_siblings[-1].end_point,
            )
        else:
            new_range = (None, None)
        logger.debug(
            (
                "Processing change of siblings %s in old tree that changed "
                "into siblings %s in new tree, spanning range: %s, %s in "
                "old tree and %s, %s in new tree."
            ),
            old_siblings,
            new_siblings,
            old_range[0],
            old_range[1],
            new_range[0],
            new_range[1],
        )

    def _re_reify_changed_subtrees(
        self,
        source_changes: dict[Symbol, list[Change]],
        control: Control,
    ) -> None:
        """Re-reify subtrees who's syntactic structure changed due to
        edit, and delete outdated facts from before edit.

        The re-reification queries are grounded in their own program
        part in the Control of the transformation, which still
        contains self.facts as they were before the edit, avoiding
        adding them to a fresh Control again.

        """
        query2new_siblings: dict[Symbol, list[ts.Node]] = {}
        new_facts: list[Symbol] = []
        for source_symb, changes in source_changes.items():
            for change in changes:
                old_siblings, new_siblings = change
                if logger.isEnabledFor(logging.DEBUG):  # nocoverage
                    self._log_change(change)
                if len(old_siblings) > 0:
                    first_old_sib_path = self._node2path_symb(old_siblings[0])
                    query = Function(
                        "re_reify_siblings",
                        [source_symb, first_old_sib_path, Number(len(old_siblings))],
                    )
                else:
                    query = Function(
                        "re_reify_siblings",
                        [source_symb, Function("append_to_source", [])],
                    )
                query2new_siblings[query] = new_siblings
        control.load(str(encoding_path / "transform" / "re_reify.lp"))
        with control.backend() as backend:
            for query in query2new_siblings:
                atom = backend.add_atom(Function("_aspen_re_reify_query", [query]))
                backend.add_rule([atom])
        control.ground(parts=[("aspen_re_reify", ())])
        # The re-reification encoding is stratified, so its results are
        # facts after grounding, and can be read off the symbolic atoms
        # without solving the transformation program again.
        symbolic_atoms = control.symbolic_atoms
        for atom in symbolic_atoms.by_signature("_aspen_re_reify_error", 2):  # nocoverage
            msg, query = atom.symbol.arguments
            raise RuntimeError(f"Re-reification query {query} failed: {msg.string}.")
        delete_facts: set[Symbol] = set()
        query2_related_dict: defaultdict[Symbol, dict[str, Symbol]] = defaultdict(dict)
        for atom in symbolic_atoms.by_signature("_aspen_re_reify_return", 2):
            query, ret_value = atom.symbol.arguments
            name = ret_value.name
            (arg,) = ret_value.arguments
            if name == "delete":
                delete_facts.add(arg)
            else:
                query2_related_dict[query][name] = arg
        for query, siblings in query2new_siblings.items():
            kwargs = query2_related_dict[query]
            logger.debug(
                "Processing query %s with new siblings %s and args %s",
                query,
                siblings,
                kwargs,
            )
            source_symb = query.arguments[0]
            source = self.sources[source_symb]
            facts = self._reify_changed_siblings(source, siblings, **kwargs)
            new_facts.extend(facts)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "Deleting following obsolete facts before adding new facts: %s",
                " ".join([str(s) + "." for s in delete_facts]),
            )
            logger.debug(
                "Adding following new facts from re-reification(s): %s",
                " ".join([str(s) + "." for s in new_facts]),
            )
        self.facts = [f for f in self.facts if f not in delete_facts]
        self.facts.extend(new_facts)

    def _reify_changed_siblings(
        self,
        source: Source,
        siblings: list[ts.Node],
        *,
        parent: Optional[Symbol] = None,
        prev_sibling: Optional[Symbol] = None,
        next_sibling: Optional[Symbol] = None,
    ) -> list[Symbol]:
        """Given a new list of sibling nodes that have changed after
        re-parsing, generate the list of facts that need to be added
        to the factbase to reflect the new sibling nodes.

        """
        facts: list[Symbol] = []
        # The siblings are consecutive children of the same parent, so
        # the index of the first one is enough to know those of all.
        parent_node = siblings[0].parent if siblings else None
        first_index = 0
        if parent is not None and parent_node is not None:
            first_index = parent_node.children.index(siblings[0])
        for idx, node in enumerate(siblings):
            subtree_facts = self._reify_ts_subtree(node, source, edited=True)
            node_id = subtree_facts[0].arguments[0]
            facts.extend(subtree_facts)
            if prev_sibling is not None:
                facts.append(Function("next_sibling", [prev_sibling, node_id]))
            if parent is not None and parent_node is not None:
                facts.append(Function("child", [parent, node_id]))
                field_name = parent_node.field_name_for_child(first_index + idx)
                if field_name is not None:
                    facts.append(Function("field", [node_id, String(field_name)]))
            if idx == len(siblings) - 1:
                if next_sibling is not None:
                    facts.append(Function("next_sibling", [node_id, next_sibling]))
            prev_sibling = node_id
        return facts
