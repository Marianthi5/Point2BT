"""Against the real Eurobot_Main_Robot_2027 workspace (skipped without it)."""
import importlib.util
import shutil

import pytest
from lxml import etree

from point2bt import btcpp_check
from point2bt.core import eurobot
from point2bt.core.compiler import compile_mission
from point2bt.core.palette import NodeType, Palette

from .conftest import EUROBOT_BT, EUROBOT_WS, ROOT, needs_eurobot

pytestmark = needs_eurobot
needs_btcpp = pytest.mark.skipif(btcpp_check.find_prefix() is None or not shutil.which("cmake"),
                                 reason="BT.CPP 4 / CMake not available")


def _load_demo_module():
    spec = importlib.util.spec_from_file_location("make_demo", ROOT / "examples/eurobot_2027/make_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_node_library_palette():
    pal = Palette.load(EUROBOT_BT / "node_library.xml")
    move = pal.get("MoveAction")
    assert move.type == NodeType.ACTION
    assert {p.name for p in move.ports} == {"color_id", "theta_deg", "side", "y", "behavior_tree", "x"}
    assert pal.get("IsHolding").type == NodeType.CONDITION
    assert pal.get("ServoMove").port("Outcome").direction == "output"


def test_subtree_library_palette():
    pal = Palette.load(EUROBOT_BT / "SubTrees_library.xml")
    gm = pal.get("GetMaterial")
    assert gm.type == NodeType.SUBTREE
    assert {"position", "offset", "side", "color_id"} <= {p.name for p in gm.ports}


def test_positions_frame():
    pois = {p.id: p for p in eurobot.load_positions(EUROBOT_WS / "ros_ws/src/positions/config/positions.yaml")}
    assert (pois["B1"].x, pois["B1"].y) == (-0.25, 1.0)  # map x = -table x


def test_nav2_group_notes(tmp_path):
    """A POI missing from, or elsewhere in, the group MoveToPosition reads gets a note."""
    f = tmp_path / "positions.yaml"
    f.write_text("positions:\n  A: [1.0, 1.0, 0.0]\n  B: [2.0, 1.0, 0.0]\n  C: [0.5, 0.5, 0.0]\n"
                 "groups:\n  nav2:\n    A: [1.0, 1.0, 0.0]\n    B: [2.5, 1.0, 0.0]\n")
    notes = {p.id: p.note for p in eurobot.load_positions(f)}
    assert notes["A"] == ""
    assert "MoveToPosition goes there" in notes["B"]
    assert "not in groups.nav2" in notes["C"]


def test_table_map_matches_positions():
    """B1 on the 2027 picture: right side, mid height (the PNG is stored rotated 180 deg)."""
    from point2bt.core.geometry import MapMeta
    meta = MapMeta.from_yaml(ROOT / "examples/eurobot_2027/table_2027.yaml")
    px, py = meta.world_to_pixel(*eurobot.table_to_map(0.25, 1.0))
    assert px / meta.width_px == pytest.approx(1 - 0.25 / 3, abs=0.002)
    assert py / meta.height_px == pytest.approx(0.5, abs=0.002)


def test_demo_project(tmp_path):
    demo = _load_demo_module()
    proj = demo.build_demo(EUROBOT_WS, tmp_path / "demo.point2bt.json")
    meta = proj.load_map()
    s1, c1 = demo.click(proj, meta, (0.15, 0.85), "Start")
    s2, c2 = demo.click(proj, meta, (1.00, 0.10), "MoveAction", 90.0)
    s3, c3 = demo.click(proj, meta, (0.60, 1.00), "MoveAction", 180.0)
    assert (c1.ref_id, c2.ref_id, c3.kind) == ("blue_start", "stone_row_south", "free")
    with pytest.raises(ValueError):  # Start is not offered outside the start zone
        demo.click(proj, meta, (0.60, 1.00), "Start")
    assert s2.ports["x"] == "-1" and s2.ports["y"] == "0.1" and s2.ports["theta_deg"] == "90"
    res = compile_mission(proj.mission, proj.build_palette(), rules=proj.rules)
    assert not res.diagnostics
    moves = etree.fromstring(res.xml.encode()).findall(".//MoveAction")
    assert moves[1].get("behavior_tree") == "" and moves[1].get("color_id") == "{color_id}"


def test_poi_click_uses_poi_key(tmp_path):
    demo = _load_demo_module()
    proj = demo.build_demo(EUROBOT_WS, tmp_path / "demo.point2bt.json")
    step, ctx = demo.click(proj, proj.load_map(), (0.851, 1.0), "MoveToPosition")
    assert ctx.ref_id == "W3" and step.ports["position"] == "W3"
    res = compile_mission(proj.mission, proj.build_palette(), rules=proj.rules)
    assert not res.diagnostics  # groups.nav2 holds the 2027 points


@needs_btcpp
def test_btcpp_accepts_demo_and_rejects_bad_port(tmp_path):
    demo = _load_demo_module()
    proj = demo.build_demo(EUROBOT_WS, tmp_path / "demo.point2bt.json")
    meta = proj.load_map()
    demo.click(proj, meta, (0.15, 0.85), "Start")
    demo.click(proj, meta, (1.00, 0.10), "MoveAction", 90.0)
    demo.click(proj, meta, (0.851, 1.0), "GetMaterial")  # SubTree from the team library
    pal = proj.build_palette()
    libs = [proj.resolve(p) for p in proj.export.library_files]
    xml = tmp_path / "t.xml"
    xml.write_text(compile_mission(proj.mission, pal).xml)
    ok, out = btcpp_check.check(xml, proj.mission.tree_id, pal, libs)
    assert ok, out

    proj.mission.root.children[1].ports["bogus"] = "1"
    xml.write_text(compile_mission(proj.mission, pal).xml)
    ok, out = btcpp_check.check(xml, proj.mission.tree_id, pal, libs)
    assert not ok and "bogus" in out
