"""Rough match-time estimate: travel between placed steps plus fixed node times.

Straight lines with a trapezoid speed profile, rotation the same way. Control
flow: Sequence = sum, Parallel = longest child, Fallback = first child (the
optimistic case), decorators = their child (+ Delay, capped by Timeout).
"""
from __future__ import annotations

import math
from typing import Optional

from pydantic import BaseModel, Field

from .mission import AnyNode, ControlNode, DecoratorNode, LeafNode, Mission


class TimingConfig(BaseModel):
    linear_vel: float = Field(0.5, gt=0, description="m/s")
    linear_accel: float = Field(0.4, gt=0, description="m/s²")
    angular_vel: float = Field(2.0, gt=0, description="rad/s")
    angular_accel: float = Field(4.0, gt=0, description="rad/s²")
    node_seconds: dict[str, float] = Field(
        default_factory=dict, description="Fixed time per node ID (e.g. a grab)")
    match_seconds: float = 100.0
    never_finish: list[str] = Field(default_factory=list, description="Dry run: stand-ins that keep running")
    start_poi: str = Field("", description="POI the robot starts on (the first move is timed from it)")
    source: str = Field("", description="Where the speeds came from")


class StepTime(BaseModel):
    uid: str
    seconds: float      # this leaf alone (travel + fixed time)
    end: float          # time from the start when it ends
    travel_m: float = 0.0


def _profile(dist: float, vmax: float, acc: float) -> float:
    if dist <= 0:
        return 0.0
    if dist >= vmax * vmax / acc:  # reaches full speed
        return dist / vmax + vmax / acc
    return 2.0 * math.sqrt(dist / acc)


def _angle_diff(a_deg: float, b_deg: float) -> float:
    d = (b_deg - a_deg + 180.0) % 360.0 - 180.0
    return abs(math.radians(d))


def _ms(node: AnyNode, key: str) -> Optional[float]:
    try:
        return float(node.ports.get(key, "")) / 1000.0
    except ValueError:
        return None  # e.g. a blackboard value


class _Pose:
    def __init__(self):
        self.x: Optional[float] = None
        self.y: Optional[float] = None
        self.theta: Optional[float] = None


def estimate(mission: Mission, cfg: TimingConfig,
             start: Optional[tuple[float, float, Optional[float]]] = None) -> tuple[dict[str, StepTime], float]:
    """Per-leaf times (by uid) and the total. ``start`` = (x, y, theta_deg) of the robot at t=0."""
    out: dict[str, StepTime] = {}
    pose = _Pose()
    if start is not None:
        pose.x, pose.y, pose.theta = start

    def leaf(n: LeafNode, t0: float) -> float:
        dt, travel = 0.0, 0.0
        if n.location is not None:
            loc = n.location
            if pose.x is not None:
                travel = math.hypot(loc.x - pose.x, loc.y - pose.y)
                dt += _profile(travel, cfg.linear_vel, cfg.linear_accel)
            if loc.theta_deg is not None and pose.theta is not None:
                dt += _profile(_angle_diff(pose.theta, loc.theta_deg), cfg.angular_vel, cfg.angular_accel)
            pose.x, pose.y = loc.x, loc.y
            if loc.theta_deg is not None:
                pose.theta = loc.theta_deg
        dt += cfg.node_seconds.get(n.node_id, 0.0)
        if n.node_id == "Sleep":
            dt += _ms(n, "msec") or 0.0
        out[n.uid] = StepTime(uid=n.uid, seconds=dt, end=t0 + dt, travel_m=travel)
        return dt

    def run(n: AnyNode, t0: float) -> float:
        if isinstance(n, LeafNode):
            return leaf(n, t0)
        if isinstance(n, DecoratorNode):
            pre = _ms(n, "delay_msec") or 0.0 if n.node_id == "Delay" else 0.0
            d = pre + (run(n.child, t0 + pre) if n.child is not None else 0.0)
            if n.node_id == "Timeout" and (cap := _ms(n, "msec")) is not None:
                d = min(d, cap)
            return d
        if isinstance(n, ControlNode):
            if not n.children:
                return 0.0
            if n.node_id.startswith("Parallel"):
                return max(run(c, t0) for c in n.children)
            if n.node_id in ("Fallback", "ReactiveFallback"):
                return run(n.children[0], t0)
            total = 0.0
            for c in n.children:
                total += run(c, t0 + total)
            return total
        return 0.0

    total = run(mission.root, 0.0)
    return out, total


def nav2_timing(params_yaml) -> Optional[TimingConfig]:
    """Speeds from a Nav2 params file (the first controller plugin)."""
    import yaml
    from pathlib import Path
    try:
        d = yaml.safe_load(Path(params_yaml).read_text())
        cs = d["controller_server"]["ros__parameters"]
        c = cs[cs["controller_plugins"][0]]
    except (OSError, KeyError, IndexError, TypeError, yaml.YAMLError):
        return None
    lin_v = float(c.get("max_linear_vel", c.get("max_vel_x", 0.5)))
    lin_a = float(c.get("max_linear_accel", c.get("acc_lim_x", 0.4)))
    if c.get("use_open_loop_rotate_to_heading"):
        ang_v = float(c.get("open_loop_rotate_angular_vel", 2.0))
        ang_a = float(c.get("open_loop_rotate_angular_accel", 4.0))
    else:
        ang_v = float(c.get("rotate_to_heading_angular_vel", c.get("max_angular_vel", 2.0)))
        ang_a = float(c.get("max_angular_accel", 4.0))
    return TimingConfig(linear_vel=lin_v, linear_accel=lin_a, angular_vel=ang_v, angular_accel=ang_a,
                        source=f"{Path(params_yaml).name}: {cs['controller_plugins'][0]} ({c.get('plugin', '')})")
