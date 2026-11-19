"""Node palette: BT node models with their ports (Groot/FastTick TreeNodesModel)."""
from __future__ import annotations

import json
import re
from enum import Enum
from pathlib import Path
from typing import Literal, Optional

from lxml import etree
from pydantic import BaseModel, Field


class NodeType(str, Enum):
    ACTION = "Action"
    CONDITION = "Condition"
    CONTROL = "Control"
    DECORATOR = "Decorator"
    SUBTREE = "SubTree"


class PortModel(BaseModel):
    name: str
    direction: Literal["input", "output", "inout"] = "input"
    type: str = ""
    default: Optional[str] = None
    description: str = ""


class NodeModel(BaseModel):
    id: str
    type: NodeType
    ports: list[PortModel] = Field(default_factory=list)
    builtin: bool = False  # part of BT.CPP itself; never written to TreeNodesModel
    source: str = ""       # file the model came from
    # SubTrees from a library: root-blackboard (@) variables and the SubTrees they call
    globals_read: list[str] = Field(default_factory=list, description="Read before this tree sets them")
    globals_written: list[str] = Field(default_factory=list)
    calls: list[str] = Field(default_factory=list)

    def port(self, name: str) -> Optional[PortModel]:
        return next((p for p in self.ports if p.name == name), None)


def _p(name, default=None, type_="", desc="") -> PortModel:
    return PortModel(name=name, default=default, type=type_, description=desc)


# BT.CPP v4 nodes that the factory registers by itself.
BUILTINS: list[NodeModel] = [
    NodeModel(id=i, type=NodeType.CONTROL, builtin=True) for i in (
        "Sequence", "SequenceWithMemory", "ReactiveSequence",
        "Fallback", "ReactiveFallback", "IfThenElse", "WhileDoElse")
] + [
    NodeModel(id="Parallel", type=NodeType.CONTROL, builtin=True, ports=[
        _p("success_count", "-1", "int"), _p("failure_count", "1", "int")]),
    NodeModel(id="ParallelAll", type=NodeType.CONTROL, builtin=True, ports=[
        _p("max_failures", "1", "int")]),
] + [
    NodeModel(id=i, type=NodeType.DECORATOR, builtin=True) for i in (
        "Inverter", "ForceSuccess", "ForceFailure", "KeepRunningUntilFailure")
] + [
    NodeModel(id="Repeat", type=NodeType.DECORATOR, builtin=True,
              ports=[_p("num_cycles", "2", "int", "-1 = forever")]),
    NodeModel(id="RetryUntilSuccessful", type=NodeType.DECORATOR, builtin=True,
              ports=[_p("num_attempts", "3", "int", "-1 = forever")]),
    NodeModel(id="Timeout", type=NodeType.DECORATOR, builtin=True,
              ports=[_p("msec", "1000", "unsigned")]),
    NodeModel(id="Delay", type=NodeType.DECORATOR, builtin=True,
              ports=[_p("delay_msec", "1000", "unsigned")]),
    NodeModel(id="RunOnce", type=NodeType.DECORATOR, builtin=True,
              ports=[_p("then_skip", "true", "bool")]),
    NodeModel(id="AlwaysSuccess", type=NodeType.ACTION, builtin=True),
    NodeModel(id="AlwaysFailure", type=NodeType.ACTION, builtin=True),
    NodeModel(id="Script", type=NodeType.ACTION, builtin=True, ports=[_p("code", "", "std::string")]),
    NodeModel(id="Sleep", type=NodeType.ACTION, builtin=True, ports=[_p("msec", "1000", "unsigned")]),
    NodeModel(id="ScriptCondition", type=NodeType.CONDITION, builtin=True,
              ports=[_p("code", "", "std::string")]),
]

_TAG_TO_DIR = {"input_port": "input", "output_port": "output", "inout_port": "inout"}
_ASSIGN = re.compile(r"@([A-Za-z_]\w*)\s*:=")
_GLOBAL = re.compile(r"@([A-Za-z_]\w*)\b(?!\s*:=)")
# attributes evaluated before the node runs; the others (_onSuccess, _post…) run after it
_BEFORE = {"_skipIf", "_successIf", "_failureIf", "_while", "if"}


