"""Start screen, Steps list, locked match frame, hidden ports, fix buttons, installer."""
import os
import tempfile

import pytest

from point2bt.core.compiler import compile_mission
from point2bt.core.fixes import apply_fix, describe, frame_uids, plan_steps
from point2bt.core.mission import ControlNode, DecoratorNode, LeafNode, Location, Mission
from point2bt.core.palette import Palette

from .conftest import GENERIC, needs_eurobot

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["POINT2BT_SETTINGS"] = os.path.join(tempfile.mkdtemp(), "settings.ini")


def _pal():
    pal = Palette.with_builtins()
    pal.merge(Palette.load(GENERIC / "palette.json"))
    return pal


def test_fix_buttons_fix_what_they_say():
    pal = _pal()
    m = Mission(root=ControlNode(node_id="Sequence", children=[
        LeafNode(uid="mv", node_id="MoveTo", ports={"x": "1", "y": "2", "yaw": "0", "speed": "9"}),
        DecoratorNode(uid="inv", node_id="Inverter"),
        LeafNode(uid="ghost", node_id="NoSuchNode"),
    ]))
    diags = {d.uid: d for d in compile_mission(m, pal).diagnostics if d.fix}
    assert diags["mv"].fix == "remove_port:speed" and diags["mv"].fix_label == "Remove 'speed'"
    for uid in ("mv", "inv", "ghost"):
        assert apply_fix(m, diags[uid])
    assert not compile_mission(m, pal).errors
    assert "speed" not in m.find("mv")[0].ports


@needs_eurobot
def test_set_globals_fix_extends_the_setup_script():
    from point2bt.core import workspace
    from .conftest import EUROBOT_PROFILE
    proj, strategy = workspace.new_project(EUROBOT_PROFILE)
    pal = proj.build_palette()
    script = next(n for n, _, _ in proj.mission.walk() if n.node_id == "Script")
    script.ports["code"] = "crate1:=0"  # the team's line, cut short
    proj.mission.find(strategy)[0].children.append(LeafNode(node_id="GetMaterial", ports={"position": "M6"}))
    d = next(d for d in compile_mission(proj.mission, pal).diagnostics if d.fix.startswith("set_globals"))
    assert apply_fix(proj.mission, d)
    assert "@magazine:=0" in script.ports["code"] and script.ports["code"].startswith("crate1:=0;")
    assert not [e for e in compile_mission(proj.mission, pal).errors if "reads" in e.message]


def test_frame_and_plain_names():
    strat = ControlNode(uid="st", node_id="Sequence", name="strategy", children=[
        DecoratorNode(uid="blk", node_id="ForceSuccess", name="Pick material", child=LeafNode(
            uid="g", node_id="GetMaterial", location=Location(x=0, y=0, kind="poi", ref_id="M6"))),
        LeafNode(uid="mv", node_id="MoveAction", location=Location(x=-1.2, y=0.8))])
    m = Mission(root=ControlNode(uid="r", node_id="Sequence", children=[LeafNode(uid="gc", node_id="GetColor"), strat]))
    assert frame_uids(m) == {"r", "gc", "st"}
    assert [describe(n) for n in plan_steps(m)] == ["Pick material at M6", "MoveAction at (-1.20, 0.80)"]
    assert frame_uids(Mission()) == set()  # no 'strategy': nothing is locked


@pytest.fixture(scope="module")
def app():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@needs_eurobot
def test_window_locks_frame_steps_list_and_hidden_ports(app):
    from point2bt.ui.main_window import MainWindow
    w = MainWindow()
    from .conftest import EUROBOT_PROFILE
    assert w.new_strategy(EUROBOT_PROFILE, ask=False)
    getcolor = next(n for n, _, _ in w.project.mission.walk() if n.node_id == "GetColor")
    w.select(getcolor.uid)
    w.delete_selected()
    assert w.project.mission.find(getcolor.uid)[0] is not None
    assert "match frame" in w.statusBar().currentMessage()
    # a click while GetColor is selected still lands in the strategy
    poi = w.project.rules.poi
    a = w.add_block("Pick material", w.context_at(poi("M6").x, poi("M6").y))
    b = w.add_block("Drop material", w.context_at(poi("W3").x, poi("W3").y))
    texts = [w.steps_list.item(i).text() for i in range(w.steps_list.count())]
    assert texts[0].startswith("1.  Pick material at M6") and texts[1].startswith("2.  Drop material at W3")
    # reorder in the Steps list
    w.steps_list.model().moveRow(w.steps_list.model().index(1, 0).parent(), 1,
                                 w.steps_list.model().index(0, 0).parent(), 0)
    app.processEvents()
    w._on_steps_reordered()
    assert [c.uid for c in plan_steps(w.project.mission)] == [b.uid, a.uid]
    # advanced ports are hidden until asked for
    get = w.project.mission.spatial_steps()[-1]
    w.select(get.uid)
    labels = [w.inspector.itemAt(i).widget().text() for i in range(w.inspector.count())
              if w.inspector.itemAt(i).widget() is not None and hasattr(w.inspector.itemAt(i).widget(), "text")]
    assert not any(t.startswith("color_id") for t in labels)
    assert any("advanced port(s) hidden" in t for t in labels)
    w.unlock_act.setChecked(True)
    w.select(getcolor.uid)
    w.delete_selected()
    assert w.project.mission.find(getcolor.uid)[0] is None
    w._dirty = False
    w.close()


def test_start_screen_choices(app, monkeypatch):
    from point2bt.ui.main_window import MainWindow
    from point2bt.ui import start
    w = MainWindow()
    opened = []
    monkeypatch.setattr(w, "open_project", lambda p, **k: opened.append(p))
    monkeypatch.setattr(start.StartScreen, "exec", lambda self: self._pick("recent", "/x/a.point2bt.json"))
    assert w.start_screen() == ("recent", "/x/a.point2bt.json") and opened == ["/x/a.point2bt.json"]
    w._dirty = False
    w.close()


def test_installer_writes_menu_entry(tmp_path, monkeypatch):
    from point2bt import install
    monkeypatch.setattr(install, "DESKTOP", tmp_path / "apps/point2bt.desktop")
    monkeypatch.setattr(install, "ICON", tmp_path / "icons/point2bt.svg")
    monkeypatch.setattr(install, "BIN", tmp_path / "bin/point2bt")
    exe = tmp_path / "venv/point2bt"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\n")
    monkeypatch.setattr(install, "launcher", lambda: exe)
    done = install.install(build=False)
    assert len(done) == 3
    text = install.DESKTOP.read_text()
    assert f"Exec={exe} %f" in text and "Icon=point2bt" in text
    assert install.BIN.resolve() == exe.resolve() and install.ICON.exists()
    assert len(install.remove()) == 3 and not install.DESKTOP.exists()
