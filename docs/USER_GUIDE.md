# Point2BT user guide

Point2BT is where you plan a match. You click on the table, it builds the behavior
tree, and you test it here or in the sim. The robot gets a normal BehaviorTree.CPP
XML file, the same kind FastTick opens.

You need no XML and no coding for a normal strategy. This guide takes about
10 minutes.

---

## 1. Install (once)

```bash
cd ~/hmu_robotics_club/Point2BT
./install.sh
```

This sets up Point2BT, adds **Point2BT** to the app menu and prepares the
BehaviorTree.CPP checker. Run the same command again after a `git pull`.

You also need the robot workspace (`Eurobot_Main_Robot_2027`) next to the Point2BT
folder in `~/hmu_robotics_club/`. Point2BT finds it by its `point2bt.yaml` (section 8).
ROS 2 Jazzy gives the dry run and the checks the BT.CPP they need.

## 2. Start

Open **Point2BT** from the app menu (or run `.venv/bin/point2bt`). The start screen
comes up:

![Start screen](guide/start.png)

- **New strategy**: on the workspace chosen under it (ours: *HMU main robot,
  Eurobot 2027*). You get the table with all our named points, our nodes, and the
  fixed start of every match already in place.
- **Open a project…** or double-click a recent one.
- Untick *Show this window at start* to go straight to your last project. Bring the
  window back with **File > Start screen…**.

## 3. Plan the match

**Click a point on the table.** The menu offers only what makes sense there:

![Click menu at M1](guide/click_menu.png)

- **M** points (stones): *Pick material*.
- **W** points (walls and the gate) and **T** points (towers): *Drop material*.
- **Every point** also offers a plain move (*MoveAction*, *MoveToPosition*), and
  so does the table between the points. Clicks off the table picture do nothing.

*Pick material* and *Drop material* are **blocks**: our full pick and drop
sequences, placed with one click.

Every click adds a step to the **Steps** list:

![Steps list](guide/steps.png)

- **Order**: steps run top to bottom. Drag a step in the list to move it.
- **⏱** is when the step ends, estimated from the Nav2 speeds: green up to 90 s,
  orange after 90 s, red past the 100 s of the match.
- **On the map**: click a step's dot to select it, drag it to move it (the step
  follows the new point's name), **Shift+drag** to turn it. Press and drag on an
  empty spot to place a move with that heading.
- **Delete** removes the selected step and **Ctrl+Z** undoes anything.
  **Ctrl+C / Ctrl+V / Ctrl+D** copy, paste and duplicate.
- The **Tree** tab shows the whole behavior tree, for when you need more than a
  list (Fallback, Retry, Parallel…).

### The 🔒 match frame

GetColor, Reset, Start, the 99 s timer and the other nodes around your steps are
the same in every match. They are locked so they can't be deleted or moved by
accident. You can still change their values (for example the start point of
*PublishRobotPose*). To change their structure, use **Edit > Unlock the match frame**.

### Editing a step

Select a step to see its values under the list:

![Inspector](guide/inspector.png)

- Fields marked 📍 come from the map and follow the step when you drag it.
- The arrow on a field lists the valid choices (point names, true/false…). A red
  border means the value has the wrong type.
- Ports that strategies almost never change (`color_id`, `side`, `offset`…) are
  hidden. Show them with **View > Show advanced ports** (Ctrl+Shift+A).
- **note** is a comment for the team. It is saved in the XML, so FastTick shows
  it too.

## 4. Problems and the *Fix it* button

When something is wrong, a box opens under the Steps list:

![Problems](guide/problems.png)

- ⛔ marks something BehaviorTree.CPP would refuse: the robot would not even load the tree.
- ⚠ marks something that loads but is probably not what you want.
- Click a problem to select the step it is about. Most problems have a fix:
  **Fix it** (or double-click the problem) fixes that one, and **Fix all** fixes
  every one that can be fixed. **Ctrl+Z** undoes a fix.

## 5. Try it

| | |
|---|---|
| **Dry run here** (F6) | Plays the strategy on this PC: the running step gets an orange ring and finished steps turn green, on the map and in the list. Speed: **Run > Dry-run speed** (1× to 10×). Nothing to start, no robot or sim needed. |
| **Test in sim ▶** (F5) | Starts the Gazebo sim with RViz and runs the strategy there. The terminals it opens show what's happening; stop with Ctrl+C. |
| **Watch live…** (F7) | Shows on the map what the robot or the sim is doing right now: `localhost:1667` for the sim, `<robot-ip>:1667` for the robot. FastTick can watch at the same time. |
| **Stop** (Shift+F7) | Ends a dry run or the live view. |

