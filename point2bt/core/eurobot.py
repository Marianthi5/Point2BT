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


# -- a new Eurobot project, ready to click ----------------------------------------
WS_DEFAULT = Path("~/hmu_robotics_club/Eurobot_Main_Robot_2027")
BT_DIR = Path("ros_ws/src/custom_btcpp/behavior_trees")
TABLE_PNG = Path("ros_ws/src/table_publisher/mesh/Eurobot_2027/Eurobot_2027_table.png")
POSITIONS = Path("ros_ws/src/positions/config/positions.yaml")
NAV2_PARAMS = Path("ros_ws/src/my_bot/config/nav2_params.yaml")
RULES = Path("ros_ws/src/custom_btcpp/config/point2bt.yaml")
SETUP_SCRIPT = "crate1:=0;crate2:=0;crate3:=0;crate4:=0;@magazine:=0;@dynamic:=0"


def find_workspace() -> Optional[Path]:
    """$EUROBOT_WS, ~/hmu_robotics_club/Eurobot_Main_Robot_2027, or next to Point2BT."""
    import os
    here = Path(__file__).resolve().parents[3]
    for c in (os.environ.get("EUROBOT_WS"), str(WS_DEFAULT), str(here / "Eurobot_Main_Robot_2027")):
        if c and (Path(c).expanduser() / BT_DIR).is_dir():
            return Path(c).expanduser().resolve()
    return None


def table_map(ws: Path):
    """The upright 2027 picture in the map frame (x_map = -col*res, y_map = row*res)."""
    from .geometry import MapMeta, image_size
    png = ws / TABLE_PNG
    w, h = image_size(png)
    res = 3.0 / w
    return MapMeta(image=str(png), resolution=res, origin=(0.0, h * res, math.pi), width_px=w, height_px=h)


def _leaf(node_id, name="", **ports):
    from .mission import LeafNode
    return LeafNode(node_id=node_id, name=name, ports={k: str(v) for k, v in ports.items()})


def blocks():
    """The team's patterns from B1_localize, as one-click blocks."""
    from .blocks import Block
    from .mission import ControlNode, DecoratorNode
    pick = DecoratorNode(node_id="ForceSuccess", child=ControlNode(
        node_id="Parallel", ports={"failure_count": "1", "success_count": "-1", "_onFailure": "@dynamic:=1"},
        children=[
            _leaf("GetMaterial", color_id="{color_id}", offset="-70", position="$poi", side="0", _autoremap="true"),
            DecoratorNode(node_id="Delay", ports={"delay_msec": "700"}, child=_leaf(
                "ServoController", Current="300.0", Acceleration="254", Speed="3400", Position="100", ServoID="7")),
        ]))
    drop = DecoratorNode(node_id="ForceSuccess", child=_leaf(
        "LeaveMaterial", position="$poi", side="0", offset="0", color_id="{color_id}", _autoremap="true"))
    return [
        Block(name="Pick material", node=pick,
              description="GetMaterial with the gripper servo in parallel; a failure sets @dynamic (as in B1_localize)"),
        Block(name="Drop material", node=drop, description="LeaveMaterial that never fails the match"),
    ]


def skeleton(start_poi: str = "B1"):
    """The frame of the team's tactics. Strategy steps go into the 'strategy' Sequence."""
    from .mission import ControlNode, DecoratorNode, Mission
    strategy = ControlNode(node_id="Sequence", name="strategy")
    match = ControlNode(node_id="Sequence", name="match", children=[
        _leaf("GetColor", color_id="{color_id}"),
        _leaf("ResetArena", Reset="true"),
        _leaf("EnableObstacles"),
        _leaf("Reset"),
        _leaf("PublishRobotPose", color_id="{color_id}", offset_mm="0", position=start_poi),
        _leaf("Script", name="match setup", code=SETUP_SCRIPT),
        _leaf("Start"),
        strategy,
    ])
    root = DecoratorNode(node_id="RunOnce", ports={"then_skip": "true"}, child=ControlNode(
        node_id="Parallel", ports={"failure_count": "1", "success_count": "1"},
        children=[match, _leaf("OutOfTime", finish_time="99")]))
    return Mission(tree_id="MainTree", root=ControlNode(node_id="Sequence", children=[root])), strategy.uid


def new_project(ws: Path):
    """A ready Eurobot 2027 project. Returns (project, uid of the strategy Sequence)."""
    from .bindings import ActionTemplate, BindingConfig
    from .project import ExportSettings, Project
    from .timing import TimingConfig, nav2_timing
    from .zones import PolygonShape, RuleSet, Zone

    bt = ws / BT_DIR
    proj = Project(name="Eurobot 2027 strategy")
    proj.map = table_map(ws)
    proj.palette_files = [str(bt / f) for f in ("node_library.xml", "SubTrees_library.xml", "Automation_library.xml")]
    proj.show_table_frame = True
    proj.mirror_x = -1.5

    def rect(x0, y0, x1, y1):
        return PolygonShape(points=[table_to_map(x, y) for x, y in [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]])

    pois = load_positions(ws / POSITIONS) if (ws / POSITIONS).exists() else []
    proj.rules = RuleSet(
        zones=[Zone(id="blue_start", name="Blue start", color="#2563eb", shape=rect(0.0, 0.75, 0.45, 1.25),
                    allowed_actions=["Start", "PublishRobotPose", "MoveAction"])],
        pois=pois,
        free_space_actions=["MoveAction", "WaitDistance", "ServoController", "UpdatePositionFromCTD"],
        poi_default_actions=["block:Pick material", "block:Drop material", "MoveToPosition", "MoveAction",
                             "GetMaterial", "LeaveMaterial"],
    )
    if (ws / RULES).exists():  # the team's rules win over the defaults above
        from .rulesfile import apply
        proj.rules_file = str(ws / RULES)
        apply(proj.rules, ws / RULES)
    common = {"side": "0", "color_id": "{color_id}", "behavior_tree": ""}
    proj.bindings = BindingConfig(port_defaults={"color_id": "{color_id}"}, templates={
        "MoveAction": ActionTemplate(node_id="MoveAction", ports={
            "x": "$x", "y": "$y", "theta_deg": "$theta_deg", **common}),
        "MoveToPosition": ActionTemplate(node_id="MoveToPosition", ports={"position": "$poi", "offset": "0", **common}),
        "GetMaterial": ActionTemplate(node_id="GetMaterial", ports={
            "position": "$poi", "offset": "0", "side": "0", "color_id": "{color_id}", "_autoremap": "true"}),
        "LeaveMaterial": ActionTemplate(node_id="LeaveMaterial", ports={
            "position": "$poi", "offset": "0", "side": "0", "color_id": "{color_id}", "_autoremap": "true"}),
    })
    proj.blocks = blocks()
    timing = nav2_timing(ws / NAV2_PARAMS) or TimingConfig()
    timing.node_seconds = {"GetMaterial": 3.0, "LeaveMaterial": 2.0, "ServoController": 0.3}
    timing.start_poi = "B1" if any(p.id == "B1" for p in pois) else ""
    proj.timing = timing
    mission, strategy_uid = skeleton()
    proj.mission = mission
    proj.export = ExportSettings(
        xml_path="",
        library_files=[str(bt / "SubTrees_library.xml"), str(bt / "Automation_library.xml")],
        model_files=[str(bt / "node_library.xml")],
    )
    return proj, strategy_uid
