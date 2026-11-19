"""Open in FastTick, and the sim-test dialog."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ..core.simtest import SimTestConfig, commands_text, problems

CACHE = Path(os.path.expanduser("~/.cache/point2bt"))


def spawn(cmd: list[str]) -> subprocess.Popen:
    """Start a program detached from Point2BT (closing Point2BT leaves it running)."""
    return subprocess.Popen(cmd, start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def terminal_cmd(title: str, script: Path) -> Optional[list[str]]:
    if shutil.which("gnome-terminal"):
        return ["gnome-terminal", f"--title={title}", "--", "bash", str(script)]
    if shutil.which("x-terminal-emulator"):
        return ["x-terminal-emulator", "-T", title, "-e", "bash", str(script)]
    return None


def open_terminal(title: str, name: str, text: str) -> Optional[subprocess.Popen]:
    """Write ``text`` as a script and run it in a new terminal window."""
    CACHE.mkdir(parents=True, exist_ok=True)
    script = CACHE / name
    script.write_text(text)
    script.chmod(0o755)
    cmd = terminal_cmd(title, script)
    return spawn(cmd) if cmd else None


class SimTestDialog(QDialog):
    def __init__(self, cfg: SimTestConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Test in simulation")
        self.resize(760, 640)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ws = QLineEdit(cfg.ws)
        browse = QPushButton("…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.ws)
        row.addWidget(browse)
        w = QWidget()
        w.setLayout(row)
        form.addRow("Workspace", w)
        self.tactic = QLineEdit(cfg.tactic)
        self.tactic.setToolTip("Written to custom_btcpp/behavior_trees/<name>.xml (tree ID MainTree)")
        form.addRow("Tactic name", self.tactic)
        self.color = QComboBox()
        self.color.addItems(["blue", "yellow"])
        self.color.setCurrentText(cfg.team_color)
        form.addRow("Team colour", self.color)
        self.domain = QSpinBox(minimum=0, maximum=232)
        self.domain.setValue(int(cfg.domain_id) if cfg.domain_id.isdigit() else 0)
        form.addRow("ROS_DOMAIN_ID", self.domain)
        self.checks = {}
        for key, text, tip in [
            ("start_sim", "Start the simulation", "Off: only load the tree into a sim that already runs"),
            ("gazebo_gui", "Gazebo window", "Show the Gazebo GUI (heavier)"),
            ("hmi", "HMI", "Also start the operator HMI"),
            ("rviz", "RViz", "Open RViz with the main robot config"),
            ("fasttick_live", "FastTick live", "Watch the tree run (port 1667)"),
            ("auto_start", "Start the match", "Publish /start_time once the tree is loaded"),
            ("run_once", "Run once", "Wrap the tree in RunOnce; without it the executor runs it again and again"),
        ]:
            cb = QCheckBox(text, toolTip=tip)
            cb.setChecked(getattr(cfg, key))
            cb.toggled.connect(self._update)
            self.checks[key] = cb
            form.addRow("", cb)
        lay.addLayout(form)
        for w in (self.ws, self.tactic):
            w.textChanged.connect(self._update)
        self.color.currentTextChanged.connect(self._update)
        self.domain.valueChanged.connect(self._update)
        self.problem_label = QLabel()
        self.problem_label.setStyleSheet("color: #b91c1c;")
        self.problem_label.setWordWrap(True)
        lay.addWidget(self.problem_label)
        lay.addWidget(QLabel("The same steps by hand (also written to ~/Downloads/point2bt_sim_commands.txt):"))
        self.preview = QPlainTextEdit(readOnly=True)
        self.preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        lay.addWidget(self.preview)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.run_btn = self.buttons.addButton("Run test", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self._update()

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Eurobot_Main_Robot_2027 folder", self.ws.text())
        if d:
            self.ws.setText(d)

    def config(self) -> SimTestConfig:
        return SimTestConfig(ws=self.ws.text().strip(), tactic=self.tactic.text().strip(),
                             team_color=self.color.currentText(), domain_id=str(self.domain.value()),
                             **{k: cb.isChecked() for k, cb in self.checks.items()})

    def _update(self) -> None:
        cfg = self.config()
        probs = problems(cfg)
        self.problem_label.setText("\n".join(probs))
        self.run_btn.setEnabled(not probs)
        self.preview.setPlainText(commands_text(cfg))
