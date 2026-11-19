"""Dry run: play the tree in real BT.CPP on this PC, at the estimated speed.

Every map step is wrapped as ``Sequence name="p2b:<uid>" [Sleep(its estimated
time), step]`` so the live view shows the robot "driving" there; the stand-in
actions only take their fixed time (Project settings > node seconds).
"""
from __future__ import annotations

from typing import Optional

from .mission import AnyNode, ControlNode, DecoratorNode, LeafNode, Mission
from .palette import NodeType, Palette
from .timing import StepTime, TimingConfig

TAG = "p2b:"
STUB_DEFAULT_S = 0.05
MIN_STEP_MS = 300  # so even an instant step shows up in the live view
# stand-ins that never finish (the match timer: it ends the match, not the strategy)
FOREVER = {"OutOfTime"}


def _stub_s(node_id: str, timing: TimingConfig) -> float:
    return timing.node_seconds.get(node_id, STUB_DEFAULT_S)


def dry_mission(mission: Mission, times: dict[str, StepTime], timing: TimingConfig,
                palette: Palette, speed: float = 1.0) -> Mission:
    """A copy of the mission with a Sleep before each map step."""
    m = mission.model_copy(deep=True)

    def is_stub(node_id: str) -> bool:
        model = palette.get(node_id)
        return model is not None and model.type == NodeType.ACTION and not model.builtin

    def wrap(n: AnyNode) -> AnyNode:
        if isinstance(n, ControlNode):
            n.children = [wrap(c) for c in n.children]
            return n
        if isinstance(n, DecoratorNode):
            if n.child is not None:
                n.child = wrap(n.child)
            return n
        if n.location is None or n.uid not in times:
            return n
        secs = times[n.uid].seconds - (_stub_s(n.node_id, timing) if is_stub(n.node_id) else 0.0)
        ms = max(MIN_STEP_MS, round(secs * 1000 / speed))
        sleep = LeafNode(node_id="Sleep", ports={"msec": str(ms)}, name=f"{TAG}{n.uid}")
        return ControlNode(node_id="Sequence", name=f"{TAG}{n.uid}", children=[sleep, n])

    m.root = wrap(m.root)
    return m


def stub_times(palette: Palette, timing: TimingConfig, speed: float = 1.0) -> dict[str, int]:
    """Milliseconds per stand-in action ID (-1 = never finishes)."""
    out = {}
    for model in palette.custom():
        if model.type != NodeType.ACTION:
            continue
        out[model.id] = -1 if model.id in FOREVER else round(_stub_s(model.id, timing) * 1000 / speed)
    return out


def stub_list_timed(palette: Palette, timing: TimingConfig, speed: float = 1.0) -> str:
    from ..btcpp_check import stub_list
    ms = stub_times(palette, timing, speed)
    lines = []
    for line in stub_list(palette).splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in ms:
            line += f" t:{ms[parts[1]]}"
        lines.append(line)
    return "\n".join(lines) + "\n"


def tagged_uid(name: str) -> Optional[str]:
    return name[len(TAG):] if name.startswith(TAG) else None
