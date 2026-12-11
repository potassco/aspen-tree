"""Module defining the AspenTree class."""

import dataclasses
import logging
import sys
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from io import TextIOBase
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable, Generator, Iterable, List, Literal, Optional, Sequence, Union

import tree_sitter as ts
from clingo.control import Control
from clingo.script import enable_python
from clingo.solving import Model
from clingo.symbol import Function, Number, String, Symbol, SymbolType

import aspen
from aspen.edit_order import (
    LocatedEdit,
    nesting_dependencies,
    order_edits,
    position_dependencies,
)
from aspen.fact_index import SourceFacts, raw_symbol
from aspen.messages import (
    EDIT_KINDS,
    SPAN_EDIT_KINDS,
    NodeFormatter,
    syntax_error_message,
)
from aspen.source import Source, StringEncoding
from aspen.symbols import NodeId, RawSymbol, SymbolReader, to_symbol
from aspen.utils.include_resolver import resolve_meta_encoding_file, rewrite_includes
from aspen.utils.log import get_clingo_logger, get_logger, get_ts_logger
from aspen.utils.tree_sitter_utils import (
    Change,
    calc_edit_range,
    calc_node_append_range,
    calc_node_prepend_range,
    describe_change,
    edit_tree,
    get_tree_changes,
    syntax_error_nodes,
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
    parsed, or after the edits of a transformation. The sources with
    syntax errors are given by the attribute sources: a source that
    failed to parse is not added, and a source edited by a
    transformation keeps its facts from before the edits, so that it
    should be removed via AspenTree.remove_source(). The other sources
    and their facts are kept in sync."""

    def __init__(self, message: str, sources: Sequence[Symbol]):
        super().__init__(message)
        self.sources = list(sources)


def _unnamed_kinds(reify_unnamed: Union[bool, Iterable[str]]) -> Optional[frozenset[str]]:
    """The kinds of unnamed nodes to reify (None: all), as given by
    the reify_unnamed option of AspenTree."""
    if reify_unnamed is True:
        return None
    if reify_unnamed is False:
        return frozenset()
    return frozenset(reify_unnamed)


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

    Unnamed nodes (anonymous nodes such as punctuation and keywords,
    which have no type/2 fact) are reified if reify_unnamed is True
    (the default); if it is False, they are left out of the facts, and
    if it is a collection of kinds (the texts of the nodes, such as
    ";"), only unnamed nodes of these kinds are reified. Leaving them
    out makes reification and transformation faster. Nodes left out
    have no facts at all, next_sibling/2 then links each reified node
    to the next reified one, and aspen_child_index/2 counts only reified
    nodes; paths still count all nodes. Similarly, the fields of
    children (field/2) are reified unless reify_fields is False.
    """

    def __init__(
        self,
        default_language: Optional[ts.Language] = None,
        default_encoding: StringEncoding = "utf8",
        id_generator: Optional[Generator[Symbol, None, None]] = None,
        textio_symbols: Optional[dict[Symbol, TextIOBase]] = None,
        raise_syntax_errors: bool = True,
        *,
        reify_unnamed: Union[bool, Iterable[str]] = True,
        reify_fields: bool = True,
    ):
        self.sources: dict[Symbol, Source] = {}
        self.default_language = default_language
        self.default_encoding = default_encoding
        self.raise_syntax_errors = raise_syntax_errors
        # the facts of each source, in the order of the sources
        self._source_facts: dict[Symbol, SourceFacts] = {}
        self._facts_outdated = False
        self._unnamed = _unnamed_kinds(reify_unnamed)
        self._fields = reify_fields
        self.next_transform_program: Optional[tuple[str, Sequence[Symbol]]] = None
        self.textio_symbols = {} if textio_symbols is None else textio_symbols
        self._id_generator = id_counter() if id_generator is None else id_generator
        self._pending_source_changes: dict[Symbol, list[Change]] = {}
        # the syntax errors introduced by the current transformation
        # step, by source, raised once the other sources are re-reified
        self._edit_syntax_errors: dict[Symbol, list[ts.Node]] = {}
        self._skip_final_re_reify = False
        # the sources as they were at the start of the current
        # transformation step, for templates inserting original text
        self._original_sources: dict[Symbol, Source] = {}
        # reads the parts of symbols (with buffers of its own, so
        # that trees can be used by different threads)
        self._symbols = SymbolReader()
        self._formatter = NodeFormatter(
            self._locate_node, self._locate_original_node, self._symbols
        )

    @property
    def reify_unnamed(self) -> Union[bool, frozenset[str]]:
        """Which unnamed nodes are reified: all (True), none (False) or
        those of the kinds given. Changing it reifies all sources anew
        when their facts are next needed."""
        if self._unnamed is None:
            return True
        return self._unnamed or False

    @reify_unnamed.setter
    def reify_unnamed(self, reify_unnamed: Union[bool, Iterable[str]]) -> None:
        unnamed = _unnamed_kinds(reify_unnamed)
        if unnamed != self._unnamed:
            self._unnamed = unnamed
            self._facts_outdated = True

    @property
    def reify_fields(self) -> bool:
        """Whether the fields of children are reified (field/2).
        Changing it reifies all sources anew when their facts are next
        needed."""
        return self._fields

    @reify_fields.setter
    def reify_fields(self, reify_fields: bool) -> None:
        if reify_fields != self._fields:
            self._fields = reify_fields
            self._facts_outdated = True

    @property
    def facts(self) -> List[Symbol]:
        """The fact representation of the sources, in the order of the
        sources.

        If re-reification was skipped after the last step of a
        transformation (see the skip_final_re_reify option of
        transform()), the sources are reified anew on first access.
        """
        self._update_outdated_facts()
        return [fact for facts in self._source_facts.values() for fact in facts]

    def source_facts(self, source: Symbol) -> List[Symbol]:
        """The facts representing the given source."""
        self._update_outdated_facts()
        return list(self._source_facts[source])

    def _update_outdated_facts(self) -> None:
        if self._facts_outdated:
            logger.info("Reifying all sources, as their facts are outdated.")
            self._source_facts = {
                symb: self._reify_source(source) for symb, source in self.sources.items()
            }
            self._facts_outdated = False

    def remove_source(self, source: Symbol) -> None:
        """Remove the given source and its facts, e.g. a source with
        syntax errors introduced by a transformation (see ParseError)."""
        del self.sources[source]
        self._source_facts.pop(source, None)

    def _node_path(self, node_symb: Symbol) -> Optional[tuple[Symbol, list[int]]]:
        """The source of the node with the given node(Id) symbol, and
        the child indices leading from the root of its tree to it, or
        None if it is not the identifier of a node. They are looked up
        in the fact index, which reflects the trees as they were at the
        start of the current transformation step."""
        node = self._symbols.node_id(node_symb)
        if node is None:
            return None
        self._update_outdated_facts()
        for source_symb, facts in self._source_facts.items():
            if facts.has_node(node):
                return source_symb, facts.path_of(node)
        return None

    def _locate_in(
        self, node_symb: Symbol, sources: dict[Symbol, Source]
    ) -> Optional[tuple[Source, ts.Node]]:
        """Retrieve source and tree-sitter node of a node(Id) symbol
        from the given sources, or None if it is not the identifier of
        a node."""
        located = self._node_path(node_symb)
        if located is None:
            return None
        source_symb, path = located
        source = sources[source_symb]
        node = source.tree.root_node
        for idx in path:
            child = node.child(idx)
            if child is None:  # nocoverage
                raise ValueError(f"No node found in tree at path {path} of {node_symb}.")
            node = child
        return source, node

    def _locate_node(self, node_symb: Symbol) -> Optional[tuple[Source, ts.Node]]:
        """Retrieve source and tree-sitter node of a node(Id) symbol,
        or None if it is not the identifier of a node."""
        return self._locate_in(node_symb, self.sources)

    def _locate_original_node(
        self, node_symb: Symbol
    ) -> Optional[tuple[Source, ts.Node]]:
        """Like _locate_node, but retrieves the node from the sources
        as they were at the start of the current transformation step."""
        return self._locate_in(node_symb, self._original_sources)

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
        # syntax errors are checked before adding the source, so that
        # no source is added if they are raised
        if self.raise_syntax_errors:
            error_nodes = syntax_error_nodes(tree)
            if error_nodes:
                raise ParseError(
                    syntax_error_message(processed_source, error_nodes),
                    [identifier],
                )
        self.sources[identifier] = processed_source
        self._source_facts[identifier] = self._reify_source(processed_source)
        return identifier

    def _reify_source(self, source: Source) -> SourceFacts:
        """Reify the current parse tree of a source, along with its path."""
        facts = self._reify_ts_tree(source.tree, source)
        if source.path is not None:
            facts.add(Function("source_path", [source.id, String(str(source.path))]))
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

    def _reify_ts_tree(self, tree: ts.Tree, source: Source) -> SourceFacts:
        """Reify tree-sitter tree into a set of facts."""
        logger.info("Reifying parse tree of source %s.", source.id)
        facts = SourceFacts(self._unnamed, self._fields)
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
        facts.add(lang_fact)
        root_id = next(self._id_generator)
        facts.add(Function("source_root", [source.id, root_id]))
        facts.root = facts.reify_subtree(
            root_node, root_id, self._id_generator, source.encoding, is_tree_root=True
        )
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
                self._update_outdated_facts()
                with control.backend() as backend:
                    for facts in self._source_facts.values():
                        facts.add_to_backend(backend)
                control.ground(parts=parts)
                self.next_transform_program = None
                control.solve(on_model=self._on_transform_model)
                if self._pending_source_changes:
                    self._re_reify_changed_subtrees(self._pending_source_changes)
                    self._pending_source_changes = {}
                if self._edit_syntax_errors:
                    self._raise_edit_syntax_errors()

    def _raise_edit_syntax_errors(self) -> None:
        """Raise a ParseError for the syntax errors introduced by the
        edits of the current transformation step."""
        errors, self._edit_syntax_errors = self._edit_syntax_errors, {}
        self.next_transform_program = None
        sources = [symb for symb in self.sources if symb in errors]
        messages = ["The edits of the transformation introduced syntax errors:"]
        messages.extend(
            syntax_error_message(self.sources[symb], errors[symb]) for symb in sources
        )
        raise ParseError("\n".join(messages), sources)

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
        self._formatter.forget_located()
        self._original_sources = {
            symb: dataclasses.replace(source, tree=source.tree.copy())
            for symb, source in self.sources.items()
        }
        edit_symbols: list[Symbol] = []
        next_transform_symbols: list[Symbol] = []
        # the raw edits that must be applied before each raw edit
        deps: defaultdict[RawSymbol, list[RawSymbol]] = defaultdict(list)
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
                self._formatter.forget_located()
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

        # Logs, prints and exceptions are processed (in order) after all
        # symbols of the model are collected.
        deferred: list[tuple[Callable[[Symbol], None], Symbol]] = []
        symbols = self._symbols
        for symb in model.symbols(terms=True):
            function = symbols.function(symb)
            if function is None or function[0] != b"aspen" or len(function[1]) != 1:
                continue  # nocoverage
            arg = to_symbol(function[1][0])
            arg_function = symbols.function(arg)
            if arg_function is None:  # nocoverage
                continue
            arg_name, arg_args = arg_function
            arg_arity = len(arg_args)
            if arg_arity == 2 and arg_name in EDIT_KINDS:
                edit_symbols.append(arg)
            elif arg_arity == 2 and arg_name == b"comes_before":
                deps[arg_args[1]].append(arg_args[0])
            elif arg_arity == 2 and arg_name == b"next_program":
                next_transform_symbols.append(arg)
            elif arg_arity == 2 and arg_name == b"log":
                deferred.append((_process_log_no_loc, arg))
            elif arg_arity == 3 and arg_name == b"log":
                deferred.append((_process_log_with_loc, arg))
            elif arg_arity == 1 and arg_name == b"print":
                deferred.append((_print_direct, arg))
            elif arg_arity == 2 and arg_name == b"print":
                deferred.append((_print_to_target, arg))
            elif arg_arity == 1 and arg_name == b"exception":
                deferred.append((_process_exception_no_loc, arg))
            elif arg_arity == 2 and arg_name == b"exception":
                deferred.append((_process_exception_with_loc, arg))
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

        sorted_edits = self._topological_sort_edits(edit_symbols, deps)
        edited_sources.update(self._edit_sources_from_symbs(sorted_edits))
        self._reparse_edited_sources(edited_sources)
        return False

    def _reparse_edited_sources(self, edited_sources: set[Symbol]) -> None:
        """Re-parse the edited sources, and record the changes of those
        without syntax errors for re-reification (unless skipped), and
        the syntax errors of the others, which are raised once the
        others are re-reified (see transform())."""
        skip_re_reify = self._skip_final_re_reify and self.next_transform_program is None
        source_changes = self._reparse_sources(
            edited_sources, compute_changes=not skip_re_reify
        )
        if self.raise_syntax_errors:
            for source_symb in edited_sources:
                error_nodes = syntax_error_nodes(self.sources[source_symb].tree)
                if error_nodes:
                    self._edit_syntax_errors[source_symb] = error_nodes
                    source_changes.pop(source_symb, None)
        if skip_re_reify:
            if edited_sources:
                self._facts_outdated = True
        else:
            self._pending_source_changes = source_changes

    def _topological_sort_edits(
        self, edit_symbols: Sequence[Symbol], deps: dict[RawSymbol, List[RawSymbol]]
    ) -> list[tuple[Symbol, LocatedEdit]]:
        """Toplogically sort edits, so they are processed in correct
        order. We edit (children of) replacement nodes before the
        target node of any given derived edit fact.

        The order is determined by edit_order.order_edits, also
        applying replacements of nodes ending where an append or
        prepend inserts its text first (see edit_order).

        The dependencies map each raw edit to the raw edits that must
        be applied before it. The edits are handled via raw symbols and
        indices, as hashing and accessing clingo.Symbol-s is costly.
        """
        located = self._check_edits(edit_symbols)
        index = {raw_symbol(edit): idx for idx, edit in enumerate(edit_symbols)}
        dependencies = [
            (index[predecessor], index[edit])
            for edit, predecessors in deps.items()
            for predecessor in predecessors
        ]
        indices = order_edits(
            located,
            dependencies + nesting_dependencies(located) + position_dependencies(located),
        )
        if indices is None:
            # the dependencies by position are left out if they are
            # incompatible with the dependencies derived by edit.lp
            indices = order_edits(located, dependencies)
        if indices is None:
            self._raise_cycle(deps)
        assert indices is not None
        order = [(edit_symbols[idx], located[idx]) for idx in indices]
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "Topological ordering found for edit symbols: %s",
                " -> ".join([str(s) for s, _ in order]),
            )
        return order

    def _raise_cycle(self, deps: dict[RawSymbol, List[RawSymbol]]) -> None:
        """Raise a ValueError describing a cycle of the dependencies."""
        try:
            TopologicalSorter(
                {
                    to_symbol(edit): [to_symbol(p) for p in preds]
                    for edit, preds in deps.items()
                }
            ).prepare()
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
        raise RuntimeError("Code should be unreachable.")  # nocoverage

    def _check_edits(self, edit_symbols: Sequence[Symbol]) -> list[LocatedEdit]:
        """Check that the edits are applicable together, raising a
        ValueError describing every problem otherwise: each node may
        have at most one edit of each kind (where a replacement of a
        span counts as one of each of its nodes), and a node in a
        replaced span may only be prepended to if it is the first
        one, and appended to if it is the last one. Return the edits
        located (see edit_order.LocatedEdit)."""
        # accessing the attributes of a symbol is costly (relatively
        # speaking), so each is accessed once
        located: list[LocatedEdit] = []
        targets: dict[int, tuple[Source, list[ts.Node]]] = {}
        symbols = self._symbols
        for edit in edit_symbols:
            function = symbols.function(edit)
            assert function is not None
            kind = EDIT_KINDS[function[0]]
            raw_target = function[1][0]
            target = to_symbol(raw_target)
            span = symbols.is_span(target)
            if span and kind not in SPAN_EDIT_KINDS:
                raise ValueError(
                    f"Error processing edit symbol {edit}: only replace edits "
                    "(and delete) may have a span as target."
                )
            if not span and symbols.node_id(target) is None:
                raise ValueError(
                    f"Error processing edit symbol {edit}. "
                    f"Symbol {target} is not a valid node symbol; "
                    "perhaps you forgot to wrap it in node(...)?"
                )
            target_nodes = targets.get(raw_target)
            if target_nodes is None:
                target_nodes = targets[raw_target] = self._formatter.locate_target(target)
            source, nodes = target_nodes
            located.append((kind, source, nodes, nodes[0].start_byte, nodes[-1].end_byte))
        # the edits of each kind of each node, by the node
        node_edits: defaultdict[tuple[ts.Node, str], list[int]] = defaultdict(list)
        for idx, (kind, _, nodes, _, _) in enumerate(located):
            for node in nodes:
                node_edits[(node, kind)].append(idx)
        conflicts = {
            frozenset(edit_symbols[idx] for idx in edits)
            for edits in node_edits.values()
            if len(edits) > 1
        }
        messages = [self._conflict_message(edits) for edits in conflicts]
        for idx, (kind, _, nodes, _, _) in enumerate(located):
            if kind == "replace":
                continue
            node = nodes[0]
            for replace in node_edits.get((node, "replace"), []):
                replaced = located[replace][2]
                end = replaced[0] if kind == "prepend" else replaced[-1]
                if node != end:
                    edit = edit_symbols[idx]
                    messages.append(
                        (
                            self._formatter.node_position(edit.arguments[0]),
                            self._formatter.node_message(
                                edit.arguments[0],
                                f"Cannot {kind} to a node inside the replaced "
                                f"span {edit_symbols[replace].arguments[0]}, only "
                                "to its first node (prepend) or last node "
                                f"(append): {self._formatter.describe_edit(edit)}.",
                            ),
                        )
                    )
        if messages:
            raise ValueError("\n".join(message for _, message in sorted(messages)))
        return located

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

    def _edit_sources_from_symbs(
        self, edits: Sequence[tuple[Symbol, LocatedEdit]]
    ) -> set[Symbol]:
        """Apply edits to tree according to operations given in
        edit_symbols, and return dictionary who's keys are source
        symbols that have been edited, and the values are a set of
        additional changed ranges that will not (necessarily) be
        detected by tree-sitter when re-parsing after the edit.

        The edits, along with where their targets were located before
        applying any of them, must first be sorted via
        _topological_sort_edits.

        """
        edited_sources: set[Symbol] = set()
        try:
            self._apply_edits(edits, edited_sources)
        finally:
            for source_symb in edited_sources:
                self.sources[source_symb].current_bytes()
        return edited_sources

    def _apply_edits(
        self, edits: Sequence[tuple[Symbol, LocatedEdit]], edited_sources: set[Symbol]
    ) -> None:
        """Apply the edits, adding the sources edited to edited_sources.
        The bytes of the sources are edited via their edit buffers.

        The target of an edit is located again only if it does not end
        before the start of the edits applied to its source so far:
        the nodes before it are unchanged by editing the tree, so
        where they were located before applying any edit is still
        valid. As the edits are applied from the end of each source
        towards its start as far as possible, most are not located
        again. Text inserted at the end of a node extends it, so a
        node ending where an edit starts is located again."""
        # the start of the first edit applied to each source so far
        edited_from: dict[int, int] = {}
        for symb, (_, located_source, located_nodes, _, located_end) in edits:
            logger.info("Processing edit symbol: %s.", symb)
            function = self._symbols.function(symb)
            assert function is not None
            kind = EDIT_KINDS[function[0]]
            target_symb, template_symb = to_symbol(function[1][0]), to_symbol(
                function[1][1]
            )
            if located_end < edited_from.get(id(located_source), located_end + 1):
                target_source, target_nodes = located_source, located_nodes
            else:
                target_source, target_nodes = self._formatter.locate_target(target_symb)
            insert_text = self._formatter.template_symb2str(template_symb)
            logger.debug("Evaluted template of edit symbol: '%s'", insert_text)
            insert_bytes = bytes(insert_text, target_source.encoding)
            if logger.isEnabledFor(logging.INFO):
                logger.info(
                    "Text of source %s before applying edit: '%s'",
                    target_source.id,
                    str(
                        target_source.current_bytes(), encoding=target_source.encoding
                    ).replace("\n", "\\n"),
                )
            first, last = target_nodes[0], target_nodes[-1]
            if kind == "replace":
                edit_range = calc_edit_range(
                    first.start_byte,
                    last.end_byte,
                    first.start_point,
                    last.end_point,
                    insert_bytes,
                )
            elif kind == "append":
                edit_range = calc_node_append_range(last, insert_bytes)
            else:
                edit_range = calc_node_prepend_range(first, insert_bytes)
            target_source.tree.edit(*edit_range)
            self._formatter.forget_located()
            edited_from[id(target_source)] = min(
                edit_range[0], edited_from.get(id(target_source), edit_range[0])
            )
            edited_sources.add(target_source.id)
            target_source.edit(edit_range[0], edit_range[1], insert_bytes)
            if logger.isEnabledFor(logging.INFO):
                logger.info(
                    "Text of source %s after applying edit: '%s'",
                    target_source.id,
                    str(
                        target_source.current_bytes(), encoding=target_source.encoding
                    ).replace("\n", "\\n"),
                )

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
            self._formatter.forget_located()
            if compute_changes:
                source_changes[source_symb] = get_tree_changes(old_tree, new_tree)
        return source_changes

    def _re_reify_changed_subtrees(
        self, source_changes: dict[Symbol, list[Change]]
    ) -> None:
        """Re-reify subtrees who's syntactic structure changed due to
        edit, and delete outdated facts from before edit.

        The changes are located by paths in the old trees, which the
        fact index of each source still mirrors.
        """
        for source_symb, changes in source_changes.items():
            source = self.sources[source_symb]
            facts = self._source_facts[source_symb]
            # Replacing the siblings of a change shifts the indices of
            # the following children of their parent, so the parents
            # are located before replacing any siblings, and the
            # indices of the following changes of a parent, which come
            # after each other in the order of the old tree, shifted.
            parents = [facts.node_at_path(change.old_parent_path) for change in changes]
            shifts: defaultdict[NodeId, int] = defaultdict(int)
            for parent, change in zip(parents, changes):
                if logger.isEnabledFor(logging.DEBUG):  # nocoverage
                    logger.debug("%s", describe_change(change))
                self._reify_changed_siblings(
                    source, facts, change, parent, change.old_start + shifts[parent]
                )
                shifts[parent] += len(change.new_siblings) - len(change.old_siblings)

    def _reify_changed_siblings(  # pylint: disable=too-many-arguments
        self,
        source: Source,
        facts: SourceFacts,
        change: Change,
        parent: NodeId,
        start: int,
    ) -> None:
        """Replace the facts of the old siblings of a change, which are
        the children of parent starting at index start, by the facts
        of its new siblings."""
        new_parent, new_start = change.new_parent, change.new_start
        facts.replace_children(
            parent,
            start,
            len(change.old_siblings),
            [
                (node, new_parent.field_name_for_child(new_start + idx))
                for idx, node in enumerate(change.new_siblings)
            ],
            ids=self._id_generator,
            encoding=source.encoding,
        )
