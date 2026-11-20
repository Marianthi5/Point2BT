"""A workspace profile: everything Point2BT knows about a robot's workspace.

One YAML file in the robot's repo (``point2bt.yaml``) says where the map, the node
libraries, the named points, the tactics and the Nav2 settings are, what the
click menu offers, how a match starts (``frame``), which blocks exist, and how to
run the sim. Point2BT has nothing workspace-specific in its code: point it at
another profile and it works for another robot or another year.

Paths are relative to the profile. Coordinates (points, zones, mirror line) are
in the profile's frame: with ``map.flip_x`` that is the table frame of
positions.yaml, where ROS map x = -x.
"""
from __future__ import annotations

import fnmatch
import math
import os
import string
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field

from .mission import LeafNode
from .zones import POI, CircleShape, PolygonShape, RuleSet, Zone

FILE_NAME = "point2bt.yaml"
POSITIONS_GROUP = "positions"
_SKIP_DIRS = {".git", "build", "install", "log", "node_modules", ".venv", "__pycache__", ".cache"}


# -- the file ----------------------------------------------------------------------
class MapSpec(BaseModel):
    yaml: str = Field("", description="A ROS map_server YAML (instead of image + width_m)")
    image: str = ""
    width_m: Optional[float] = Field(None, description="The picture's width in metres (sets the scale)")
    resolution: Optional[float] = Field(None, description="m/pixel, instead of width_m")
    flip_x: bool = Field(False, description="ROS map x = -x (e.g. a table frame mirrored in x)")


class PositionsSpec(BaseModel):
    file: str = ""
    section: str = Field("positions", description="Top-level key with the points, or a group name")
    check_group: str = Field("", description="groups.<name> the robot reads: warn when a point differs there")


class MatchSpec(BaseModel):
    seconds: float = 100.0
    start_point: str = ""
    mirror_x: Optional[float] = Field(None, description="The other team's side is mirrored about x = this")
    frame: str = Field("", description="BT XML of the tree around the strategy (has a Sequence name='strategy')")


class ZoneSpec(BaseModel):
    id: str
    name: str = ""
    color: str = "#3b82f6"
    rect: Optional[list[float]] = None      # x0, y0, x1, y1
    polygon: Optional[list[list[float]]] = None
    circle: Optional[list[float]] = None    # cx, cy, r
    actions: list[str] = Field(default_factory=list)
    keep_out: bool = False
    priority: int = 0


class SimSpec(BaseModel):
    """Shell lines, with $team $hmi $gazebo_gui $tactic $live_port filled in."""
    workdir: str = ""
    setup: list[str] = Field(default_factory=list)
    launch: str = ""
    wait_for_service: str = ""
    load: str = ""
    start: str = ""
    rviz_config: str = ""
    live_port: int = 1667
    teams: list[str] = Field(default_factory=lambda: ["blue", "yellow"])


