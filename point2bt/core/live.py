"""Live view of a running tree over BT.CPP's Groot2 protocol (what FastTick uses).

The executor's ``Groot2Publisher`` answers ZMQ requests on its server port
(1667 by default). Each request is a 6-byte header (protocol 2, type, id);
the reply repeats it plus the 16-byte tree UUID, then the payload:

- ``T`` (full tree): the running tree as XML, every node with a ``_uid``;
- ``S`` (status): 3 bytes per node, uint16 uid + status. Status 0..4 is
  IDLE/RUNNING/SUCCESS/FAILURE/SKIPPED; 10 + s means "idle again, last was s".

Nodes are matched to the mission by walking both trees in order and pairing
equal node IDs, so a wrapper the executor adds (RunOnce) doesn't break it.
"""
from __future__ import annotations

import random
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional

from .mission import AnyNode, Mission, children_of

PROTOCOL = 2
IDLE, RUNNING, SUCCESS, FAILURE, SKIPPED = range(5)
STATUS_NAMES = {IDLE: "idle", RUNNING: "running", SUCCESS: "success", FAILURE: "failure", SKIPPED: "skipped"}
_SKIP_TAGS = {"TreeNodesModel", "Metadata", "include"}


def base_status(s: int) -> int:
    """The status a node shows: an idle node that already ran keeps its last result."""
    return s - 10 if s >= 10 else s


def status_text(s: int) -> str:
    b = base_status(s)
    name = STATUS_NAMES.get(b, str(b))
    return f"{name} (done)" if s >= 10 else name


@dataclass
class LiveNode:
    uid: int
    key: str           # node ID (a SubTree's ID for SubTree nodes)
    tree: str          # "" in the root tree, else the subtree's path
    ports: dict[str, str] = field(default_factory=dict)


@dataclass
class LiveTree:
    uuid: bytes
    nodes: list[LiveNode]              # document order
    main_tree: str

    def main_nodes(self) -> list[LiveNode]:
        return [n for n in self.nodes if n.tree == ""]


def parse_tree(xml_text: str, uuid: bytes = b"") -> LiveTree:
    root = ET.fromstring(xml_text)
    trees = root.findall("BehaviorTree")
    # every subtree instance is its own BehaviorTree; the running root has _fullpath=""
    main_el = next((bt for bt in trees if bt.get("_fullpath") == ""), trees[0] if trees else None)
    main = main_el.get("ID", "") if main_el is not None else ""
    nodes: list[LiveNode] = []

    def walk(el: ET.Element, tree_id: str) -> None:
        for c in el:
            if c.tag in _SKIP_TAGS:
                continue
            uid = c.get("_uid")
            if uid is not None:
                key = c.get("ID", c.tag) if c.tag == "SubTree" else c.tag
                ports = {k: v for k, v in c.attrib.items() if not k.startswith("_") and k != "ID"}
                nodes.append(LiveNode(int(uid), key, tree_id, ports))
            walk(c, tree_id)

    for bt in trees:
        walk(bt, "" if bt is main_el else (bt.get("_fullpath") or bt.get("ID", "")))
    return LiveTree(uuid, nodes, main)


def match(mission: Mission, live: LiveTree) -> dict[int, str]:
    """Live uid -> mission uid, pairing equal IDs in tree order."""
    ours: list[AnyNode] = []

    def walk(n: AnyNode) -> None:
        ours.append(n)
        for c in children_of(n):
            walk(c)

    walk(mission.root)
    out: dict[int, str] = {}
    theirs = []
    for n in live.main_nodes():
        name = n.ports.get("name", "")
        if name.startswith("p2b:"):  # a dry-run wrapper around a step
            out[n.uid] = name[4:]
        else:
            theirs.append(n)
    j = 0
    for n in ours:
        k = j
        while k < len(theirs) and theirs[k].key != n.node_id:
            k += 1
        if k < len(theirs):
            out[theirs[k].uid] = n.uid
            j = k + 1
    return out


def decode_status(payload: bytes) -> dict[int, int]:
    out = {}
    for i in range(0, len(payload) - 2, 3):
        uid, st = struct.unpack_from("<HB", payload, i)
        out[uid] = st
    return out


def header(kind: str, req_id: Optional[int] = None) -> tuple[bytes, int]:
    req_id = random.getrandbits(32) if req_id is None else req_id
    return struct.pack("<BBI", PROTOCOL, ord(kind), req_id), req_id


class LiveError(RuntimeError):
    pass


class LiveClient:
    """Blocking client; use it from a worker thread. Reconnects after a timeout."""

    def __init__(self, host: str = "localhost", port: int = 1667, timeout_ms: int = 1000):
        import zmq
        self._zmq = zmq
        self.ctx = zmq.Context.instance()
        self.address = f"tcp://{host}:{port}"
        self.timeout_ms = timeout_ms
        self.sock = None
        self._open()

    def _open(self) -> None:
        zmq = self._zmq
        if self.sock is not None:
            self.sock.close(linger=0)
        self.sock = self.ctx.socket(zmq.REQ)
        self.sock.setsockopt(zmq.LINGER, 0)
        self.sock.setsockopt(zmq.RCVTIMEO, self.timeout_ms)
        self.sock.setsockopt(zmq.SNDTIMEO, self.timeout_ms)
        self.sock.connect(self.address)

    def request(self, kind: str, *extra: bytes) -> tuple[bytes, list[bytes]]:
        """(tree uuid, payload frames)."""
        hdr, req_id = header(kind)
        try:
            self.sock.send_multipart([hdr, *extra])
            frames = self.sock.recv_multipart()
        except self._zmq.Again as e:
            self._open()  # a REQ socket is stuck after a lost reply
            raise LiveError(f"no answer from {self.address}") from e
        if frames and frames[0] == b"error":
            raise LiveError(frames[1].decode(errors="replace") if len(frames) > 1 else "error reply")
        if not frames or len(frames[0]) < 22:
            raise LiveError("bad reply")
        proto, typ, rid = struct.unpack_from("<BBI", frames[0])
        if proto != PROTOCOL:
            raise LiveError(f"protocol {proto}, expected {PROTOCOL}")
        if rid != req_id:
            raise LiveError("reply to another request")
        return frames[0][6:22], frames[1:]

    def full_tree(self) -> LiveTree:
        uuid, frames = self.request("T")
        return parse_tree(frames[0].decode(), uuid)

    def status(self) -> tuple[bytes, dict[int, int]]:
        uuid, frames = self.request("S")
        return uuid, decode_status(frames[0] if frames else b"")

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close(linger=0)
            self.sock = None


def mission_status(statuses: dict[int, int], mapping: dict[int, str]) -> dict[str, int]:
    """Status per mission uid. Several live nodes can stand for one step (a dry-run
    wrapper and the step itself): what is happening now wins over an old result."""
    out: dict[str, int] = {}
    for live_uid, st in statuses.items():
        uid = mapping.get(live_uid)
        if uid is None:
            continue
        old = out.get(uid)
        if old is None or _score(st) > _score(old):
            out[uid] = st
    return out


# BT.CPP reports some finished nodes as "idle, last RUNNING" (11), so among old
# results a real SUCCESS/FAILURE is worth more than a stale RUNNING.
_SCORE = {RUNNING: 9, FAILURE: 8, SUCCESS: 7, 10 + FAILURE: 6, 10 + SUCCESS: 5,
          10 + RUNNING: 4, SKIPPED: 3, 10 + SKIPPED: 2, IDLE: 0}


def _score(s: int) -> int:
    return _SCORE.get(s, 1)
