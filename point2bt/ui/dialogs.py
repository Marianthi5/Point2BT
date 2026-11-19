"""Small dialogs: whitelist editor, zone properties, node chooser, raw-image map setup."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QSpinBox, QVBoxLayout)

from ..core.palette import NodeModel, NodeType, Palette

LEAF_TYPES = (NodeType.ACTION, NodeType.CONDITION, NodeType.SUBTREE)


def _filter_list(lst: QListWidget, text: str) -> None:
    t = text.lower()
    for i in range(lst.count()):
        it = lst.item(i)
        it.setHidden(t not in it.text().lower())


class ActionChecklist(QVBoxLayout):
    """Filterable checklist of leaf node IDs."""

    def __init__(self, palette: Palette, checked: list[str], blocks: list[str] = ()):
        super().__init__()
        self.search = QLineEdit(placeholderText="Filter…")
        self.list = QListWidget()
        ids = [f"block:{b}" for b in blocks] + [m.id for m in palette.by_type(*LEAF_TYPES)]
        for extra in checked:  # keep whitelisted IDs that the palette lacks
            if extra not in ids:
                ids.append(extra)
        for node_id in ids:
            m = palette.get(node_id)
            if node_id.startswith("block:"):
                text = f"▣ {node_id[6:]}   [block]"
            else:
                text = f"{node_id}   [{m.type.value}]" if m else f"{node_id}   [not in palette]"
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, node_id)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if node_id in checked else Qt.Unchecked)
            self.list.addItem(it)
        self.search.textChanged.connect(lambda t: _filter_list(self.list, t))
        self.addWidget(self.search)
        self.addWidget(self.list)

    def checked(self) -> list[str]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]


class WhitelistDialog(QDialog):
    def __init__(self, title: str, palette: Palette, checked: list[str], parent=None, blocks: list[str] = ()):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(420, 520)
        lay = QVBoxLayout(self)
        self.checklist = ActionChecklist(palette, checked, blocks)
        lay.addLayout(self.checklist)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def result_ids(self) -> list[str]:
        return self.checklist.checked()


class ZoneDialog(QDialog):
    def __init__(self, palette: Palette, name: str = "", color: str = "#3b82f6",
                 priority: int = 0, allowed: Optional[list[str]] = None, parent=None,
                 title: str = "Zone", keep_out: bool = False, blocks: list[str] = ()):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(440, 580)
        self.color = color
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(name)
        form.addRow("Name / ID", self.name)
        self.color_btn = QPushButton()
        self._paint_color()
        self.color_btn.clicked.connect(self._pick_color)
        form.addRow("Colour", self.color_btn)
        self.priority = QSpinBox()
        self.priority.setRange(-100, 100)
        self.priority.setValue(priority)
        self.priority.setToolTip("Where zones overlap, the higher priority wins")
        form.addRow("Priority", self.priority)
        self.keep_out = QCheckBox("Keep out (warn when a straight move crosses it)")
        self.keep_out.setChecked(keep_out)
        form.addRow("", self.keep_out)
        lay.addLayout(form)
        self.checklist = ActionChecklist(palette, allowed or [], blocks)
        lay.addLayout(self.checklist)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _paint_color(self) -> None:
        self.color_btn.setText(self.color)
        self.color_btn.setStyleSheet(f"background:{self.color}; color:white;")

    def _pick_color(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self)
        if c.isValid():
            self.color = c.name()
            self._paint_color()


class NodeChooser(QDialog):
    """Pick one node from the palette."""

    def __init__(self, palette: Palette, types: tuple[NodeType, ...], title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(380, 480)
        lay = QVBoxLayout(self)
        self.search = QLineEdit(placeholderText="Type to filter…")
        self.list = QListWidget()
        for m in palette.by_type(*types):
            it = QListWidgetItem(f"{m.id}   [{m.type.value}]")
            it.setData(Qt.UserRole, m.id)
            self.list.addItem(it)
        self.search.textChanged.connect(self._filter)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        lay.addWidget(self.search)
        lay.addWidget(self.list)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _filter(self, t: str) -> None:
        _filter_list(self.list, t)
        for i in range(self.list.count()):
            if not self.list.item(i).isHidden():
                self.list.setCurrentRow(i)
                break

    def chosen(self) -> Optional[str]:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None


class RawMapDialog(QDialog):
    """Resolution and origin for an image without a YAML file."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Map metadata")
        form = QFormLayout(self)
        self.res = QDoubleSpinBox(decimals=6, minimum=1e-6, maximum=10, value=0.05, singleStep=0.01)
        self.ox = QDoubleSpinBox(decimals=3, minimum=-1e4, maximum=1e4)
        self.oy = QDoubleSpinBox(decimals=3, minimum=-1e4, maximum=1e4)
        self.oyaw = QDoubleSpinBox(decimals=4, minimum=-7, maximum=7)
        form.addRow("Resolution (m/px)", self.res)
        row = QHBoxLayout()
        for w in (self.ox, self.oy, self.oyaw):
            row.addWidget(w)
        form.addRow("Origin x, y, yaw", row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def values(self) -> tuple[float, tuple[float, float, float]]:
        return self.res.value(), (self.ox.value(), self.oy.value(), self.oyaw.value())


from .widgets import model_tooltip  # noqa: E402,F401  (kept importable from here)
