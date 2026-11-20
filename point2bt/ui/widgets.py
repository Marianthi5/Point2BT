"""Mission tree with drag and drop, node palette, port editors, project settings."""
from __future__ import annotations

import re
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from ..core.blocks import Block
from ..core.palette import NodeModel, NodeType, Palette, PortModel
from ..core.timing import TimingConfig

UID = Qt.UserRole


class MissionTree(QTreeWidget):
    """Drag a node onto another: before/after it, or into a control node.

    The tree is redrawn from the mission after each move, so Qt never moves items itself.
    """

    moved = Signal(str, str, str)  # uid, target uid, "before" | "after" | "into"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)

    def dropEvent(self, e) -> None:
        target = self.itemAt(e.position().toPoint())
        src = self.currentItem()
        e.ignore()
        if target is None or src is None or target is src:
            return
        pos = self.dropIndicatorPosition()
        where = {QAbstractItemView.AboveItem: "before", QAbstractItemView.BelowItem: "after",
                 QAbstractItemView.OnItem: "into"}.get(pos)
        if where:
            self.moved.emit(src.data(0, UID), target.data(0, UID), where)


def model_tooltip(m: Optional[NodeModel]) -> str:
    if m is None:
        return "Not in the palette"
    lines = [f"{m.id} ({m.type.value})"]
    for p in m.ports:
        d = f" = {p.default}" if p.default is not None else ""
        lines.append(f"  {p.direction} {p.name}: {p.type or 'any'}{d}  {p.description}".rstrip())
    if m.globals_read:
        lines.append("  reads " + ", ".join("@" + g for g in m.globals_read))
    return "\n".join(lines)


class NodePalette(QWidget):
    """Every node and block, searchable. Double-click inserts it at the selection."""

    chosen = Signal(str)  # node ID, or "block:<name>"

    GROUPS = [("Actions", (NodeType.ACTION,)), ("Conditions", (NodeType.CONDITION,)),
              ("SubTrees", (NodeType.SUBTREE,)), ("Control", (NodeType.CONTROL,)),
              ("Decorators", (NodeType.DECORATOR,))]

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.search = QLineEdit(placeholderText="Search nodes…  (double-click to add)")
        self.search.setClearButtonEnabled(True)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemDoubleClicked.connect(self._activate)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._first)
        lay.addWidget(self.search)
        lay.addWidget(self.tree)

    def fill(self, palette: Palette, blocks: list[Block]) -> None:
        self.tree.clear()
        if blocks:
            g = QTreeWidgetItem(["Blocks"])
            for b in blocks:
                it = QTreeWidgetItem([f"▣ {b.name}"])
                it.setData(0, UID, f"block:{b.name}")
                it.setToolTip(0, b.description or b.name)
                g.addChild(it)
            self.tree.addTopLevelItem(g)
        for title, types in self.GROUPS:
            nodes = palette.by_type(*types)
            if not nodes:
                continue
            g = QTreeWidgetItem([f"{title} ({len(nodes)})"])
            for m in nodes:
                it = QTreeWidgetItem([m.id + ("" if not m.builtin else "  ·")])
                it.setData(0, UID, m.id)
                it.setToolTip(0, model_tooltip(m) + ("\n(built into BT.CPP)" if m.builtin else ""))
                g.addChild(it)
            self.tree.addTopLevelItem(g)
        self.tree.expandAll()
        self._filter(self.search.text())

    def _filter(self, text: str) -> None:
        t = text.lower().strip()
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            shown = 0
            for j in range(g.childCount()):
                it = g.child(j)
                hit = not t or t in it.text(0).lower()
                it.setHidden(not hit)
                shown += hit
            g.setHidden(shown == 0)

    def _first(self) -> None:
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                if not g.child(j).isHidden():
                    self.chosen.emit(g.child(j).data(0, UID))
                    return

    def _activate(self, item, _col=0) -> None:
        if item.data(0, UID):
            self.chosen.emit(item.data(0, UID))


