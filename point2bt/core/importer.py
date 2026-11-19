"""BT.CPP v4 XML -> Mission AST, so an existing tree can be edited on the map."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from lxml import etree
from pydantic import BaseModel, Field

from .bindings import _AUTO, BindingConfig
from .mission import AnyNode, ControlNode, DecoratorNode, LeafNode, Location, Mission
from .palette import NodeType, Palette
from .zones import RuleSet


class ImportInfo(BaseModel):
    tree_id: str
    other_trees: list[str] = Field(default_factory=list, description="Trees in the file not imported")
    unknown_nodes: list[str] = Field(default_factory=list)
    has_models: bool = False
    wrapped_root: bool = False  # the tree's root was not a control node
    placed: int = 0             # steps put back on the map


def tree_ids(path: str | Path) -> tuple[list[str], Optional[str]]:
    """The BehaviorTree IDs in a file and its ``main_tree_to_execute``."""
    root = etree.parse(str(path)).getroot()
    ids = [bt.get("ID") for bt in root.iter("BehaviorTree") if bt.get("ID")]
    return ids, root.get("main_tree_to_execute")


def _convert(el, palette: Palette, unknown: set[str]) -> AnyNode:
    kids = [c for c in el if isinstance(c.tag, str)]
    attrs = dict(el.attrib)
    name = attrs.pop("name", "")
    if el.tag == "SubTree":
        node_id = attrs.pop("ID", "")
        model = palette.get(node_id)
        if model is None:
            unknown.add(node_id)
        return LeafNode(node_id=node_id, name=name, ports=attrs)
    node_id = el.tag
    model = palette.get(node_id)
    if model is None:
        unknown.add(node_id)
    children = [_convert(c, palette, unknown) for c in kids]
    kind = model.type if model else (NodeType.CONTROL if children else NodeType.ACTION)
    if kind == NodeType.DECORATOR:
        child = children[0] if len(children) == 1 else (
            ControlNode(node_id="Sequence", children=children) if children else None)
        return DecoratorNode(node_id=node_id, name=name, ports=attrs, child=child)
    if kind == NodeType.CONTROL or children:
        return ControlNode(node_id=node_id, name=name, ports=attrs, children=children)
    return LeafNode(node_id=node_id, name=name, ports=attrs)


def import_tree(path: str | Path, palette: Palette, tree_id: Optional[str] = None) -> tuple[Mission, ImportInfo]:
    """Read one ``<BehaviorTree>`` (default: the main one, else the first)."""
    root = etree.parse(str(path), etree.XMLParser(remove_comments=True)).getroot()
    trees = {bt.get("ID"): bt for bt in root.iter("BehaviorTree") if bt.get("ID")}
    if not trees:
        raise ValueError("No <BehaviorTree> in the file")
    tid = tree_id or root.get("main_tree_to_execute") or next(iter(trees))
    if tid not in trees:
        raise ValueError(f"No tree '{tid}' in the file")
    body = [c for c in trees[tid] if isinstance(c.tag, str)]
    if len(body) != 1:
        raise ValueError(f"Tree '{tid}' must have exactly one root node, found {len(body)}")

    unknown: set[str] = set()
    top = _convert(body[0], palette, unknown)
    wrapped = not isinstance(top, ControlNode)
    mission = Mission(tree_id=tid, root=top if not wrapped else ControlNode(node_id="Sequence", children=[top]))
    info = ImportInfo(tree_id=tid, other_trees=[t for t in trees if t != tid],
                      unknown_nodes=sorted(unknown), wrapped_root=wrapped,
                      has_models=root.find("TreeNodesModel") is not None)
    return mission, info


def _float(v: Optional[str]) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _port_for(token: str, node: LeafNode, bindings: BindingConfig) -> Optional[str]:
    """Which port of this node holds ``$x``/``$y``/... (template first, then the usual names)."""
    tmpl = bindings.templates.get(node.node_id)
    if tmpl:
        for port, raw in tmpl.ports.items():
            if raw.strip() == token:
                return port
    if bindings.auto_bind:
        return next((p for p in _AUTO[token] if p in node.ports), None)
    return None


def place_steps(mission: Mission, bindings: BindingConfig, rules: RuleSet) -> int:
    """Give imported leaves a map location from their ports where it is plain.

    A literal x/y (or a known POI key) places the step; blackboard values do not.
    Returns how many steps were placed.
    """
    placed = 0
    for node, _, _ in mission.walk():
        if not isinstance(node, LeafNode) or node.location is not None:
            continue
        theta = None
        if (p := _port_for("$theta_deg", node, bindings)) is not None:
            theta = _float(node.ports.get(p))
        elif (p := _port_for("$yaw", node, bindings)) is not None and (yaw := _float(node.ports.get(p))) is not None:
            theta = math.degrees(yaw)
        px, py = _port_for("$x", node, bindings), _port_for("$y", node, bindings)
        x = _float(node.ports.get(px)) if px else None
        y = _float(node.ports.get(py)) if py else None
        if x is not None and y is not None:
            ctx = rules.resolve(x, y)
            kind, ref = (ctx.kind, ctx.ref_id) if ctx.kind != "poi" else ("free", None)
            if ctx.kind == "poi" and (poi := rules.poi(ctx.ref_id)) is not None \
                    and math.hypot(poi.x - x, poi.y - y) < 1e-3:  # exactly on the point
                kind, ref = "poi", poi.id
            if kind == "free" and (zones := rules.zones_at(x, y)):
                kind, ref = "zone", zones[0].id
            node.location = Location(x=x, y=y, theta_deg=theta, kind=kind, ref_id=ref)
            placed += 1
            continue
        if (pp := _port_for("$poi", node, bindings)) is not None:
            poi = rules.poi(node.ports.get(pp, ""))
            if poi is not None:
                node.location = Location(x=poi.x, y=poi.y, theta_deg=theta if theta is not None else poi.theta_deg,
                                         kind="poi", ref_id=poi.id)
                placed += 1
    return placed


def carry_locations(old: Mission, new: Mission) -> int:
    """Give leaves of ``new`` that have no map location the one of the same leaf in
    ``old`` (paired by node ID in tree order). For a re-import of our own export:
    a step on the map whose node has no position ports (e.g. Start) keeps its spot."""
    old_leaves = [n for n, _, _ in old.walk() if isinstance(n, LeafNode)]
    j, carried = 0, 0
    for n, _, _ in new.walk():
        if not isinstance(n, LeafNode):
            continue
        k = j
        while k < len(old_leaves) and old_leaves[k].node_id != n.node_id:
            k += 1
        if k == len(old_leaves):
            continue
        j = k + 1
        if n.location is None and old_leaves[k].location is not None:
            n.location = old_leaves[k].location.model_copy()
            carried += 1
    return carried
