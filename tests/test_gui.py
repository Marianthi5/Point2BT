"""The window, headless (QT_QPA_PLATFORM=offscreen)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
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
