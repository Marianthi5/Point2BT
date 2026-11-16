"""A generic warehouse example: map, two zones, the battery fallback from the spec.

    .venv/bin/python examples/generic/make_example.py

Writes warehouse.pgm/.yaml and warehouse.point2bt.json next to this file.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from point2bt.core.bindings import BindingConfig, make_node, make_step  # noqa: E402
from point2bt.core.mission import ControlNode, DecoratorNode  # noqa: E402
from point2bt.core.project import ExportSettings, Project  # noqa: E402
from point2bt.core.zones import POI, CircleShape, PolygonShape, RuleSet, Zone  # noqa: E402


def make_map() -> None:
    """10 m x 6 m at 5 cm/px: walls and two shelf rows."""
    im = Image.new("L", (200, 120), 254)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 199, 119], outline=0, width=2)
    for x0 in (60, 110):
        d.rectangle([x0, 20, x0 + 10, 80], fill=0)
    im.save(HERE / "warehouse.pgm")
    (HERE / "warehouse.yaml").write_text(
        "image: warehouse.pgm\nresolution: 0.05\norigin: [0.0, 0.0, 0.0]\n"
        "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\n")


def main() -> None:
    make_map()
    proj = Project(name="Warehouse example", map_yaml="warehouse.yaml", palette_files=["palette.json"])
    proj._path = HERE / "warehouse.point2bt.json"
    proj.rules = RuleSet(
        zones=[
            Zone(id="charging", name="Charging Station", color="#f59e0b",
                 shape=CircleShape(center=(1.0, 1.0), radius=0.6),
                 allowed_actions=["Dock", "Undock"]),
            Zone(id="picking_a", name="Picking Zone A", color="#16a34a",
                 shape=PolygonShape(points=[(3.6, 1.2), (5.4, 1.2), (5.4, 4.8), (3.6, 4.8)]),
                 allowed_actions=["PickObject", "MoveTo"]),
        ],
        pois=[POI(id="dropoff", name="Dropoff", x=8.8, y=5.0, snap_radius=0.3,
                  allowed_actions=["MoveTo", "DropObject"])],
        free_space_actions=["MoveTo", "ScanArea"],
    )
    proj.bindings = BindingConfig()
    pal = proj.build_palette()
    meta = proj.load_map()

    def click(x, y, node_id, theta=0.0):
        ctx = proj.rules.resolve(*meta.pixel_to_world(*meta.world_to_pixel(x, y)))
        assert node_id in ctx.allowed_actions, (node_id, ctx)
        step = make_step(pal.get(node_id), ctx, proj.bindings, theta)
        proj.mission.insert(step)
        return step

    click(1.0, 1.0, "Undock")
    pick = click(4.5, 3.0, "PickObject")
    pick.ports["item_id"] = "box_42"
    click(8.8, 5.0, "MoveTo", 90.0)
    click(8.8, 5.0, "DropObject")
    battery = ControlNode(node_id="Fallback", children=[
        DecoratorNode(node_id="Inverter", child=make_node(pal.get("IsBatteryLow"), proj.bindings)),
        DecoratorNode(node_id="RetryUntilSuccessful", ports={"num_attempts": "3"},
                      child=make_step(pal.get("Dock"), proj.rules.resolve(1.0, 1.0), proj.bindings)),
    ])
    proj.mission.root.children.insert(0, battery)
    proj.mission.tree_id = "WarehouseRun"
    proj.export = ExportSettings(xml_path="out/WarehouseRun.xml")
    proj.save()
    print("saved", proj.path)


if __name__ == "__main__":
    main()
