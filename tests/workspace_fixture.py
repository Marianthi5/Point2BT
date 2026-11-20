"""A small made-up workspace (not Eurobot) with its own point2bt.yaml."""
from pathlib import Path

from PIL import Image

from .conftest import GENERIC

PROFILE = """\
name: Warehouse bot
map:
  yaml: maps/floor.yaml
libraries: [{palette}]
tactics_dir: trees
tree_id: Mission
positions:
  file: points.yaml
  section: stations
match:
  seconds: 300
  start_point: home
  frame: frame.xml
blocks: blocks.xml
node_seconds: {{Dock: 4.0}}
never_finish: [Undock]
zones:
  - {{id: dock_area, name: Dock area, circle: [0.0, 0.0, 0.5], actions: [Dock, Undock]}}
default: [MoveTo]
free_space: [MoveTo, ScanArea]
points:
  "shelf_*": ["block:Pick box", ScanArea]
advanced_ports: [yaw]
templates:
  MoveTo: {{x: $x, y: $y, yaw: $yaw}}
sim:
  workdir: .
  setup: ["source env.sh"]
  launch: run_sim --team $team --gui $gazebo_gui
  load: "load_mission $tactic"
  start: go
  live_port: 1999
  teams: [red, green]
"""

FRAME = """<root BTCPP_format="4" main_tree_to_execute="Mission">
  <BehaviorTree ID="Mission">
    <Sequence>
      <Undock/>
      <Sequence name="strategy"/>
      <Dock/>
    </Sequence>
  </BehaviorTree>
</root>
"""

BLOCKS = """<root BTCPP_format="4">
  <BehaviorTree ID="Pick box" _description="Go there and scan">
    <Sequence>
      <MoveTo x="$x" y="$y" yaw="$yaw"/>
      <ScanArea/>
    </Sequence>
  </BehaviorTree>
</root>
"""


def make_workspace(root: Path) -> Path:
    """Returns the profile path."""
    (root / "maps").mkdir(parents=True)
    Image.new("L", (200, 100), 255).save(root / "maps/floor.pgm")
    (root / "maps/floor.yaml").write_text(
        "image: floor.pgm\nresolution: 0.05\norigin: [-1.0, -2.0, 0.0]\nnegate: 0\n"
        "occupied_thresh: 0.65\nfree_thresh: 0.196\n")
    (root / "trees").mkdir()
    (root / "env.sh").write_text("")
    (root / "points.yaml").write_text("stations:\n  home: [0.0, 0.0, 0.0]\n  shelf_1: [5.0, 1.0, 90.0]\n"
                                      "  shelf_2: [6.0, 1.0, 90.0]\n  charger: [1.0, -1.0, 0.0]\n")
    (root / "frame.xml").write_text(FRAME)
    (root / "blocks.xml").write_text(BLOCKS)
    prof = root / "point2bt.yaml"
    prof.write_text(PROFILE.format(palette=GENERIC / "palette.json"))
    return prof
