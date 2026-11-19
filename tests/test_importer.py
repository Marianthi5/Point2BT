import pytest
from lxml import etree

from point2bt.core.bindings import BindingConfig
from point2bt.core.compiler import compile_mission
from point2bt.core.importer import import_tree, place_steps, tree_ids
from point2bt.core.mission import ControlNode, DecoratorNode, LeafNode
from point2bt.core.project import Project
from point2bt.core.zones import POI, PolygonShape, RuleSet, Zone

from .conftest import EUROBOT_BT, EUROBOT_WS, GENERIC, ROOT, needs_eurobot


def test_roundtrip_generic(tmp_path):
    proj = Project.load(GENERIC / "warehouse.point2bt.json")
    pal = proj.build_palette()
    xml = compile_mission(proj.mission, pal).xml
    f = tmp_path / "w.xml"
    f.write_text(xml)
    mission, info = import_tree(f, pal)
    assert info.tree_id == "WarehouseRun" and not info.unknown_nodes and not info.wrapped_root
    assert compile_mission(mission, pal).xml == xml


def test_types_names_and_placement(tmp_path, palette):
    f = tmp_path / "t.xml"
    f.write_text("""<root BTCPP_format="4" main_tree_to_execute="B">
  <BehaviorTree ID="A"><AlwaysSuccess/></BehaviorTree>
  <BehaviorTree ID="B">
    <Sequence>
      <!-- a comment -->
      <Timeout msec="500"><MoveTo name="go" x="4.5" y="1" yaw="1.5708"/></Timeout>
      <MoveTo x="{gx}" y="{gy}"/>
      <PickObject item_id="box" zone="dropoff" _skipIf="done"/>
      <SubTree ID="A" _autoremap="true"/>
      <Mystery a="1"/>
    </Sequence>
  </BehaviorTree>
</root>""")
    assert tree_ids(f) == (["A", "B"], "B")
    m, info = import_tree(f, palette)
    assert info.other_trees == ["A"] and info.unknown_nodes == ["A", "Mystery"]
    to, mv2, pick, sub, mys = m.root.children
    assert isinstance(to, DecoratorNode) and to.child.name == "go"
    assert sub.node_id == "A" and sub.ports == {"_autoremap": "true"}
    assert isinstance(mys, LeafNode) and mys.ports == {"a": "1"}

    rules = RuleSet(zones=[Zone(id="pz", name="P", shape=PolygonShape(points=[(4, 0), (5, 0), (5, 2), (4, 2)]))],
                    pois=[POI(id="dropoff", x=8, y=5)])
    cfg = BindingConfig(templates={"PickObject": {"node_id": "PickObject", "ports": {"zone": "$poi"}}})
    assert place_steps(m, cfg, rules) == 2
    loc = to.child.location
    assert (loc.x, loc.y, loc.kind, loc.ref_id) == (4.5, 1.0, "zone", "pz")
    assert loc.theta_deg == pytest.approx(90.0, abs=1e-3)
    assert mv2.location is None  # blackboard values are not a place
    assert (pick.location.kind, pick.location.ref_id) == ("poi", "dropoff")
    # _skipIf is a BT.CPP built-in attribute, not an unknown port
    assert not [d for d in compile_mission(m, palette).diagnostics if "_skipIf" in d.message]


def test_decorator_root_is_wrapped(tmp_path, palette):
    f = tmp_path / "t.xml"
    f.write_text('<root BTCPP_format="4"><BehaviorTree ID="T"><Inverter><Dock/></Inverter></BehaviorTree></root>')
    m, info = import_tree(f, palette)
    assert info.wrapped_root and isinstance(m.root, ControlNode) and m.root.children[0].node_id == "Inverter"


@needs_eurobot
def test_import_team_tree_b1_localize(tmp_path):
    from point2bt import btcpp_check
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_demo", ROOT / "examples/eurobot_2027/make_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    proj = demo.build_demo(EUROBOT_WS, tmp_path / "demo.point2bt.json")
    pal = proj.build_palette()
    src = EUROBOT_BT / "B1_localize.xml"
    m, info = import_tree(src, pal)
    assert info.tree_id == "MainTree" and not info.unknown_nodes and info.wrapped_root
    n_src = sum(1 for e in etree.parse(str(src)).getroot().find("BehaviorTree").iter() if isinstance(e.tag, str)) - 1
    assert sum(1 for _ in m.walk()) == n_src + 1  # + the wrapping Sequence
    assert place_steps(m, proj.bindings, proj.rules) >= 1  # the MoveAction x=-0.175 y=0.175
    res = compile_mission(m, pal, rules=proj.rules)
    assert not res.errors, res.errors
    if btcpp_check.find_prefix() is None:
        pytest.skip("BT.CPP not available")
    out = tmp_path / "B1.xml"
    out.write_text(res.xml)
    ok, msg = btcpp_check.check(out, "MainTree", pal, [proj.resolve(p) for p in proj.export.library_files])
    assert ok, msg
