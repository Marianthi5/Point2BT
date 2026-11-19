"""Spatial rules: zones and points of interest, each with an allowed-actions whitelist."""
from __future__ import annotations

import math
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field


class PolygonShape(BaseModel):
    kind: Literal["polygon"] = "polygon"
    points: list[tuple[float, float]] = Field(min_length=3, description="World metres")

    def contains(self, x: float, y: float) -> bool:
        inside = False
        pts = self.points
        j = len(pts) - 1
        for i, (xi, yi) in enumerate(pts):
            xj, yj = pts[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
        return inside


class CircleShape(BaseModel):
    kind: Literal["circle"] = "circle"
    center: tuple[float, float]
    radius: float = Field(gt=0)

    def contains(self, x: float, y: float) -> bool:
        return math.hypot(x - self.center[0], y - self.center[1]) <= self.radius


Shape = Annotated[Union[PolygonShape, CircleShape], Field(discriminator="kind")]


class Zone(BaseModel):
    id: str
    name: str
    shape: Shape
    allowed_actions: list[str] = Field(default_factory=list, description="Node IDs")
    color: str = "#3b82f6"
    priority: int = 0  # higher wins where zones overlap
    keep_out: bool = Field(False, description="Warn when a straight move crosses it")


class POI(BaseModel):
    """A named point. Clicks within ``snap_radius`` snap to it."""

    id: str = Field(description="Key, e.g. the positions.yaml name 'W3'")
    name: str = ""
    x: float
    y: float
    theta_deg: float = 0.0
    snap_radius: float = Field(0.06, gt=0)
    allowed_actions: Optional[list[str]] = Field(
        None, description="None = use the POI default whitelist of the rule set")
    group: str = ""
    note: str = Field("", description="Shown as a warning when the POI is used")


class ClickContext(BaseModel):
    kind: Literal["poi", "zone", "free"]
    x: float
    y: float
    ref_id: Optional[str] = None
    label: str
    allowed_actions: list[str]


class RuleSet(BaseModel):
    zones: list[Zone] = Field(default_factory=list)
    pois: list[POI] = Field(default_factory=list)
    free_space_actions: list[str] = Field(default_factory=list)
    poi_default_actions: list[str] = Field(default_factory=list)

    def zone(self, zone_id: str) -> Optional[Zone]:
        return next((z for z in self.zones if z.id == zone_id), None)

    def poi(self, poi_id: str) -> Optional[POI]:
        return next((p for p in self.pois if p.id == poi_id), None)

    def nearest_poi(self, x: float, y: float) -> Optional[POI]:
        best, best_d = None, math.inf
        for p in self.pois:
            d = math.hypot(p.x - x, p.y - y)
            if d <= p.snap_radius and d < best_d:
                best, best_d = p, d
        return best

    def zones_at(self, x: float, y: float) -> list[Zone]:
        """Zones containing the point, highest priority first (later wins on ties)."""
        hits = [(z.priority, i, z) for i, z in enumerate(self.zones) if z.shape.contains(x, y)]
        return [z for _, _, z in sorted(hits, key=lambda t: (t[0], t[1]), reverse=True)]

    def resolve(self, x: float, y: float) -> ClickContext:
        """What a click at (x, y) means: a POI beats a zone, a zone beats free space."""
        poi = self.nearest_poi(x, y)
        if poi is not None:
            allowed = poi.allowed_actions if poi.allowed_actions is not None else self.poi_default_actions
            return ClickContext(kind="poi", x=poi.x, y=poi.y, ref_id=poi.id,
                                label=f"{poi.id}" + (f" ({poi.name})" if poi.name else ""),
                                allowed_actions=list(allowed))
        zones = self.zones_at(x, y)
        if zones:
            z = zones[0]
            return ClickContext(kind="zone", x=x, y=y, ref_id=z.id, label=z.name,
                                allowed_actions=list(z.allowed_actions))
        return ClickContext(kind="free", x=x, y=y, label="Free space",
                            allowed_actions=list(self.free_space_actions))
