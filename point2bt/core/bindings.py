"""Turn a map click + chosen node into a mission step with its spatial ports filled in."""
from __future__ import annotations

import math
import re
from typing import Optional

from pydantic import BaseModel, Field

from .mission import LeafNode, Location
from .palette import NodeModel
from .zones import ClickContext

# Placeholders a template may use. World metres / degrees / radians.
_TOKEN = re.compile(r"\$(x|y|theta_deg|yaw|poi|zone)\b")

# Port names bound automatically when no template says otherwise.
_AUTO = {
    "$x": {"x", "target_x", "goal_x", "pos_x"},
    "$y": {"y", "target_y", "goal_y", "pos_y"},
    "$theta_deg": {"theta_deg", "yaw_deg", "heading_deg", "target_theta_deg"},
    "$yaw": {"yaw", "theta", "target_yaw", "goal_yaw", "heading"},
    "$poi": {"position", "poi", "location", "waypoint", "target_name"},
    "$zone": {"zone", "area", "zone_id"},
}


class ActionTemplate(BaseModel):
    """How a node is filled in when it is placed on the map.

    Port values may hold placeholders: ``$x $y`` (world metres), ``$theta_deg``,
    ``$yaw`` (radians), ``$poi`` (POI key), ``$zone`` (zone id).
    """

    node_id: str
    ports: dict[str, str] = Field(default_factory=dict)


class BindingConfig(BaseModel):
    templates: dict[str, ActionTemplate] = Field(default_factory=dict)
    port_defaults: dict[str, str] = Field(
        default_factory=dict, description="Value for any port with this name, e.g. a team colour key")
    auto_bind: bool = True
    precision: int = 3


def _fmt(v: float, precision: int) -> str:
    s = f"{v:.{precision}f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def substitute(text: str, values: dict[str, Optional[str]]) -> str:
    return _TOKEN.sub(lambda m: values.get(m.group(1)) or "", text)


def make_step(model: NodeModel, ctx: ClickContext, config: BindingConfig,
              theta_deg: Optional[float] = None) -> LeafNode:
    p = config.precision
    values = {
        "x": _fmt(ctx.x, p), "y": _fmt(ctx.y, p),
        "theta_deg": _fmt(theta_deg, 1) if theta_deg is not None else None,
        "yaw": _fmt(math.radians(theta_deg), 4) if theta_deg is not None else None,
        "poi": ctx.ref_id if ctx.kind == "poi" else None,
        "zone": ctx.ref_id if ctx.kind == "zone" else None,
    }
    ports: dict[str, str] = {}
    tmpl = config.templates.get(model.id)
    for port in model.ports:
        raw: Optional[str] = None
        if tmpl and port.name in tmpl.ports:
            raw = tmpl.ports[port.name]
        elif port.name in config.port_defaults:
            raw = config.port_defaults[port.name]
        elif config.auto_bind and port.direction != "output":
            for token, names in _AUTO.items():
                if port.name in names and values[token[1:]] is not None:
                    raw = token
                    break
        if raw is None:
            continue
        val = substitute(raw, values)
        if val != "" or raw == "":  # an explicit "" in a template is kept
            ports[port.name] = val
    # template ports that the model does not list (e.g. SubTree remaps)
    if tmpl:
        for name, raw in tmpl.ports.items():
            if name not in ports and model.port(name) is None:
                val = substitute(raw, values)
                if val != "" or raw == "":
                    ports[name] = val
    loc = Location(x=ctx.x, y=ctx.y, theta_deg=theta_deg, kind=ctx.kind, ref_id=ctx.ref_id)
    return LeafNode(node_id=model.id, ports=ports, location=loc)


def make_node(model: NodeModel, config: BindingConfig) -> LeafNode:
    """A non-spatial step (e.g. a condition): only the port defaults are filled."""
    ports = {p.name: config.port_defaults[p.name] for p in model.ports if p.name in config.port_defaults}
    return LeafNode(node_id=model.id, ports=ports)


def spatial_ports(node_id: str, port_names: list[str], config: BindingConfig) -> dict[str, str]:
    """Ports of a node that hold a click value, with their template text (e.g. ``x -> $x``)."""
    out: dict[str, str] = {}
    tmpl = config.templates.get(node_id)
    for name in port_names:
        raw = tmpl.ports.get(name) if tmpl else None
        if raw is not None:
            if _TOKEN.search(raw):
                out[name] = raw
        elif config.auto_bind:
            for token, names in _AUTO.items():
                if name in names:
                    out[name] = token
                    break
    return out


def rebind(step: LeafNode, model: Optional[NodeModel], ctx: ClickContext, config: BindingConfig,
           theta_deg: Optional[float]) -> None:
    """Move a placed step: refill only its click-bound ports, keep the rest."""
    p = config.precision
    values = {
        "x": _fmt(ctx.x, p), "y": _fmt(ctx.y, p),
        "theta_deg": _fmt(theta_deg, 1) if theta_deg is not None else None,
        "yaw": _fmt(math.radians(theta_deg), 4) if theta_deg is not None else None,
        "poi": ctx.ref_id if ctx.kind == "poi" else None,
        "zone": ctx.ref_id if ctx.kind == "zone" else None,
    }
    names = [pm.name for pm in model.ports] if model else []
    names += [k for k in step.ports if k not in names]
    for name, raw in spatial_ports(step.node_id, names, config).items():
        if name not in step.ports and (model is None or model.port(name) is None):
            continue
        val = substitute(raw, values)
        if val != "":
            step.ports[name] = val
        elif name in step.ports and raw.strip() in ("$poi", "$zone"):
            step.ports.pop(name)  # moved off the POI/zone
    step.location = Location(x=ctx.x, y=ctx.y, theta_deg=theta_deg, kind=ctx.kind, ref_id=ctx.ref_id)
