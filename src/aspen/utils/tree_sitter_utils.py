"""
Utilities related to tree-sitter.
"""

import os
import re
from typing import NamedTuple, Optional

import tree_sitter as ts

from aspen.utils.log import get_logger

logger = get_logger(__name__)

EditRange = tuple[int, int, int, ts.Point, ts.Point, ts.Point]

NL_PATTERN = re.compile(b"\n")

ByteRange = tuple[int, int]


def pprint_node(ts_node: ts.Node) -> None:  # nocoverage
    """Pretty-prints the string representation of a tree-sitter Tree."""

    formatted_str = ""
    sep = " " * 2
    tab_count = 0
    for token in str(ts_node).split():
        if token.endswith(":"):
            formatted_str += " " + token + " "
            continue
        l = len(token) - len(token.lstrip("("))
        r = len(token) - len(token.rstrip(")"))
        tab_count = tab_count + l - r
        formatted_str += token + os.linesep + sep * tab_count
    print(formatted_str)


def print_supertypes(lang: ts.Language) -> None:  # nocoverage
    """Prints all supertype and their respective subtypes defined in a grammar."""
    for supertype in lang.supertypes:
        supertype_name = lang.node_kind_for_id(supertype)
        if supertype_name is not None:
            print(supertype_name + ":")
        subtype_str = ""
        for subtype_id in lang.subtypes(supertype):
            subtype = lang.node_kind_for_id(subtype_id)
            if subtype is None:
                continue
            subtype_str += subtype + ", "
        print(subtype_str)


def print_changed_ranges(old_tree: ts.Tree, new_tree: ts.Tree) -> None:  # nocoverage
    """Print changed ranges after editing tree."""
    for changed_range in old_tree.changed_ranges(new_tree):
        print("Changed range:")
        print(f"  Start point {changed_range.start_point}")
        print(f"  Start byte {changed_range.start_byte}")
        print(f"  End point {changed_range.end_point}")
        print(f"  End byte {changed_range.end_byte}")


def get_node_at_path(tree: ts.Tree, path: list[int], reverse: bool = False) -> ts.Node:
    """Given an input tree and a path, represented as a sequence of
    integer indices (in reverse order by default), retrieve the node found at the
    path in the tree.

    """
    if reverse:
        path.reverse()
    current_node = tree.root_node
    while path:
        idx = path.pop()
        child_node = current_node.child(idx)
        if child_node is None:  # nocoverage
            raise ValueError("No node found at path.")
        current_node = child_node
    return current_node


def calc_edit_range(
    start_byte: int,
    old_end_byte: int,
    start_point: ts.Point,
    old_end_point: ts.Point,
    replacement: bytes,
) -> EditRange:
    """Calculate start/end bytes and points for an arbitrary replacement"""
    new_end_byte = start_byte + len(replacement)
    num_newline = len(NL_PATTERN.findall(replacement))
    if num_newline == 0:
        new_end_col = start_point.column + len(replacement)
    else:
        new_end_col = len(replacement.split(b"\n")[-1])
    new_end_point = ts.Point(row=start_point.row + num_newline, column=new_end_col)
    edit_range = (
        start_byte,
        old_end_byte,
        new_end_byte,
        start_point,
        old_end_point,
        new_end_point,
    )
    logger.debug(
        (
            "Calculated range for edit: start byte: %s, old end byte: %s, "
            "new end byte: %s, start point: %s, old end point: %s, new end point:%s."
        ),
        *edit_range,
    )
    return edit_range


def calc_node_edit_range(node: ts.Node, replacement: bytes) -> EditRange:
    """Calculate start/end bytes and points for a node edit."""
    start_byte = node.start_byte
    old_end_byte = node.end_byte
    start_point = node.start_point
    old_end_point = node.end_point
    return calc_edit_range(
        start_byte, old_end_byte, start_point, old_end_point, replacement
    )


