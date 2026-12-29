"""Navigation over the message tree.

Every node has one parent and any number of children; regenerating creates a
sibling rather than replacing. The active path is the walk from the active
leaf back to the root, reversed — and that path alone is what gets sent to the
model.

All functions take a flat sequence of nodes (as stored in nodes.json) and are
pure. Node lists are small at this scale, so rebuilding the index per call is
cheaper than keeping a second structure in sync.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from sealedlore.models.node import Node


def index_nodes(nodes: Sequence[Node]) -> dict[str, Node]:
    return {node.id: node for node in nodes}


def path_to(nodes: Sequence[Node], leaf_id: str) -> list[Node]:
    """Root-to-leaf path ending at `leaf_id`."""
    index = index_nodes(nodes)
    if leaf_id not in index:
        raise KeyError(f"unknown node id: {leaf_id!r}")

    reversed_path: list[Node] = []
    seen: set[str] = set()
    current: str | None = leaf_id
    while current is not None:
        if current in seen:
            raise ValueError(f"cycle in node tree at {current!r}")
        seen.add(current)
        node = index.get(current)
        if node is None:
            raise ValueError(f"node {current!r} has a missing parent reference")
        reversed_path.append(node)
        current = node.parent_id

    reversed_path.reverse()
    return reversed_path


def active_path(nodes: Sequence[Node], active_leaf_id: str | None) -> list[Node]:
    if active_leaf_id is None:
        return []
    try:
        return path_to(nodes, active_leaf_id)
    except KeyError as exc:
        # A story whose file names a current message it doesn't hold: said
        # as a damaged story is (ValueError), never a lookup that failed.
        raise ValueError(
            f"the story's current message {active_leaf_id!r} is not among its messages"
        ) from exc


def _reaches_a_root(index: Mapping[str, Node], node_id: str) -> bool:
    seen: set[str] = set()
    current: str | None = node_id
    while current is not None:
        node = index.get(current)
        if node is None or current in seen:
            return False
        seen.add(current)
        current = node.parent_id
    return True


def _whole(index: Mapping[str, Node]) -> set[str]:
    """Every id whose path back to a root is whole: no missing parent, no
    cycle. One walk per line, each message settled once."""
    settled: dict[str, bool] = {}
    for start in index:
        line: list[str] = []
        on_line: set[str] = set()
        current: str | None = start
        verdict = True
        while current is not None:
            if current in settled:
                verdict = settled[current]
                break
            node = index.get(current)
            if node is None or current in on_line:
                verdict = False
                break
            line.append(current)
            on_line.add(current)
            current = node.parent_id
        for node_id in line:
            settled[node_id] = verdict
    return {node_id for node_id, whole in settled.items() if whole}


def mend(nodes: Sequence[Node]) -> int:
    """Make every message one that can be shown, and say how many began a
    line of their own for it: none in a story SealedLore wrote, but a file
    edited by hand, or made by something else, can name a parent it doesn't
    hold, or messages that follow each other in a circle, and then no message
    of its story could be shown at all. Such a message becomes a first
    message, with whatever follows it. What each lists as following it is put
    right too: `parent_id` says where a message belongs."""
    index = index_nodes(nodes)
    cut = 0
    settled: set[str] = set()
    for start in index.values():
        line: set[str] = set()
        node = start
        while node.id not in settled:
            line.add(node.id)
            if node.parent_id is None:
                break
            parent = index.get(node.parent_id)
            if parent is None or parent.id in line:
                node.parent_id = None
                cut += 1
                break
            node = parent
        settled |= line
    following: dict[str, list[str]] = {}
    for node in index.values():
        if node.parent_id is not None:
            following.setdefault(node.parent_id, []).append(node.id)
    for node in index.values():
        children = [c for c in node.children if c not in index or index[c].parent_id == node.id]
        children = list(dict.fromkeys([*children, *following.get(node.id, ())]))
        if children != node.children:
            node.children = children
    return cut


def standing_leaf(
    nodes: Sequence[Node], leaf_id: str | None, *, earlier: Sequence[Node] = ()
) -> str | None:
    """`leaf_id` when its path is whole; else the message nearest it whose
    path is.

    A story's files are saved one after another, so a crash between two can
    leave story.json naming a message nodes.json never got (or one a
    deletion took out of it). Nearest is first the leaf's own line, as
    `earlier` (the previous nodes.json) recorded it, walked up to the first
    message still here; else the newest message here whose path is whole;
    else none."""
    if leaf_id is None:
        return None
    index = index_nodes(nodes)
    if _reaches_a_root(index, leaf_id):
        return leaf_id
    whole = _whole(index)
    before = index_nodes(earlier)
    seen: set[str] = set()
    current = before[leaf_id].parent_id if leaf_id in before else None
    while current is not None and current not in seen:
        seen.add(current)
        if current in whole:
            return current
        node = before.get(current)
        current = node.parent_id if node is not None else None
    # Nodes are appended as they are made, so among equal times the later
    # in the list is the newer.
    newest = [
        (node.created_at, position, node.id)
        for position, node in enumerate(nodes)
        if node.id in whole
    ]
    return max(newest)[2] if newest else None


def roots(nodes: Sequence[Node]) -> list[Node]:
    return [node for node in nodes if node.parent_id is None]


def children_of(nodes: Sequence[Node], node_id: str) -> list[Node]:
    index = index_nodes(nodes)
    parent = index.get(node_id)
    if parent is None:
        raise KeyError(f"unknown node id: {node_id!r}")
    return [index[child_id] for child_id in parent.children if child_id in index]


def siblings_of(nodes: Sequence[Node], node_id: str) -> list[Node]:
    """All nodes sharing a parent with `node_id`, including it, in order."""
    index = index_nodes(nodes)
    node = index.get(node_id)
    if node is None:
        raise KeyError(f"unknown node id: {node_id!r}")
    if node.parent_id is None:
        return roots(nodes)
    return children_of(nodes, node.parent_id)


def sibling_position(nodes: Sequence[Node], node_id: str) -> tuple[int, int]:
    """1-based position and sibling count, for the variant cycler (`‹ 2 / 4 ›`)."""
    group = siblings_of(nodes, node_id)
    ids = [node.id for node in group]
    return ids.index(node_id) + 1, len(ids)


def leaves(nodes: Sequence[Node]) -> list[Node]:
    return [node for node in nodes if not node.children]


def subtree_ids(nodes: Sequence[Node], node_id: str) -> list[str]:
    """`node_id` and every descendant, depth-first."""
    index = index_nodes(nodes)
    if node_id not in index:
        raise KeyError(f"unknown node id: {node_id!r}")

    collected: list[str] = []
    stack = [node_id]
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        collected.append(current)
        node = index.get(current)
        if node is not None:
            stack.extend(reversed(node.children))
    return collected


def link_child(parent: Node, child: Node) -> None:
    """Attach `child` to `parent`, keeping both sides of the link consistent."""
    child.parent_id = parent.id
    if child.id not in parent.children:
        parent.children.append(child.id)


def takes_of(
    nodes: Sequence[Node],
    node_id: str,
    active_ids: set[str],
    index: Mapping[str, Node] | None = None,
) -> list[Node]:
    """The takes of a passage, in order: the passages answering the same
    author turn. A take swaps in place, so at most one of them carries the
    story on. A sibling carrying a story of its own that isn't the one being
    read (a fork made before takes swapped in place) is a line of its own,
    not a take; so is anything that isn't a passage. `index` is
    `index_nodes(nodes)`, for callers asking about many passages at once."""
    index = index if index is not None else index_nodes(nodes)
    node = index.get(node_id)
    if node is None:
        raise KeyError(f"unknown node id: {node_id!r}")
    parent = index.get(node.parent_id) if node.parent_id else None
    if node.kind != "assistant" or parent is None or parent.kind != "user":
        return [node]
    # A branch's own first passage has takes of its own: the same name.
    group = [
        index[c]
        for c in parent.children
        if c in index
        and index[c].kind == "assistant"
        and index[c].meta.branch_name == node.meta.branch_name
    ]
    return [
        take
        for take in group
        if take.id == node_id
        or take.id in active_ids
        or not any(child in index for child in take.children)
    ]


def move_continuation(nodes: Sequence[Node], from_node: Node, to_node: Node) -> None:
    """What followed `from_node` follows `to_node` instead (a take swapped in)."""
    index = index_nodes(nodes)
    for child_id in from_node.children:
        child = index.get(child_id)
        if child is not None:
            child.parent_id = to_node.id
        if child_id not in to_node.children:
            to_node.children.append(child_id)
    from_node.children = []
