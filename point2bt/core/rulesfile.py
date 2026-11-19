"""Click rules kept in the robot's repo instead of in Point2BT.

A project can point at a YAML file (``rules_file``). Point2BT reads it each time
the project opens and whenever the file changes, so the team changes what the
click menu offers without touching Point2BT::

    positions: ../../positions/config/positions.yaml   # the named points (optional)
    default: [MoveAction, MoveToPosition]              # offered at every point
    free_space: [MoveAction, WaitDistance]             # off any point or zone (optional)
    points:                                            # added at points whose name matches
      "M*": [GetMaterial, "block:Pick material"]       # * and ? wildcards, [1-5] ranges
      "W*": [LeaveMaterial]

Paths are relative to the rules file.
"""
from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field

from .mission import LeafNode
from .zones import RuleSet

FILE_NAME = "point2bt.yaml"
POSITIONS_GROUP = "positions"


class RulesFile(BaseModel):
    positions: str = ""
    default: list[str] = Field(default_factory=list)
    free_space: Optional[list[str]] = None
    points: dict[str, list[str]] = Field(default_factory=dict)
    advanced_ports: Optional[list[str]] = None  # hidden until View > Show advanced ports

    @classmethod
    def load(cls, path: str | Path) -> "RulesFile":
        data = yaml.safe_load(Path(path).read_text()) or {}
        if not isinstance(data, dict):
            raise ValueError(f"{Path(path).name}: expected a mapping at the top")
        data["points"] = {str(k): list(v or []) for k, v in (data.get("points") or {}).items()}
        return cls.model_validate(data)

    def actions_for(self, poi_id: str) -> list[str]:
        """The point's own actions first (they head the click menu), then the default ones."""
        out: list[str] = []
        for pattern, acts in self.points.items():
            if fnmatch.fnmatchcase(poi_id, pattern):
                out += [a for a in acts if a not in out]
        return out + [a for a in self.default if a not in out]


def apply(rules: RuleSet, path: Path, steps: list[LeafNode] = ()) -> list[str]:
    """Update ``rules`` (and steps on moved points) from the file. Returns notes for the user."""
    from .eurobot import load_positions  # the positions.yaml format (table frame)

    rf = RulesFile.load(path)
    notes = []
    if rf.positions:
        pos = (path.parent / Path(rf.positions).expanduser()).resolve()
        fresh = load_positions(pos)
        others = [p for p in rules.pois if p.group != POSITIONS_GROUP]
        rules.pois = fresh + [p for p in others if p.id not in {f.id for f in fresh}]
        by_id = {p.id: p for p in fresh}
        moved = 0
        for s in steps:
            loc = s.location
            if loc is not None and loc.kind == "poi" and (p := by_id.get(loc.ref_id)) is not None \
                    and (abs(p.x - loc.x) > 1e-6 or abs(p.y - loc.y) > 1e-6):
                loc.x, loc.y = p.x, p.y
                moved += 1
        notes.append(f"{len(fresh)} points from {pos.name}" + (f", {moved} step(s) follow moved points" if moved else ""))
    rules.poi_default_actions = list(rf.default)
    if rf.free_space is not None:
        rules.free_space_actions = list(rf.free_space)
    for p in rules.pois:
        p.allowed_actions = rf.actions_for(p.id)
    unused = [pat for pat in rf.points if not any(fnmatch.fnmatchcase(p.id, pat) for p in rules.pois)]
    if unused:
        notes.append(f"no point matches {', '.join(unused)}")
    return notes


EUROBOT_TEMPLATE = """\
# What Point2BT offers when you click the table.
# Point2BT reads this file when it opens a project and every time you save it,
# so change the rules here, not in Point2BT.
#
#   default    offered at every named point
#   free_space offered off the points (and outside zones)
#   points     added at the points whose name matches: * = anything, ? = one
#              character, [1-5] = one of 1..5 (e.g. "W[1-5]")
#   positions  where the named points come from (relative to this file)
#   advanced_ports  ports hidden until View > Show advanced ports
#
# A name in a list is a node ID from node_library.xml / the SubTree libraries,
# or "block:<name>" for a Point2BT block.

positions: ../../positions/config/positions.yaml

default: [MoveAction, MoveToPosition]

free_space: [MoveAction, WaitDistance, ServoController, UpdatePositionFromCTD]

advanced_ports: [color_id, behavior_tree, _autoremap, side, offset, offset_mm]

points:
  "M*": ["block:Pick material", GetMaterial]      # grab stones
  "W*": ["block:Drop material", LeaveMaterial]    # walls and the gate
  "T*": ["block:Drop material", LeaveMaterial]    # towers
"""
