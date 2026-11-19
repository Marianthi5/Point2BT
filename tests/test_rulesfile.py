"""Click rules read from a YAML file in the robot repo, re-read when it changes."""
import os
import tempfile
import time

import pytest

from point2bt.core.mission import ControlNode, LeafNode, Location, Mission
from point2bt.core.rulesfile import RulesFile, apply
from point2bt.core.zones import POI, RuleSet

POSITIONS = "positions:\n  M1: [0.75, 1.0, 0.0]\n  A2: [1.05, 1.0, 90.0]\n  W1: [0.2, 1.6, 0.0]\n"
RULES = ("positions: positions.yaml\ndefault: [MoveAction]\nfree_space: [MoveAction, Wait]\n"
         "points:\n  'M*': [GetMaterial]\n  'W[1-5]': [LeaveMaterial]\n  'Q*': [Nothing]\n")


def _files(tmp_path, rules=RULES):
    (tmp_path / "positions.yaml").write_text(POSITIONS)
    (tmp_path / "point2bt.yaml").write_text(rules)
    return tmp_path / "point2bt.yaml"


def test_patterns_and_positions(tmp_path):
    rf = _files(tmp_path)
    rules = RuleSet(pois=[POI(id="mine", x=9, y=9, group="drawn")])
    step = LeafNode(node_id="GetMaterial", location=Location(x=0, y=0, kind="poi", ref_id="M1"))
    notes = apply(rules, rf, [step])
    acts = {p.id: p.allowed_actions for p in rules.pois}
    assert acts == {"M1": ["GetMaterial", "MoveAction"], "A2": ["MoveAction"],
                    "W1": ["LeaveMaterial", "MoveAction"], "mine": ["MoveAction"]}
    assert rules.free_space_actions == ["MoveAction", "Wait"]
    assert step.location.x == pytest.approx(-0.75)  # follows M1 (map x = -table x)
    assert any("Q*" in n for n in notes)
    assert RulesFile.load(rf).actions_for("W7") == ["MoveAction"]


def test_window_rereads_the_file(tmp_path, map_yaml):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["POINT2BT_SETTINGS"] = os.path.join(tempfile.mkdtemp(), "settings.ini")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from point2bt.core.project import Project
    from point2bt.ui.main_window import MainWindow

    rf = _files(tmp_path)
    proj = Project(name="r", map_yaml=str(map_yaml), rules_file=str(rf))
    proj.mission = Mission(root=ControlNode(node_id="Sequence"))
    w = MainWindow(proj)
    a2 = w.project.rules.poi("A2")
    assert w.context_at(a2.x, a2.y).allowed_actions == ["MoveAction"]
    assert "Rules come from" in w.rules_src_label.text()
    rf.write_text(RULES.replace("'M*'", "'A*'"))  # the team changes its mind
    t0 = time.time()
    while time.time() - t0 < 1.5:
        app.processEvents()
        time.sleep(0.02)
    assert w.context_at(a2.x, a2.y).allowed_actions == ["GetMaterial", "MoveAction"]
    rf.write_text("points: [oops")  # a typo keeps the old rules and says so
    t0 = time.time()
    while time.time() - t0 < 1.5:
        app.processEvents()
        time.sleep(0.02)
    assert "⚠" in w.rules_src_label.text()
    assert w.context_at(a2.x, a2.y).allowed_actions == ["GetMaterial", "MoveAction"]
    w._dirty = False
    w.close()
