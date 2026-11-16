# Point2BT

Plan a robot mission by clicking on the map, and get a **BehaviorTree.CPP v4
XML** that `robot_bt_executor` runs and that FastTick / Groot2 open.

- Load a map (ROS `map_server` YAML, or a PNG/PGM/JPG with a resolution and origin).
- Draw **zones** (polygons, circles) and place **points of interest**. Each one
  has a whitelist of the actions that make sense there; clicks elsewhere get the
  **free-space** whitelist.
- Click the map: the menu offers only the actions allowed at that spot, and the
  new step gets its spatial ports filled in (`x`, `y`, heading, POI key…).
  Press-drag instead of clicking to set the heading.
- Group steps under `Sequence`, `Fallback`, `Parallel`, `RetryUntilSuccessful`,
  `Timeout`, `Repeat`, … and add conditions (e.g. `IsBatteryLow`) with **Add node**.
- The tree, the path on the map and the XML update live. **Export** writes the
  XML (with its `<TreeNodesModel>`) and a FastTick `.ftproj` next to it.

![Eurobot 2027 demo](docs/screenshot.png)

## Where it fits

| Tool | Job |
|---|---|
| **Point2BT** | Map, zones, click-to-tree, XML export |
| **FastTick** / Groot2 | Edit the XML as a tree, debug the running executor live (port 1667), replay `.btlog` files |
| **`robot_bt_executor`** (`custom_btcpp`) | Runs the tree on the robot with BehaviorTree.CPP 4 |

FastTick is an editor and debugger, not a runtime. Point2BT writes the same
format FastTick saves (`BTCPP_format="4"`, one attribute per line), so a tree can
go back and forth between the two.

## Install and run

Python 3.10+ (Ubuntu 24.04: the system Python 3.12 works).

```bash
cd ~/hmu_robotics_club/Point2BT
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/point2bt examples/eurobot_2027/demo.point2bt.json
```

The Eurobot example expects `Eurobot_Main_Robot_2027` next to this folder
(`~/hmu_robotics_club/`). Rebuild it with
`.venv/bin/python examples/eurobot_2027/make_demo.py` (option `--ws <path>`).

### Controls

| | |
|---|---|
| Left click | Add a step (menu of the allowed actions) |
| Left press-drag | Add a step with that heading |
| Shift + click | Ignore POIs (place a free point near one) |
| Wheel | Zoom · Middle-drag or Ctrl+drag: pan · `F`: fit |
| Draw polygon | Click the corners; double-click, right-click or Enter to close |
| Draw circle | Press at the centre, drag the radius |
| Tree | New steps go into the selected control node, or after the selected step |

## Eurobot (HMU main robot)

`examples/eurobot_2027/` is set up for our robot:

- **Map:** `table_2027.yaml` puts the 2027 table picture in the ROS `map`
  frame (resolution 0.000635 m/px, origin `[-3, 0, 0]`). The picture is stored
  rotated 180°, which is exactly the map frame.
- **Frames:** `positions.yaml` uses the table frame; the map frame has
  `x_map = -x_table`. The status bar and inspector show both.
- **Blue only:** plan for blue. Every move gets `color_id="{color_id}"`, and
  `MoveAction` / `MoveToPosition` mirror it for yellow (47) at runtime.
- **Palette:** `node_library.xml`, `SubTrees_library.xml`,
  `Automation_library.xml` from `custom_btcpp/behavior_trees/`. Their
  `<BehaviorTree>`s (`GetMaterial`, `LeaveMaterial`, …) show up as SubTrees.
- **POIs:** File > Import POIs from positions.yaml.
- **Free points** become `MoveAction x y theta_deg` (map frame, metres,
  degrees). **POIs** offer `MoveToPosition position="W3"` and the material SubTrees.

> **Note:** `MoveToPosition` (and so `GetMaterial` / `LeaveMaterial`) reads
> `groups.nav2` in `positions.yaml`, which still holds the 2026 points. The
> 2027 points are either missing there (W, T, A, B2…) or somewhere else
> (`M1` → 2026 `(2.825, 1.2)`). Point2BT warns on every step that uses such a
> POI. Until `groups.nav2` is updated, use `MoveAction` at a POI (it takes the
> POI's coordinates).

**To make a tactic:** set the export path to
`…/custom_btcpp/behavior_trees/<Name>.xml` (File > Export BT XML as…). The
executor lists every XML there as a tactic and loads `SubTrees_library.xml` and
`Automation_library.xml` with it. The `.ftproj` opens the tree in FastTick with
those libraries and the node models.

## Check an export with the real BehaviorTree.CPP

```bash
.venv/bin/python -m point2bt.btcpp_check examples/eurobot_2027/demo.point2bt.json
# OK: Point2BT_demo created, 6 nodes, 32 stub types
```

This builds `tools/btcpp_check` against BT.CPP 4 (`/opt/ros/jazzy`, or
`BTCPP_PREFIX`). It loads the tree and the SubTree libraries in a real
`BehaviorTreeFactory`, with a stand-in node for every model in the palette, and
fails just like the executor would: unknown node, unknown port, missing
SubTree, bad structure. `--tick` also ticks it once with stand-ins that succeed.

## Files

```
point2bt/
  core/                 no Qt; usable from scripts and tests
    geometry.py         MapMeta: map_server YAML, pixel_to_world / world_to_pixel
    zones.py            Zone, POI, RuleSet.resolve(x, y) -> allowed actions
    palette.py          Node models: TreeNodesModel XML, SubTree libraries, JSON, BT.CPP built-ins
    mission.py          Mission AST: LeafNode, ControlNode, DecoratorNode + edits
    bindings.py         Click + node -> step with ports ($x $y $theta_deg $yaw $poi $zone)
    compiler.py         AST -> BT.CPP v4 XML, checks, .ftproj
    project.py          .point2bt.json (paths relative to the file), export
    eurobot.py          Table frame, positions.yaml -> POIs
  ui/                   PySide6 window, map view, dialogs
  btcpp_check.py        Runs tools/btcpp_check on a project
tools/btcpp_check/      C++ loader linked to BT.CPP 4
examples/eurobot_2027/  Our robot: table map, demo project, make_demo.py
examples/generic/       Warehouse example (MoveTo, Dock, IsBatteryLow…), JSON palette
tests/                  pytest (core, GUI offscreen, Eurobot workspace, BT.CPP)
```

### Project file

`*.point2bt.json`: map, palette files, rules (zones, POIs, whitelists), port
templates, the mission tree and the export settings. Paths are relative to the
project file. **Templates** say how a node is filled on a click, e.g.

```json
"MoveAction": {"node_id": "MoveAction",
               "ports": {"x": "$x", "y": "$y", "theta_deg": "$theta_deg",
                         "side": "0", "color_id": "{color_id}", "behavior_tree": ""}}
```

Without a template, ports named `x`/`y`, `theta_deg`, `yaw` (radians),
`position`/`poi` and `zone` are filled automatically.

### JSON palette

```json
{"nodes": [{"id": "MoveTo", "type": "Action",
            "ports": [{"name": "x", "type": "double"}, {"name": "yaw", "default": "0"}]}]}
```

## Tests

```bash
.venv/bin/python -m pytest -q
```

The Eurobot tests skip without the workspace (`EUROBOT_WS` to point
elsewhere), and the BT.CPP test skips without BT.CPP and CMake.