def calc_node_append_range(node: ts.Node, to_append: bytes) -> EditRange:
    """Calculate start/end bytes and points for appending text after node."""
    start_byte = node.end_byte
    old_end_byte = node.end_byte
    start_point = node.end_point
    old_end_point = node.end_point
    return calc_edit_range(
        start_byte, old_end_byte, start_point, old_end_point, to_append
    )


def calc_node_prepend_range(node: ts.Node, to_prepend: bytes) -> EditRange:
    """Calculate start/end bytes and points for prepending text before node."""
    start_byte = node.start_byte
    old_end_byte = node.start_byte
    start_point = node.start_point
    old_end_point = node.start_point
    return calc_edit_range(
        start_byte, old_end_byte, start_point, old_end_point, to_prepend
    )


def edit_tree(
    tree: ts.Tree,
    edit_range: EditRange,
    replacement: bytes,
    old_source: Optional[bytes] = None,
) -> bytes:
    """Edit a node in the tree by replacing with the given text.

    Note that this function does not re-parse the tree."""

    start_byte, old_end_byte, new_end_byte, start_point, old_end_point, new_end_point = (
        edit_range
    )
    if old_source is None:  # nocoverage
        if tree.root_node.text is None:
            raise ValueError
        old_source = tree.root_node.text
    new_source = old_source[0:start_byte] + replacement + old_source[old_end_byte:]
    tree.edit(
        start_byte, old_end_byte, new_end_byte, start_point, old_end_point, new_end_point
    )
    return new_source


class Change(NamedTuple):
    """A change of a list of consecutive siblings in the old tree into
    a list of consecutive siblings in the new tree.

    The old siblings are located by the path of their parent in the
    old tree (the indices of the children to traverse to reach it from
    the root) and the index of the first of them among the children of
    that parent; the new siblings by their parent in the new tree and
    the index of the first of them among its children."""

    old_parent_path: tuple[int, ...]
    old_start: int
    old_siblings: list[ts.Node]
    new_parent: ts.Node
    new_start: int
    new_siblings: list[ts.Node]


def _find_reused_children(
    old_children: list[ts.Node], new_children: list[ts.Node]
) -> list[tuple[int, int]]:
    """Find pairs of indices (old_idx, new_idx) of children that are
    literally the same node, reused verbatim across the edit.

    Tree-sitter reuses a node's identity (its ``id``) across an
    incremental edit and re-parse whenever that node's subtree is
    unaffected by the edit: "if a new tree is created based on an older
    tree, and a node from the old tree is reused in the process, then
    that node will have the same id in both trees" (tree-sitter docs).
    Two children sharing an id are therefore guaranteed structurally
    identical, and since edits never reorder siblings, matches occur in
    the same relative order in both sequences.

    """
    new_index_by_id = {child.id: idx for idx, child in enumerate(new_children)}
    matches: list[tuple[int, int]] = []
    last_new_idx = -1
    for old_idx, child in enumerate(old_children):
        new_idx = new_index_by_id.get(child.id)
        if new_idx is not None and new_idx > last_new_idx:
            matches.append((old_idx, new_idx))
            last_new_idx = new_idx
    return matches


def _reified_attrs(node: ts.Node) -> tuple[object, ...]:
    """The attributes of a node that determine its reification, along
    with its position."""
    return (
        node.start_byte,
        node.end_byte,
        node.type,
        node.is_named,
        node.is_error,
        node.is_missing,
        node.is_extra,
        [node.field_name_for_child(idx) for idx in range(node.child_count)],
    )


def _same_reification(old: ts.Node, new: ts.Node) -> bool:
    """Whether the subtrees rooted at old and new are reified into the
    same facts, up to node identifiers: they agree on the types, flags
    and leaf texts of their nodes, and on the field names of their
    children. The field names of old and new themselves are not
    compared.

    The texts of nodes of the old tree are no longer available after it
    has been edited. Instead, editing marks the old nodes affected by
    the edit as changed, and shifts the positions of all other old
    nodes to their positions in the edited text. Hence, the subtree of
    old has the same leaf texts as that of new if old is unchanged and
    its nodes span the same bytes as those of new; otherwise they are
    considered different."""
    if old.has_changes:
        return False
    stack = [(old, new)]
    while stack:
        o, n = stack.pop()
        if _reified_attrs(o) != _reified_attrs(n):
            return False
        stack.extend(zip(o.children, n.children))
    return True


