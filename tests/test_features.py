"""Blocks, moving steps, timing, Eurobot projects (core, no Qt)."""
import math

import pytest

from point2bt.core import eurobot
from point2bt.core.bindings import ActionTemplate, BindingConfig, make_step, rebind
from point2bt.core.blocks import Block, block_name, instantiate
from point2bt.core.compiler import compile_mission, validate
from point2bt.core.mission import ControlNode, DecoratorNode, LeafNode, Location, Mission, clone
from point2bt.core.timing import TimingConfig, _profile, estimate, nav2_timing
from point2bt.core.zones import POI, PolygonShape, RuleSet, Zone

from .conftest import EUROBOT_WS, needs_eurobot


def test_clone_gives_new_uids():
    n = ControlNode(node_id="Sequence", children=[LeafNode(node_id="A"), LeafNode(node_id="B")])
    c = clone(n)
    old = {n.uid, *(x.uid for x in n.children)}
    new = {c.uid, *(x.uid for x in c.children)}
    assert not old & new and [x.node_id for x in c.children] == ["A", "B"]


def test_relocate():
    m = Mission()
    for u in "abc":
        m.insert(LeafNode(node_id=u.upper(), uid=u))
    m.insert(ControlNode(node_id="Fallback", uid="fb"))
    assert m.relocate("a", "c", "after")
    assert [c.uid for c in m.root.children] == ["b", "c", "a", "fb"]
    assert m.relocate("b", "fb", "into")
    assert [c.uid for c in m.root.children[2].children] == ["b"]
    assert m.relocate("c", "b", "before")
    assert [c.uid for c in m.root.children[1].children] == ["c", "b"]
    assert not m.relocate("fb", "b", "after")  # not into itself


def test_block_instantiate_fills_placeholders():
    from point2bt.core.zones import ClickContext
    b = Block(name="Pick", node=DecoratorNode(node_id="ForceSuccess", child=ControlNode(
        node_id="Parallel", children=[LeafNode(node_id="Get", ports={"position": "$poi", "x": "$x"}),
                                      LeafNode(node_id="Servo", ports={"Position": "100"})])))
    ctx = ClickContext(kind="poi", x=-0.75, y=0.055, ref_id="M1", label="M1", allowed_actions=[])
    n1, n2 = instantiate(b, ctx), instantiate(b, ctx)
    get = n1.child.children[0]
    assert get.ports == {"position": "M1", "x": "-0.75"} and get.location.ref_id == "M1"
    assert n1.child.children[1].location is None  # one marker per block
    assert n1.uid != n2.uid and b.node.child.children[0].ports["position"] == "$poi"  # template untouched
    assert block_name("block:Pick") == "Pick" and block_name("MoveTo") is None


def test_rebind_moves_only_bound_ports(palette):
    rules = RuleSet(pois=[POI(id="dropoff", x=8, y=5)], free_space_actions=["MoveTo"])
    cfg = BindingConfig()
    step = make_step(palette.get("MoveTo"), rules.resolve(1, 1), cfg, 0.0)
    step.ports["extra"] = "keep"
    rebind(step, palette.get("MoveTo"), rules.resolve(8, 5), cfg, 90.0)
    assert step.ports["x"] == "8" and step.ports["y"] == "5" and step.ports["yaw"] == "1.5708"
    assert step.ports["extra"] == "keep" and step.location.ref_id == "dropoff"
    cfg2 = BindingConfig(templates={"PickObject": ActionTemplate(node_id="PickObject", ports={"zone": "$poi"})})
    pick = make_step(palette.get("PickObject"), rules.resolve(8, 5), cfg2)
    assert pick.ports["zone"] == "dropoff"
    rebind(pick, palette.get("PickObject"), rules.resolve(1, 1), cfg2, None)
    assert "zone" not in pick.ports  # moved off the POI


