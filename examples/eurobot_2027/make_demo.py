"""Build the Eurobot 2027 demo project the way a user would click it, and export it.

    .venv/bin/python examples/eurobot_2027/make_demo.py [--ws ~/hmu_robotics_club/Eurobot_Main_Robot_2027]

Two zones with different whitelists, three map clicks, one RetryUntilSuccessful,
then the XML + .ftproj go to examples/eurobot_2027/out/.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from point2bt.core.workspace import read_points  # noqa: E402
from point2bt.core.bindings import ActionTemplate, BindingConfig, make_node, make_step  # noqa: E402
from point2bt.core.compiler import compile_mission  # noqa: E402
from point2bt.core.mission import DecoratorNode  # noqa: E402
from point2bt.core.project import ExportSettings, Project, write_export  # noqa: E402
from point2bt.core.zones import PolygonShape, RuleSet, Zone  # noqa: E402

DEFAULT_WS = Path(os.environ.get("EUROBOT_WS", HERE / "../../../Eurobot_Main_Robot_2027")).resolve()


def table_to_map(x: float, y: float) -> tuple[float, float]:
    """Eurobot table frame (positions.yaml) -> ROS map frame."""
    return -x, y


def rect_table(x0, y0, x1, y1) -> PolygonShape:
    """A rectangle given in table coordinates, stored in the map frame."""
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return PolygonShape(points=[table_to_map(x, y) for x, y in pts])


def build_demo(ws: Path, project_path: Path) -> Project:
    bt = ws / "ros_ws/src/custom_btcpp/behavior_trees"
    proj = Project(name="Eurobot 2027 demo")
    proj._path = project_path.resolve()  # makes the stored paths relative to it
    proj.map_yaml = proj.relative(HERE / "table_2027.yaml")
    proj.palette_files = [proj.relative(bt / f) for f in
                          ("node_library.xml", "SubTrees_library.xml", "Automation_library.xml")]
    proj.show_table_frame = True
    proj.rules = RuleSet(
        zones=[
            Zone(id="blue_start", name="Blue start", color="#2563eb",
                 shape=rect_table(0.0, 0.75, 0.45, 1.25),
                 allowed_actions=["Start", "PublishRobotPose", "MoveAction"]),
            Zone(id="stone_row_south", name="Stone row (M1-M4)", color="#16a34a",
                 shape=rect_table(0.55, 0.0, 2.45, 0.16),
                 allowed_actions=["MoveAction", "GetMaterial", "IsHolding", "ServoController"]),
        ],
        pois=read_points(ws / "ros_ws/src/positions/config/positions.yaml", flip_x=True, check_group="nav2"),
        free_space_actions=["MoveAction", "WaitDistance"],
        poi_default_actions=["MoveAction", "MoveToPosition", "GetMaterial", "LeaveMaterial"],
    )
    common = {"side": "0", "color_id": "{color_id}", "behavior_tree": ""}
    proj.bindings = BindingConfig(
        port_defaults={"color_id": "{color_id}"},
        templates={
            "MoveAction": ActionTemplate(node_id="MoveAction", ports={
                "x": "$x", "y": "$y", "theta_deg": "$theta_deg", **common}),
            "MoveToPosition": ActionTemplate(node_id="MoveToPosition", ports={
                "position": "$poi", "offset": "0", **common}),
            "GetMaterial": ActionTemplate(node_id="GetMaterial", ports={
                "position": "$poi", "offset": "0", "side": "0", "color_id": "{color_id}",
                "_autoremap": "true"}),
            "LeaveMaterial": ActionTemplate(node_id="LeaveMaterial", ports={
                "position": "$poi", "offset": "0", "side": "0", "color_id": "{color_id}",
                "_autoremap": "true"}),
        },
    )
    proj.mission.tree_id = "Point2BT_demo"
    proj.export = ExportSettings(
        xml_path=proj.relative(HERE / "out/Point2BT_demo.xml"),
        library_files=[proj.relative(bt / f) for f in ("SubTrees_library.xml", "Automation_library.xml")],
        model_files=[proj.relative(bt / "node_library.xml")],
    )
    return proj


def click(proj: Project, meta, table_xy, node_id: str, theta_deg=None, target=None):
    """What the UI does on a map click + menu choice. Returns the new step."""
    px, py = meta.world_to_pixel(*table_to_map(*table_xy))  # where the user clicks
    x, y = meta.pixel_to_world(px, py)
    ctx = proj.rules.resolve(x, y)
    if node_id not in ctx.allowed_actions:
        raise ValueError(f"{node_id} is not offered at {ctx.label}: {ctx.allowed_actions}")
    step = make_step(proj.build_palette().get(node_id), ctx, proj.bindings, theta_deg)
    proj.mission.insert(step, target)
    return step, ctx


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ws", type=Path, default=DEFAULT_WS, help="Eurobot_Main_Robot_2027 checkout")
    args = ap.parse_args()
    project_path = HERE / "demo.point2bt.json"
    proj = build_demo(args.ws.resolve(), project_path)
    meta = proj.load_map()
    pal = proj.build_palette()

    proj.mission.insert(make_node(pal.get("GetColor"), proj.bindings))
    s1, c1 = click(proj, meta, (0.15, 0.85), "Start")                  # in "Blue start"
    s2, c2 = click(proj, meta, (1.00, 0.10), "MoveAction", 90.0)       # in "Stone row"
    proj.mission.wrap([s2.uid], DecoratorNode(node_id="RetryUntilSuccessful",
                                              ports={"num_attempts": "3"}))
    s3, c3 = click(proj, meta, (0.60, 1.00), "MoveAction", 180.0)      # free space
    for s, c in ((s1, c1), (s2, c2), (s3, c3)):
        print(f"click -> {c.kind:5} {c.label:20} -> {s.node_id} {s.ports}")

    proj.save(project_path)
    res = compile_mission(proj.mission, pal, models=proj.export.models, rules=proj.rules)
    for p in write_export(proj, res):
        print("wrote", p)
    for d in res.diagnostics:
        print(f"{d.level}: {d.message}")
    print("saved", project_path)
    return 1 if res.errors else 0


if __name__ == "__main__":
    sys.exit(main())
