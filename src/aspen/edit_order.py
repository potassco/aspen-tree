"""The order in which the edits of a transformation step are applied.

Edits are identified by their indices, and described by their kind
("replace", "append" or "prepend") and the source and nodes of their
target, as edits are applied one after the other to the sources, each
at the position of its target in the source as edited so far.

Besides the dependencies derived by the transformation encoding (see
edit.lp), the following ones are added if possible:

- A replacement of nodes ending where an append or prepend inserts its
  text is applied first (see position_dependencies): tree-sitter extends
  the nodes ending at a position over text inserted there when editing
  a tree, so that the replacement would overwrite the inserted text
  otherwise. Such nodes are the last descendants of a node appended to,
  and, if there is no whitespace in between, the previous sibling of a
  node prepended to (and its last descendants).
- Replacements of the same text, such as of a node and its only child,
  are applied from the inner node to the outer one, so that the outer
  one overwrites the inner one (see nesting_dependencies), as for
  replacements of nodes starting at the same position (see order_edits).
"""

import heapq
from collections import defaultdict
from typing import Optional, Sequence

import tree_sitter as ts

from aspen.source import Source

# the kind of an edit, the source and nodes of its target, and the
# start and end of the nodes (which are read once, as reading them from
# tree-sitter nodes takes time)
LocatedEdit = tuple[str, Source, list[ts.Node], int, int]


def _insert_position(kind: str, start: int, end: int) -> int:
    """The position at which an append or prepend inserts its text."""
    return end if kind == "append" else start


def _depth(node: ts.Node) -> int:
    """The number of ancestors of node."""
    depth = 0
    parent = node.parent
    while parent is not None:
        depth += 1
        parent = parent.parent
    return depth


def nesting_dependencies(edits: Sequence[LocatedEdit]) -> list[tuple[int, int]]:
    """The pairs (A, B) of replacements of the same text, such as of a
    node and its only child, where A replaces nodes inside those B
    replaces, so that B overwrites A (as for replacements of nodes
    inside others starting at the same position, see order_edits)."""
    same_text: defaultdict[tuple[int, int, int], list[int]] = defaultdict(list)
    for idx, (kind, source, _, start, end) in enumerate(edits):
        if kind == "replace":
            same_text[(id(source), start, end)].append(idx)
    dependencies: list[tuple[int, int]] = []
    for replaces in same_text.values():
        if len(replaces) > 1:
            replaces.sort(key=lambda idx: -_depth(edits[idx][2][0]))
            dependencies.extend(zip(replaces, replaces[1:]))
    return dependencies


def position_dependencies(edits: Sequence[LocatedEdit]) -> list[tuple[int, int]]:
    """The pairs (R, I) of a replacement R of nodes ending where the
    append or prepend I inserts its text, see the module docstring."""
    replaced_ends: defaultdict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, (kind, source, _, _, end) in enumerate(edits):
        if kind == "replace":
            replaced_ends[(id(source), end)].append(idx)
    return [
        (replace, idx)
        for idx, (kind, source, _, start, end) in enumerate(edits)
        if kind != "replace"
        for replace in replaced_ends.get(
            (id(source), _insert_position(kind, start, end)), []
        )
    ]


def _key(edit: LocatedEdit, source_str: str, idx: int) -> tuple[str, int, int, int, int]:
    """The key of an edit for ordering edits whose dependencies are
    applied, see order_edits."""
    kind, _, _, start, end = edit
    if kind == "append":
        return source_str, -end, 0, -start, idx
    if kind == "prepend":
        return source_str, -start, 1, -end, idx
    return source_str, -start, 2, end, idx


def order_edits(
    edits: Sequence[LocatedEdit], dependencies: Sequence[tuple[int, int]]
) -> Optional[list[int]]:
    """Order the edits topologically, such that for each pair (A, B)
    of dependencies, A comes before B, or return None if the
    dependencies are cyclic.

    Among the edits whose dependencies are applied, the one at the
    latest position is applied next, so that the edits of a source are
    applied from its end towards its start as far as possible, which
    its EditBuffer handles in linear time. At the same position,
    appends (of inner nodes first) are applied before prepends (of
    outer nodes first), so that their texts end up in this order, and
    before replacements (of inner nodes first, so that a replacement of
    an outer node overwrites them, as when their starts differ).
    """
    successors: list[list[int]] = [[] for _ in edits]
    indegree = [0] * len(edits)
    for before, after in dependencies:
        successors[before].append(after)
        indegree[after] += 1
    source_strs: dict[int, str] = {}

    def entry(idx: int) -> tuple[str, int, int, int, int]:
        source = edits[idx][1]
        source_str = source_strs.get(id(source))
        if source_str is None:
            source_str = source_strs[id(source)] = str(source.id)
        return _key(edits[idx], source_str, idx)

    ready = [entry(idx) for idx, degree in enumerate(indegree) if degree == 0]
    heapq.heapify(ready)
    order: list[int] = []
    while ready:
        idx = heapq.heappop(ready)[-1]
        order.append(idx)
        for successor in successors[idx]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                heapq.heappush(ready, entry(successor))
    return order if len(order) == len(edits) else None