class Profile(BaseModel):
    name: str = ""
    map: MapSpec = Field(default_factory=MapSpec)
    libraries: list[str] = Field(default_factory=list, description="Node models and SubTree libraries")
    tactics_dir: str = ""
    tree_id: str = "MainTree"
    nav2_params: str = ""
    positions: PositionsSpec = Field(default_factory=PositionsSpec)
    match: MatchSpec = Field(default_factory=MatchSpec)
    blocks: str = Field("", description="BT XML; each BehaviorTree is a block, ID = block name")
    node_seconds: dict[str, float] = Field(default_factory=dict)
    never_finish: list[str] = Field(default_factory=list, description="Dry run: stand-ins that keep running")
    templates: dict[str, dict[str, str]] = Field(default_factory=dict)
    port_defaults: dict[str, str] = Field(default_factory=dict)
    zones: list[ZoneSpec] = Field(default_factory=list)
    default: list[str] = Field(default_factory=list)
    free_space: Optional[list[str]] = None
    points: dict[str, list[str]] = Field(default_factory=dict)
    advanced_ports: Optional[list[str]] = None
    sim: SimSpec = Field(default_factory=SimSpec)

    _path: Optional[Path] = None

    @classmethod
    def load(cls, path: str | Path) -> "Profile":
        path = Path(path).expanduser().resolve()
        data = yaml.safe_load(path.read_text()) or {}
        if not isinstance(data, dict):
            raise ValueError(f"{path.name}: expected a mapping at the top")
        if isinstance(data.get("positions"), str):  # the short form
            data["positions"] = {"file": data["positions"]}
        data["points"] = {str(k): list(v or []) for k, v in (data.get("points") or {}).items()}
        p = cls.model_validate(data)
        p._path = path
        return p

    @property
    def path(self) -> Path:
        return self._path

    @property
    def title(self) -> str:
        return self.name or self._path.parent.name

    def resolve(self, rel: str) -> Optional[Path]:
        if not rel:
            return None
        q = Path(os.path.expanduser(rel))
        return q if q.is_absolute() else (self._path.parent / q).resolve()

    # -- frames -----------------------------------------------------------------
    def to_map(self, x: float, y: float) -> tuple[float, float]:
        return (-x, y) if self.map.flip_x else (x, y)

    def map_mirror_x(self) -> Optional[float]:
        m = self.match.mirror_x
        return None if m is None else self.to_map(m, 0)[0]

    # -- click rules ------------------------------------------------------------
    def actions_for(self, poi_id: str) -> list[str]:
        """The point's own actions first (they head the click menu), then the default ones."""
        out: list[str] = []
        for pattern, acts in self.points.items():
            if fnmatch.fnmatchcase(poi_id, pattern):
                out += [a for a in acts if a not in out]
        return out + [a for a in self.default if a not in out]

    # -- what it points at --------------------------------------------------------
    def map_meta(self):
        from .geometry import MapMeta, image_size
        if self.map.yaml:
            return MapMeta.from_yaml(self.resolve(self.map.yaml))
        img = self.resolve(self.map.image)
        if img is None:
            return None
        w, h = image_size(img)
        res = self.map.resolution or ((self.map.width_m / w) if self.map.width_m else None)
        if res is None:
            raise ValueError(f"{FILE_NAME}: map needs width_m or resolution")
        # flip_x: the picture's left edge is x=0 and x grows to the right in the
        # profile frame, so the ROS map (x = -x) is the picture turned by pi
        origin = (0.0, h * res, math.pi) if self.map.flip_x else (0.0, 0.0, 0.0)
        return MapMeta(image=str(img), resolution=res, origin=origin, width_px=w, height_px=h)

    def library_paths(self) -> list[Path]:
        return [self.resolve(p) for p in self.libraries]

    def load_points(self, snap_radius: float = 0.06, tolerance: float = 0.02) -> list[POI]:
        """The named points, in the map frame. A point the robot reads elsewhere
        (``check_group``) gets a note when it is missing or sits somewhere else there."""
        f = self.resolve(self.positions.file)
        if f is None:
            return []
        data = yaml.safe_load(f.read_text()) or {}
        groups = data.get("groups") or {}
        sec = self.positions.section
        pts = _entries(data.get(sec) if sec in data else groups.get(sec))
        chk = self.positions.check_group
        executor = _entries(groups.get(chk)) if chk and chk != sec else None
        out = []
        for key, (tx, ty, th) in pts.items():
            note = ""
            if executor is not None:
                if key not in executor:
                    note = f"'{key}' is not in groups.{chk}: the robot cannot find it"
                elif math.hypot(executor[key][0] - tx, executor[key][1] - ty) > tolerance:
                    ex, ey, _ = executor[key]
                    note = f"groups.{chk} has '{key}' at ({ex:.3f}, {ey:.3f}), not ({tx:.3f}, {ty:.3f})"
            mx, my = self.to_map(tx, ty)
            out.append(POI(id=key, x=mx, y=my, theta_deg=th, snap_radius=snap_radius,
                           group=POSITIONS_GROUP, note=note))
        return out

    def load_zones(self) -> list[Zone]:
        out = []
        for z in self.zones:
            if z.rect:
                x0, y0, x1, y1 = z.rect
                shape = PolygonShape(points=[self.to_map(x, y) for x, y in [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]])
            elif z.polygon:
                shape = PolygonShape(points=[self.to_map(x, y) for x, y in z.polygon])
            elif z.circle:
                cx, cy = self.to_map(z.circle[0], z.circle[1])
                shape = CircleShape(center=(cx, cy), radius=z.circle[2])
            else:
                continue
            out.append(Zone(id=z.id, name=z.name or z.id, color=z.color, shape=shape,
                            allowed_actions=list(z.actions), keep_out=z.keep_out, priority=z.priority))
        return out

    def load_blocks(self, palette):
        from .blocks import Block
        from .importer import import_tree, tree_ids
        f = self.resolve(self.blocks)
        if f is None or not f.exists():
            return []
        out = []
        for tid in tree_ids(f)[0]:
            m, info = import_tree(f, palette, tid)
            node = m.root.children[0] if info.wrapped_root else m.root
            out.append(Block(name=tid, description=_tree_attr(f, tid, "_description"), node=node,
                             from_profile=True))
        return out

    def load_frame(self, palette):
        """The mission to start from and the uid of its 'strategy' Sequence (None without a frame)."""
        from .fixes import strategy_node
        from .importer import import_tree
        from .mission import ControlNode, Mission
        f = self.resolve(self.match.frame)
        if f is None or not f.exists():
            m = Mission(tree_id=self.tree_id, root=ControlNode(node_id="Sequence"))
            return m, None
        m, info = import_tree(f, palette)
        m.tree_id = self.tree_id
        strat = strategy_node(m)
        return m, strat.uid if strat else None


