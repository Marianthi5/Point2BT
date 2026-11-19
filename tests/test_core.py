import math

import pytest
from lxml import etree

from point2bt.core.bindings import ActionTemplate, BindingConfig, make_node, make_step
from point2bt.core.compiler import compile_mission, validate
from point2bt.core.geometry import MapMeta
from point2bt.core.mission import ControlNode, DecoratorNode, LeafNode, Mission
from point2bt.core.palette import NodeType
from point2bt.core.project import Project
from point2bt.core.zones import CircleShape, POI, PolygonShape, RuleSet, Zone


# -- geometry ---------------------------------------------------------------
def test_map_yaml_corners(map_yaml):
    m = MapMeta.from_yaml(map_yaml)
    assert (m.width_px, m.height_px) == (200, 100)
    # bottom-left image corner is the origin, top-right is origin + size
    assert m.pixel_to_world(0, 100) == pytest.approx((-1.0, -2.0))
    assert m.pixel_to_world(200, 0) == pytest.approx((9.0, 3.0))
    assert m.world_bounds() == pytest.approx((-1.0, -2.0, 9.0, 3.0))


@pytest.mark.parametrize("yaw", [0.0, 0.7, math.pi, -2.0])
def test_pixel_world_roundtrip(yaw):
    m = MapMeta(image="x.png", resolution=0.02, origin=(1.5, -0.5, yaw), width_px=300, height_px=120)
    for px, py in [(0, 0), (10.5, 3.25), (299, 119), (150, 60)]:
        assert m.world_to_pixel(*m.pixel_to_world(px, py)) == pytest.approx((px, py))


def test_yaw_pi_flips_both_axes():
    m = MapMeta(image="x.png", resolution=1.0, origin=(0.0, 2.0, math.pi), width_px=3, height_px=2)
    assert m.pixel_to_world(1, 0) == pytest.approx((-1.0, 0.0))  # x = -col, y = row


# -- zones --------------------------------------------------------------------
def _rules() -> RuleSet:
    return RuleSet(
        zones=[
            Zone(id="charge", name="Charging", shape=CircleShape(center=(0, 0), radius=1),
                 allowed_actions=["Dock", "Undock"]),
            Zone(id="pick", name="Picking A",
                 shape=PolygonShape(points=[(2, 0), (4, 0), (4, 2), (2, 2)]),
                 allowed_actions=["PickObject", "MoveTo"]),
            Zone(id="pick_hot", name="Hot corner", priority=5,
                 shape=PolygonShape(points=[(3, 1), (5, 1), (5, 3), (3, 3)]),
                 allowed_actions=["ScanArea"]),
        ],
        pois=[POI(id="P1", x=6, y=6, snap_radius=0.2, allowed_actions=["Dock"]),
              POI(id="P2", x=7, y=6, snap_radius=0.2)],
        free_space_actions=["MoveTo", "ScanArea"],
        poi_default_actions=["MoveTo"],
    )


def test_resolve_order():
    r = _rules()
    assert r.resolve(0.2, 0.2).ref_id == "charge"
    assert r.resolve(2.5, 0.5).allowed_actions == ["PickObject", "MoveTo"]
    assert r.resolve(3.5, 1.5).ref_id == "pick_hot"  # overlap: higher priority wins
    poi = r.resolve(6.1, 6.05)
    assert (poi.kind, poi.ref_id, poi.x, poi.y) == ("poi", "P1", 6, 6)  # snaps to the POI
    assert r.resolve(7.0, 6.0).allowed_actions == ["MoveTo"]  # POI default
    free = r.resolve(-5, -5)
    assert (free.kind, free.allowed_actions) == ("free", ["MoveTo", "ScanArea"])


def test_polygon_concave():
    u = PolygonShape(points=[(0, 0), (3, 0), (3, 3), (2, 3), (2, 1), (1, 1), (1, 3), (0, 3)])
    assert u.contains(0.5, 2) and u.contains(2.5, 2) and not u.contains(1.5, 2)


# -- bindings -----------------------------------------------------------------
def test_make_step_auto_binds_xy_yaw(palette):
    ctx = _rules().resolve(2.5, 0.5)
    step = make_step(palette.get("MoveTo"), ctx, BindingConfig(), theta_deg=90)
    assert step.ports == {"x": "2.5", "y": "0.5", "yaw": "1.5708"}
    assert step.location.kind == "zone" and step.location.ref_id == "pick"


def test_make_step_template_and_defaults(palette):
    cfg = BindingConfig(port_defaults={"item_id": "{item}"},
                        templates={"PickObject": ActionTemplate(node_id="PickObject",
                                                                ports={"zone": "$zone"})})
    step = make_step(palette.get("PickObject"), _rules().resolve(2.5, 0.5), cfg)
    assert step.ports == {"item_id": "{item}", "zone": "pick"}


