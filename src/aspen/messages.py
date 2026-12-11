"""Module rendering the templates derived by transformation
meta-encodings, and messages about nodes of the sources."""

from typing import Callable, Optional

import tree_sitter as ts
from clingo.symbol import Symbol

from aspen.source import Source, source_str
from aspen.symbols import RawSymbol, SymbolReader, to_symbol
from aspen.utils.tree_sitter_utils import format_span, format_syntax_error

NodeLocator = Callable[[Symbol], Optional[tuple[Source, ts.Node]]]

# The kinds of edits by their names as bytes, and those whose target
# may be a span.
EDIT_KINDS = {b"replace": "replace", b"append": "append", b"prepend": "prepend"}
SPAN_EDIT_KINDS = ("replace",)


def cons_list_symb2py(l: Symbol) -> list[Symbol]:
    """Convert symbolic cons list consisting of nested tuples into a
    python list of symbols."""
    return SymbolReader().cons_list(l)


def loc_prefix(source: Source, start_p: ts.Point, end_p: ts.Point) -> str:
    """The location prefix of the part of a source between two points
    for error and log messages."""
    if start_p.row == end_p.row:
        span_str = f"{start_p.row + 1}:{start_p.column}-{end_p.column}"
    else:
        span_str = f"{start_p.row + 1}:{start_p.column}-{end_p.row + 1}:{end_p.column}"
    return f"{source_str(source)}:{span_str}: "


def _nodes_text(source: Source, nodes: list[ts.Node]) -> str:
    """The text of a run of sibling nodes of a source."""
    start, end = nodes[0].start_byte, nodes[-1].end_byte
    return source.read(start, end).decode(source.encoding)


def _depth_in(node: ts.Node, ancestors: list[ts.Node]) -> Optional[int]:
    """The number of steps from node up to one of ancestors, or None
    if there is none."""
    for ancestor in ancestors:
        depth = _depth_below(node, ancestor)
        if depth is not None:
            return depth
    return None


def _depth_below(node: ts.Node, ancestor: ts.Node) -> Optional[int]:
    """The number of steps from node up to ancestor, or None if
    ancestor is not node or one of its ancestors."""
    depth = 0
    current: Optional[ts.Node] = node
    while current is not None:
        if current == ancestor:
            return depth
        current = current.parent
        depth += 1
    return None


def syntax_error_message(source: Source, error_nodes: list[ts.Node]) -> str:
    """Describe the given ERROR/MISSING nodes of a source, sorted by
    position."""
    language = source.parser.language
    assert language is not None
    error_nodes = sorted(
        error_nodes, key=lambda node: (node.start_point.row, node.start_point.column)
    )
    return "\n".join(
        format_syntax_error(
            node, source.source_bytes, source.encoding, language, source_str(source)
        )
        for node in error_nodes
    )