def read_points(file: str | Path, section: str = "positions", flip_x: bool = False,
                check_group: str = "") -> list[POI]:
    """Named points from a positions.yaml-style file (``name: [x, y, theta_deg]``)."""
    reader = Profile(map=MapSpec(flip_x=flip_x),
                     positions=PositionsSpec(file=str(Path(file).resolve()), section=section,
                                             check_group=check_group))
    reader._path = Path(file).resolve()
    return reader.load_points()


def _entries(block) -> dict[str, list[float]]:
    out = {}
    for k, v in (block or {}).items():
        if isinstance(v, (list, tuple)) and len(v) >= 2 and all(isinstance(n, (int, float)) for n in v[:3]):
            out[str(k)] = [float(n) for n in v[:3]] + [0.0] * (3 - len(v[:3]))
    return out


def _tree_attr(path: Path, tree_id: str, attr: str) -> str:
    from lxml import etree
    for bt in etree.parse(str(path)).getroot().iter("BehaviorTree"):
        if bt.get("ID") == tree_id:
            return bt.get(attr, "")
    return ""


# -- finding profiles ------------------------------------------------------------------
def find_profiles(roots: list[Path], max_depth: int = 6) -> list[Path]:
    """Every point2bt.yaml under the given folders (not in build/install/.git…)."""
    found: list[Path] = []
    for root in roots:
        root = Path(root).expanduser()
        if not root.is_dir():
            continue
        base = len(root.parts)
        for d, dirs, files in os.walk(root):
            depth = len(Path(d).parts) - base
            dirs[:] = [x for x in dirs if x not in _SKIP_DIRS and not x.startswith(".")] if depth < max_depth else []
            if FILE_NAME in files:
                p = (Path(d) / FILE_NAME).resolve()
                if p not in found:
                    found.append(p)
    return found


def search_roots() -> list[Path]:
    """Where to look by default: $POINT2BT_WORKSPACES (":"-separated), else the folder
    that holds the Point2BT checkout (robot repos usually sit next to it)."""
    env = os.environ.get("POINT2BT_WORKSPACES")
    if env:
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p]
    return [Path(__file__).resolve().parents[3]]


def profile_of(paths: list[Path]) -> Optional[Path]:
    """A point2bt.yaml in a folder above any of the paths (e.g. above a node library)."""
    for p in paths:
        for parent in Path(p).resolve().parents:
            for cand in (parent / FILE_NAME, parent / "config" / FILE_NAME):
                if cand.is_file():
                    return cand
    return None


