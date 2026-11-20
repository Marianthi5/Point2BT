"""A workspace profile drives everything: map, nodes, points, frame, blocks, sim."""
import os
import tempfile
import time

import pytest

from point2bt.core import workspace
from point2bt.core.fixes import strategy_node
from point2bt.core.simtest import SimTestConfig, commands_text, problems, runner_script, sim_script
from point2bt.core.workspace import Profile, find_profiles, profile_of

from .workspace_fixture import make_workspace


def test_new_project_from_a_non_eurobot_profile(tmp_path):
    prof_path = make_workspace(tmp_path / "ws")
    proj, strategy = workspace.new_project(prof_path)
    assert proj.map is not None and proj.map.resolution == 0.05 and proj.map.origin[:2] == (-1.0, -2.0)
    assert not proj.show_table_frame and proj.mirror_x is None
    pois = {p.id: p for p in proj.rules.pois}
    assert (pois["shelf_1"].x, pois["shelf_1"].y) == (5.0, 1.0)  # no flip
    assert pois["shelf_1"].allowed_actions == ["block:Pick box", "ScanArea", "MoveTo"]
    assert pois["charger"].allowed_actions == ["MoveTo"]
    assert proj.rules.free_space_actions == ["MoveTo", "ScanArea"]
    assert [z.id for z in proj.rules.zones] == ["dock_area"]
    assert proj.mission.tree_id == "Mission" and strategy == strategy_node(proj.mission).uid
    assert [b.name for b in proj.blocks] == ["Pick box"] and proj.blocks[0].description == "Go there and scan"
    assert proj.timing.match_seconds == 300 and proj.timing.start_poi == "home"
    assert proj.timing.node_seconds == {"Dock": 4.0} and proj.timing.never_finish == ["Undock"]
    assert proj.bindings.templates["MoveTo"].ports == {"x": "$x", "y": "$y", "yaw": "$yaw"}


def test_profiles_are_found(tmp_path):
    prof = make_workspace(tmp_path / "a" / "ws")
    (tmp_path / "a" / "ws" / "build").mkdir()
    (tmp_path / "a" / "ws" / "build" / "point2bt.yaml").write_text("name: copy in build")
    assert find_profiles([tmp_path]) == [prof.resolve()]
    assert profile_of([tmp_path / "a/ws/trees/x.xml"]) == prof


def test_sim_comes_from_the_profile(tmp_path):
    prof = make_workspace(tmp_path / "ws")
    cfg = SimTestConfig(profile=str(prof), tactic="t1", team_color="green", gazebo_gui=True, domain_id="5")
    assert problems(cfg) == []
    assert cfg.tactic_path == (tmp_path / "ws/trees/t1.xml").resolve()
    sim = sim_script(cfg)
    assert "source env.sh" in sim and "run_sim --team green --gui true" in sim and "ROS_DOMAIN_ID=5" in sim
    run = runner_script(cfg)
    assert "load_mission t1" in run and "\ngo > /dev/null" in run and "localhost:1999" in run
    assert "ros2 service list" not in run  # no wait_for_service in this profile
    assert commands_text(cfg).startswith("# Terminal 1: simulation")
    bad = SimTestConfig(profile=str(tmp_path / "nope.yaml"))
    assert "Cannot read" in problems(bad)[0]


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["POINT2BT_SETTINGS"] = os.path.join(tempfile.mkdtemp(), "settings.ini")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_window_follows_profile_edits(app, tmp_path):
    from point2bt.ui.main_window import MainWindow
    prof = make_workspace(tmp_path / "ws")
    w = MainWindow()
    assert w.new_strategy(prof, ask=False)
    assert w.meta is not None and w.meta.width_px == 200
    shelf = w.project.rules.poi("shelf_2")
    step = w.add_step_at(w.context_at(shelf.x, shelf.y), "block:Pick box", None)
    assert w.project.mission.find(step.uid)[0] is not None
    assert w._default_export_name().endswith("trees/home_strategy.xml")
    # the team edits the profile and the points file: the open window follows
    prof.write_text(prof.read_text().replace('"shelf_*": ["block:Pick box", ScanArea]', '"shelf_*": [Dock]'))
    (tmp_path / "ws/points.yaml").write_text((tmp_path / "ws/points.yaml").read_text()
                                             .replace("shelf_2: [6.0, 1.0", "shelf_2: [7.0, 1.0"))
    t0 = time.time()
    while time.time() - t0 < 2:
        app.processEvents()
        time.sleep(0.02)
    assert w.context_at(7.0, 1.0).allowed_actions == ["Dock", "MoveTo"]
    assert step.children[0].location.x == 7.0  # the block's step followed shelf_2
    w._dirty = False
    w.close()
