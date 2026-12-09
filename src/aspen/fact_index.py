"""The facts representing a source, indexed by the nodes of its tree,
so that the facts of changed subtrees can be replaced after an edit
without querying the whole fact base.

Reification creates several facts per node of a tree, which makes the
cost of creating a symbol dominate it. The python API of clingo creates
symbols via cffi, allocating buffers for the arguments and the result
on each call, which takes several times as long as the call itself.
Hence, the facts are created by calling the C API of clingo directly,
reusing buffers, and are stored as raw symbols (the integers that
clingo.Symbol wraps), which are also cheaper to hash than
clingo.Symbol-s. They are only wrapped into clingo.Symbol-s when
handed out.
"""

import gc
from contextlib import contextmanager
from typing import Iterator, Optional, Sequence

import tree_sitter as ts

# pylint: disable=protected-access
from clingo import _internal
from clingo.backend import Backend
from clingo.symbol import Symbol

# the cffi module of clingo, as imported by clingo
_ffi = _internal._ffi  # type: ignore[attr-defined]
_lib = _internal._lib  # type: ignore[attr-defined]

_create_function = _lib.clingo_symbol_create_function
_create_string = _lib.clingo_symbol_create_string

# string symbols by text; the texts of strings recur (types, field
# names, leaf texts), and clingo keeps string symbols alive forever
_STRINGS: dict[str, int] = {}


def _string(text: str) -> int:
    """The raw string symbol with the given text."""
    raw = _STRINGS.get(text)
    if raw is None:
        result = _ffi.new("clingo_symbol_t*")
        _internal._handle_error(_create_string(text.encode(), result))
        raw = _STRINGS[text] = result[0]
    return raw


def _function(name: bytes, arguments: Sequence[int]) -> int:
    """The raw function symbol with the given name and raw arguments."""
    result = _ffi.new("clingo_symbol_t*")
    _internal._handle_error(
        _create_function(name, list(arguments), len(arguments), True, result)
    )
    return int(result[0])


@contextmanager
def gc_paused() -> Iterator[None]:
    """Pause the cyclic garbage collector.

    Reification and processing the model of a transformation step
    allocate many objects, which triggers collections that scan all
    objects alive, e.g. the fact indices of all sources and the symbols
    of a model, making their cost grow faster than the size of the
    sources. The objects allocated hardly form cycles, so there is
    little to collect anyway; any cycles are collected once the
    collector is resumed."""
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def raw_symbol(symbol: Symbol) -> int:
    """The raw form of a symbol."""
    return int(symbol._rep)


class NodeFacts:  # pylint: disable=too-few-public-methods
    """The raw facts describing a node: its attributes, its field and
    its child/2 fact, and the next_sibling/2 fact linking it to its
    next sibling, along with the raw identifiers of its parent and
    children."""

    __slots__ = ("parent", "children", "facts", "next_sibling")

    def __init__(self, parent: Optional[int] = None) -> None:
        self.parent = parent
        self.children: list[int] = []
        self.facts: list[int] = []
        self.next_sibling: Optional[int] = None


