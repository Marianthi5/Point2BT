"""Live view (Groot2 protocol), dry run, and the XML coming back from FastTick."""
import os
import struct
import tempfile
import time

import pytest

from point2bt.core.importer import carry_locations
from point2bt.core.live import (RUNNING, SUCCESS, decode_status, header, match, mission_status,
                                parse_tree)
from point2bt.core.mission import ControlNode, LeafNode, Location, Mission

from .conftest import ROOT

LIVE_XML = """<root BTCPP_format="4">
  <BehaviorTree ID="MainTree" _fullpath="">
    <RunOnce _uid="1"><Sequence _uid="2">
      <Sequence name="p2b:aa" _uid="3"><Sleep msec="10" name="p2b:aa" _uid="4"/><MoveTo x="1" _uid="5"/></Sequence>
      <SubTree ID="Pick" _fullpath="Pick::6" _uid="6"/>
      <MoveTo x="2" _uid="7"/>
    </Sequence></RunOnce>
  </BehaviorTree>
  <BehaviorTree ID="Pick" _fullpath="Pick::6"><MoveTo x="9" _uid="8"/></BehaviorTree>
  <TreeNodesModel><Action ID="MoveTo"/></TreeNodesModel>
</root>"""


def _mission():
    return Mission(tree_id="MainTree", root=ControlNode(uid="root", node_id="Sequence", children=[
        LeafNode(uid="aa", node_id="MoveTo", ports={"x": "1"}),
        LeafNode(uid="bb", node_id="Pick"),
        LeafNode(uid="cc", node_id="MoveTo", ports={"x": "2"}),
    ]))


def test_parse_and_match_skip_wrappers_and_subtree_insides():
    live = parse_tree(LIVE_XML)
    assert live.main_tree == "MainTree"
    assert [n.uid for n in live.main_nodes()] == [1, 2, 3, 4, 5, 6, 7]
    m = match(_mission(), live)
    # RunOnce is skipped, the dry-run wrapper maps by name, MoveTo inside Pick is not used
    assert m == {2: "root", 3: "aa", 4: "aa", 5: "aa", 6: "bb", 7: "cc"}


def test_status_decoding_and_ranking():
    payload = struct.pack("<HBHBHB", 3, RUNNING, 4, 12, 5, 11)
    st = decode_status(payload)
    assert st == {3: RUNNING, 4: 12, 5: 11}
    m = {3: "aa", 4: "aa", 5: "aa", 7: "cc"}
    assert mission_status(st, m) == {"aa": RUNNING}
    # a real success beats the stale "was running" BT.CPP leaves on some finished nodes
    assert mission_status({4: 12, 5: 11}, m) == {"aa": 12}
    assert mission_status({7: SUCCESS}, m) == {"cc": SUCCESS}
    hdr, rid = header("S", 7)
    assert hdr == bytes([2, ord("S")]) + struct.pack("<I", 7)


def test_carry_locations_keeps_spots_the_xml_does_not_hold():
    old = _mission()
    old.root.children[1].location = Location(x=1, y=2, kind="zone", ref_id="start")
    new = _mission()
    new.root.children[0].location = Location(x=5, y=5)
    assert carry_locations(old, new) == 1
    assert new.root.children[1].location.ref_id == "start"
    assert new.root.children[0].location.x == 5  # what the file says wins


def _needs_btcpp():
    from point2bt import btcpp_check
    if btcpp_check.find_prefix() is None:
        pytest.skip("BT.CPP 4 not installed")
    pytest.importorskip("zmq")


