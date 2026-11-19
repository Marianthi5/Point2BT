"""One-click fixes for check results, the locked match frame, and plain step names."""
from __future__ import annotations

from typing import Optional

from .compiler import Diagnostic
from .mission import AnyNode, ControlNode, LeafNode, Mission, children_of, contains

STRATEGY = "strategy"
SETUP_NAMES = ("match setup", "setup")


# -- fixes ----------------------------------------------------------------------
def apply_fix(mission: Mission, diag: Diagnostic) -> bool:
    """Apply ``diag.fix`` to the mission. False if it needs the user (or did nothing)."""
    kind, _, arg = diag.fix.partition(":")
    node, parent = mission.find(diag.uid) if diag.uid else (None, None)
    if kind == "remove_node" and node is not None:
        return mission.remove(node.uid) is not None
    if kind == "remove_port" and node is not None and arg in node.ports:
        del node.ports[arg]
        return True
    if kind == "set_globals" and node is not None:
        return _set_globals(mission, node, arg)
    return False  # edit_port and the like: the window opens the editor


def _set_globals(mission: Mission, reader: AnyNode, code: str) -> bool:
    # the team keeps them in one setup Script: add to it when it runs before the reader
    order = [n.uid for n, _, _ in mission.walk()]
    for n, _, _ in mission.walk():
        if n.node_id == "Script" and n.name in SETUP_NAMES and order.index(n.uid) < order.index(reader.uid):
            have = n.ports.get("code", "")
            n.ports["code"] = f"{have};{code}" if have else code
            return True
    script = LeafNode(node_id="Script", name="setup", ports={"code": code})
    # just before the reader, in the nearest Sequence-like parent above it
    target = reader
    while True:
        _, parent = mission.find(target.uid)
        if parent is None:
            return False
        if isinstance(parent, ControlNode):
            parent.children.insert(parent.children.index(target), script)
            return True
        target = parent


# -- the match frame --------------------------------------------------------------
def strategy_node(mission: Mission) -> Optional[ControlNode]:
    return next((n for n, _, _ in mission.walk() if isinstance(n, ControlNode) and n.name == STRATEGY), None)


def frame_uids(mission: Mission) -> set[str]:
    """The nodes around the 'strategy' Sequence (GetColor, Reset, Start, the timer…).

    They are the same in every match, so the window keeps them from being deleted
    or moved by accident. Without a 'strategy' Sequence nothing is locked.
    """
    strat = strategy_node(mission)
    if strat is None:
        return set()
    return {n.uid for n, _, _ in mission.walk() if not contains(strat, n.uid) or n is strat}


# -- plain step names ---------------------------------------------------------------
def first_spot(node: AnyNode) -> Optional[LeafNode]:
    if isinstance(node, LeafNode):
        return node if node.location else None
    for c in children_of(node):
        if (s := first_spot(c)) is not None:
            return s
    return None


def describe(node: AnyNode) -> str:
    """'Pick material at M6', 'MoveAction at (-1.20, 0.80)'…"""
    what = node.name or node.node_id
    spot = first_spot(node)
    if spot is None:
        return what
    loc = spot.location
    if loc.ref_id:
        where = loc.ref_id
    else:
        where = f"({loc.x:.2f}, {loc.y:.2f})"
    return f"{what} at {where}"


def plan_steps(mission: Mission) -> list[AnyNode]:
    """The strategy's steps: the children of 'strategy', else of the root."""
    strat = strategy_node(mission)
    return list((strat or mission.root).children)