class SourceFacts:
    """The facts representing a source, in the order they were added,
    with the facts describing nodes indexed by node identifier. Node
    identifiers and facts are kept as raw symbols."""

    def __init__(self) -> None:
        # dicts keep the insertion order, and allow removing facts in
        # constant time
        self._facts: dict[int, None] = {}
        self.nodes: dict[int, NodeFacts] = {}
        self.root: Optional[int] = None
        # the positions of the children of parents, computed when a
        # path through the parent is first needed, and dropped when
        # its children change
        self._positions: dict[int, dict[int, int]] = {}

    def __iter__(self) -> Iterator[Symbol]:
        return map(Symbol, self._facts)

    def __len__(self) -> int:
        return len(self._facts)

    def add(self, fact: Symbol) -> None:
        """Add a fact not describing a node."""
        self._facts[raw_symbol(fact)] = None

    def add_to_backend(self, backend: Backend) -> None:
        """Add the facts to a backend of a clingo.Control."""
        rep = backend._rep
        symbol = _ffi.new("clingo_symbol_t*")
        atom = _ffi.new("clingo_atom_t[1]")
        add_atom, add_rule, null = (
            _lib.clingo_backend_add_atom,
            _lib.clingo_backend_rule,
            _ffi.NULL,
        )
        for fact in self._facts:
            symbol[0] = fact
            if not add_atom(rep, symbol, atom) or not add_rule(  # nocoverage
                rep, False, atom, 1, null, 0
            ):
                _internal._handle_error(False)

    def reify_subtree(
        self,
        subtree_root: ts.Node,
        subtree_root_id: Symbol,
        ids: Iterator[Symbol],
        encoding: str,
        is_tree_root: bool = False,
    ) -> int:
        """Reify the subtree of a tree-sitter node, whose identifier is
        given, taking the identifiers of its descendants from ids, and
        return the raw identifier of its root, which is not linked to a
        parent.

        Syntax errors are reified as error/1 and missing/1 facts. The
        root of a whole tree (is_tree_root) has no leaf_text/2 fact.
        """
        with gc_paused():
            return self._reify_subtree(
                subtree_root, raw_symbol(subtree_root_id), ids, encoding, is_tree_root
            )

    def _reify_subtree(
        self,
        subtree_root: ts.Node,
        root_id: int,
        ids: Iterator[Symbol],
        encoding: str,
        is_tree_root: bool,
    ) -> int:
        # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        facts, nodes = self._facts, self.nodes
        create = _create_function
        args = _ffi.new("clingo_symbol_t[2]")
        result = _ffi.new("clingo_symbol_t*")
        node_facts = nodes[root_id] = NodeFacts()
        stack = [(root_id, subtree_root, node_facts)]
        # The facts are created inline, as calling a function for each
        # of them adds significantly to the cost of reification.
        while stack:
            node_id, node, node_facts = stack.pop()
            own = node_facts.facts
            args[0] = node_id
            if not create(b"node", args, 1, True, result):  # nocoverage
                _internal._handle_error(False)
            fact = result[0]
            facts[fact] = None
            own.append(fact)
            is_error = node.is_error
            # we don't reify the type of error nodes as we mark them
            # via error(Node), making the fact type(Node, "ERROR")
            # redundant.
            if node.is_named and not is_error:
                args[1] = _string(node.type)
                if not create(b"type", args, 2, True, result):  # nocoverage
                    _internal._handle_error(False)
                fact = result[0]
                facts[fact] = None
                own.append(fact)
            if is_error:
                if not create(b"error", args, 1, True, result):  # nocoverage
                    _internal._handle_error(False)
                fact = result[0]
                facts[fact] = None
                own.append(fact)
            if node.is_missing:
                if not create(b"missing", args, 1, True, result):  # nocoverage
                    _internal._handle_error(False)
                fact = result[0]
                facts[fact] = None
                own.append(fact)
            if node.is_extra:  # nocoverage
                if not create(b"extra", args, 1, True, result):
                    _internal._handle_error(False)
                fact = result[0]
                facts[fact] = None
                own.append(fact)
            children = node.children
            if not children:
                text = node.text
                if text is not None and (node_id != root_id or not is_tree_root):
                    args[1] = _string(text.decode(encoding))
                    if not create(b"leaf_text", args, 2, True, result):  # nocoverage
                        _internal._handle_error(False)
                    fact = result[0]
                    facts[fact] = None
                    own.append(fact)
                continue
            child_ids = node_facts.children
            field_name_for_child = node.field_name_for_child
            prev_facts: Optional[NodeFacts] = None
            for idx, child in enumerate(children):
                child_id = raw_symbol(next(ids))
                child_facts = nodes[child_id] = NodeFacts(node_id)
                child_ids.append(child_id)
                if prev_facts is not None:
                    args[0] = child_ids[-2]
                    args[1] = child_id
                    if not create(b"next_sibling", args, 2, True, result):  # nocoverage
                        _internal._handle_error(False)
                    fact = result[0]
                    facts[fact] = None
                    prev_facts.next_sibling = fact
                args[0] = node_id
                args[1] = child_id
                if not create(b"child", args, 2, True, result):  # nocoverage
                    _internal._handle_error(False)
                fact = result[0]
                facts[fact] = None
                child_facts.facts.append(fact)
                field_name = field_name_for_child(idx)
                if field_name is not None:
                    args[0] = child_id
                    args[1] = _string(field_name)
                    if not create(b"field", args, 2, True, result):  # nocoverage
                        _internal._handle_error(False)
                    fact = result[0]
                    facts[fact] = None
                    child_facts.facts.append(fact)
                prev_facts = child_facts
                stack.append((child_id, child, child_facts))
        return root_id

    def node_at_path(self, path: Sequence[int]) -> int:
        """The raw identifier of the node reached from the root by
        following the given child indices."""
        if self.root is None:  # nocoverage
            raise ValueError("Source has no root node.")
        node = self.root
        for idx in path:
            node = self.nodes[node].children[idx]
        return node

    def path_of(self, node: int) -> list[int]:
        """The child indices leading from the root to the node with the
        given raw identifier."""
        nodes, positions = self.nodes, self._positions
        path: list[int] = []
        parent = nodes[node].parent
        while parent is not None:
            parent_positions = positions.get(parent)
            if parent_positions is None:
                parent_positions = positions[parent] = {
                    child: idx for idx, child in enumerate(nodes[parent].children)
                }
            path.append(parent_positions[node])
            node, parent = parent, nodes[parent].parent
        path.reverse()
        return path

    def replace_children(
        self,
        parent: int,
        start: int,
        count: int,
        new_children: Sequence[tuple[ts.Node, Optional[str]]],
        *,
        ids: Iterator[Symbol],
        encoding: str,
    ) -> None:
        """Replace count consecutive children of parent, starting at
        index start, by the given tree-sitter nodes, along with their
        field names, removing the facts of the subtrees of the old
        children and adding those of the new ones.
        """
        children = self.nodes[parent].children
        end = start + count
        prev_sibling = children[start - 1] if start > 0 else None
        next_sibling = children[end] if end < len(children) else None
        if prev_sibling is not None:
            self._unset_next_sibling(prev_sibling)
        self._remove_subtrees(children[start:end])
        new_ids: list[int] = []
        for node, field_name in new_children:
            node_id = self.reify_subtree(node, next(ids), ids, encoding)
            node_facts = self.nodes[node_id]
            node_facts.parent = parent
            if prev_sibling is not None:
                self._set_next_sibling(prev_sibling, node_id)
            self._add_node_fact(node_facts, _function(b"child", (parent, node_id)))
            if field_name is not None:
                self._add_node_fact(
                    node_facts, _function(b"field", (node_id, _string(field_name)))
                )
            prev_sibling = node_id
            new_ids.append(node_id)
        if prev_sibling is not None and next_sibling is not None:
            self._set_next_sibling(prev_sibling, next_sibling)
        children[start:end] = new_ids
        self._positions.pop(parent, None)

    def _add_node_fact(self, node_facts: NodeFacts, fact: int) -> None:
        self._facts[fact] = None
        node_facts.facts.append(fact)

    def _set_next_sibling(self, node: int, next_sibling: int) -> None:
        fact = _function(b"next_sibling", (node, next_sibling))
        self.nodes[node].next_sibling = fact
        self._facts[fact] = None

    def _unset_next_sibling(self, node: int) -> None:
        node_facts = self.nodes[node]
        if node_facts.next_sibling is not None:
            del self._facts[node_facts.next_sibling]
            node_facts.next_sibling = None

    def _remove_subtrees(self, roots: list[int]) -> None:
        stack = list(roots)
        while stack:
            node = stack.pop()
            node_facts = self.nodes.pop(node)
            self._positions.pop(node, None)
            for fact in node_facts.facts:
                del self._facts[fact]
            if node_facts.next_sibling is not None:
                del self._facts[node_facts.next_sibling]
            stack.extend(node_facts.children)