def _refine_change(
    *,
    old_path: tuple[int, ...],
    old_parent: ts.Node,
    old_start: int,
    old_siblings: list[ts.Node],
    new_parent: ts.Node,
    new_start: int,
    new_siblings: list[ts.Node],
) -> list[Change]:
    """Refine the change of old_siblings into new_siblings, which start
    at the given child indices of their parents; old_path is the path
    of old_parent.

    Tree-sitter does not reuse every unaffected node across a re-parse,
    so a change may contain siblings whose subtrees are unchanged.
    These are trimmed from both ends of the change, keeping at least
    one pair of siblings to anchor the change if the numbers of old and
    new siblings differ. If the remaining old and new siblings
    correspond one to one by type, the change is split into a change
    per pair of changed siblings, narrowed to their children.
    As changes are applied independently of each other, this is only
    done for consecutive changed pairs that can all be narrowed, so
    that no two changes are adjacent; otherwise these pairs remain a
    single change."""

    def same(old_idx: int, new_idx: int) -> bool:
        return old_parent.field_name_for_child(
            old_start + old_idx
        ) == new_parent.field_name_for_child(new_start + new_idx) and _same_reification(
            old_siblings[old_idx], new_siblings[new_idx]
        )

    num_old, num_new = len(old_siblings), len(new_siblings)
    max_trim = min(num_old, num_new) - (num_old != num_new)
    prefix = 0
    while prefix < max_trim and same(prefix, prefix):
        prefix += 1
    suffix = 0
    while prefix + suffix < max_trim and same(num_old - suffix - 1, num_new - suffix - 1):
        suffix += 1
    old_siblings = old_siblings[prefix : num_old - suffix]
    new_siblings = new_siblings[prefix : num_new - suffix]
    old_start += prefix
    new_start += prefix
    if len(old_siblings) != len(new_siblings) or any(
        o.type != n.type for o, n in zip(old_siblings, new_siblings)
    ):
        return [
            Change(old_path, old_start, old_siblings, new_parent, new_start, new_siblings)
        ]
    changes: list[Change] = []
    run: list[int] = []
    for idx in range(len(old_siblings) + 1):
        if idx < len(old_siblings) and not same(idx, idx):
            run.append(idx)
            continue
        if all(
            old_siblings[i].child_count > 0 and new_siblings[i].child_count > 0
            for i in run
        ):
            for i in run:
                changes.extend(
                    _diff_children(
                        old_siblings[i], new_siblings[i], (*old_path, old_start + i)
                    )
                )
        else:
            changes.append(
                Change(
                    old_path,
                    old_start + run[0],
                    [old_siblings[i] for i in run],
                    new_parent,
                    new_start + run[0],
                    [new_siblings[i] for i in run],
                )
            )
        run = []
    return changes