def test_profile_and_estimate():
    assert _profile(1.0, 0.5, 0.4) == pytest.approx(1.0 / 0.5 + 0.5 / 0.4)
    assert _profile(0.1, 0.5, 0.4) == pytest.approx(2 * math.sqrt(0.1 / 0.4))
    cfg = TimingConfig(linear_vel=1.0, linear_accel=1000.0, angular_vel=math.pi, angular_accel=1000.0,
                       node_seconds={"Grab": 2.0})
    a = LeafNode(node_id="Go", location=Location(x=0, y=0, theta_deg=0))
    b = LeafNode(node_id="Go", location=Location(x=3, y=4, theta_deg=180))
    m = Mission()
    for n in (a, DecoratorNode(node_id="Delay", ports={"delay_msec": "1500"}, child=LeafNode(node_id="Grab")), b):
        m.insert(n)
    times, total = estimate(m, cfg)
    assert times[b.uid].travel_m == pytest.approx(5.0)
    assert total == pytest.approx(1.5 + 2.0 + 5.0 + 1.0, abs=0.05)  # delay + grab + drive + 180° turn
    par = Mission(root=ControlNode(node_id="Parallel", children=[LeafNode(node_id="Grab"),
                                                                  LeafNode(node_id="Grab")]))
    assert estimate(par, cfg)[1] == pytest.approx(2.0)


def test_keep_out_warning(palette):
    rules = RuleSet(zones=[Zone(id="w", name="Wall", keep_out=True,
                                shape=PolygonShape(points=[(1, -1), (2, -1), (2, 1), (1, 1)]))])
    m = Mission()
    m.insert(LeafNode(node_id="MoveTo", ports={"x": "0", "y": "0"}, location=Location(x=0, y=0)))
    m.insert(LeafNode(node_id="MoveTo", ports={"x": "3", "y": "0"}, location=Location(x=3, y=0)))
    assert any("keep-out zone Wall" in d.message for d in validate(m, palette, rules))
    m.root.children[1].location = Location(x=0, y=3)
    assert not any("keep-out" in d.message for d in validate(m, palette, rules))


@needs_eurobot
def test_nav2_timing_and_new_eurobot_project():
    t = nav2_timing(EUROBOT_WS / eurobot.NAV2_PARAMS)
    assert t is not None and t.linear_vel > 0 and "FollowPath" in t.source
    proj, strategy = eurobot.new_project(EUROBOT_WS)
    pal = proj.build_palette()
    errs = [d.message for d in compile_mission(proj.mission, pal, rules=proj.rules).errors]
    assert errs == ['Sequence "strategy": a control node needs at least one child (click the map to add steps)']
    # B1 sits where the upright picture shows it: left side, middle
    meta = proj.load_map()
    px, py = meta.world_to_pixel(*eurobot.table_to_map(0.25, 1.0))
    assert px / meta.width_px == pytest.approx(0.25 / 3, abs=0.002) and py / meta.height_px == pytest.approx(0.5, abs=0.002)
    # a "Pick material" block at M6 fills the strategy and the tree is clean
    ctx = proj.rules.resolve(*eurobot.table_to_map(1.5, 1.5))
    assert ctx.ref_id == "M6" and "block:Pick material" in ctx.allowed_actions
    node = instantiate(next(b for b in proj.blocks if b.name == "Pick material"), ctx)
    proj.mission.insert(node, strategy)
    res = compile_mission(proj.mission, pal, rules=proj.rules)
    assert not res.errors and 'position="M6"' in res.xml


def test_estimate_from_start_pose():
    cfg = TimingConfig(linear_vel=1.0, linear_accel=1000.0)
    m = Mission()
    m.insert(LeafNode(node_id="Go", location=Location(x=3, y=4)))
    assert estimate(m, cfg)[1] == 0.0
    assert estimate(m, cfg, start=(0.0, 0.0, None))[1] == pytest.approx(5.0, abs=0.01)
