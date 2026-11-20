"""Blocks: reusable pieces of tree (e.g. "pick material") placed with one click.

A block's port values may hold the same placeholders as templates
(``$x $y $theta_deg $yaw $poi $zone``). In a whitelist a block is ``block:<name>``.
"""
from __future__ import annotations

import math
from typing import Optional

from pydantic import BaseModel

from .bindings import _fmt, substitute
from .mission import AnyNode, LeafNode, Location, MissionNode, children_of, clone
from .zones import ClickContext

BLOCK_PREFIX = "block:"


class Block(BaseModel):
    name: str
    description: str = ""
    node: MissionNode
    from_profile: bool = False  # comes from the workspace profile (re-read), not saved by the user


def block_name(entry: str) -> Optional[str]:
    """``block:Pick`` -> ``Pick``; anything else -> None."""
    return entry[len(BLOCK_PREFIX):] if entry.startswith(BLOCK_PREFIX) else None


def instantiate(block: Block, ctx: Optional[ClickContext], theta_deg: Optional[float] = None,
                precision: int = 3) -> AnyNode:
    """A fresh copy of the block (new uids) with its placeholders filled from the click."""
    node = clone(block.node)
    values = {}
    if ctx is not None:
        values = {
            "x": _fmt(ctx.x, precision), "y": _fmt(ctx.y, precision),
            "theta_deg": _fmt(theta_deg, 1) if theta_deg is not None else None,
            "yaw": _fmt(math.radians(theta_deg), 4) if theta_deg is not None else None,
            "poi": ctx.ref_id if ctx.kind == "poi" else None,
            "zone": ctx.ref_id if ctx.kind == "zone" else None,
        }
    leaves: list[LeafNode] = []
    spatial: list[LeafNode] = []

    def fill(n: AnyNode) -> None:
        for k, v in list(n.ports.items()):
            if "$" in v:
                n.ports[k] = substitute(v, values)
                if isinstance(n, LeafNode) and n not in spatial:
                    spatial.append(n)
        if isinstance(n, LeafNode):
            leaves.append(n)
        for c in children_of(n):
            fill(c)

    fill(node)
    if ctx is not None:
        loc = Location(x=ctx.x, y=ctx.y, theta_deg=theta_deg, kind=ctx.kind, ref_id=ctx.ref_id)
        for leaf in (spatial[:1] or leaves[:1]):  # one map marker per block
            leaf.location = loc
    return node