def _diff_children(
    old_node: ts.Node,
    new_node: ts.Node,
    old_path: tuple[int, ...] = (),
    top_level: bool = False,
) -> list[Change]:
    """Diff the children of two corresponding nodes (nodes occupying the
    same structural position in the old and new tree, e.g. both roots),
    returning the changes needed to turn old_node's children into
    new_node's children. old_path is the path of old_node.

    A change with an empty list of old siblings describes a pure
    insertion with no old node to anchor it to; callers of
    get_tree_changes can only make sense of such a change if it is a
    plain append at the very end of the whole source (``top_level``),
    since that is the only position that can be identified without an
    anchor. Everywhere else, a pure insertion is folded together with
    one adjacent reused node (which is then reported as changed too,
    even though only its neighbourhood changed) so that every change has
    a real node to anchor it to.

    """
    old_children = old_node.children
    new_children = new_node.children
    reused = _find_reused_children(old_children, new_children)
    changes: list[Change] = []
    old_pos = new_pos = 0
    last_fold_was_used = False
    for old_idx, new_idx in reused:
        old_gap = old_children[old_pos:old_idx]
        new_gap = new_children[new_pos:new_idx]
        old_start, new_start = old_pos, new_pos
        last_fold_was_used = False
        if not old_gap and new_gap:  # nocoverage
            # pure insertion right before this reused node: fold the
            # node in as an anchor, in place of excluding it as unchanged
            # note: in practice, I could not produce an instance where this
            # happens; it seems that a pure insertion always causes the
            # previous node before to get a new id, eveng though it is unchanged.
            # We might remove this code in the future, but leave it here for
            # now to be defensive
            old_gap = [old_children[old_idx]]
            new_gap = new_gap + [new_children[new_idx]]
            old_start = old_idx
            last_fold_was_used = True
        if old_gap or new_gap:
            changes.extend(
                _refine_change(
                    old_path=old_path,
                    old_parent=old_node,
                    old_start=old_start,
                    old_siblings=old_gap,
                    new_parent=new_node,
                    new_start=new_start,
                    new_siblings=new_gap,
                )
            )
        old_pos, new_pos = old_idx + 1, new_idx + 1
    # gap after the last reused node
    old_gap = old_children[old_pos:]
    new_gap = new_children[new_pos:]
    old_start, new_start = old_pos, new_pos
    if not old_gap and new_gap and not top_level:
        # trailing pure insertion with no root to fall back on: anchor
        # it to the last reused node, which is the only one left that
        # could possibly serve, extending the change it was already
        # folded into, or folding it in now if it wasn't needed there.
        if last_fold_was_used:  # nocoverage
            changes[-1] = changes[-1]._replace(
                new_siblings=changes[-1].new_siblings + new_gap
            )
            old_gap, new_gap = [], []
        elif reused:  # nocoverage
            last_reused_old, last_reused_new = reused[-1]
            old_gap = [old_children[last_reused_old]]
            new_gap = [new_children[last_reused_new]] + new_gap
            old_start, new_start = last_reused_old, last_reused_new
        # else: old_node had no children of its own to anchor to; only
        # reachable when old_node is the (possibly empty) tree root
    if old_gap or new_gap:
        changes.extend(
            _refine_change(
                old_path=old_path,
                old_parent=old_node,
                old_start=old_start,
                old_siblings=old_gap,
                new_parent=new_node,
                new_start=new_start,
                new_siblings=new_gap,
            )
        )
    return changes


def get_tree_changes(old_tree: ts.Tree, new_tree: ts.Tree) -> list[Change]:
    """Given an old tree, and a new tree that has just been re-parsed
    from the old one, calculate the changes that need to be made to
    old_tree (and data structures derived from old_tree) to get a tree
    isomorphic to new_tree.

    The necessary changes are returned as a list of Change-s, in the
    order of their positions in the old tree. Each contains two lists
    of sibling nodes, the first one from the old tree and the second
    one from the new tree, located by the path of their parent in the
    old tree. By replacing the old siblings with the new siblings in
    the old tree for each change in the returned list, the old tree
    becomes isomorphic to the new tree.

    """
    # note: when re-parsing, the root node id is always new, so I think the branch
    # below is not needed.
    # if old_tree.root_node.id == new_tree.root_node.id:
    #     return []
    if old_tree.root_node.type != new_tree.root_node.type:
        # The edit left text that tree-sitter cannot parse into the
        # expected top-level grammar rule at all (e.g. an unterminated
        # rule at the very end of the source), so the *root* node itself
        # would need replacing - not just some of its children. A
        # replacement of the root can't be expressed as a change to a
        # list of siblings (the root has no parent to splice it into),
        # so this can't be diffed incrementally; the caller needs to
        # re-reify the whole source instead.
        raise ValueError(
            "Old and new tree root nodes have different types "
            f"({old_tree.root_node.type!r} vs {new_tree.root_node.type!r}); "
            "the new tree cannot be expressed as sibling-level changes to "
            "the old tree and must be reified from scratch."
        )
    return _diff_children(old_tree.root_node, new_tree.root_node, top_level=True)


