from lxml import etree

from point2bt.core.mission import LeafNode, Mission
from point2bt.core.simtest import (SimTestConfig, commands_text, find_ws, problems, runner_script,
                                   sim_script, tactic_xml)

from .conftest import EUROBOT_BT, EUROBOT_WS, needs_eurobot


def _ws(tmp_path):
    bt = tmp_path / "ros_ws/src/custom_btcpp/behavior_trees"
    bt.mkdir(parents=True)
    (bt / "node_library.xml").write_text("<root/>")
    (tmp_path / "ros_ws/install").mkdir(parents=True)
    (tmp_path / "ros_ws/install/setup.bash").write_text("")
    return tmp_path


def test_find_ws_and_problems(tmp_path):
    ws = _ws(tmp_path)
    assert find_ws([tmp_path / "elsewhere.xml", ws / "ros_ws/src/custom_btcpp/behavior_trees/node_library.xml"]) == ws
    assert problems(SimTestConfig(ws=str(ws), domain_id="14")) == []
    bad = problems(SimTestConfig(ws=str(tmp_path / "nope"), tactic="a b", domain_id="x"))
    assert len(bad) == 4


def test_tactic_is_maintree_and_run_once(palette):
    m = Mission(tree_id="Mine")
    m.insert(LeafNode(node_id="Undock"))
    root = etree.fromstring(tactic_xml(m, palette).xml.encode())
    assert root.get("main_tree_to_execute") == "MainTree"
    assert [e.tag for e in root.find("BehaviorTree").iter()][:4] == ["BehaviorTree", "Sequence", "RunOnce", "Sequence"]
    assert m.tree_id == "Mine"  # the project's mission is left alone
    again = Mission.model_validate(m.model_dump())
    once = tactic_xml(again, palette).xml
    # a tree that already starts with RunOnce is not wrapped twice
    from point2bt.core.importer import import_tree
    import tempfile, pathlib
    f = pathlib.Path(tempfile.mkdtemp()) / "t.xml"
    f.write_text(once)
    m2, _ = import_tree(f, palette)
    assert tactic_xml(m2, palette).xml.count("<RunOnce") == 1
    assert "<RunOnce" not in tactic_xml(m, palette, run_once=False).xml


def test_scripts(tmp_path):
    cfg = SimTestConfig(ws=str(_ws(tmp_path)), domain_id="77", team_color="yellow", tactic="T1",
                        rviz=True, fasttick_live=True, auto_start=True)
    sim = sim_script(cfg)
    assert "export ROS_DOMAIN_ID=77" in sim and "team_color:=yellow hmi:=false gazebo_gui:=false" in sim
    run = runner_script(cfg)
    assert 'SetTactic "{tactic: T1}"' in run and "/start_time" in run
    assert "rviz2 -d" in run and "fasttick --mode live --connect localhost:1667" in run
    assert run.index("grep -qx /set_tactic") < run.index("set_tactic T1") < run.index("/start_time")
    cmds = commands_text(cfg)
    assert cmds.startswith("# Terminal 1: simulation") and "# Terminal 4: watch the tree live" in cmds


@needs_eurobot
def test_real_workspace_ready():
    cfg = SimTestConfig(ws=str(EUROBOT_WS))
    assert find_ws([EUROBOT_BT / "node_library.xml"]) == EUROBOT_WS
    assert problems(cfg) == [] or "build the workspace" in " ".join(problems(cfg))
