"""HMU Eurobot specifics: the table frame and ``positions.yaml``.

Table frame (positions.yaml): metres, x along the 3 m side from the blue edge,
y along the 2 m side. The ROS map frame has x = -x_table, y = y_table.
Trees are written for blue; ``color_id`` mirrors them for yellow at runtime.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

import yaml

from .zones import POI

YELLOW = 47
BLUE = 36


def table_to_map(x: float, y: float) -> tuple[float, float]:
    return -x, y


def map_to_table(x: float, y: float) -> tuple[float, float]:
    return -x, y


def mirror_map(x: float, y: float, theta_deg: float) -> tuple[float, float, float]:
    """Blue -> yellow, as MoveAction does it for color_id 47."""
    return -3.0 - x, y, 180.0 - theta_deg


def _entries(block) -> dict[str, list[float]]:
    out = {}
    for k, v in (block or {}).items():
        if isinstance(v, (list, tuple)) and len(v) >= 2 and all(isinstance(n, (int, float)) for n in v[:3]):
            out[str(k)] = [float(n) for n in v[:3]] + [0.0] * (3 - len(v[:3]))
    return out


def load_positions(path: str | Path, source: str = "positions",
                   executor_group: Optional[str] = "nav2",
                   snap_radius: float = 0.06, tolerance: float = 0.02) -> list[POI]:
    """POIs from ``positions.yaml``.

    ``source`` is ``positions`` (the top level) or a group name.
    ``executor_group`` is the group MoveToPosition reads. A POI that is missing
    from it, or sits at another place there, gets a note, because the robot
    would not go where the map shows.
    """
    data = yaml.safe_load(Path(path).read_text()) or {}
    groups = data.get("groups") or {}
    pts = _entries(data.get("positions")) if source == "positions" else _entries(groups.get(source))
    executor = _entries(groups.get(executor_group)) if executor_group else None

    pois = []
    for key, (tx, ty, th) in pts.items():
        mx, my = table_to_map(tx, ty)
        note = ""
        if executor is not None and executor_group != source:
            if key not in executor:
                note = f"'{key}' is not in groups.{executor_group}: MoveToPosition cannot find it"
            else:
                ex, ey, _ = executor[key]
                if math.hypot(ex - tx, ey - ty) > tolerance:
                    note = (f"groups.{executor_group} has '{key}' at ({ex:.3f}, {ey:.3f}), "
                            f"not ({tx:.3f}, {ty:.3f}): MoveToPosition goes there")
        pois.append(POI(id=key, x=mx, y=my, theta_deg=th, snap_radius=snap_radius,
                        group=source, note=note))
    return pois
