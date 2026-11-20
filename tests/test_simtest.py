from lxml import etree

from point2bt.core.mission import LeafNode, Mission
from point2bt.core.simtest import SimTestConfig, commands_text, problems, runner_script, sim_script, tactic_xml

from .conftest import EUROBOT_PROFILE, needs_eurobot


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


@needs_eurobot
def test_eurobot_scripts_from_the_profile():
    cfg = SimTestConfig(profile=str(EUROBOT_PROFILE), domain_id="77", team_color="yellow", tactic="T1",
                        rviz=True, fasttick_live=True, auto_start=True)
    sim = sim_script(cfg)
    assert "export ROS_DOMAIN_ID=77" in sim and "team_color:=yellow hmi:=false gazebo_gui:=false" in sim
    assert "source /opt/ros/jazzy/setup.bash" in sim and sim.split("\n")[1].endswith("/ros_ws")
    run = runner_script(cfg)
    assert 'SetTactic "{tactic: T1}"' in run and "/start_time std_msgs/msg/Int32 '{data: 1}'" in run
    assert "rviz2 -d" in run and "main_robot_rviz_config.rviz" in run
    assert "fasttick --mode live --connect localhost:1667" in run
    assert run.index("grep -qx /set_tactic") < run.index("loading the tactic T1") < run.index("starting the match")
    cmds = commands_text(cfg)
    assert cmds.startswith("# Terminal 1: simulation") and "# Terminal 4: watch the tree live" in cmds
    assert cfg.tactic_path.parent.name == "behavior_trees"
    assert problems(cfg) == [] or "build the workspace" in " ".join(problems(cfg))
