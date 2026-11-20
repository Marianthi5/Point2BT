"""Open in FastTick, and the sim-test dialog."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QSpinBox, QVBoxLayout)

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
        self.profile = cfg.profile
        prof = cfg.prof
        ws = QLabel(f"{prof.title}  <span style='color:gray'>({cfg.profile})</span>" if prof else cfg.profile)
        ws.setToolTip("The workspace profile (point2bt.yaml) says how the sim starts")
        form.addRow("Workspace", ws)
        self.tactic = QLineEdit(cfg.tactic)
        self.tactic.setToolTip(f"Written to {cfg.tactic_path.parent}/<name>.xml")
        form.addRow("Tactic name", self.tactic)
        self.color = QComboBox()
        self.color.addItems(prof.sim.teams if prof and prof.sim.teams else ["blue"])
        self.color.setCurrentText(cfg.team_color)
        form.addRow("Team colour", self.color)
        self.domain = QSpinBox(minimum=0, maximum=232)
        self.domain.setValue(int(cfg.domain_id) if cfg.domain_id.isdigit() else 0)
        form.addRow("ROS_DOMAIN_ID", self.domain)
        self.checks = {}
        for key, text, tip in [
            ("start_sim", "Start the simulation", "Off: only load the tree into a sim that already runs"),
            ("gazebo_gui", "Simulator window", "Show the simulator GUI, heavier ($gazebo_gui in point2bt.yaml)"),
            ("hmi", "HMI", "Also start the operator HMI ($hmi in point2bt.yaml)"),
            ("rviz", "RViz", "Open RViz with the sim.rviz_config of point2bt.yaml"),
            ("fasttick_live", "FastTick live", "Watch the tree run (port 1667)"),
            ("auto_start", "Start the match", "Run sim.start of point2bt.yaml once the tree is loaded"),
            ("run_once", "Run once", "Wrap the tree in RunOnce; without it the executor runs it again and again"),
        ]:
            cb = QCheckBox(text, toolTip=tip)
            cb.setChecked(getattr(cfg, key))
            cb.toggled.connect(self._update)
            self.checks[key] = cb
            form.addRow("", cb)
        lay.addLayout(form)
        self.tactic.textChanged.connect(self._update)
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

    def config(self) -> SimTestConfig:
        return SimTestConfig(profile=self.profile, tactic=self.tactic.text().strip(),
                             team_color=self.color.currentText(), domain_id=str(self.domain.value()),
                             **{k: cb.isChecked() for k, cb in self.checks.items()})

    def _update(self) -> None:
        cfg = self.config()
        probs = problems(cfg)
        self.problem_label.setText("\n".join(probs))
        self.run_btn.setEnabled(not probs)
        self.preview.setPlainText(commands_text(cfg))