_NUMERIC = ("int", "unsigned", "double", "float", "long", "short")
_BB = re.compile(r"^\{@?[A-Za-z_]\w*\}$")


def port_suggestions(port: Optional[PortModel], name: str, value: str, pois: list[str],
                     bb_keys: list[str], is_poi_port: bool) -> list[str]:
    """Values worth offering for a port: options from the description, POIs, bools, keys."""
    out: list[str] = []
    typ = (port.type if port else "").lower()
    if port and port.default is not None:
        out.append(port.default)
    if port and "|" in port.description:  # e.g. "hold | damp | release | keep"
        head = port.description.split(";")[0]
        out += [w.strip() for w in head.split("|") if w.strip() and " " not in w.strip()]
    if typ == "bool" or name in ("_autoremap", "then_skip"):
        out += ["true", "false"]
    if name == "side":
        out += ["0", "1"]
    if is_poi_port:
        out += pois
    out += [f"{{{k}}}" for k in bb_keys]
    seen, uniq = set(), []
    for v in out:
        if v not in seen and v != "":
            seen.add(v)
            uniq.append(v)
    return uniq


def value_problem(port: Optional[PortModel], value: str) -> str:
    """Why a value looks wrong for the port type ('' = fine)."""
    if not value or port is None or _BB.match(value.strip()):
        return ""
    typ = port.type.lower()
    if typ in ("bool",) and value not in ("true", "false", "1", "0"):
        return "expects true/false"
    if any(typ.startswith(n) for n in _NUMERIC):
        try:
            float(value)
        except ValueError:
            return f"expects a number ({port.type})"
    return ""


class PortEditor(QComboBox):
    """Editable combo: free text, with suggestions. ``committed`` fires on change."""

    committed = Signal(str)

    def __init__(self, value: str, suggestions: list[str], port: Optional[PortModel], placeholder: str = ""):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.port = port
        self.addItems(suggestions)
        self.setCurrentIndex(-1)
        self.setEditText(value)
        self._last = value
        le = self.lineEdit()
        le.setPlaceholderText(placeholder)
        comp = QCompleter(suggestions, self)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        self.setCompleter(comp)
        le.editingFinished.connect(self._commit)
        self.activated.connect(lambda _i: self._commit())
        self._check()
        le.textChanged.connect(lambda _t: self._check())

    def _check(self) -> None:
        why = value_problem(self.port, self.currentText())
        self.setStyleSheet("QComboBox { border: 1px solid #dc2626; }" if why else "")
        tip = f"{self.port.direction} {self.port.type or 'any'}\n{self.port.description}".strip() if self.port else ""
        self.setToolTip((why + "\n" + tip).strip() if why else tip)

    def _commit(self) -> None:
        v = self.currentText()
        if v != self._last:
            self._last = v
            self.committed.emit(v)


