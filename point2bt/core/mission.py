"""Mission AST: the behaviour tree being built, one node per BT XML element."""
from __future__ import annotations

import uuid
from typing import Annotated, Iterator, Literal, Optional, Union

from pydantic import BaseModel, Field


def new_uid() -> str:
    return uuid.uuid4().hex[:8]


class Location(BaseModel):
    """Where on the map a step was placed (world metres, map frame)."""

    x: float
    y: float
    theta_deg: Optional[float] = None
    kind: Literal["poi", "zone", "free"] = "free"
    ref_id: Optional[str] = None


class _Node(BaseModel):
    uid: str = Field(default_factory=new_uid)
    node_id: str
    ports: dict[str, str] = Field(default_factory=dict)
    name: str = ""  # optional instance name, written as the XML `name` attribute


class LeafNode(_Node):
    """An Action, Condition or SubTree call."""

    kind: Literal["leaf"] = "leaf"
    location: Optional[Location] = None


class ControlNode(_Node):
    kind: Literal["control"] = "control"
    children: list["MissionNode"] = Field(default_factory=list)


class DecoratorNode(_Node):
    kind: Literal["decorator"] = "decorator"
    child: Optional["MissionNode"] = None


MissionNode = Annotated[Union[LeafNode, ControlNode, DecoratorNode], Field(discriminator="kind")]
ControlNode.model_rebuild()
DecoratorNode.model_rebuild()

AnyNode = Union[LeafNode, ControlNode, DecoratorNode]


def children_of(node: AnyNode) -> list[AnyNode]:
    if isinstance(node, ControlNode):
        return list(node.children)
    if isinstance(node, DecoratorNode) and node.child is not None:
        return [node.child]
    return []


def clone(node: AnyNode) -> AnyNode:
    """A deep copy with fresh uids everywhere (copy/paste, blocks)."""
    new = node.model_copy(deep=True)
    stack = [new]
    while stack:
        n = stack.pop()
        n.uid = new_uid()
        stack.extend(children_of(n))
    return new


def contains(node: AnyNode, uid: str) -> bool:
    """True if ``uid`` is ``node`` or inside it."""
    stack = [node]
    while stack:
        n = stack.pop()
        if n.uid == uid:
            return True
        stack.extend(children_of(n))
    return False


class Mission(BaseModel):
    tree_id: str = "MainTree"
    root: ControlNode = Field(default_factory=lambda: ControlNode(node_id="Sequence"))

    # -- queries ----------------------------------------------------------
    def walk(self) -> Iterator[tuple[AnyNode, Optional[AnyNode], int]]:
        """Depth-first (execution order): (node, parent, depth)."""
        stack: list[tuple[AnyNode, Optional[AnyNode], int]] = [(self.root, None, 0)]
        while stack:
            node, parent, depth = stack.pop()
            yield node, parent, depth
            for c in reversed(children_of(node)):
                stack.append((c, node, depth + 1))

    def find(self, uid: str) -> tuple[Optional[AnyNode], Optional[AnyNode]]:
        for node, parent, _ in self.walk():
            if node.uid == uid:
                return node, parent
        return None, None

    def spatial_steps(self) -> list[LeafNode]:
        return [n for n, _, _ in self.walk() if isinstance(n, LeafNode) and n.location]

    # -- edits ------------------------------------------------------------
    def insert(self, node: AnyNode, target_uid: Optional[str] = None) -> None:
        """Insert ``node`` at ``target``: into it if it is a container, else right after it.

        No target appends to the root.
        """
        target, parent = self.find(target_uid) if target_uid else (self.root, None)
        if target is None:
            target, parent = self.root, None
        if isinstance(target, ControlNode):
            target.children.append(node)
        elif isinstance(target, DecoratorNode) and target.child is None:
            target.child = node
        elif isinstance(parent, ControlNode):
            parent.children.insert(parent.children.index(target) + 1, node)
        elif isinstance(parent, DecoratorNode):
            # a decorator holds one child: put both under a Sequence
            parent.child = ControlNode(node_id="Sequence", children=[target, node])
        else:
            self.root.children.append(node)

    def remove(self, uid: str) -> Optional[AnyNode]:
        node, parent = self.find(uid)
        if node is None or parent is None:
            return None  # the root stays
        if isinstance(parent, ControlNode):
            parent.children.remove(node)
        elif isinstance(parent, DecoratorNode):
            parent.child = None
        return node

    def move(self, uid: str, delta: int) -> bool:
        node, parent = self.find(uid)
        if not isinstance(parent, ControlNode):
            return False
        i = parent.children.index(node)
        j = i + delta
        if not 0 <= j < len(parent.children):
            return False
        parent.children[i], parent.children[j] = parent.children[j], parent.children[i]
        return True

    def relocate(self, uid: str, target_uid: str, where: str) -> bool:
        """Move a node ``before``/``after`` a sibling target, or ``into`` a container."""
        node, _ = self.find(uid)
        target, tparent = self.find(target_uid)
        if node is None or target is None or node is self.root or contains(node, target_uid):
            return False
        if where == "into":
            if isinstance(target, ControlNode):
                self.remove(uid)
                target.children.append(node)
                return True
            if isinstance(target, DecoratorNode) and target.child is None:
                self.remove(uid)
                target.child = node
                return True
            where = "after"
        if not isinstance(tparent, ControlNode):
            return False
        self.remove(uid)
        i = tparent.children.index(target)
        tparent.children.insert(i if where == "before" else i + 1, node)
        return True

    def wrap(self, uids: list[str], wrapper: ControlNode | DecoratorNode) -> bool:
        """Put sibling nodes under a new control node or decorator, in place.

        A decorator takes one child; several siblings go under a Sequence first.
        """
        if not uids:
            return False
        nodes, parents = zip(*(self.find(u) for u in uids))
        parent = parents[0]
        if any(n is None for n in nodes):
            return False
        if parent is None:  # wrapping the root itself
            if len(uids) != 1:
                return False
            self._attach(wrapper, [self.root])
            new_root = ControlNode(node_id="Sequence", children=[wrapper])
            self.root = new_root
            return True
        if any(p is not parent for p in parents):
            return False
        if isinstance(parent, DecoratorNode):
            self._attach(wrapper, list(nodes))
            parent.child = wrapper
            return True
        order = sorted(parent.children.index(n) for n in nodes)
        picked = [parent.children[i] for i in order]
        self._attach(wrapper, picked)
        parent.children[order[0]] = wrapper
        for i in reversed(order[1:]):
            del parent.children[i]
        return True

    @staticmethod
    def _attach(wrapper: ControlNode | DecoratorNode, nodes: list[AnyNode]) -> None:
        if isinstance(wrapper, ControlNode):
            wrapper.children = list(nodes)
        elif len(nodes) == 1:
            wrapper.child = nodes[0]
        else:
            wrapper.child = ControlNode(node_id="Sequence", children=list(nodes))