class NodeFormatter:
    """Renders templates and messages about nodes, using locate_node
    to find the source and tree-sitter node of a node(Id) symbol
    (which returns None if the symbol is not the identifier of a
    node), and locate_original_node to find them in the sources as
    they were at the start of the current transformation step. The
    parts of symbols are read via the given SymbolReader."""

    def __init__(
        self,
        locate_node: NodeLocator,
        locate_original_node: NodeLocator,
        symbols: SymbolReader,
    ):
        self._locate_node = locate_node
        self._locate_original_node = locate_original_node
        self._symbols = symbols
        # the targets located so far, by raw target symbol and whether
        # located in the original sources; templates locate the same
        # targets repeatedly, e.g. those of mutate templates producing
        # variants of a node
        self._located: dict[tuple[int, bool], tuple[Source, list[ts.Node]]] = {}
        # the texts of the (non-string) templates rendered so far, by
        # raw template symbol; nested templates repeat subtemplates
        self._rendered: dict[int, str] = {}

    def forget_located(self) -> None:
        """Forget the targets located and the templates rendered so
        far, which must be called whenever a tree of a source
        changes."""
        self._located.clear()
        self._rendered.clear()

    def node_message(self, node_symb: Symbol, text: str) -> str:
        """Message about the node with the given node(Id) symbol (or
        the nodes of a span(node(N), node(M)) symbol), consisting of
        its location in the source, the text, and the part of the
        source spanned by the node. If the node is not known (e.g. as
        the symbol is not the identifier of a node, which is reported
        separately), the symbol is shown instead."""
        located = self._locate_ends(node_symb)
        if located is None:
            return f"{node_symb}: {text}"
        source, first, last = located
        span = format_span(first, last, source.current_bytes(), source.encoding)
        prefix = loc_prefix(source, first.start_point, last.end_point)
        return f"{prefix}{text}\n{span}"

    def node_position(self, node_symb: Symbol) -> tuple[str, int]:
        """Key to sort node(Id) (and span) symbols by their position in
        the sources."""
        located = self._locate_ends(node_symb)
        # references to symbols that are not node identifiers are
        # reported as exceptions (see edit.lp) before this is reached
        assert located is not None
        source, first, _ = located
        return str(source.id), first.start_byte

    def _locate_ends(
        self, node_symb: Symbol
    ) -> Optional[tuple[Source, ts.Node, ts.Node]]:
        """The source, and first and last node of a node(Id) or span
        symbol, or None if they are not known. The span is not
        checked, so that this can be used to report invalid spans."""
        first_symb, last_symb = (
            self._symbols.arguments(node_symb)
            if self._symbols.is_span(node_symb)
            else (node_symb, node_symb)
        )
        first = self._locate_node(first_symb)
        last = self._locate_node(last_symb)
        if first is None or last is None:
            return None
        return first[0], first[1], last[1]

    def locate_target(
        self, target_symb: Symbol, original: bool = False
    ) -> tuple[Source, list[ts.Node]]:
        """The source and nodes of a node(Id) symbol, or of a
        span(node(N), node(M)) symbol, whose nodes are N and its next
        siblings up to M. If original is set, they are located in the
        sources as they were at the start of the transformation step.
        Raises a ValueError if a node is not known, or M is not N or a
        later sibling of it."""
        key = (target_symb._rep, original)  # pylint: disable=protected-access
        located = self._located.get(key)
        if located is None:
            located = self._located[key] = self._locate_target(target_symb, original)
        return located

    def _locate_target(
        self, target_symb: Symbol, original: bool
    ) -> tuple[Source, list[ts.Node]]:
        locate_node = self._locate_original_node if original else self._locate_node
        if not self._symbols.is_span(target_symb):
            source, node = self._locate_template_node(target_symb, locate_node)
            return source, [node]
        first_symb, last_symb = self._symbols.arguments(target_symb)
        source, first = self._locate_template_node(first_symb, locate_node)
        _, last = self._locate_template_node(last_symb, locate_node)
        # The siblings are taken from the children of the parent, as
        # next_sibling skips nodes of zero width, such as empty pool
        # items.
        siblings = [first] if first.parent is None else first.parent.children
        start = siblings.index(first)
        for end in range(start, len(siblings)):
            if siblings[end] == last:
                return source, siblings[start : end + 1]
        raise ValueError(
            self.node_message(
                first_symb,
                f"Invalid span {target_symb}: {last_symb} is not "
                f"{first_symb} or a later sibling of it.",
            )
        )

    def describe_edit(self, edit_symb: Symbol) -> str:
        """Describe an edit symbol by its kind and the text it inserts
        (or its template, if it cannot be converted to text)."""
        template = edit_symb.arguments[1]
        try:
            insert = repr(self.template_symb2str(template))
        except ValueError:
            insert = str(template)
        if edit_symb.name == "replace":
            return f"replace with {insert}"
        return f"{edit_symb.name} {insert}"

    def template_symb2str(self, symb: Symbol) -> str:
        """Convert template symbol to python str.

        A template is a string, or one of:
        - node(N): the current text of node N, i.e. including the
          edits of it and its descendants applied so far (which the
          transformation encoding orders before the edit using the
          template);
        - span(node(N), node(M)): the current text from the start of
          node N to the end of node M, which must be N or a later
          sibling of N;
        - original(node(N)), original(span(node(N), node(M))): the
          text of node N (or the span) at the start of the current
          transformation step, before any edits;
        - format(S, L) and join(S, L): the format string S with the
          templates of the list L inserted, or the templates of the
          list L joined by S;
        - mutate(B, E): the text of B, which is node(N), a span, or
          either of them wrapped in original(...), with the edits E
          applied, without changing the source. E is an edit or a
          list of edits of the form replace(T, S), append(node(M), S)
          or prepend(node(M), S), where T is node(M) or a span, and
          the nodes are in B or descendants of nodes in B, see
          _mutate_text;
        - syntax_error(node(N)): a description of the syntax error
          at node N.
        """
        rep = symb._rep  # pylint: disable=protected-access
        text = self._rendered.get(rep)
        if text is None:
            text = self._rendered[rep] = self._template_symb2str(symb)
        return text

    def _template_symb2str(self, symb: Symbol) -> str:
        symbols = self._symbols
        text = symbols.string(symb)
        if text is not None:
            return text
        function = symbols.function(symb)
        if function is not None:
            name, raw_args = function
            arity = len(raw_args)
            if (arity == 1 and name == b"node") or (arity == 2 and symbols.is_span(symb)):
                return _nodes_text(*self.locate_target(symb))
            args = [to_symbol(arg) for arg in raw_args]
            if arity == 1 and name == b"original" and symbols.is_target(args[0]):
                return _nodes_text(*self.locate_target(args[0], original=True))
            if arity == 2 and name in (b"format", b"join"):
                pattern = symbols.string(args[0])
                if pattern is not None and (
                    symbols.match(args[1], b"", 2) or symbols.match(args[1], b"", 0)
                ):
                    insert_strs = [
                        self.template_symb2str(s) for s in symbols.cons_list(args[1])
                    ]
                    if name == b"format":
                        return pattern.format(*insert_strs)
                    return pattern.join(insert_strs)
            if arity == 2 and name == b"mutate":
                return self._mutate_text(symb, args[0], args[1])
            if (
                arity == 1
                and name == b"syntax_error"
                and symbols.node_id(args[0]) is not None
            ):
                source, node = self._locate_template_node(args[0], self._locate_node)
                language = source.parser.language
                assert language is not None
                return format_syntax_error(
                    node,
                    source.current_bytes(),
                    source.encoding,
                    language,
                    source_str(source),
                )
        raise ValueError(f"Symbol {symb} could not be converted to string.")

    def _mutate_text(self, symb: Symbol, base: Symbol, edits_symb: Symbol) -> str:
        """Convert the template symbol mutate(base, edits_symb) to
        python str, by splicing the texts of the edits into the text
        of the base node (or span).

        Like edits of the source, each node may have at most one edit
        of each kind, and the replacement of a node comes before the
        text prepended and appended to it. A replaced node (or span)
        must not contain the target of another edit, as the
        replacement would overwrite its text, except that the first
        node of a replaced span may be prepended to, and its last node
        appended to.
        """
        symbols = self._symbols
        original = symbols.match(base, b"original", 1)
        if original:
            base = symbols.arguments(base)[0]
        if not symbols.is_target(base):
            raise ValueError(f"Symbol {symb} could not be converted to string.")
        source, base_nodes = self.locate_target(base, original)
        if symbols.match(edits_symb, b"", 2) or symbols.match(edits_symb, b"", 0):
            edits = symbols.cons_list(edits_symb)
        else:
            edits = [edits_symb]
        if not edits:
            return _nodes_text(source, base_nodes)
        targets = self._mutate_targets(symb, edits, base, base_nodes, original)
        # The texts to splice in, as (start, end, key, text), sorted so
        # that at the same position, appends of nodes ending there come
        # first (inner ones first), then prepends of nodes starting
        # there (outer ones first), then the replacements of nodes, where
        # those of empty nodes come first.
        pieces: list[tuple[int, int, tuple[int, int], bytes]] = []
        for kind, (_, template, nodes, depth) in targets.items():
            start, end = nodes[0].start_byte, nodes[-1].end_byte
            text = bytes(self.template_symb2str(template), source.encoding)
            if kind[1] == "append":
                pieces.append((end, end, (0, -depth), text))
            elif kind[1] == "prepend":
                pieces.append((start, start, (1, depth), text))
            else:
                pieces.append((start, end, (2, 0), text))
        pieces.sort(key=lambda piece: (piece[0], piece[2], piece[1]))
        cursor = base_nodes[0].start_byte
        parts = []
        for start, end, _, text in pieces:
            parts += [source.read(cursor, start), text]
            cursor = end
        parts.append(source.read(cursor, base_nodes[-1].end_byte))
        return b"".join(parts).decode(source.encoding)

    def _mutate_targets(
        self,
        symb: Symbol,
        edits: list[Symbol],
        base: Symbol,
        base_nodes: list[ts.Node],
        original: bool,
    ) -> dict[tuple[RawSymbol, str], tuple[Symbol, Symbol, list[ts.Node], int]]:
        """Check the edits of the template symbol symb, which mutates
        the node (or span) base (see _mutate_text), and return, by the
        raw target symbol and kind of each edit, its target and
        template, and the nodes of its target together with their depth
        below the nodes of the base."""
        symbols = self._symbols
        targets: dict[
            tuple[RawSymbol, str], tuple[Symbol, Symbol, list[ts.Node], int]
        ] = {}
        for edit in edits:
            function = symbols.function(edit)
            kind = None if function is None else EDIT_KINDS.get(function[0])
            if (
                function is None
                or kind is None
                or len(function[1]) != 2
                or not (
                    symbols.node_id(to_symbol(function[1][0])) is not None
                    or (
                        kind in SPAN_EDIT_KINDS
                        and symbols.is_span(to_symbol(function[1][0]))
                    )
                )
            ):
                raise ValueError(
                    f"Symbol {edit} in template {symb} is not an edit of a node "
                    "(or for replace, of a span)."
                )
            target_symb, template = to_symbol(function[1][0]), to_symbol(function[1][1])
            _, nodes = self.locate_target(target_symb, original)
            depth = _depth_in(nodes[0], base_nodes)
            if depth is None or _depth_in(nodes[-1], base_nodes) is None:
                raise ValueError(
                    self.node_message(
                        target_symb,
                        f"Target of edit {edit} in template {symb} is not "
                        f"inside the mutated {base}.",
                    )
                )
            key = (function[1][0], kind)
            if key in targets:
                raise ValueError(
                    self.node_message(
                        target_symb,
                        f"Multiple {kind} edits defined for node in "
                        f"template {symb}, expected at most one.",
                    )
                )
            targets[key] = (target_symb, template, nodes, depth)
        for key, (replaced_symb, _, replaced, _) in targets.items():
            if key[1] == "replace":
                self._check_inside_replaced(symb, key, replaced_symb, replaced, targets)
        return targets

    def _check_inside_replaced(  # pylint: disable=too-many-arguments
        self,
        symb: Symbol,
        replaced_key: tuple[RawSymbol, str],
        replaced_symb: Symbol,
        replaced: list[ts.Node],
        targets: dict[tuple[RawSymbol, str], tuple[Symbol, Symbol, list[ts.Node], int]],
    ) -> None:
        """Check that no target of an edit of the template symbol symb
        is inside the nodes replaced by the edit with the given key,
        except for the edits prepending to the first one and appending
        to the last one."""
        start, end = replaced[0].start_byte, replaced[-1].end_byte
        for key, (target_symb, _, nodes, _) in targets.items():
            name = key[1]
            if key == replaced_key:
                continue
            if name == "prepend" and nodes[0] == replaced[0]:
                continue
            if name == "append" and nodes[-1] == replaced[-1]:
                continue
            # a node inside the replaced nodes is within their bytes,
            # which is cheaper to check than walking up its ancestors
            if any(
                start <= node.start_byte
                and node.end_byte <= end
                and _depth_in(node, replaced) is not None
                for node in nodes
            ):
                raise ValueError(
                    self.node_message(
                        target_symb,
                        f"Edit of node in template {symb} is inside "
                        f"{replaced_symb}, which is replaced.",
                    )
                )

    def _locate_template_node(
        self, symb: Symbol, locate_node: NodeLocator
    ) -> tuple[Source, ts.Node]:
        located = locate_node(symb)
        if located is None:
            raise ValueError(
                f"Symbol {symb} could not be converted to string, "
                "as it is not the identifier of a node."
            )
        return located