class SettingsDialog(QDialog):
    """Project settings: name, speeds and fixed node times, mirror line, export."""

    def __init__(self, name: str, timing: TimingConfig, mirror_x: Optional[float], table_frame: bool,
                 models: str, ftproj: bool, nav2_reload=None, parent=None, pois: list[str] = ()):
        super().__init__(parent)
        self.setWindowTitle("Project settings")
        self.resize(520, 560)
        self.nav2_reload = nav2_reload
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(name)
        form.addRow("Project name", self.name)
        self.lin_v = QDoubleSpinBox(decimals=2, minimum=0.01, maximum=10, singleStep=0.05, suffix=" m/s")
        self.lin_a = QDoubleSpinBox(decimals=2, minimum=0.01, maximum=20, singleStep=0.05, suffix=" m/s²")
        self.ang_v = QDoubleSpinBox(decimals=2, minimum=0.01, maximum=50, singleStep=0.1, suffix=" rad/s")
        self.ang_a = QDoubleSpinBox(decimals=2, minimum=0.01, maximum=100, singleStep=0.1, suffix=" rad/s²")
        self.match = QDoubleSpinBox(decimals=0, minimum=1, maximum=10000, suffix=" s")
        self._set_timing(timing)
        form.addRow("Drive speed", self.lin_v)
        form.addRow("Drive acceleration", self.lin_a)
        form.addRow("Turn speed", self.ang_v)
        form.addRow("Turn acceleration", self.ang_a)
        form.addRow("Match length", self.match)
        self.start_poi = QComboBox(editable=True)
        self.start_poi.addItems([""] + list(pois))
        self.start_poi.setCurrentText(timing.start_poi)
        self.start_poi.setToolTip("The robot starts here; the first move is timed from it (empty = no start)")
        form.addRow("Start point (POI)", self.start_poi)
        self.source = QLabel(timing.source or "typed in")
        self.source.setWordWrap(True)
        form.addRow("Speeds from", self.source)
        if nav2_reload is not None:
            b = QPushButton("Read again from the Nav2 params")
            b.clicked.connect(self._reload)
            form.addRow("", b)
        self.node_seconds = QPlainTextEdit("\n".join(f"{k} = {v:g}" for k, v in timing.node_seconds.items()))
        self.node_seconds.setPlaceholderText("NodeID = seconds, one per line")
        self.node_seconds.setMaximumHeight(110)
        form.addRow("Fixed time per node (s)", self.node_seconds)
        self.mirror_on = QCheckBox("Mirror line at x =")
        self.mirror = QDoubleSpinBox(decimals=3, minimum=-1e4, maximum=1e4, singleStep=0.1, suffix=" m (map)")
        self.mirror_on.setChecked(mirror_x is not None)
        self.mirror.setValue(mirror_x if mirror_x is not None else -1.5)
        row = QWidget()
        rl = QFormLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addRow(self.mirror_on, self.mirror)
        form.addRow("Other team", row)
        self.table_frame = QCheckBox("Also show table coordinates (x = -map x)")
        self.table_frame.setChecked(table_frame)
        form.addRow("", self.table_frame)
        self.models = QComboBox()
        self.models.addItems(["used", "all", "none"])
        self.models.setCurrentText(models)
        form.addRow("TreeNodesModel in export", self.models)
        self.ftproj = QCheckBox("Also write a FastTick .ftproj")
        self.ftproj.setChecked(ftproj)
        form.addRow("", self.ftproj)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._reloaded: Optional[tuple] = None

    def _set_timing(self, t: TimingConfig) -> None:
        self.lin_v.setValue(t.linear_vel)
        self.lin_a.setValue(t.linear_accel)
        self.ang_v.setValue(t.angular_vel)
        self.ang_a.setValue(t.angular_accel)
        self.match.setValue(t.match_seconds)

    def _reload(self) -> None:
        t = self.nav2_reload()
        if t is not None:
            self._set_timing(t)
            self._reloaded = (self._speeds(), t.source)
            self.source.setText(t.source)

    def _speeds(self) -> tuple:
        return (self.lin_v.value(), self.lin_a.value(), self.ang_v.value(), self.ang_a.value())

    def timing(self, old: TimingConfig) -> TimingConfig:
        secs = {}
        for line in self.node_seconds.toPlainText().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                try:
                    secs[k.strip()] = float(v)
                except ValueError:
                    pass
        now = self._speeds()
        if self._reloaded is not None and now == self._reloaded[0]:
            source = self._reloaded[1]
        elif now == (old.linear_vel, old.linear_accel, old.angular_vel, old.angular_accel):
            source = old.source
        else:
            source = "typed in"
        return TimingConfig(linear_vel=self.lin_v.value(), linear_accel=self.lin_a.value(),
                            angular_vel=self.ang_v.value(), angular_accel=self.ang_a.value(),
                            match_seconds=self.match.value(), node_seconds=secs, source=source,
                            start_poi=self.start_poi.currentText().strip())

    def mirror_x(self) -> Optional[float]:
        return self.mirror.value() if self.mirror_on.isChecked() else None


def time_color(seconds: float, limit: float) -> QColor:
    if seconds > limit:
        return QColor("#dc2626")
    if seconds > 0.9 * limit:
        return QColor("#d97706")
    return QColor("#16a34a")
