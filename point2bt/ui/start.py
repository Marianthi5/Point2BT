"""The window shown when Point2BT starts: new strategy, open, recent files."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout)

from .style import icon, settings

HOW_TO = """<ol style="margin-left:-20px">
<li><b>Click a point on the table</b> and choose what the robot does there
(only the actions allowed at that point are offered).</li>
<li><b>Check the Steps list</b>: drag to reorder, the ⏱ shows when each step ends
(the match is 100 s). Problems show up under it, most with a <i>Fix it</i> button.</li>
<li><b>Try it</b>: <i>Dry run here</i> (F6) plays it on this PC; <i>Test in sim</i> (F5)
runs it in Gazebo. <b>Export</b> (Ctrl+E) writes the XML for the robot.</li>
</ol>"""


class StartScreen(QDialog):
    def __init__(self, recent: list[str], eurobot_ws: Optional[Path], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Point2BT")
        self.resize(720, 460)
        self.choice: Optional[tuple[str, str]] = None
        lay = QHBoxLayout(self)

        left = QVBoxLayout()
        title = QLabel("<h2>Point2BT</h2>Plan the match on the table, get a behavior tree for the robot.")
        title.setWordWrap(True)
        left.addWidget(title)
        how = QLabel(HOW_TO)
        how.setWordWrap(True)
        how.setTextFormat(Qt.RichText)
        left.addWidget(how)
        left.addStretch(1)
        self.show_again = QCheckBox("Show this window at start")
        self.show_again.setChecked(settings().value("show_start", True, bool))
        left.addWidget(self.show_again)
        lay.addLayout(left, 3)

        right = QVBoxLayout()
        self.new_btn = self._big("New Eurobot strategy", "plan", "eurobot")
        if eurobot_ws is None:
            self.new_btn.setEnabled(False)
            self.new_btn.setToolTip("Eurobot_Main_Robot_2027 not found (set EUROBOT_WS)")
        else:
            self.new_btn.setToolTip(f"The 2027 table, our nodes and points, from {eurobot_ws}")
        right.addWidget(self.new_btn)
        right.addWidget(self._big("Open a project…", "export", "open"))
        right.addWidget(QLabel("<b>Recent</b> (double-click)"))
        self.recent = QListWidget()
        for p in recent:
            it = QListWidgetItem(Path(p).name.replace(".point2bt.json", ""))
            it.setToolTip(p)
            it.setData(Qt.UserRole, p)
            self.recent.addItem(it)
        if not recent:
            it = QListWidgetItem("(nothing yet)")
            it.setFlags(Qt.NoItemFlags)
            self.recent.addItem(it)
        self.recent.itemDoubleClicked.connect(self._open_recent)
        right.addWidget(self.recent, 1)
        empty = QPushButton("Empty project (any robot, any map)")
        empty.setFlat(True)
        empty.clicked.connect(lambda: self._pick("empty"))
        right.addWidget(empty)
        lay.addLayout(right, 2)

    def _big(self, text: str, ic: str, choice: str) -> QPushButton:
        b = QPushButton(icon(ic), "  " + text)
        b.setIconSize(QSize(28, 28))
        b.setMinimumHeight(52)
        f = b.font()
        f.setPointSizeF(f.pointSizeF() * 1.15)
        f.setBold(True)
        b.setFont(f)
        b.clicked.connect(lambda: self._pick(choice))
        return b

    def _open_recent(self, item) -> None:
        if item.data(Qt.UserRole):
            self._pick("recent", item.data(Qt.UserRole))

    def _pick(self, kind: str, arg: str = "") -> None:
        self.choice = (kind, arg)
        self.accept()

    def done(self, r: int) -> None:  # noqa: D401  (also on close / Esc)
        settings().setValue("show_start", self.show_again.isChecked())
        super().done(r)