# -- mission AST --------------------------------------------------------------
def _leaf(i):
    return LeafNode(node_id="Undock", uid=f"n{i}")


def test_insert_wrap_unwrap_move():
    m = Mission()
    for i in range(4):
        m.insert(_leaf(i))
    assert m.wrap(["n1", "n2"], ControlNode(node_id="Fallback", uid="fb"))
    assert [c.uid for c in m.root.children] == ["n0", "fb", "n3"]
    assert [c.uid for c in m.root.children[1].children] == ["n1", "n2"]
    m.insert(_leaf(9), "n1")  # after n1, inside the Fallback
    assert [c.uid for c in m.root.children[1].children] == ["n1", "n9", "n2"]
    assert m.wrap(["n3"], DecoratorNode(node_id="RetryUntilSuccessful", uid="r"))
    assert m.root.children[2].child.uid == "n3"
    assert m.move("n0", 1) and [c.uid for c in m.root.children][:2] == ["fb", "n0"]
    m.remove("fb")
    assert [c.uid for c in m.root.children] == ["n0", "r"]


def test_decorator_wrapping_many_adds_sequence():
    m = Mission()
    for i in range(2):
        m.insert(_leaf(i))
    assert m.wrap(["n0", "n1"], DecoratorNode(node_id="Timeout", uid="t"))
    t = m.root.children[0]
    assert isinstance(t.child, ControlNode) and t.child.node_id == "Sequence"


def test_wrap_needs_same_parent():
    m = Mission()
    m.insert(_leaf(0))
    m.insert(ControlNode(node_id="Sequence", uid="s", children=[_leaf(1)]))
    assert not m.wrap(["n0", "n1"], ControlNode(node_id="Fallback"))


# -- compiler -----------------------------------------------------------------
def test_compile_battery_fallback(palette):
    """IsBatteryLow -> Fallback -> Dock, then a move; valid XML with the models."""
    m = Mission(tree_id="Patrol")
    m.insert(ControlNode(node_id="Fallback", uid="fb", children=[
        DecoratorNode(node_id="Inverter", child=LeafNode(node_id="IsBatteryLow",
                                                         ports={"threshold": "0.3"})),
        LeafNode(node_id="Dock"),
    ]))
    m.insert(LeafNode(node_id="MoveTo", ports={"x": "1", "y": "2", "yaw": "0"}))
    res = compile_mission(m, palette)
    assert res.diagnostics == []
    root = etree.fromstring(res.xml.encode())
    assert root.get("BTCPP_format") == "4" and root.get("main_tree_to_execute") == "Patrol"
    seq = root.find("BehaviorTree").find("Sequence")
    assert [c.tag for c in seq] == ["Fallback", "MoveTo"]
    assert seq.find("Fallback/Inverter/IsBatteryLow").get("threshold") == "0.3"
    models = {e.get("ID"): e.tag for e in root.find("TreeNodesModel")}
    assert models == {"Dock": "Action", "IsBatteryLow": "Condition", "MoveTo": "Action"}


def test_compile_layout_and_escaping(palette):
    m = Mission()
    m.insert(LeafNode(node_id="Script", ports={"code": 'a:=1; b:="x" & c<2'}))
    m.insert(LeafNode(node_id="MoveTo", ports={"x": "1", "y": "2"}))
    xml = compile_mission(m, palette, models="none", header_comment="").xml
    assert '<Script code="a:=1; b:=&quot;x&quot; &amp; c&lt;2"/>' in xml
    assert '      <MoveTo x="1"\n              y="2"/>' in xml  # one attribute per line, aligned
    assert "TreeNodesModel" not in xml
    assert etree.fromstring(xml.encode()).find(".//Script").get("code") == 'a:=1; b:="x" & c<2'


def test_validate_errors(palette):
    m = Mission()
    m.insert(LeafNode(node_id="Nope"))
    m.insert(LeafNode(node_id="MoveTo", ports={"x": "1", "bogus": "2"}))
    m.insert(ControlNode(node_id="Sequence"))
    m.insert(DecoratorNode(node_id="Timeout"))
    msgs = [(d.level, d.message) for d in validate(m, palette)]
    assert ("error", "Nope: not in the palette (load its TreeNodesModel)") in msgs
    assert ("error", "MoveTo: unknown port 'bogus' (BT.CPP refuses it)") in msgs
    assert ("warning", "MoveTo: input 'y' has no value and no default") in msgs
    assert ("error", "Sequence: a control node needs at least one child") in msgs
    assert ("error", "Timeout: a decorator needs exactly one child") in msgs


