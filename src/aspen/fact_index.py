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

The index consists of a few dicts mapping node identifiers to integers
or tuples of integers, rather than of objects per node, as the cyclic
garbage collector scans all objects alive in its collections, which
are triggered by allocations: objects per node would make the cost of
reification, and of anything allocating while the facts are alive,
grow faster than the size of the sources. A dict is scanned as one
object, and tuples of integers are untracked by the collector once it
has seen them.

Unnamed nodes (anonymous nodes such as punctuation and keywords, which
have no type/2 fact) can be left out of the facts, as they make up a
large share of the nodes of a tree and many encodings do not look at
them. Such nodes keep their place in the index, so that the paths and
positions of nodes are still those of the tree, but have no facts, and
next_sibling/2 links each reified node to the next reified one.
"""

from typing import Iterator, Optional, Sequence

import tree_sitter as ts

# pylint: disable=protected-access
from clingo import _internal
from clingo.backend import Backend
from clingo.symbol import Symbol

from aspen.symbols import NodeId, RawFact, RawSymbol

# the cffi module of clingo, as imported by clingo
_ffi = _internal._ffi  # type: ignore[attr-defined]
_lib = _internal._lib  # type: ignore[attr-defined]

_create_function = _lib.clingo_symbol_create_function
_create_string = _lib.clingo_symbol_create_string

# string symbols by text; the texts of strings recur (types, field
# names, leaf texts), and clingo keeps string symbols alive forever
_STRINGS: dict[str, RawSymbol] = {}

# the parent of a node not linked to a parent (raw symbols are not
# negative)
_NO_PARENT = NodeId(RawSymbol(-1))


def _string(text: str) -> RawSymbol:
    """The raw string symbol with the given text."""
    raw = _STRINGS.get(text)
    if raw is None:
        result = _ffi.new("clingo_symbol_t*")
        _internal._handle_error(_create_string(text.encode(), result))
        raw = _STRINGS[text] = result[0]
    return raw


def _function(name: bytes, arguments: Sequence[RawSymbol]) -> RawFact:
    """The raw fact with the given predicate name and raw arguments."""
    result = _ffi.new("clingo_symbol_t*")
    _internal._handle_error(
        _create_function(name, list(arguments), len(arguments), True, result)
    )
    fact: RawFact = result[0]
    return fact


# The raw forms of symbols are assigned to annotated variables rather
# than wrapped into their NewType, which would add a function call
# (raw_node_id is called for every reified node).


def raw_symbol(symbol: Symbol) -> RawSymbol:
    """The raw form of a symbol."""
    rep: RawSymbol = symbol._rep
    return rep


def raw_node_id(symbol: Symbol) -> NodeId:
    """The raw form of a symbol identifying a node."""
    node: NodeId = symbol._rep
    return node


class SourceFacts:  # pylint: disable=too-many-instance-attributes
    """The facts representing a source, in the order they were added,
    with the facts describing nodes indexed by node identifier. Node
    identifiers and facts are kept as raw symbols."""

    def __init__(
        self, unnamed: Optional[frozenset[str]] = None, fields: bool = True
    ) -> None:
        # the kinds of unnamed nodes to reify (None: all)
        self.unnamed = unnamed
        # whether to reify the fields of children (field/2)
        self.fields = fields
        # the nodes that are indexed but not reified
        self._dropped: set[NodeId] = set()
        # dicts keep the insertion order, and allow removing facts in
        # constant time
        self._facts: dict[RawFact, None] = {}
        # the parent of each node, also indexing which nodes exist
        self._parent: dict[NodeId, NodeId] = {}
        # the children of each node that has (or had) children
        self._children: dict[NodeId, tuple[NodeId, ...]] = {}
        # the facts describing each node: its attributes, and its
        # child/2 and field/2 facts
        self._own: dict[NodeId, tuple[RawFact, ...]] = {}
        # the next_sibling/2 fact linking a node to its next sibling
        self._next_sibling: dict[NodeId, RawFact] = {}
        self.root: Optional[NodeId] = None
        # the indices of the children of parents among their siblings,
        # computed when a path through the parent is first needed, and
        # dropped when its children change
        self._positions: dict[NodeId, dict[NodeId, int]] = {}

    def __iter__(self) -> Iterator[Symbol]:
        return map(Symbol, self._facts)

    def __len__(self) -> int:
        return len(self._facts)

    def reifies(self, node: ts.Node) -> bool:
        """Whether the given node is reified: named nodes and syntax
        errors always are, unnamed ones depending on unnamed."""
        unnamed = self.unnamed
        return (
            unnamed is None
            or node.is_named
            or node.is_error
            or node.is_missing
            or node.is_extra
            or node.type in unnamed
        )

    def has_node(self, node: RawSymbol) -> bool:
        """Whether the node with the given raw identifier is indexed."""
        return node in self._parent

    def add(self, fact: Symbol) -> None:
        """Add a fact not describing a node."""
        self._facts[RawFact(raw_symbol(fact))] = None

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
        *,
        is_tree_root: bool = False,
        parent_reified: bool = True,
    ) -> NodeId:
        """Reify the subtree of a tree-sitter node, whose identifier is
        given, taking the identifiers of its descendants from ids, and
        return the raw identifier of its root, which is not linked to a
        parent.

        Syntax errors are reified as error/1 and missing/1 facts. The
        root of a whole tree (is_tree_root) has no leaf_text/2 fact.
        Unnamed nodes not to be reified (see reifies()), and their
        descendants, are indexed without facts, as is the whole subtree
        if its parent has no facts (parent_reified).
        """
        # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        facts, parents, children_of, own_facts, next_siblings = (
            self._facts,
            self._parent,
            self._children,
            self._own,
            self._next_sibling,
        )
        create = _create_function
        args = _ffi.new("clingo_symbol_t[2]")
        result = _ffi.new("clingo_symbol_t*")
        # the facts created, read from result
        fact: RawFact
        child_ids: list[NodeId]
        root_id = raw_node_id(subtree_root_id)
        parents[root_id] = _NO_PARENT
        all_unnamed = self.unnamed is None
        fields = self.fields
        reifies, dropped = self.reifies, self._dropped
        # the nodes to reify, along with the facts linking them to their
        # parent, which are created along with those of their siblings,
        # and whether they get facts at all
        stack: list[tuple[NodeId, ts.Node, list[RawFact], bool]] = [
            (
                root_id,
                subtree_root,
                [],
                is_tree_root or (parent_reified and reifies(subtree_root)),
            )
        ]
        # The facts are created inline, as calling a function for each
        # of them adds significantly to the cost of reification.
        while stack:
            node_id, node, own, kept = stack.pop()
            if not kept:
                dropped.add(node_id)
                own_facts[node_id] = ()
                child_ids = []
                for child in node.children:
                    child_id = raw_node_id(next(ids))
                    parents[child_id] = node_id
                    child_ids.append(child_id)
                    stack.append((child_id, child, [], False))
                if child_ids:
                    children_of[node_id] = tuple(child_ids)
                continue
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
                own_facts[node_id] = tuple(own)
                continue
            own_facts[node_id] = tuple(own)
            child_ids = []
            field_name_for_child = node.field_name_for_child
            # the last child with facts, linked to the next one
            last_kept: Optional[NodeId] = None
            for idx, child in enumerate(children):
                child_id = raw_node_id(next(ids))
                parents[child_id] = node_id
                child_ids.append(child_id)
                if not (all_unnamed or reifies(child)):
                    stack.append((child_id, child, [], False))
                    continue
                if last_kept is not None:
                    args[0] = last_kept
                    args[1] = child_id
                    if not create(b"next_sibling", args, 2, True, result):  # nocoverage
                        _internal._handle_error(False)
                    fact = result[0]
                    facts[fact] = None
                    next_siblings[last_kept] = fact
                last_kept = child_id
                args[0] = node_id
                args[1] = child_id
                if not create(b"child", args, 2, True, result):  # nocoverage
                    _internal._handle_error(False)
                fact = result[0]
                facts[fact] = None
                child_own = [fact]
                field_name = field_name_for_child(idx) if fields else None
                if field_name is not None:
                    args[0] = child_id
                    args[1] = _string(field_name)
                    if not create(b"field", args, 2, True, result):  # nocoverage
                        _internal._handle_error(False)
                    fact = result[0]
                    facts[fact] = None
                    child_own.append(fact)
                stack.append((child_id, child, child_own, True))
            children_of[node_id] = tuple(child_ids)
        return root_id

    def node_at_path(self, path: Sequence[int]) -> NodeId:
        """The raw identifier of the node reached from the root by
        following the given child indices."""
        if self.root is None:  # nocoverage
            raise ValueError("Source has no root node.")
        node = self.root
        for idx in path:
            node = self._children[node][idx]
        return node

    def path_of(self, node: NodeId) -> list[int]:
        """The child indices leading from the root to the node with the
        given raw identifier."""
        parents, positions = self._parent, self._positions
        path: list[int] = []
        parent = parents[node]
        while parent != _NO_PARENT:
            parent_positions = positions.get(parent)
            if parent_positions is None:
                parent_positions = positions[parent] = {
                    child: idx for idx, child in enumerate(self._children[parent])
                }
            path.append(parent_positions[node])
            node, parent = parent, parents[parent]
        path.reverse()
        return path

    def replace_children(
        self,
        parent: NodeId,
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
        children = self._children.get(parent, ())
        end = start + count
        dropped = self._dropped
        parent_reified = parent not in dropped
        # the siblings with facts around the replaced children
        prev_sibling = next(
            (c for c in reversed(children[:start]) if c not in dropped), None
        )
        next_sibling = next((c for c in children[end:] if c not in dropped), None)
        if prev_sibling is not None:
            self._unset_next_sibling(prev_sibling)
        self._remove_subtrees(children[start:end])
        new_ids: list[NodeId] = []
        for node, field_name in new_children:
            node_id = self.reify_subtree(
                node, next(ids), ids, encoding, parent_reified=parent_reified
            )
            self._parent[node_id] = parent
            new_ids.append(node_id)
            if node_id in dropped:
                continue
            if prev_sibling is not None:
                self._set_next_sibling(prev_sibling, node_id)
            link = [_function(b"child", (parent, node_id))]
            if field_name is not None and self.fields:
                link.append(_function(b"field", (node_id, _string(field_name))))
            for fact in link:
                self._facts[fact] = None
            self._own[node_id] += tuple(link)
            prev_sibling = node_id
        if prev_sibling is not None and next_sibling is not None:
            self._set_next_sibling(prev_sibling, next_sibling)
        self._children[parent] = children[:start] + tuple(new_ids) + children[end:]
        self._positions.pop(parent, None)

    def _set_next_sibling(self, node: NodeId, next_sibling: NodeId) -> None:
        fact = _function(b"next_sibling", (node, next_sibling))
        self._next_sibling[node] = fact
        self._facts[fact] = None

    def _unset_next_sibling(self, node: NodeId) -> None:
        fact = self._next_sibling.pop(node, None)
        if fact is not None:
            del self._facts[fact]

    def _remove_subtrees(self, roots: Sequence[NodeId]) -> None:
        facts, parents, children_of, own_facts = (
            self._facts,
            self._parent,
            self._children,
            self._own,
        )
        dropped = self._dropped
        stack = list(roots)
        while stack:
            node = stack.pop()
            del parents[node]
            dropped.discard(node)
            self._positions.pop(node, None)
            for fact in own_facts.pop(node):
                del facts[fact]
            self._unset_next_sibling(node)
            stack.extend(children_of.pop(node, ()))