# -- applying it ------------------------------------------------------------------------
def apply(rules: RuleSet, path: Path, steps: list[LeafNode] = ()) -> list[str]:
    """Update ``rules`` (points, click rules; steps on moved points follow). Returns notes."""
    prof = Profile.load(path)
    notes = []
    if prof.positions.file:
        fresh = prof.load_points()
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
        notes.append(f"{len(fresh)} points from {Path(prof.positions.file).name}"
                     + (f", {moved} step(s) follow moved points" if moved else ""))
    if prof.zones:
        mine = [z for z in rules.zones if z.id not in {s.id for s in prof.zones}]
        rules.zones = prof.load_zones() + mine
    rules.poi_default_actions = list(prof.default)
    if prof.free_space is not None:
        rules.free_space_actions = list(prof.free_space)
    for p in rules.pois:
        p.allowed_actions = prof.actions_for(p.id)
    unused = [pat for pat in prof.points if not any(fnmatch.fnmatchcase(p.id, pat) for p in rules.pois)]
    if unused:
        notes.append(f"no point matches {', '.join(unused)}")
    return notes


def refresh_project(project, prof: Profile) -> None:
    """Bring a project in line with its profile (on open and when the profile changes):
    map, libraries, export targets, timing, blocks, click templates, mirror line."""
    from .bindings import ActionTemplate
    from .timing import nav2_timing
    meta = prof.map_meta()
    if meta is not None:
        project.map_yaml = ""
        project.map = meta
    libs = [str(p) for p in prof.library_paths()]
    if libs:
        project.palette_files = libs
        models = [p for p in libs if not _has_trees(p)]  # node models only, no BehaviorTree
        project.export.model_files = models
        project.export.library_files = [p for p in libs if p not in models]
    project.show_table_frame = prof.map.flip_x
    project.mirror_x = prof.map_mirror_x()
    t = project.timing
    if prof.nav2_params and (nav := nav2_timing(prof.resolve(prof.nav2_params))) is not None:
        t.linear_vel, t.linear_accel = nav.linear_vel, nav.linear_accel
        t.angular_vel, t.angular_accel, t.source = nav.angular_vel, nav.angular_accel, nav.source
    if prof.node_seconds:
        t.node_seconds = dict(prof.node_seconds)
    t.never_finish = list(prof.never_finish)
    t.match_seconds = prof.match.seconds
    if prof.match.start_point:
        t.start_poi = prof.match.start_point
    if prof.templates:
        project.bindings.templates = {k: ActionTemplate(node_id=k, ports=dict(v)) for k, v in prof.templates.items()}
    if prof.port_defaults:
        project.bindings.port_defaults = dict(prof.port_defaults)
    theirs = prof.load_blocks(project.build_palette())
    names = {b.name for b in theirs}
    # the profile's blocks are replaced each time; blocks saved in the project stay
    project.blocks = theirs + [b for b in project.blocks if not b.from_profile and b.name not in names]


def _has_trees(path: str) -> bool:
    from lxml import etree
    try:
        return etree.parse(path).getroot().find("BehaviorTree") is not None
    except (OSError, etree.XMLSyntaxError):
        return False


def new_project(path: str | Path):
    """A new project from a profile. Returns (project, uid of the 'strategy' Sequence or None)."""
    from .project import Project
    prof = Profile.load(path)
    proj = Project(name=f"{prof.title} strategy", rules_file=str(prof.path))
    refresh_project(proj, prof)
    pal = proj.build_palette()
    proj.rules = RuleSet()
    apply(proj.rules, prof.path)
    if prof.match.start_point and not proj.rules.poi(prof.match.start_point):
        proj.timing.start_poi = ""
    proj.mission, strategy = prof.load_frame(pal)
    return proj, strategy


def sim_vars(**kw) -> dict[str, str]:
    return {k: ("true" if v is True else "false" if v is False else str(v)) for k, v in kw.items()}


def fill(template: str, values: dict[str, str]) -> str:
    """``$name`` placeholders; other text (YAML braces, $(…) shell) stays as it is."""
    return string.Template(template).safe_substitute(values)
