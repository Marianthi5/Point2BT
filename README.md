# Point2BT

Plan a robot mission by clicking on the map, and get a **BehaviorTree.CPP v4
XML** that `robot_bt_executor` runs and that FastTick / Groot2 open.

**New here? Read the [user guide](docs/USER_GUIDE.md)** (10 minutes, with pictures).
Install with `./install.sh`, then start **Point2BT** from the app menu.

- **Start screen:** new Eurobot strategy, open, recent files, and the three steps
  to get going. **Steps list:** the strategy in plain words ("Pick material at
  M6 ⏱ 6.9 s"), drag to reorder; the Tree tab has the full tree. The match frame
  around the steps is 🔒 locked (Edit > Unlock the match frame), and rarely-changed
  ports are hidden (View > Show advanced ports). Problems show under the list with
  **Fix it** / **Fix all** buttons.
- **Eurobot-first:** a new
  Eurobot 2027 project has the upright table, the team libraries, every point of
  `positions.yaml`, the Nav2 speeds and the team's tactic frame (GetColor, setup
  Script, Start, a `strategy` Sequence, OutOfTime 99, all in RunOnce).
- Draw **zones** (polygons, circles; optionally *keep out*) and place **points of
  interest**. Each one has a whitelist of the actions and blocks that make sense
  there; clicks elsewhere get the **free-space** whitelist.
- Click the map: the menu offers only what is allowed there, and the new step gets
  its map ports filled in (`x`, `y`, heading, POI key…). Press-drag to set the heading.
- **Blocks:** reusable pieces of tree placed with one click (Eurobot: *Pick material*
  = GetMaterial with the gripper servo in parallel, *Drop material*). Save your own
  from a selection (Edit > Save selection as block).
- **Edit on the map:** click a step to select it, drag it to move it (its 📍 ports
  follow, a POI key too), Shift+drag to turn it.
- **Edit the tree:** drag and drop, copy/cut/paste/duplicate (Ctrl+C/X/V/D), wrap in
  Sequence/Fallback/Parallel/Retry/Timeout…, the Palette panel (search, double-click),
  port editors with suggestions (POIs, true/false, `{blackboard}` keys, the options
  in the port description) and red marks for values of the wrong type, a note per
  node (exported as `_note`).
- **Strategy insight:** a time estimate per step and in total against the 100 s
  match (Nav2 speeds and accelerations, from a start point), the yellow side's
  mirrored path (View > Show the yellow side), warnings for moves through keep-out zones.
- **Checks:** everything BT.CPP would refuse, plus root variables (`@magazine`…) a
  SubTree reads before the tree sets them. "Test in sim" also ticks the tree once in
  the real BT.CPP first.
- **Import BT** an existing XML to edit it here, **Export** XML + FastTick `.ftproj`,
  **Open in FastTick** (what you save there comes back), **Test in sim ▶**.
- **Watch live** the sim or the robot on the map (port 1667, like FastTick), or
  **dry run** the tree here in BT.CPP at the estimated speed.
- Dockable panels, light/dark theme, recent files, autosave every minute, reload when
  the project file changes on disk.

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

## Status

- **Works and is tested:** everything above, by 75 automated tests (core, the window
  offscreen, the Eurobot workspace, the real BehaviorTree.CPP 4). A tree made here
  ran in the Gazebo sim through `set_tactic` (headless run, 2026-11-16). The dry
  run and the live view were checked against BT.CPP's own Groot2 publisher.
- **Not tried yet:** Watch live against the real sim or robot executor, and a
  Point2BT tactic on the robot.
- **Waiting on the robot side:** the wall / tower / gate nodes. When they exist, they
  go into `custom_btcpp/config/point2bt.yaml`; Point2BT needs no change.