def test_dry_run_plays_steps_in_order(tmp_path):
    """Real BT.CPP with a Groot2 publisher; the client sees each step run in turn."""
    _needs_btcpp()
    from point2bt.btcpp_check import build_checker, find_prefix
    from point2bt.core.compiler import compile_mission
    from point2bt.core.dryrun import dry_mission, stub_list_timed
    from point2bt.core.live import LiveClient, LiveError
    from point2bt.core.palette import Palette
    from point2bt.core.timing import TimingConfig, estimate
    import subprocess

    pal = Palette.with_builtins()
    pal.merge(Palette.load(ROOT / "examples/generic/palette.json"))
    mission = Mission(tree_id="Dry", root=ControlNode(node_id="Sequence", children=[
        LeafNode(uid=f"s{i}", node_id="MoveTo", ports={"x": str(i), "y": "0", "yaw": "0"},
                 location=Location(x=float(i), y=0.0)) for i in range(3)]))
    timing = TimingConfig(linear_vel=2.0, linear_accel=4.0)
    times, _ = estimate(mission, timing, (-1.0, 0.0, None))
    dm = dry_mission(mission, times, timing, pal, speed=1)
    xml = compile_mission(dm, pal).xml
    (tmp_path / "t.xml").write_text(xml)
    (tmp_path / "m.txt").write_text(stub_list_timed(pal, timing))
    port = 18000 + os.getpid() % 1000
    env = dict(os.environ, LD_LIBRARY_PATH=f"{find_prefix()}/lib")
    proc = subprocess.Popen([str(build_checker()), "--models", str(tmp_path / "m.txt"), "--xml",
                             str(tmp_path / "t.xml"), "--tree", "Dry", "--serve", str(port),
                             "--hold-ms", "500"], stdout=subprocess.PIPE, text=True, env=env)
    try:
        client = LiveClient(port=port, timeout_ms=1000)
        live = client.full_tree()
        mapping = match(mission, live)
        order = []
        t0 = time.time()
        while time.time() - t0 < 15:
            try:
                _, st = client.status()
            except LiveError:
                break
            for uid, s in mission_status(st, mapping).items():
                if s == RUNNING and uid.startswith("s") and uid not in order:
                    order.append(uid)
            time.sleep(0.03)
        client.close()
        out = proc.communicate(timeout=10)[0]
    finally:
        if proc.poll() is None:
            proc.kill()
    assert "TICK: SUCCESS" in out
    assert order == ["s0", "s1", "s2"]


def test_window_dry_run_and_fasttick_sync(tmp_path, map_yaml):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["POINT2BT_SETTINGS"] = os.path.join(tempfile.mkdtemp(), "settings.ini")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from point2bt.core.project import Project
    from point2bt.ui.main_window import MainWindow

    proj = Project(name="sync", map_yaml=str(map_yaml), palette_files=[str(ROOT / "examples/generic/palette.json")])
    proj._path = tmp_path / "sync.point2bt.json"
    proj.export.xml_path = str(tmp_path / "out.xml")
    proj.mission = Mission(tree_id="Sync", root=ControlNode(node_id="Sequence", children=[
        LeafNode(node_id="Undock", location=Location(x=0.5, y=0.5)),
        LeafNode(node_id="MoveTo", ports={"x": "5", "y": "1", "yaw": "0"}, location=Location(x=5, y=1))]))
    w = MainWindow(proj)
    w._dirty = False
    xp = w.export()
    w.export()  # our own write is not "a change from FastTick"

    def spin(sec):
        t0 = time.time()
        while time.time() - t0 < sec:
            app.processEvents()
            time.sleep(0.02)

    spin(0.5)
    assert len(w._undo) == 0
    xp.write_text(xp.read_text().replace('x="5"', 'x="7"'))
    spin(1.5)
    steps = w.project.mission.spatial_steps()
    assert [s.node_id for s in steps] == ["Undock", "MoveTo"]
    assert steps[1].location.x == 7 and steps[0].location.x == 0.5  # Undock kept its spot
    w.undo()
    assert w.project.mission.spatial_steps()[1].location.x == 5

    from point2bt import btcpp_check
    if btcpp_check.find_prefix() is not None and __import__("importlib").util.find_spec("zmq"):
        import point2bt.ui.main_window as mw
        mw.DRY_PORT = 19000 + os.getpid() % 1000
        assert w.dry_run()
        seen = set()
        t0 = time.time()
        while time.time() - t0 < 20 and not w._dry_done:
            spin(0.05)
            seen |= {s.node_id for _, s in w.running_steps()}
        assert w._dry_done and "SUCCESS" in w.statusBar().currentMessage()
        assert seen == {"Undock", "MoveTo"}
        w.stop_live()
        assert not w.dry.running() and w.live_status == {}
    w._dirty = False
    w.close()