# Above this many candidates, an "expected" hint stops being a specific
# pointer to the mistake and starts being generic noise - see
# expected_symbols' docstring for why the list length varies so much.
_MAX_EXPECTED_HINT_SYMBOLS = 6


# Grammar-internal bookkeeping symbols that aren't meaningful to a human
# reading an "expected: ..." hint. Extend as needed.
_NOISE_SYMBOLS = {
    "line_comment",
    "block_comment",
    "end",
}


def _first_leaf(node: ts.Node) -> ts.Node:
    """The leftmost leaf descendant of `node` (itself, if already one)."""
    leaf = node
    while leaf.child_count > 0:
        leaf = leaf.children[0]
    return leaf


def _preceding_leaf(node: ts.Node) -> Optional[ts.Node]:
    """Find the last real, non-extra token that appears before `node` in
    document order, walking up through parents when `node` is the first
    child at its level, and skipping over extras (e.g. comments) - those
    are invisible to the grammar, so they carry no parse state of their
    own that's useful here."""
    anchor = node
    prev = anchor.prev_sibling
    while True:
        while prev is None and anchor.parent is not None:
            anchor = anchor.parent
            prev = anchor.prev_sibling
        if prev is None or not prev.is_extra:
            break
        anchor = prev
        prev = anchor.prev_sibling
    if prev is None:
        return None
    leaf = prev
    while leaf.child_count > 0:
        leaf = leaf.children[-1]
    return leaf


def _symbols_at_state(language: ts.Language, state: int) -> list[str]:
    iterator = language.lookahead_iterator(state)
    if iterator is None:  # nocoverage
        return []
    return sorted({iterator.current_symbol_name for _ in iterator} - _NOISE_SYMBOLS)


def expected_symbols(language: ts.Language, node: ts.Node) -> list[str]:
    """What the grammar would have accepted at `node`'s position.

    This follows tree-sitter's own recommendation (see
    Language.lookahead_iterator's docstring), which differs by node
    kind: for an ERROR node, use the lookahead iterator on its own
    first leaf's parse_state - that leaf is the token the parser
    actually choked on, so its state captures exactly where things
    went wrong. A MISSING node has no such leaf of its own, so the
    next best thing is the last real, non-extra leaf *before* it,
    using that leaf's next_parse_state. Anything that's neither ERROR
    nor MISSING falls back to the same preceding-leaf approach as
    MISSING, as the more general "what's valid at this position"
    query.

    Separately, tree-sitter merges "compatible" parse states that are
    reused across multiple unrelated grammar contexts (see
    https://github.com/tree-sitter/tree-sitter/issues/4711), which can
    inflate this list with symbols only valid in some other context.
    There's no way to filter those out from here;
    --disable-optimizations at grammar-generation time is the only
    fix, at the cost of a larger parse table, which we choose not to
    do for now.

    """
    if node.is_error:
        state = _first_leaf(node).parse_state
    else:
        leaf = _preceding_leaf(node)
        if leaf is None:
            return []
        state = leaf.next_parse_state
    return _symbols_at_state(language, state)


def _expected_hint(language: ts.Language, node: ts.Node) -> list[str]:
    """A short, specific "expected" list for an ERROR node, or none.

    Deliberately narrow: MISSING nodes already carry their one answer
    in node.type, so this is never called for them. For ERROR nodes,
    expected_symbols() is often either empty or very long (a generic
    "end of expression"-style continuation point, reused across many
    unrelated grammar contexts) - neither is worth showing. What's
    worth showing is the narrow case: right after a keyword-like
    token, where the parser has a small, specific set of valid
    continuations, typically because an almost-correct keyword was
    mistyped.

    """
    names = expected_symbols(language, node)
    if not names or len(names) > _MAX_EXPECTED_HINT_SYMBOLS:
        return []
    return names


def format_node_span(node: ts.Node, source_bytes: bytes, encoding: str) -> str:
    """Render the source line(s) spanned by node, with the span
    underlined by carets, see format_span."""
    return format_span(node, node, source_bytes, encoding)