def test_validate_whitelist_changed(palette):
    rules = _rules()
    m = Mission()
    m.insert(make_step(palette.get("PickObject"), rules.resolve(2.5, 0.5), BindingConfig()))
    assert not [d for d in validate(m, palette, rules) if "not in the allowed actions" in d.message]
    rules.zones[1].allowed_actions = ["MoveTo"]
    assert [d for d in validate(m, palette, rules) if "not in the allowed actions at pick" in d.message]


# -- MVP flow: map, two zones, three clicks, export, save/load ----------------
def test_mvp_flow(tmp_path, map_yaml, palette):
    proj = Project(name="mvp", map_yaml=str(map_yaml))
    proj._path = tmp_path / "mvp.point2bt.json"
    proj.rules = RuleSet(
        zones=[Zone(id="dock", name="Charging", shape=CircleShape(center=(0, 0), radius=0.5),
                    allowed_actions=["Dock", "Undock"]),
               Zone(id="pickA", name="Picking A",
                    shape=PolygonShape(points=[(3, 0), (5, 0), (5, 2), (3, 2)]),
                    allowed_actions=["PickObject"])],
        free_space_actions=["MoveTo", "ScanArea"])
    meta = proj.load_map()
    clicks = [((0.1, 0.1), "Undock"), ((4.0, 1.0), "PickObject"), ((7.0, -1.0), "MoveTo")]
    for (wx, wy), node_id in clicks:
        px, py = meta.world_to_pixel(wx, wy)
        ctx = proj.rules.resolve(*meta.pixel_to_world(px, py))
        assert node_id in ctx.allowed_actions
        proj.mission.insert(make_step(palette.get(node_id), ctx, proj.bindings, 0.0))
    proj.mission.root.children[1].ports["item_id"] = "box_7"
    res = compile_mission(proj.mission, palette, rules=proj.rules)
    assert not res.errors
    tags = [c.tag for c in etree.fromstring(res.xml.encode()).find("BehaviorTree/Sequence")]
    assert tags == ["Undock", "PickObject", "MoveTo"]

    proj.save()
    again = Project.load(proj.path)
    assert again.mission == proj.mission and again.rules == proj.rules
    assert again.load_map() == meta


def test_save_as_rebases_paths(tmp_path, map_yaml):
    proj = Project(map_yaml="map.yaml")
    proj._path = map_yaml.parent / "a.point2bt.json"
    sub = tmp_path / "deeper" / "dir"
    sub.mkdir(parents=True)
    proj.save(sub / "b.point2bt.json")
    assert Project.load(sub / "b.point2bt.json").resolve(proj.map_yaml) == map_yaml.resolve()


def test_node_types(palette):
    assert palette.get("Fallback").type == NodeType.CONTROL
    assert palette.get("IsBatteryLow").type == NodeType.CONDITION
    assert make_node(palette.get("Dock"), BindingConfig()).ports == {}


def test_script_globals_regex():
    from point2bt.core.palette import script_globals
    el = etree.fromstring('<BehaviorTree ID="G"><Sequence _skipIf="@magazine==1">'
                          '<Script code="@magazine:=1; x:=@dynamic + 1"/>'
                          '<AlwaysSuccess _onSuccess="@done:=true"/></Sequence></BehaviorTree>')
    reads, writes = script_globals(el)
    assert reads == ["magazine", "dynamic"] and writes == ["magazine", "done"]


def test_subtree_reading_unset_global_is_an_error(tmp_path, palette):
    lib = tmp_path / "lib.xml"
    lib.write_text('<root BTCPP_format="4">'
                   '<BehaviorTree ID="Inner"><AlwaysSuccess _skipIf="@ready==0"/></BehaviorTree>'
                   '<BehaviorTree ID="Outer"><Sequence><SubTree ID="Inner"/>'
                   '<Script code="@count:=1"/></Sequence></BehaviorTree></root>')
    from point2bt.core.palette import Palette
    pal = Palette.with_builtins()
    pal.merge(Palette.load(lib))
    m = Mission()
    m.insert(LeafNode(node_id="Outer"))
    m.insert(LeafNode(node_id="Outer"))
    errs = [d.message for d in validate(m, pal) if d.level == "error"]
    assert len(errs) == 1 and "Outer reads @ready" in errs[0] and 'Script code="@ready:=0"' in errs[0]
    m.root.children.insert(0, LeafNode(node_id="Script", ports={"code": "ready:=1"}))  # main tree = root
    assert not [d for d in validate(m, pal) if d.level == "error"]
