"""The window, headless (QT_QPA_PLATFORM=offscreen)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile  # noqa: E402
os.environ["POINT2BT_SETTINGS"] = os.path.join(tempfile.mkdtemp(), "settings.ini")  # keep the user's settings
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from point2bt.core.project import Project  # noqa: E402
from point2bt.core.zones import CircleShape, RuleSet, Zone  # noqa: E402
from point2bt.ui.main_window import MainWindow  # noqa: E402

from .conftest import GENERIC  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _window(tmp_path, map_yaml):
    proj = Project(name="gui", map_yaml=str(map_yaml), palette_files=[str(GENERIC / "palette.json")])
    proj._path = tmp_path / "gui.point2bt.json"
    proj.rules = RuleSet(zones=[Zone(id="dock", name="Charging", shape=CircleShape(center=(0, 0), radius=0.5),
                                     allowed_actions=["Dock", "Undock"])],
                         free_space_actions=["MoveTo", "ScanArea", "NotInPalette"])
    w = MainWindow(proj)
    w._dirty = False
    return w


def _menu_entries(menu):
    return {a.data(): a.isEnabled() for a in menu.actions() if a.data()}


def test_click_menu_offers_only_allowed(app, tmp_path, map_yaml):
    w = _window(tmp_path, map_yaml)
    assert _menu_entries(w.click_menu(0.1, 0.1)) == {"Dock": True, "Undock": True}
    assert _menu_entries(w.click_menu(5.0, 1.0)) == {"MoveTo": True, "ScanArea": True, "NotInPalette": False}


def test_menu_choice_adds_step_and_undo(app, tmp_path, map_yaml):
    w = _window(tmp_path, map_yaml)
    menu = w.click_menu(5.0, 1.0, heading=0.0)
    next(a for a in menu.actions() if a.data() == "MoveTo").trigger()
    steps = w.project.mission.spatial_steps()
    assert len(steps) == 1 and steps[0].ports == {"x": "5", "y": "1", "yaw": "0"}
    assert 'x="5"' in w.xml_view.toPlainText()
    assert w.tree.topLevelItem(0).childCount() == 1
    w.wrap_selected("RetryUntilSuccessful")
    assert w.project.mission.root.children[0].node_id == "RetryUntilSuccessful"
    w.undo()
    assert w.project.mission.root.children[0].node_id == "MoveTo"
    w.undo()
    assert w.project.mission.root.children == []
    w.redo()
    assert len(w.project.mission.spatial_steps()) == 1
    w._dirty = False


def test_draw_zone_by_signal_and_export(app, tmp_path, map_yaml, monkeypatch):
    w = _window(tmp_path, map_yaml)
    monkeypatch.setattr("point2bt.ui.main_window.ZoneDialog.exec", lambda self: True)
    px = [w.meta.world_to_pixel(x, y) for x, y in [(2, 0), (4, 0), (4, 2), (2, 2)]]
    w.map.polygonDrawn.emit(px)
    z = w.project.rules.zones[-1]
    assert z.shape.contains(3, 1) and not z.shape.contains(5, 1)
    w.project.export.xml_path = "out/gui.xml"
    w.add_step_at(w.context_at(0.1, 0.1), "Undock", 0.0)
    out = w.export()
    assert out == tmp_path / "out" / "gui.xml" and "<Undock/>" in out.read_text()
    assert (tmp_path / "out" / "gui.ftproj").exists()
    w._dirty = False


def test_map_refits_on_resize_until_user_zooms(app, tmp_path, map_yaml):
    w = _window(tmp_path, map_yaml)
    w.resize(800, 600)
    w.show()
    app.processEvents()
    small = w.map.transform().m11()
    w.resize(1600, 1000)
    app.processEvents()
    assert w.map.transform().m11() > small * 1.3  # re-fitted to the bigger view
    w.map._auto_fit = False  # as after a wheel zoom
    zoom = w.map.transform().m11()
    w.resize(900, 700)
    app.processEvents()
    assert w.map.transform().m11() == zoom
    w._dirty = False


def test_map_has_no_scrollbars(app, tmp_path, map_yaml):
    """Scrollbars appearing on a fit would resize the view and re-fit forever (froze the app)."""
    from PySide6.QtCore import Qt
    w = _window(tmp_path, map_yaml)
    assert w.map.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff
    assert w.map.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOff
    w._dirty = False


def test_import_bt_button(app, tmp_path, map_yaml):
    w = _window(tmp_path, map_yaml)
    f = tmp_path / "in.xml"
    f.write_text('<root BTCPP_format="4"><BehaviorTree ID="Imp"><Sequence>'
                 '<Undock/><MoveTo x="5" y="1" yaw="0"/></Sequence></BehaviorTree></root>')
    assert w.import_btn.text() == "Import BT…"
    summary = w.import_bt(f)
    assert "1 step(s) placed" in summary
    assert w.project.mission.tree_id == "Imp" and len(w.project.mission.root.children) == 2
    w.select(w.project.mission.root.children[0].uid)
    w.import_bt(f, mode="insert")  # the imported Sequence goes after the selected step
    assert [c.node_id for c in w.project.mission.root.children] == ["Undock", "Sequence", "MoveTo"]
    w.undo()
    assert len(w.project.mission.root.children) == 2
    w._dirty = False


def test_fasttick_and_sim_buttons(app, tmp_path, map_yaml, monkeypatch):
    import point2bt.ui.main_window as mw
    from point2bt.core.simtest import SimTestConfig
    w = _window(tmp_path, map_yaml)
    started = []
    monkeypatch.setattr(mw, "spawn", lambda cmd: started.append(cmd))
    monkeypatch.setattr(mw.shutil, "which", lambda name: f"/usr/bin/{name}")
    w.project.export.xml_path = "out/t.xml"
    w.add_step_at(w.context_at(0.1, 0.1), "Undock", 0.0)
    assert w.fasttick_act.text() == "Open in FastTick" and w.sim_act.text().startswith("Test in sim")
    cmd = w.open_in_fasttick()
    assert cmd == ["/usr/bin/fasttick", str(tmp_path / "out" / "t.ftproj")] and started == [cmd]

    ws = tmp_path / "ws"
    (ws / "ros_ws/src/custom_btcpp/behavior_trees").mkdir(parents=True)
    (ws / "ros_ws/install").mkdir(parents=True)
    (ws / "ros_ws/install/setup.bash").write_text("")
    terms = []
    monkeypatch.setattr(mw, "open_terminal", lambda title, name, text: terms.append((name, text)) or object())
    monkeypatch.setattr(mw.Path, "home", lambda: tmp_path)
    cfg = SimTestConfig(ws=str(ws), domain_id="77")
    w.run_sim_test(cfg, "<root/>")
    assert (ws / "ros_ws/src/custom_btcpp/behavior_trees/Point2BT_test.xml").read_text() == "<root/>"
    assert [n for n, _ in terms] == ["sim.sh", "run_test.sh"]
    w._dirty = False


@pytest.mark.skipif(not __import__("point2bt.core.eurobot", fromlist=["x"]).find_workspace(),
                    reason="no Eurobot workspace")
def test_eurobot_project_blocks_moves_clipboard(app, tmp_path, monkeypatch):
    from point2bt.ui.main_window import MainWindow
    from point2bt.core import eurobot
    w = MainWindow()
    assert w.new_eurobot_project()
    strategy = w.selected[0]
    assert w.project.mission.find(strategy)[0].name == "strategy"
    x, y = eurobot.table_to_map(1.5, 1.5)  # M6
    menu = w.click_menu(x, y)
    entries = [a.data() for a in menu.actions() if a.data()]
    assert entries[0] == "block:Pick material"
    next(a for a in menu.actions() if a.data() == "block:Pick material").trigger()
    s = w.project.mission.find(strategy)[0]
    assert len(s.children) == 1 and s.children[0].node_id == "ForceSuccess"
    assert not w.last_result.errors and w.total_time > 0
    get = w.project.mission.spatial_steps()[0]
    assert get.ports["position"] == "M6"
    # drag the step to M5: its position port follows
    w.move_step(get.uid, *eurobot.table_to_map(1.5, 0.5))
    assert get.ports["position"] == "M5" and get.location.ref_id == "M5"
    # duplicate, copy/paste and a saved block
    w.select(s.children[0].uid)
    assert len(w.duplicate_selected()) == 1 and len(s.children) == 2
    w.select(s.children[0].uid)
    assert w.copy_selected() == 1
    assert len(w.paste()) == 1 and len(s.children) == 3
    w.select(s.children[0].uid)
    block = w.block_from_selection("Mine")
    leaf = block.node.child.children[0]
    assert leaf.ports["position"] == "$poi" and leaf.location is None
    # the yellow side draws without trouble, and undo goes all the way back
    w.mirror_act.setChecked(True)
    while w._undo:
        w.undo()
    assert w.project.mission.find(strategy)[0].children == []
    w._dirty = False


def test_tree_drag_and_drop_relocates(app, tmp_path, map_yaml):
    w = _window(tmp_path, map_yaml)
    a = w.add_step_at(w.context_at(0.1, 0.1), "Undock", 0.0)
    b = w.add_step_at(w.context_at(0.1, 0.1), "Dock", 0.0)
    w._on_tree_moved(b.uid, a.uid, "before")
    assert [c.node_id for c in w.project.mission.root.children] == ["Dock", "Undock"]
    w.undo()
    assert [c.node_id for c in w.project.mission.root.children] == ["Undock", "Dock"]
    w._dirty = False


def test_recent_reload_and_autosave(app, tmp_path, map_yaml, monkeypatch):
    import time as _t
    from point2bt.ui.style import settings
    w = _window(tmp_path, map_yaml)
    path = tmp_path / "p.point2bt.json"
    w._write(str(path))
    assert settings().value("recent", [], list)[0] == str(path)
    # another program changes the file: a clean window reloads it
    other = __import__("point2bt.core.project", fromlist=["Project"]).Project.load(path)
    other.name = "changed elsewhere"
    other.save()
    w._ignore_fs_until = 0
    w._on_file_changed(str(path))
    assert w.project.name == "changed elsewhere"
    # unsaved work is autosaved and offered back on open
    w.add_step_at(w.context_at(0.1, 0.1), "Undock", 0.0)
    auto = w._autosave()
    assert auto is not None and auto.exists()
    _t.sleep(0.01)
    import os as _os
    _os.utime(auto, (auto.stat().st_mtime + 5, auto.stat().st_mtime + 5))
    monkeypatch.setattr("point2bt.ui.main_window.QMessageBox.question",
                        lambda *a, **k: __import__("PySide6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.Yes)
    w2 = MainWindow()
    w2.open_project(path)
    assert w2._dirty and len(w2.project.mission.root.children) == 1
    w2._write()
    assert not auto.exists()
    w._dirty = w2._dirty = False


def test_theme_switch(app, tmp_path, map_yaml):
    from point2bt.ui.style import is_dark
    w = _window(tmp_path, map_yaml)
    w.set_theme("dark")
    assert is_dark()
    w.set_theme("light")
    assert not is_dark()
    w._dirty = False