![Dry run](guide/dry_run.png)

**View > Show the yellow side** (Ctrl+M) draws the same strategy as the robot
drives it when we are yellow.

## 6. Give it to the robot

- **Export** (Ctrl+E) writes the XML (and a FastTick project next to it). The
  first time, it asks for a name and suggests one in
  `ros_ws/src/custom_btcpp/behavior_trees/`, next to the team's tactics
  (`B1_center.xml`, `B1_fast.xml`…). The executor loads a tactic by that name, so
  `B1_mystrategy.xml` becomes the tactic `B1_mystrategy`. Don't reuse the name of
  an existing tactic unless you mean to replace it.
- **Save** (Ctrl+S) saves the Point2BT project (`.point2bt.json`): the steps, where
  they are on the map, and the notes. Keep it next to the XML, and open it to
  change the strategy later.

## 7. With FastTick

**Open in FastTick** (Ctrl+Shift+F) exports and opens the tree in FastTick. Edit
it there and save: Point2BT loads the change by itself, and the steps keep their
place on the map. If you also changed something in Point2BT since the export, it
asks which one to keep. Ctrl+Z goes back.

## 8. Changing things: the workspace profile (`point2bt.yaml`)

Point2BT itself has nothing about our robot in it. Everything comes from three files
in the robot repo, next to each other:

```
Eurobot_Main_Robot_2027/ros_ws/src/custom_btcpp/config/
├── point2bt.yaml          the profile: files, points, rules, match, timing, sim
├── point2bt_frame.xml     the start of every match (open and edit it in FastTick)
└── point2bt_blocks.xml    the blocks, like Pick material (edit them in FastTick too)
```

Change a file and save it. Point2BT picks the change up right away, even while it
is open. The **Rules** tab shows which profile is in use, or the error if the file
has a typo (then the old values stay). Common changes:

| To change | Edit |
|---|---|
| What a point offers | `points:` in point2bt.yaml, e.g. `"M*": ["block:Pick material"]`. `*` matches anything; `"W[1-5]"` means W1 to W5 only |
| What every point offers / the empty table offers | `default:` / `free_space:` |
| A new node (say `PlaceTower`) | Put it in `node_library.xml`, then write its name in `points:` |
| A new block | Add a `<BehaviorTree ID="My block">` to point2bt_blocks.xml; use `$poi` (or `$x`, `$y`, `$theta_deg`) where the clicked point goes |
| How every match starts | point2bt_frame.xml (keep the `<Sequence name="strategy"/>`) |
| Start point, match length, the yellow mirror line | `match:` |
| A point's position | `positions/config/positions.yaml` (steps on it move too) |
| Times in the estimate | `node_seconds:` (fixed time per node); speeds come from `nav2_params.yaml` |
| How the sim test starts | `sim:` |
| Next year's table or another robot | Copy the three files to that workspace and change the paths, the map and the rules. Point2BT doesn't change |

## 9. Keys

| | |
|---|---|
| Click / press-drag on the table | Add a step / a step with a heading |
| Shift + click | Place a free point even next to a named one |
| Drag / Shift+drag a step | Move / turn it |
| Wheel · middle-drag · `F` | Zoom · pan · fit the table |
| Ctrl+Z · Ctrl+Shift+Z | Undo · redo |
| Ctrl+C / X / V / D · Delete | Copy / cut / paste / duplicate · delete |
| Ctrl+S · Ctrl+E · Ctrl+Shift+F | Save · export · open in FastTick |
| F5 · F6 · F7 · Shift+F7 | Sim · dry run · watch live · stop |
| Ctrl+M · Ctrl+Shift+A · Ctrl+, | Yellow side · advanced ports · settings |

## 10. When something is off

| | |
|---|---|
| The workspace isn't in the list | Point2BT looks for `point2bt.yaml` next to its own folder. Pick *Other workspace…* and choose the file, or set `POINT2BT_WORKSPACES`. |
| The menu at a point has the wrong actions | Edit `point2bt.yaml` (section 8). |
| A time looks wrong | Edit > Project settings: speeds (read from `nav2_params.yaml`), fixed time per node, start point. |
| Dry run says BT.CPP is missing | Install ROS 2 Jazzy (it brings BT.CPP 4), then run `./install.sh` again. |
| "Variable not found: @…" in the sim | Point2BT shows this as a problem before you run. Use **Fix it** (it adds the setup line). |
| The first dry run takes a while | It prepares the BT.CPP checker once (about 30 s). The status bar says so. |

Regenerate the pictures in this guide with
`QT_QPA_PLATFORM=offscreen .venv/bin/python docs/make_screenshots.py`.