def _line_at(source_bytes: bytes, byte: int, encoding: str) -> str:
    """The line of the source containing the given byte offset,
    without its line ending (the \r of \r\n line endings is not part
    of the line shown)."""
    start = source_bytes.rfind(b"\n", 0, byte) + 1
    end = source_bytes.find(b"\n", byte)
    if end == -1:
        end = len(source_bytes)
    return source_bytes[start:end].rstrip(b"\r").decode(encoding, errors="replace")


def format_span(first: ts.Node, last: ts.Node, source_bytes: bytes, encoding: str) -> str:
    """Render the source line(s) from the start of node first to the
    end of node last, with the span underlined by carets.

    A span within a single line gets that line, followed by one
    caret-underlined line. A span crossing multiple lines shows its
    first line (underlined from the start column to the end of that
    line) and its last line (underlined from the start of that line
    to the end column), with a single '...' line in between when the
    span covers more than two lines.

    Only the lines shown are extracted from the source, so that the
    cost does not depend on the size of the source.
    """
    start, end = first.start_point, last.end_point
    first_line = _line_at(source_bytes, first.start_byte, encoding)
    if start.row == end.row:
        width = max(1, end.column - start.column)
        caret = " " * start.column + "^" * width
        return f"{first_line}\n{caret}"
    first_caret = " " * start.column + "^" * max(1, len(first_line) - start.column)
    last_line = _line_at(source_bytes, last.end_byte, encoding)
    last_caret = "^" * max(1, end.column)
    parts = [first_line, first_caret]
    if end.row > start.row + 1:
        parts.append("...")
    parts.extend([last_line, last_caret])
    return "\n".join(parts)


def format_syntax_error(
    node: ts.Node,
    source_bytes: bytes,
    encoding: str,
    language: ts.Language,
    source_str: str,
) -> str:
    """Render a tree-sitter ERROR/MISSING node as a human-readable
    message: which source it came from (a file path, or a source id
    such as 's(0)' for stdin or any other in-memory source), its
    location, the offending source line(s) with the span underlined
    (see format_node_span), and - for ERROR nodes only, when there's
    a short and specific enough hint to be worth it (see
    _expected_hint) - a note of what the parser would have accepted
    instead.

    """
    start = node.start_point
    if node.is_missing:
        head = f"missing {node.type!r}"
    else:
        offending_text = (node.text or b"").decode(encoding, errors="replace")
        head = f"unexpected {offending_text!r}"
        hint = _expected_hint(language, node)
        if hint:
            head += f", expected one of: {', '.join(hint)}"
    span = format_node_span(node, source_bytes, encoding)
    return f"{source_str}:{start.row + 1}:{start.column}: {head}\n{span}"


def syntax_error_nodes(tree: ts.Tree) -> list[ts.Node]:
    """The ERROR and MISSING nodes of a parse tree. Every node of
    tree-sitter records whether it contains syntax errors, so only the
    subtrees containing them are visited, and a tree without syntax
    errors is checked in constant time."""
    error_nodes: list[ts.Node] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            error_nodes.append(node)
        if node.has_error:
            stack.extend(node.children)
    return error_nodes


def describe_change(change: Change) -> str:  # nocoverage
    """Describe a change detected in a parse tree after re-parsing via
    tree-sitter, for debug messages."""
    old_siblings, new_siblings = change.old_siblings, change.new_siblings
    old_range = (
        (old_siblings[0].start_point, old_siblings[-1].end_point)
        if old_siblings
        else (None, None)
    )
    new_range = (
        (new_siblings[0].start_point, new_siblings[-1].end_point)
        if new_siblings
        else (None, None)
    )
    return (
        f"Processing change of siblings {old_siblings} in old tree that changed "
        f"into siblings {new_siblings} in new tree, spanning range: "
        f"{old_range[0]}, {old_range[1]} in old tree and {new_range[0]}, "
        f"{new_range[1]} in new tree."
    )