def script_globals(el) -> tuple[list[str], list[str]]:
    """Root-blackboard variables (``@x``) a tree reads before setting, and the ones it sets.

    Document order approximates execution order.
    """
    read: list[str] = []
    written: list[str] = []
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        items = sorted(e.attrib.items(), key=lambda kv: kv[0] not in _BEFORE)  # pre-checks first
        for k, v in items:
            if "@" not in v or not (k.startswith("_") or k in ("code", "if")):
                continue
            for name in _GLOBAL.findall(v):
                if name not in written and name not in read:
                    read.append(name)
            for name in _ASSIGN.findall(v):
                if name not in written:
                    written.append(name)
    return read, written


class Palette(BaseModel):
    nodes: dict[str, NodeModel] = Field(default_factory=dict)

    @classmethod
    def with_builtins(cls) -> "Palette":
        return cls(nodes={n.id: n for n in BUILTINS})

    def get(self, node_id: str) -> Optional[NodeModel]:
        return self.nodes.get(node_id)

    def add(self, model: NodeModel, override: bool = True) -> None:
        if override or model.id not in self.nodes:
            self.nodes[model.id] = model

    def merge(self, other: "Palette", override: bool = True) -> None:
        for m in other.nodes.values():
            self.add(m, override)

    def by_type(self, *types: NodeType) -> list[NodeModel]:
        return sorted((n for n in self.nodes.values() if n.type in types), key=lambda n: n.id)

    def custom(self) -> list[NodeModel]:
        return sorted((n for n in self.nodes.values() if not n.builtin), key=lambda n: n.id)

    # -- import -----------------------------------------------------------
    @classmethod
    def from_tree_nodes_model_xml(cls, path: str | Path) -> "Palette":
        """Read every ``<TreeNodesModel>`` in a BT XML file (Groot palette format)."""
        path = Path(path)
        root = etree.parse(str(path)).getroot()
        pal = cls()
        for tnm in root.iter("TreeNodesModel"):
            for el in tnm:
                if not isinstance(el.tag, str) or el.tag not in NodeType._value2member_map_:
                    continue
                ports = [
                    PortModel(name=p.get("name"), direction=_TAG_TO_DIR[p.tag],
                              type=p.get("type", ""), default=p.get("default"),
                              description=(p.text or "").strip())
                    for p in el if isinstance(p.tag, str) and p.tag in _TAG_TO_DIR
                ]
                pal.add(NodeModel(id=el.get("ID"), type=NodeType(el.tag), ports=ports,
                                  source=str(path)))
        return pal

    @classmethod
    def subtrees_from_library(cls, path: str | Path) -> "Palette":
        """One SubTree entry per ``<BehaviorTree>`` of a library file.

        Ports are guessed from the ``{key}`` blackboard references inside the
        tree, so the inspector can offer them; none of them is required.
        """
        path = Path(path)
        root = etree.parse(str(path)).getroot()
        pal = cls()
        for bt in root.iter("BehaviorTree"):
            keys: list[str] = []
            for el in bt.iter():
                if not isinstance(el.tag, str):
                    continue
                for v in el.attrib.values():
                    for k in re.findall(r"^\{([A-Za-z_]\w*)\}$", v):
                        if k not in keys:
                            keys.append(k)
            ports = [PortModel(name=k, direction="inout") for k in keys]
            ports.append(PortModel(name="_autoremap", type="bool", default="false",
                                   description="Remap every port to a parent key of the same name"))
            reads, writes = script_globals(bt)
            calls = []
            for e in bt.iter("SubTree"):
                if e.get("ID") and e.get("ID") not in calls:
                    calls.append(e.get("ID"))
            pal.add(NodeModel(id=bt.get("ID"), type=NodeType.SUBTREE, ports=ports, source=str(path),
                              globals_read=reads, globals_written=writes, calls=calls))
        return pal

    @classmethod
    def from_json(cls, path: str | Path) -> "Palette":
        """JSON palette: ``{"nodes": [{"id", "type", "ports": [...]}, ...]}``."""
        data = json.loads(Path(path).read_text())
        items = data["nodes"] if isinstance(data, dict) else data
        pal = cls()
        for item in items:
            item.setdefault("source", str(path))
            pal.add(NodeModel.model_validate(item))
        return pal

    @classmethod
    def load(cls, path: str | Path) -> "Palette":
        """Load any supported palette file (TreeNodesModel XML or JSON).

        For XML, the ``<BehaviorTree>`` definitions also become SubTree entries.
        """
        path = Path(path)
        if path.suffix.lower() == ".json":
            return cls.from_json(path)
        pal = cls.subtrees_from_library(path)
        pal.merge(cls.from_tree_nodes_model_xml(path))
        return pal