To work on Point2BT: `./install.sh`, then `QT_QPA_PLATFORM=offscreen .venv/bin/python
-m pytest -q` must stay green. The code map is under [Files](#files). `core/` has no
Qt and is where the logic lives.

## Install and run

Python 3.10+ (Ubuntu 24.04: the system Python 3.12 works).

```bash
cd ~/hmu_robotics_club/Point2BT
./install.sh            # .venv, the packages, the app-menu entry, the BT.CPP checker
```

Then start **Point2BT** from the app menu, or from a terminal:

```bash
.venv/bin/point2bt                                       # the start screen
.venv/bin/point2bt examples/eurobot_2027/demo.point2bt.json
```

`./install.sh` again after a `git pull`; `.venv/bin/python -m point2bt.install --remove`
takes the app-menu entry away.

The Eurobot workspace is found at `$EUROBOT_WS`, `~/hmu_robotics_club/Eurobot_Main_Robot_2027`
or next to this folder. The example expects `Eurobot_Main_Robot_2027` next to this folder
(`~/hmu_robotics_club/`). Rebuild it with
`.venv/bin/python examples/eurobot_2027/make_demo.py` (option `--ws <path>`).

### Controls

| | |
|---|---|
| Click the map | Add a step or block (menu of the allowed ones) |
| Press-drag on the map | Add a step with that heading |
| Shift + click | Ignore POIs (place a free point near one) |
| Click / drag / Shift+drag a step | Select / move / turn it |
| Wheel · middle-drag or Ctrl+drag · `F` | Zoom · pan · fit |
| Polygon / Circle / POI tools | Click corners, double-click or Enter to close · press and drag · click |
| Tree | New steps go into the selected control node, or after the selected step; drag to move |
| Ctrl+C/X/V/D, Delete | Copy, cut, paste, duplicate, delete (in the tree) |
| Ctrl+Z / Ctrl+Shift+Z | Undo / redo |
| Ctrl+E · Ctrl+Shift+F · F5 | Export · open in FastTick · test in sim |
| F6 · F7 · Shift+F7 | Dry run here · watch live · stop |
| Ctrl+M · Ctrl+, | Yellow side · project settings (speeds, start point, match length) |

## Eurobot (HMU main robot)

`examples/eurobot_2027/` is set up for our robot:

- **Map:** the upright 2027 table picture in the ROS `map` frame (resolution
  0.000635 m/px, origin `[0, 2.00025, π]`, i.e. turned 180°). `table_2027.yaml`
  is the same as a YAML file.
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

### The click rules live in the robot repo

Which actions each table point offers is set in
`custom_btcpp/config/point2bt.yaml` (Eurobot repo), not in Point2BT. For example
`"M*": ["block:Pick material"]`, plus `default` (every point) and
`free_space`. The file also names `positions.yaml`. Point2BT reads both when a
project opens and again whenever either one is saved. Steps on a point that moved
follow it. Projects inside the Eurobot workspace find the file by themselves; any
other project can use **File > Use rules file…**. A typo keeps the old rules and
shows the error in the Rules tab. Edits made in the Rules tab are replaced the
next time the file is read.

## FastTick, live view, dry run, sim

Point2BT plans on the table; FastTick edits and debugs the tree. They share the
exported XML:

- **Open in FastTick** (toolbar, Ctrl+Shift+F): exports, then opens the `.ftproj`
  in FastTick. **When you save in FastTick, Point2BT loads the change by itself**
  (it watches the exported XML). Steps keep their map spot, Ctrl+Z undoes the
  reload, and if you also changed the mission here since the export, it asks
  first. If FastTick has the file open while you export from here, reopen it there.
- **Watch live…** (Run menu, F7): connects to the executor's Groot2 port, like
  FastTick's live mode (`localhost:1667` for the sim, `<robot-ip>:1667` for the
  robot). The running step gets an orange ring on the map, finished steps turn
  green (red on failure), and the mission tree is coloured the same way. The
  status bar shows the running step and the time since the tree started. Both
  FastTick and Point2BT can watch at the same time.
- **Dry run here** (Run menu, F6): plays the tree in the real BehaviorTree.CPP
  on this PC with stand-in nodes. Each step takes its estimated time (Run >
  Dry-run speed: 1×–10×), and the live view shows it. It uses port 1777, so it
  doesn't clash with a running sim. It needs BT.CPP 4 and CMake (from ROS).
- **Test in sim ▶** (toolbar, F5): writes the mission as
  `custom_btcpp/behavior_trees/Point2BT_test.xml` (tree ID `MainTree`, wrapped
  in `RunOnce` like the team's tactics, since the executor re-runs a finished
  tree), then opens two terminals:
  1. `ros2 launch my_bot launch_sim.launch.py team_color:=… hmi:=… gazebo_gui:=…`
  2. waits for `/set_tactic`, loads the tactic, opens RViz and FastTick live,
     publishes `/start_time` to start the match.

  The dialog shows the same commands per terminal and writes them to
  `~/Downloads/point2bt_sim_commands.txt`. Untick *Start the simulation* to load
  the tree into a sim that already runs. Stop the sim with Ctrl+C in its terminal.
  The executor rewrites `node_library.xml` when it starts (same models, other
  order): `git checkout` it if you don't want that change.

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
    zones.py            Zone (keep-out), POI, RuleSet.resolve(x, y) -> allowed actions
    palette.py          Node models: TreeNodesModel XML, SubTree libraries (+ @variables), JSON, built-ins
    mission.py          Mission AST: LeafNode, ControlNode, DecoratorNode + edits (insert, wrap, relocate, clone)
    bindings.py         Click + node -> step with ports ($x $y $theta_deg $yaw $poi $zone); rebind on move
    blocks.py           Reusable pieces of tree with placeholders
    timing.py           Match-time estimate, Nav2 speeds
    compiler.py         AST -> BT.CPP v4 XML, checks, .ftproj
    importer.py         BT.CPP XML -> AST, steps put back on the map
    simtest.py          Tactic file + terminal scripts for the sim test
    live.py             Groot2 protocol client (port 1667), matching the running tree to the mission
    dryrun.py           The mission with timed stand-ins, for the dry run
    rulesfile.py        Click rules from point2bt.yaml in the robot repo
    fixes.py            Fix buttons, the locked match frame, plain step names
    project.py          .point2bt.json (paths relative to the file), export
    eurobot.py          Table frame, positions.yaml, a new Eurobot project (skeleton, blocks)
  ui/                   PySide6: main window (docks), map view, tree/palette/port widgets,
                        dialogs, launchers (FastTick, sim), themes and icons
  install.py            App-menu entry + icon (python -m point2bt.install)
  btcpp_check.py        Runs tools/btcpp_check (load + one stand-in tick; --serve for the dry run)
tools/btcpp_check/      C++ loader linked to BT.CPP 4
examples/eurobot_2027/  Our robot: table map, demo project, make_demo.py
examples/generic/       Warehouse example (MoveTo, Dock, IsBatteryLow…), JSON palette
tests/                  pytest (core, GUI offscreen, Eurobot workspace, BT.CPP)
```

### Project file

`*.point2bt.json`: map, palette files, rules (zones, POIs, whitelists), port
templates, blocks, timing (speeds, fixed node times, start point), the mirror
line, the mission tree and the export settings. Unsaved work is autosaved to
`<project>.autosave` every minute. Paths are relative to the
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
