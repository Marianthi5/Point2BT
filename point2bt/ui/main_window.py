"""Main window: the map in the middle, dockable panels around it."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QFileSystemWatcher, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QBrush, QColor, QFont, QKeySequence
from PySide6.QtWidgets import (QApplication, QDockWidget, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QAbstractItemView, QScrollArea, QSplitter, QTabWidget, QToolButton,
                               QTreeWidgetItem,
                               QTreeWidgetItemIterator, QVBoxLayout, QWidget)

from ..core.bindings import make_node, make_step, rebind, spatial_ports
from ..core.blocks import Block, block_name, instantiate
from ..core.compiler import CompileResult, compile_mission
from ..core.dryrun import dry_mission, stub_list_timed
from ..core.fixes import apply_fix, describe, frame_uids, plan_steps, strategy_node
from ..core.geometry import MapMeta
from ..core.importer import carry_locations, import_tree, place_steps, tree_ids
from ..core.live import FAILURE, RUNNING, SKIPPED, SUCCESS, base_status, mission_status, status_text
from ..core.live import match as live_match
from ..core.mission import (AnyNode, ControlNode, DecoratorNode, LeafNode, MissionNode, children_of,
                            clone)
from ..core.palette import NodeType, Palette
from ..core.project import PROJECT_SUFFIX, Project, write_export
from ..core import workspace
from ..core.workspace import Profile, profile_of, refresh_project
from ..core.workspace import apply as apply_rules_file
from ..core.simtest import (SimTestConfig, commands_text, problems, runner_script, sim_script,
                            tactic_xml)
from ..core.timing import estimate, nav2_timing
from ..core.zones import POI, CircleShape, ClickContext, PolygonShape, Zone
from .dialogs import NodeChooser, RawMapDialog, WhitelistDialog, ZoneDialog
from .launchers import CACHE, SimTestDialog, open_terminal, spawn
from .live import DryRun, LiveWorker
from .map_view import MapView, Mode
from .style import THEMES, apply_theme, icon, settings
from .widgets import (MissionTree, NodePalette, PortEditor, SettingsDialog, model_tooltip,
                      port_suggestions, time_color)

WRAPPERS = ["Sequence", "Fallback", "ReactiveSequence", "ReactiveFallback", "Parallel",
            None, "RetryUntilSuccessful", "Timeout", "Repeat", "Delay", "ForceSuccess",
            "ForceFailure", "Inverter", "RunOnce"]
UNDO_LIMIT = 100
CLIP_TAG = "point2bt-nodes:"
MAX_RECENT = 8
AUTOSAVE_MS = 60_000
_BB_KEY = re.compile(r"\{(@?[A-Za-z_]\w*)\}")
DRY_PORT = 1777
DRY_SPEEDS = (1, 2, 5, 10)
# ports most people never change, hidden until View > Show advanced ports: the
# workspace profile lists them (advanced_ports)
ADVANCED_PORTS: list[str] = []
LOCK_MSG = "🔒 That is part of the match frame. Edit > Unlock the match frame to change it."
LIVE_COLORS = {RUNNING: "#f59e0b", SUCCESS: "#16a34a", FAILURE: "#dc2626", SKIPPED: "#9ca3af"}


class MainWindow(QMainWindow):
    def __init__(self, project: Optional[Project] = None, focus_uid: Optional[str] = None):
        super().__init__()
        self.resize(1600, 950)
        self.setDockNestingEnabled(True)
        self.project = project or Project()
        self.palette = Palette.with_builtins()
        self.meta: Optional[MapMeta] = None
        self.selected: list[str] = []
        self._undo: list[str] = []
        self._redo: list[str] = []
        self._dirty = False
        self._ignore_fs_until = 0.0
        self._sim_cfg: Optional[SimTestConfig] = None
        self.last_result: Optional[CompileResult] = None
        self.times: dict = {}
        self.total_time = 0.0
        self.live_worker: Optional[LiveWorker] = None
        self.live_tree = None
        self.live_map: dict[int, str] = {}
        self._live_raw: dict[int, int] = {}
        self.live_status: dict[str, int] = {}
        self._live_t0: Optional[float] = None
        self.dry = DryRun()
        self._dry_done = False
        self._export_seen: Optional[str] = None
        self.frame_unlocked = False
        self.advanced_ports = list(ADVANCED_PORTS)
        self._build_ui()
        self._build_actions()
        self._restore_layout()
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._on_file_changed)
        self.autosave_timer = QTimer(self, interval=AUTOSAVE_MS, timeout=self._autosave)
        self.autosave_timer.start()
        self.dry_timer = QTimer(self, interval=400, timeout=self._check_dry)
        self._apply_project()
        if focus_uid:
            self.select(focus_uid)

    # ======================================================================
    # UI
    # ======================================================================
    def _dock(self, title: str, widget: QWidget, area, name: str) -> QDockWidget:
        d = QDockWidget(title, self)
        d.setObjectName(name)
        d.setWidget(widget)
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable |
                      QDockWidget.DockWidgetClosable)
        self.addDockWidget(area, d)
        return d

    def _build_ui(self) -> None:
        self.map = MapView()
        self.map.mouseMoved.connect(self._on_hover)
        self.map.planClicked.connect(self._on_plan_click)
        self.map.polygonDrawn.connect(self._on_polygon)
        self.map.circleDrawn.connect(self._on_circle)
        self.map.poiPlaced.connect(self._on_poi_placed)
        self.map.stepClicked.connect(self._on_step_clicked)
        self.map.stepMoved.connect(self._on_step_moved)
        self.map.stepHeading.connect(self._on_step_heading)
        self.map.outsideMap.connect(lambda: self.statusBar().showMessage(
            "That is off the table: steps, zones and points go on the map only", 4000))
        self.setCentralWidget(self.map)

        # -- mission ------------------------------------------------------------
        self.time_label = QLabel()
        self.time_label.setToolTip("Rough estimate: straight moves with the Nav2 speeds, plus fixed node "
                                   "times (Edit > Project settings)")
        f = self.time_label.font()
        f.setBold(True)
        self.time_label.setFont(f)
        self.tree = MissionTree()
        self.tree.setHeaderLabels(["Node", "⏱ ends", "Ports"])
        self.tree.setColumnWidth(0, 270)
        self.tree.setColumnWidth(1, 64)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        self.tree.moved.connect(self._on_tree_moved)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        for text, seq, slot in [("Copy", QKeySequence.Copy, self.copy_selected),
                                ("Cut", QKeySequence.Cut, self.cut_selected),
                                ("Paste", QKeySequence.Paste, self.paste),
                                ("Duplicate", "Ctrl+D", self.duplicate_selected),
                                ("Delete", QKeySequence.Delete, self.delete_selected)]:
            a = QAction(text, self.tree, shortcut=QKeySequence(seq))
            a.triggered.connect(lambda *_, s=slot: s())
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            self.tree.addAction(a)
        btns = QHBoxLayout()
        self.import_btn = QPushButton("Import BT…")
        self.import_btn.setToolTip("Load an existing BehaviorTree.CPP XML into the mission (Ctrl+I)")
        self.import_btn.clicked.connect(self.import_bt_dialog)
        self.add_btn = QPushButton("Add node…")
        self.add_btn.setToolTip("A node that needs no map point (condition, SubTree, Script…); "
                                "or double-click one in the Palette")
        self.add_btn.clicked.connect(self.add_node_dialog)
        wrap_btn = QToolButton(text="Wrap in ▾", popupMode=QToolButton.InstantPopup)
        wrap_btn.setMenu(self._wrap_menu(wrap_btn))
        unwrap_btn = QPushButton("Unwrap")
        unwrap_btn.setToolTip("Replace the selected control node/decorator by its children")
        unwrap_btn.clicked.connect(self.unwrap_selected)
        up = QPushButton("↑")
        up.setToolTip("Move up (or drag in the tree)")
        up.clicked.connect(lambda: self.move_selected(-1))
        down = QPushButton("↓")
        down.clicked.connect(lambda: self.move_selected(1))
        dele = QPushButton("Delete")
        dele.clicked.connect(self.delete_selected)
        for w in (self.import_btn, self.add_btn, wrap_btn, unwrap_btn, up, down, dele):
            btns.addWidget(w)
        self.inspector_box = QWidget()
        self.inspector = QFormLayout(self.inspector_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.inspector_box)
        hint = QLabel("Click the map to add a step · drag to set its heading · Shift = ignore POIs. "
                      "On a step: click selects, drag moves, Shift+drag turns. "
                      "New steps go into/after the selected node.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(4, 4, 4, 0)
        self.steps_list = QListWidget()
        self.steps_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.steps_list.setDefaultDropAction(Qt.MoveAction)
        self.steps_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.steps_list.setToolTip("The strategy, one line per step. Drag to reorder; "
                                   "the Tree tab shows everything")
        self.steps_list.itemSelectionChanged.connect(self._on_steps_selection)
        self.steps_list.model().rowsMoved.connect(lambda *_: QTimer.singleShot(0, self._on_steps_reordered))
        for a in self.tree.actions():
            self.steps_list.addAction(a)
        self.mission_tabs = QTabWidget()
        self.mission_tabs.addTab(self.steps_list, "Steps")
        self.mission_tabs.addTab(self.tree, "Tree")
        self.mission_tabs.setCurrentIndex(settings().value("mission_tab", 0, int))
        self.mission_tabs.currentChanged.connect(lambda i: settings().setValue("mission_tab", i))
        self.problems = QListWidget()
        self.problems.setMaximumHeight(110)
        self.problems.setWordWrap(True)
        self.problems.itemClicked.connect(self._on_diag_click)
        self.problems.itemDoubleClicked.connect(lambda it: self.fix_problem(it))
        self.fix_btn = QPushButton("Fix it")
        self.fix_btn.setToolTip("Apply the fix of the selected problem (Ctrl+Z undoes it)")
        self.fix_btn.clicked.connect(lambda: self.fix_problem(self.problems.currentItem()))
        self.fix_all_btn = QPushButton("Fix all")
        self.fix_all_btn.clicked.connect(self.fix_all)
        self.problems.currentItemChanged.connect(lambda *_: self._update_fix_btn())
        self.problems_box = QWidget()
        pl = QVBoxLayout(self.problems_box)
        pl.setContentsMargins(0, 0, 0, 0)
        self.problems_title = QLabel()
        prow = QHBoxLayout()
        prow.addWidget(self.problems_title, 1)
        prow.addWidget(self.fix_btn)
        prow.addWidget(self.fix_all_btn)
        pl.addLayout(prow)
        pl.addWidget(self.problems)
        tl.addWidget(self.time_label)
        tl.addWidget(hint)
        tl.addWidget(self.mission_tabs)
        tl.addWidget(self.problems_box)
        tl.addLayout(btns)
        mission = QSplitter(Qt.Vertical)
        mission.addWidget(top)
        mission.addWidget(scroll)
        mission.setSizes([560, 320])
        self.mission_dock = self._dock("Mission", mission, Qt.RightDockWidgetArea, "mission")

        # -- rules --------------------------------------------------------------
        rules = QWidget()
        rl = QVBoxLayout(rules)
        self.rules_src_label = QLabel()
        self.rules_src_label.setWordWrap(True)
        self.rules_src_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        rl.addWidget(self.rules_src_label)
        rl.addWidget(QLabel("<b>Zones</b> (toolbar: draw polygon / circle). Double-click to edit."))
        self.zone_list = QListWidget()
        self.zone_list.itemDoubleClicked.connect(self._edit_zone_item)
        rl.addWidget(self.zone_list)
        zdel = QPushButton("Delete zone")
        zdel.clicked.connect(self._delete_zone)
        rl.addWidget(zdel)
        rl.addWidget(QLabel("<b>Points of interest</b> (clicks within the ring snap to them)"))
        self.poi_list = QListWidget()
        self.poi_list.itemDoubleClicked.connect(self._edit_poi_item)
        rl.addWidget(self.poi_list)
        pb = QHBoxLayout()
        pdel = QPushButton("Delete POI")
        pdel.clicked.connect(self._delete_poi)
        pdefault = QPushButton("POI default actions…")
        pdefault.clicked.connect(self._edit_poi_defaults)
        pb.addWidget(pdel)
        pb.addWidget(pdefault)
        rl.addLayout(pb)
        rl.addWidget(QLabel("<b>Free space</b> (outside every zone and POI)"))
        self.free_label = QLabel()
        self.free_label.setWordWrap(True)
        rl.addWidget(self.free_label)
        fb = QPushButton("Edit free-space actions…")
        fb.clicked.connect(self._edit_free_space)
        rl.addWidget(fb)
        self.rules_dock = self._dock("Rules", rules, Qt.RightDockWidgetArea, "rules")

        # -- xml + checks -------------------------------------------------------
        xml = QWidget()
        xl = QVBoxLayout(xml)
        self.xml_view = QPlainTextEdit(readOnly=True)
        self.xml_view.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.Monospace)
        self.xml_view.setFont(mono)
        self.diag_list = QListWidget()
        self.diag_list.setMaximumHeight(160)
        self.diag_list.itemClicked.connect(self._on_diag_click)
        xl.addWidget(self.xml_view)
        xl.addWidget(QLabel("Checks (click one to select its node)"))
        xl.addWidget(self.diag_list)
        self.xml_dock = self._dock("XML", xml, Qt.RightDockWidgetArea, "xml")
        self.tabifyDockWidget(self.mission_dock, self.rules_dock)
        self.tabifyDockWidget(self.rules_dock, self.xml_dock)
        self.mission_dock.raise_()

        # -- palette ------------------------------------------------------------
        self.node_palette = NodePalette()
        self.node_palette.chosen.connect(self.add_from_palette)
        self.node_palette.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.node_palette.tree.customContextMenuRequested.connect(self._palette_menu)
        self.palette_dock = self._dock("Palette", self.node_palette, Qt.LeftDockWidgetArea, "palette")
        self.resizeDocks([self.palette_dock, self.mission_dock], [250, 560], Qt.Horizontal)

        self.live_label = QLabel()
        self.live_label.setToolTip("Live view (Run menu)")
        self.statusBar().addPermanentWidget(self.live_label)
        self.coord_label = QLabel()
        self.statusBar().addPermanentWidget(self.coord_label)

    def _wrap_menu(self, parent) -> QMenu:
        menu = QMenu(parent)
        for w in WRAPPERS:
            if w is None:
                menu.addSeparator()
            else:
                a = QAction(w, menu)
                a.triggered.connect(lambda _=False, w=w: self.wrap_selected(w))
                menu.addAction(a)
        return menu

    def _build_actions(self) -> None:
        def act(menu, text, slot, shortcut=None, tip=None, ic=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if tip:
                a.setToolTip(tip)
            if ic:
                a.setIcon(icon(ic))
            a.triggered.connect(lambda *_, s=slot: s())
            menu.addAction(a)
            return a

        mb = self.menuBar()
        f = mb.addMenu("&File")
        act(f, "New strategy…", self.new_strategy, QKeySequence.New,
            "A new strategy for a workspace (its point2bt.yaml: map, nodes, points, match frame)")
        act(f, "New empty project", self.new_project)
        act(f, "Start screen…", self.start_screen)
        act(f, "Open project…", self.open_project_dialog, QKeySequence.Open)
        self.recent_menu = f.addMenu("Open recent")
        act(f, "Save project", self.save_project, QKeySequence.Save)
        act(f, "Save project as…", self.save_project_as, QKeySequence.SaveAs)
        f.addSeparator()
        act(f, "Load map (YAML or image)…", self.load_map_dialog)
        act(f, "Import node palette (XML/JSON)…", self.import_palette_dialog)
        act(f, "Import POIs from positions.yaml…", self.import_positions_dialog)
        act(f, "Use workspace profile (point2bt.yaml)…", self.rules_file_dialog,
            tip="Take the map, nodes, points and click rules from a workspace's point2bt.yaml, "
                "re-read whenever it changes")
        act(f, "Import behavior tree (XML)…", self.import_bt_dialog, "Ctrl+I")
        f.addSeparator()
        self.export_act = act(f, "Export BT XML", self.export, "Ctrl+E", ic="export")
        act(f, "Export BT XML as…", lambda: self.export(ask=True), "Ctrl+Shift+E")
        self.fasttick_act = act(f, "Open in FastTick", self.open_in_fasttick, "Ctrl+Shift+F",
                                "Export, then open the .ftproj (or XML) in FastTick. What you save "
                                "there comes back here on its own", "tree")
        f.addSeparator()
        act(f, "Quit", self.close, QKeySequence.Quit)

        e = mb.addMenu("&Edit")
        act(e, "Undo", self.undo, QKeySequence.Undo, ic="undo")
        act(e, "Redo", self.redo, QKeySequence.Redo)
        e.addSeparator()
        for a in self.tree.actions():
            e.addAction(a)
        act(e, "Save selection as block…", self.save_block_dialog)
        self.unlock_act = act(e, "Unlock the match frame", lambda: None,
                              tip="Allow moving and deleting GetColor, Reset, Start, the timer… "
                                  "(everything outside the 'strategy' Sequence)")
        self.unlock_act.setCheckable(True)
        self.unlock_act.toggled.connect(self._set_unlocked)
        e.addSeparator()
        act(e, "Rename tree…", self._rename_tree)
        act(e, "Common port values…", self._edit_port_defaults)
        act(e, "Project settings…", self.settings_dialog, "Ctrl+,")

        v = mb.addMenu("&View")
        self.mirror_act = act(v, "Show the yellow side", lambda: None, "Ctrl+M",
                              "Draw the mirrored path the robot drives for the other team", "mirror")
        self.mirror_act.setCheckable(True)
        self.mirror_act.setChecked(settings().value("show_mirror", False, bool))
        self.mirror_act.toggled.connect(lambda on: (settings().setValue("show_mirror", on), self._draw_map()))
        act(v, "Fit map", lambda: self.map.fit(), "F", ic="fit")
        self.advanced_act = act(v, "Show advanced ports", lambda: None, "Ctrl+Shift+A",
                                "Also show the ports the workspace profile marks as advanced")
        self.advanced_act.setCheckable(True)
        self.advanced_act.setChecked(settings().value("advanced", False, bool))
        self.advanced_act.toggled.connect(lambda on: (settings().setValue("advanced", on), self.refresh()))
        v.addSeparator()
        for d in (self.mission_dock, self.rules_dock, self.xml_dock, self.palette_dock):
            v.addAction(d.toggleViewAction())
        act(v, "Reset panel layout", self.reset_layout)
        v.addSeparator()
        theme_menu = v.addMenu("Theme")
        group = QActionGroup(self)
        current = settings().value("theme", "system")
        for t in THEMES:
            a = QAction(t.capitalize(), self, checkable=True, checked=(t == current))
            a.triggered.connect(lambda _=False, t=t: self.set_theme(t))
            group.addAction(a)
            theme_menu.addAction(a)

        r = mb.addMenu("&Run")
        self.sim_act = act(r, "Test in sim ▶", self.test_in_sim, "F5",
                           "Load the tree into the Gazebo sim and run it, with RViz", "play")
        self.dry_act = act(r, "Dry run here", self.dry_run, "F6",
                           "Play the tree in BT.CPP on this PC (stand-in nodes, estimated times) "
                           "and watch it on the map", "dry")
        speed_menu = r.addMenu("Dry-run speed")
        group = QActionGroup(self)
        cur = settings().value("dry_speed", 1, int)
        for sp in DRY_SPEEDS:
            a = QAction(f"{sp}×", self, checkable=True, checked=(sp == cur))
            a.triggered.connect(lambda _=False, sp=sp: settings().setValue("dry_speed", sp))
            group.addAction(a)
            speed_menu.addAction(a)
        r.addSeparator()
        self.live_act = act(r, "Watch live…", self.watch_live_dialog, "F7",
                            "Show the running tree of the sim or the robot (port 1667, like FastTick) "
                            "on the map and in the mission tree", "live")
        self.stop_live_act = act(r, "Stop live view / dry run", self.stop_live, "Shift+F7")
        self.stop_live_act.setEnabled(False)

        h = mb.addMenu("&Help")
        act(h, "User guide", self.open_guide, QKeySequence.HelpContents)
        act(h, "Start screen…", self.start_screen)

        tb = self.addToolBar("Tools")
        tb.setObjectName("tools")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        group = QActionGroup(self)
        self.mode_actions = {}
        for mode, text, tip, ic in [
            (Mode.PLAN, "Plan", "Click to add mission steps; drag steps to move them", "plan"),
            (Mode.POLYGON, "Polygon", "Click the corners; double-click, right-click or Enter to finish", "polygon"),
            (Mode.CIRCLE, "Circle", "Press at the centre and drag the radius", "circle"),
            (Mode.POI, "POI", "Click to place a named point", "poi"),
        ]:
            a = QAction(icon(ic), text, self, checkable=True, toolTip=tip)
            a.triggered.connect(lambda _=False, m=mode: self.map.set_mode(m))
            group.addAction(a)
            tb.addAction(a)
            self.mode_actions[mode] = a
        self.mode_actions[Mode.PLAN].setChecked(True)
        tb.addSeparator()
        tb.addAction(icon("fit"), "Fit", self.map.fit)
        tb.addAction(self.mirror_act)
        tb.addSeparator()
        tb.addAction(self.export_act)
        tb.addAction(self.fasttick_act)
        tb.addAction(self.sim_act)
        tb.addAction(self.dry_act)
        tb.addAction(self.live_act)
        self._fill_recent()

    # ======================================================================
    # layout, theme, settings
    # ======================================================================
    def _restore_layout(self) -> None:
        s = settings()
        self._default_state = self.saveState()
        geo, state = s.value("geometry"), s.value("window_state")
        if geo is not None:
            self.restoreGeometry(geo)
        if state is not None:
            self.restoreState(state)

    def reset_layout(self) -> None:
        self.restoreState(self._default_state)

    def set_theme(self, theme: str) -> None:
        settings().setValue("theme", theme)
        apply_theme(QApplication.instance(), theme)
        for mode, a in self.mode_actions.items():  # icons follow the text colour
            a.setIcon(icon({Mode.PLAN: "plan", Mode.POLYGON: "polygon", Mode.CIRCLE: "circle",
                            Mode.POI: "poi"}[mode]))
        for a, ic in [(self.export_act, "export"), (self.fasttick_act, "tree"), (self.mirror_act, "mirror")]:
            a.setIcon(icon(ic))

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        recent = [p for p in settings().value("recent", [], list) or [] if Path(p).exists()]
        for p in recent:
            _menu_action(self.recent_menu, Path(p).name, lambda p=p: self._open_recent(p)).setToolTip(p)
        self.recent_menu.setEnabled(bool(recent))

    def _remember(self, path: Path) -> None:
        s = settings()
        recent = [str(path)] + [p for p in (s.value("recent", [], list) or []) if p != str(path)]
        s.setValue("recent", recent[:MAX_RECENT])
        self._fill_recent()

    def _open_recent(self, path: str) -> None:
        if self._confirm_discard():
            self.open_project(path)

    def settings_dialog(self) -> None:
        prof = self._profile()
        nav2 = prof.resolve(prof.nav2_params) if prof and prof.nav2_params else None
        reload = (lambda: nav2_timing(nav2)) if nav2 else None
        p = self.project
        dlg = SettingsDialog(p.name, p.timing, p.mirror_x, p.show_table_frame, p.export.models,
                             p.export.write_ftproj, reload, self, pois=[q.id for q in p.rules.pois])
        if dlg.exec():
            self.snapshot()
            p.name = dlg.name.text().strip() or p.name
            p.timing = dlg.timing(p.timing)
            p.mirror_x = dlg.mirror_x()
            p.show_table_frame = dlg.table_frame.isChecked()
            p.export.models = dlg.models.currentText()
            p.export.write_ftproj = dlg.ftproj.isChecked()
            self.refresh()

    # ======================================================================
    # project state
    # ======================================================================
    def _apply_project(self) -> None:
        self._attach_rules_file()
        self._load_rules_file()
        self._reload_assets(force_map=True)
        self.selected = []
        self._export_seen = self._read_export()
        self._watch()
        self.refresh()

    def _reload_assets(self, force_map: bool = False) -> None:
        """Palette and map from the project (after it opened or its profile changed)."""
        try:
            self.palette = self.project.build_palette()
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "Palette", f"Could not load a palette file:\n{ex}")
            self.palette = Palette.with_builtins()
        try:
            meta = self.project.load_map()
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "Map", f"Could not load the map:\n{ex}")
            meta = None
        if force_map or meta != self.meta:
            self.meta = meta
            self.map.set_map(self.meta)
        self.mirror_act.setEnabled(self.project.mirror_x is not None)

    def _title(self) -> None:
        p = self.project.path.name if self.project.path else "unsaved"
        self.setWindowTitle(f"Point2BT — {self.project.name} ({p}){' *' if self._dirty else ''}")

    def snapshot(self) -> None:
        """Call before every change, for undo."""
        self._undo.append(self.project.model_dump_json())
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        self._dirty = True

    def _restore(self, data: str) -> None:
        path = self.project.path
        self.project = Project.model_validate_json(data)
        self.project._path = path
        self.refresh()

    def undo(self) -> None:
        if self._undo:
            self._redo.append(self.project.model_dump_json())
            self._restore(self._undo.pop())

    def redo(self) -> None:
        if self._redo:
            self._undo.append(self.project.model_dump_json())
            self._restore(self._redo.pop())

    def refresh(self, tree: bool = True, inspector: bool = True) -> None:
        sp = self.project.rules.poi(self.project.timing.start_poi) if self.project.timing.start_poi else None
        start = (sp.x, sp.y, sp.theta_deg) if sp else None
        self.times, self.total_time = estimate(self.project.mission, self.project.timing, start)
        if self.live_tree is not None:
            self.live_map = live_match(self.project.mission, self.live_tree)
            self.live_status = mission_status(self._live_raw, self.live_map)
        if tree:
            self._fill_tree()
            self._fill_steps()
        if inspector:
            self._fill_inspector()
        self._fill_rules()
        self._fill_time()
        sig = (id(self.palette), tuple(b.model_dump_json() for b in self.project.blocks))
        if sig != getattr(self, "_palette_sig", None):
            self._palette_sig = sig
            self.node_palette.fill(self.palette, self.project.blocks)
        self._draw_map()
        self._compile()
        self._title()

    def _fill_time(self) -> None:
        t, lim = self.total_time, self.project.timing.match_seconds
        self.time_label.setText(f"⏱ about {t:.1f} s of {lim:.0f} s")
        self.time_label.setStyleSheet(f"color: {time_color(t, lim).name()};")

    def _draw_map(self) -> None:
        if self.meta is not None:
            sel = self.selected[0] if len(self.selected) == 1 else None
            mirror = self.project.mirror_x if self.mirror_act.isChecked() else None
            self.map.draw_overlay(self.project.rules, self.project.mission.spatial_steps(), sel,
                                  mirror_x=mirror, times=self.times, live=self.live_status or None)

    def _compile(self) -> None:
        self.last_result = compile_mission(self.project.mission, self.palette,
                                           models=self.project.export.models,
                                           rules=self.project.rules)
        sb = self.xml_view.verticalScrollBar().value()
        self.xml_view.setPlainText(self.last_result.xml)
        self.xml_view.verticalScrollBar().setValue(sb)
        self.diag_list.clear()
        for d in self.last_result.diagnostics:
            it = QListWidgetItem(("⛔ " if d.level == "error" else "⚠ ") + d.message)
            it.setData(Qt.UserRole, d.uid)
            self.diag_list.addItem(it)
        self._fill_problems()
        n_err = len(self.last_result.errors)
        n_warn = len(self.last_result.diagnostics) - n_err
        self.xml_dock.setWindowTitle(f"XML ({n_err}⛔ {n_warn}⚠)" if self.last_result.diagnostics else "XML")

    # ======================================================================
    # mission tree + inspector
    # ======================================================================
    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        mission = self.project.mission
        step_no = {s.uid: i for i, s in enumerate(mission.spatial_steps(), start=1)}
        items: dict[str, QTreeWidgetItem] = {}
        lim = self.project.timing.match_seconds
        frame = frame_uids(mission)

        def add(node: AnyNode, parent_item) -> None:
            label = node.node_id
            m = self.palette.get(node.node_id)
            if m and m.type == NodeType.SUBTREE:
                label = f"SubTree: {label}"
            if node.uid in step_no:
                label = f"{step_no[node.uid]}. {label}"
                if node.location.kind != "free":
                    label += f"  @ {node.location.ref_id}"
            if node.name:
                label += f'  "{node.name}"'
            shown = {k: v for k, v in node.ports.items() if self._show_port(k)}
            ports = " ".join(f"{k}={v}" for k, v in shown.items())
            if node.uid in frame and not self.frame_unlocked:
                label = "🔒 " + label
            st = self.times.get(node.uid)
            tcol = f"{st.end:.1f}" if st and (st.seconds > 0 or node.uid in step_no) else ""
            it = QTreeWidgetItem([label, tcol, ports])
            it.setData(0, Qt.UserRole, node.uid)
            it.setToolTip(0, model_tooltip(m) + (f"\nnote: {node.ports['_note']}" if "_note" in node.ports else ""))
            it.setToolTip(2, ports)
            if st:
                it.setToolTip(1, f"{st.seconds:.1f} s here, {st.travel_m:.2f} m driven, ends at {st.end:.1f} s")
                it.setForeground(1, QBrush(time_color(st.end, lim)))
            if isinstance(node, (ControlNode, DecoratorNode)):
                fnt = it.font(0)
                fnt.setBold(True)
                it.setFont(0, fnt)
            (parent_item.addChild(it) if parent_item else self.tree.addTopLevelItem(it))
            items[node.uid] = it
            for c in children_of(node):
                add(c, it)

        add(mission.root, None)
        top = self.tree.topLevelItem(0)
        if top:
            top.setText(0, f"{mission.tree_id}: {top.text(0)}")
        self.tree.expandAll()
        self._paint_live_tree()
        self.selected = [u for u in self.selected if u in items]
        for u in self.selected:
            items[u].setSelected(True)
        if self.selected:
            self.tree.setCurrentItem(items[self.selected[-1]], 0)
            self.tree.scrollToItem(items[self.selected[-1]])
        self.tree.blockSignals(False)

    def _on_tree_selection(self) -> None:
        self.selected = [it.data(0, Qt.UserRole) for it in self.tree.selectedItems()]
        self._fill_inspector()
        self._draw_map()

    def _target_uid(self) -> Optional[str]:
        return self.selected[-1] if self.selected else None

    def select(self, uid: Optional[str]) -> None:
        self.selected = [uid] if uid else []
        self._fill_tree()
        self._fill_inspector()
        self._draw_map()

    def _clear_inspector(self) -> None:
        while self.inspector.rowCount():
            self.inspector.removeRow(0)

    def _bb_keys(self) -> list[str]:
        keys = []
        for n, _, _ in self.project.mission.walk():
            for v in n.ports.values():
                for k in _BB_KEY.findall(v):
                    if k not in keys:
                        keys.append(k)
        return sorted(keys)

    def _fill_inspector(self) -> None:
        self._clear_inspector()
        if len(self.selected) != 1:
            self.inspector.addRow(QLabel("Select one node to edit its ports." if not self.selected
                                         else f"{len(self.selected)} nodes selected"))
            return
        node, _ = self.project.mission.find(self.selected[0])
        if node is None:
            return
        m = self.palette.get(node.node_id)
        head = QLabel(f"<b>{node.node_id}</b>  <i>{m.type.value if m else 'not in palette'}</i>")
        head.setToolTip(model_tooltip(m))
        self.inspector.addRow(head)
        name = QLineEdit(node.name, placeholderText="(optional)")
        name.editingFinished.connect(lambda w=name, u=node.uid: self._set_name(u, w.text()))
        self.inspector.addRow("name", name)
        note = QLineEdit(node.ports.get("_note", ""), placeholderText="a note for the team (exported as _note)")
        note.editingFinished.connect(lambda w=note, u=node.uid: self._set_port(u, "_note", w.text()))
        self.inspector.addRow("note", note)
        names = [p.name for p in m.ports] if m else []
        names += [k for k in node.ports if k not in names and k != "_note"]
        poi_ids = [p.id for p in self.project.rules.pois]
        bb_keys = self._bb_keys()
        sp = spatial_ports(node.node_id, names, self.project.bindings)
        auto = node.ports.get("_autoremap", "").lower() == "true"
        # with _autoremap an empty SubTree port takes the blackboard entry of the same name
        hidden = [n for n in names if not self._show_port(n)
                  or (auto and not self.advanced_act.isChecked() and not node.ports.get(n))]
        for pname in names:
            if pname in hidden:
                continue
            p = m.port(pname) if m else None
            value = node.ports.get(pname, "")
            placeholder = ""
            if pname in node.ports and value == "":
                placeholder = 'set to ""'
            elif p is not None and p.default is not None:
                placeholder = f"default: {p.default}"
            elif p is not None and p.direction == "input" and m.type != NodeType.SUBTREE:
                placeholder = "required"
            is_poi = sp.get(pname, "").strip() == "$poi" or pname in ("position", "poi")
            ed = PortEditor(value, port_suggestions(p, pname, value, poi_ids, bb_keys, is_poi), p, placeholder)
            ed.committed.connect(lambda v, u=node.uid, k=pname: self._set_port(u, k, v))
            lab = pname if p is None or p.direction == "input" else f"{pname} ({p.direction})"
            if pname in sp:
                lab += "  📍"
            self.inspector.addRow(lab, ed)
        if hidden:
            more = QLabel(f"<i>{len(hidden)} advanced port(s) hidden: {', '.join(hidden)} "
                          "(View > Show advanced ports)</i>")
            more.setWordWrap(True)
            self.inspector.addRow(more)
        if node.uid in frame_uids(self.project.mission) and not self.frame_unlocked:
            self.inspector.addRow(QLabel("🔒 Part of the match frame: its ports can change, "
                                         "it can't be moved or deleted."))
        if m is None or m.type == NodeType.SUBTREE:
            add_port = QPushButton("Add port / remap…")
            add_port.clicked.connect(lambda _=False, u=node.uid: self._add_port(u))
            self.inspector.addRow(add_port)
        if isinstance(node, LeafNode) and node.location:
            loc = node.location
            text = f"map ({loc.x:.3f}, {loc.y:.3f})"
            if self.project.show_table_frame:
                tx, ty = -loc.x, loc.y
                text += f"  table ({tx:.3f}, {ty:.3f})"
            if loc.theta_deg is not None:
                text += f"  θ {loc.theta_deg:.1f}°"
            text += f"  [{loc.kind}{': ' + loc.ref_id if loc.ref_id else ''}]"
            lab = QLabel(text + "\n📍 ports follow the step when you drag it on the map")
            lab.setWordWrap(True)
            self.inspector.addRow("placed at", lab)
        st = self.times.get(node.uid)
        if st:
            self.inspector.addRow("time", QLabel(f"{st.seconds:.1f} s here ({st.travel_m:.2f} m), "
                                                 f"ends at {st.end:.1f} s"))

    def _set_name(self, uid: str, text: str) -> None:
        node, _ = self.project.mission.find(uid)
        if node is not None and node.name != text.strip():
            self.snapshot()
            node.name = text.strip()
            self.refresh(inspector=False)

    def _set_port(self, uid: str, key: str, text: str) -> None:
        node, _ = self.project.mission.find(uid)
        if node is None or node.ports.get(key, "") == text:
            return
        self.snapshot()
        if text == "":
            node.ports.pop(key, None)
        else:
            node.ports[key] = text
        self.refresh(inspector=False)

    def _add_port(self, uid: str) -> None:
        key, ok = QInputDialog.getText(self, "Add port", "Port name:")
        node, _ = self.project.mission.find(uid)
        if ok and key.strip() and node is not None and key.strip() not in node.ports:
            self.snapshot()
            node.ports[key.strip()] = "{" + key.strip() + "}"
            self.refresh()

    def _tree_menu(self, pos) -> None:
        menu = QMenu(self)
        _menu_action(menu, "Add node…", self.add_node_dialog)
        menu.addMenu(self._wrap_menu(menu)).setText("Wrap in")
        _menu_action(menu, "Unwrap", self.unwrap_selected)
        menu.addSeparator()
        for a in self.tree.actions():
            menu.addAction(a)
        menu.addSeparator()
        _menu_action(menu, "Save as block…", self.save_block_dialog)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    # -- simple mode: steps list, advanced ports, the locked frame ----------------
    def _show_port(self, name: str) -> bool:
        return self.advanced_act.isChecked() or name not in self.advanced_ports

    def _set_unlocked(self, on: bool) -> None:
        self.frame_unlocked = on
        self.refresh()

    def _blocked(self, uids) -> bool:
        """True (and says why) if one of the nodes is part of the locked match frame."""
        if self.frame_unlocked:
            return False
        if set(uids) & frame_uids(self.project.mission):
            self.statusBar().showMessage(LOCK_MSG, 8000)
            return True
        return False

    def _fill_steps(self) -> None:
        lst = self.steps_list
        lst.blockSignals(True)
        lst.clear()
        steps = plan_steps(self.project.mission)
        lim = self.project.timing.match_seconds
        for i, node in enumerate(steps, start=1):
            end = max((self.times[n.uid].end for n, _, _ in _walk(node) if n.uid in self.times), default=None)
            text = f"{i}.  {describe(node)}"
            it = QListWidgetItem(text + (f"   ⏱ {end:.1f} s" if end is not None else ""))
            it.setData(Qt.UserRole, node.uid)
            if end is not None:
                it.setForeground(QBrush(time_color(end, lim)))
                it.setToolTip(f"{node.node_id}: ends at about {end:.1f} s of {lim:.0f} s")
            lst.addItem(it)
            if any(n.uid in self.selected for n, _, _ in _walk(node)):
                it.setSelected(True)
        if not steps:
            it = QListWidgetItem("Click a point on the table to add the first step.")
            it.setFlags(Qt.NoItemFlags)
            lst.addItem(it)
        lst.blockSignals(False)
        self._paint_live_steps()

    def _on_steps_selection(self) -> None:
        uids = [it.data(Qt.UserRole) for it in self.steps_list.selectedItems() if it.data(Qt.UserRole)]
        if uids:
            self.selected = uids
            self._fill_tree()
            self._fill_inspector()
            self._draw_map()

    def _on_steps_reordered(self) -> None:
        order = [self.steps_list.item(i).data(Qt.UserRole) for i in range(self.steps_list.count())]
        container = strategy_node(self.project.mission) or self.project.mission.root
        by_uid = {c.uid: c for c in container.children}
        if sorted(order) != sorted(by_uid) or order == [c.uid for c in container.children]:
            return
        self.snapshot()
        container.children = [by_uid[u] for u in order]
        self.refresh()

    def _fill_problems(self) -> None:
        self.problems.clear()
        diags = self.last_result.diagnostics if self.last_result else []
        for d in diags:
            it = QListWidgetItem(("⛔ " if d.level == "error" else "⚠ ") + d.message
                                 + (f"   → {d.fix_label}" if d.fix_label else ""))
            it.setData(Qt.UserRole, d.uid)
            it.setData(Qt.UserRole + 1, d.model_dump_json())
            self.problems.addItem(it)
        n_err = sum(d.level == "error" for d in diags)
        self.problems_box.setVisible(bool(diags))
        self.problems_title.setText(f"<b>{n_err} problem(s)</b> BT.CPP would refuse, "
                                    f"{len(diags) - n_err} warning(s). Click one to see it."
                                    if diags else "")
        self.fix_all_btn.setEnabled(any(d.fix and not d.fix.startswith("edit_port") for d in diags))
        self._update_fix_btn()

    def _update_fix_btn(self) -> None:
        it = self.problems.currentItem()
        d = self._diag(it)
        self.fix_btn.setEnabled(bool(d and d.fix))
        self.fix_btn.setText(d.fix_label if d and d.fix_label else "Fix it")

    @staticmethod
    def _diag(item):
        from ..core.compiler import Diagnostic
        if item is None or not item.data(Qt.UserRole + 1):
            return None
        return Diagnostic.model_validate_json(item.data(Qt.UserRole + 1))

    def fix_problem(self, item) -> bool:
        d = self._diag(item)
        if d is None or not d.fix:
            return False
        if d.fix.startswith("edit_port:"):
            self.select(d.uid)
            self.mission_dock.raise_()
            self.statusBar().showMessage(f"Fill in '{d.fix.split(':', 1)[1]}' below", 6000)
            return False
        before = self.project.model_dump_json()
        if not apply_fix(self.project.mission, d):
            return False
        self._commit(before, None)
        self.statusBar().showMessage(f"Fixed: {d.fix_label} (Ctrl+Z undoes)", 6000)
        return True

    def fix_all(self) -> int:
        before = self.project.model_dump_json()
        done = 0
        for _ in range(50):  # fixes can change the list: redo the checks each time
            res = compile_mission(self.project.mission, self.palette, models="none", rules=self.project.rules)
            d = next((d for d in res.diagnostics if d.fix and not d.fix.startswith("edit_port")), None)
            if d is None or not apply_fix(self.project.mission, d):
                break
            done += 1
        if done:
            self._commit(before, None)
            self.statusBar().showMessage(f"Applied {done} fix(es) (Ctrl+Z undoes them all)", 6000)
        return done

    # -- mission edits --------------------------------------------------------
    def _commit(self, before: str, select_uid: Optional[str]) -> None:
        """Record an edit that was done in place (``before`` = the JSON before it)."""
        self._undo.append(before)
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        self._dirty = True
        self.selected = [select_uid] if select_uid else []
        self.refresh()

    def _insert_target(self) -> Optional[str]:
        """Where new steps go: the selection, but never into the locked frame
        (then the end of the strategy)."""
        t = self._target_uid()
        strat = strategy_node(self.project.mission)
        if strat is not None and not self.frame_unlocked and (t is None or t in frame_uids(self.project.mission)):
            return strat.uid
        return t

    def add_leaf(self, step: AnyNode) -> None:
        self.snapshot()
        self.project.mission.insert(step, self._insert_target())
        self.selected = [step.uid]
        self.refresh()

    def add_step_at(self, ctx: ClickContext, node_id: str, heading_deg: Optional[float]) -> AnyNode:
        if (bname := block_name(node_id)) is not None:
            return self.add_block(bname, ctx, heading_deg)
        model = self.palette.get(node_id)
        step = make_step(model, ctx, self.project.bindings, heading_deg)
        self.add_leaf(step)
        return step

    def add_block(self, name: str, ctx: Optional[ClickContext], heading_deg: Optional[float] = None) -> AnyNode:
        block = next(b for b in self.project.blocks if b.name == name)
        node = instantiate(block, ctx, heading_deg, self.project.bindings.precision)
        if not node.name:
            node.name = block.name  # the Steps list reads "Pick material at M6"
        self.add_leaf(node)
        return node

    def add_from_palette(self, entry: str) -> None:
        """Double-click in the palette: leaves are inserted, control nodes and decorators wrap."""
        if (bname := block_name(entry)) is not None:
            self.add_block(bname, None)
            return
        m = self.palette.get(entry)
        if m is None:
            return
        if m.type in (NodeType.CONTROL, NodeType.DECORATOR):
            if self.selected:
                self.wrap_selected(entry)
            else:
                defaults = {p.name: p.default for p in m.ports if p.default is not None}
                cls = ControlNode if m.type == NodeType.CONTROL else DecoratorNode
                self.add_leaf(cls(node_id=entry, ports=defaults))
            return
        self.add_leaf(make_node(m, self.project.bindings))

    def add_node_dialog(self) -> None:
        dlg = NodeChooser(self.palette, (NodeType.ACTION, NodeType.CONDITION, NodeType.SUBTREE),
                          "Add node", self)
        if dlg.exec() and (node_id := dlg.chosen()):
            self.add_leaf(make_node(self.palette.get(node_id), self.project.bindings))

    def _on_tree_moved(self, uid: str, target: str, where: str) -> None:
        strat = strategy_node(self.project.mission)
        into_strategy = strat is not None and where == "into" and target == strat.uid
        if self._blocked([uid]) or (not into_strategy and self._blocked([target])):
            self.refresh()
            return
        before = self.project.model_dump_json()
        if self.project.mission.relocate(uid, target, where):
            self._commit(before, uid)

    # -- clipboard ------------------------------------------------------------
    def _selected_nodes(self) -> list[AnyNode]:
        nodes = []
        for u in self.selected:
            n, parent = self.project.mission.find(u)
            if n is not None and parent is not None:
                nodes.append(n)
        # skip nodes inside another selected node
        return [n for n in nodes if not any(o is not n and any(x is n for x, _, _ in _walk(o)) for o in nodes)]

    def copy_selected(self) -> int:
        nodes = self._selected_nodes()
        if nodes:
            QApplication.clipboard().setText(CLIP_TAG + json.dumps([n.model_dump() for n in nodes]))
            self.statusBar().showMessage(f"Copied {len(nodes)} node(s)", 3000)
        return len(nodes)

    def cut_selected(self) -> None:
        if self._blocked(self.selected):
            return
        if self.copy_selected():
            self.delete_selected()

    def paste(self) -> list[AnyNode]:
        text = QApplication.clipboard().text()
        if not text.startswith(CLIP_TAG):
            return []
        from pydantic import TypeAdapter
        try:
            nodes = TypeAdapter(list[MissionNode]).validate_python(json.loads(text[len(CLIP_TAG):]))
        except Exception:  # noqa: BLE001
            return []
        self.snapshot()
        target = self._target_uid()
        out = []
        for n in nodes:
            c = clone(n)
            self.project.mission.insert(c, target)
            target = c.uid
            out.append(c)
        self.selected = [out[-1].uid] if out else []
        self.refresh()
        return out

    def duplicate_selected(self) -> list[AnyNode]:
        nodes = self._selected_nodes()
        if not nodes:
            return []
        self.snapshot()
        out = []
        for n in nodes:
            c = clone(n)
            self.project.mission.insert(c, n.uid)
            out.append(c)
        self.selected = [c.uid for c in out]
        self.refresh()
        return out

    # -- blocks ---------------------------------------------------------------
    def block_from_selection(self, name: str, description: str = "") -> Optional[Block]:
        """A block from the selection; map-bound ports become placeholders again."""
        nodes = self._selected_nodes()
        if not nodes:
            return None
        root = clone(nodes[0]) if len(nodes) == 1 else ControlNode(
            node_id="Sequence", children=[clone(n) for n in nodes])
        for n, _, _ in _walk(root):
            if isinstance(n, LeafNode) and n.location is not None:
                for port, raw in spatial_ports(n.node_id, list(n.ports), self.project.bindings).items():
                    n.ports[port] = raw
                n.location = None
        return Block(name=name, description=description, node=root)

    def save_block_dialog(self) -> None:
        if not self._selected_nodes():
            QMessageBox.information(self, "Block", "Select the node(s) to keep as a block first.")
            return
        name, ok = QInputDialog.getText(self, "Save as block", "Block name (shows in the click menu):")
        if not ok or not name.strip():
            return
        name = name.strip()
        if any(b.name == name for b in self.project.blocks):
            if QMessageBox.question(self, "Block", f"Replace the block '{name}'?") != QMessageBox.Yes:
                return
        block = self.block_from_selection(name)
        self.snapshot()
        self.project.blocks = [b for b in self.project.blocks if b.name != name] + [block]
        self.refresh()
        self.statusBar().showMessage(f"Block '{name}' saved: add 'block:{name}' to a whitelist "
                                     "(Rules) to offer it on the map, or double-click it in the Palette", 10000)

    def _palette_menu(self, pos) -> None:
        it = self.node_palette.tree.itemAt(pos)
        entry = it.data(0, Qt.UserRole) if it else None
        if not entry or block_name(entry) is None:
            return
        menu = QMenu(self)
        _menu_action(menu, f"Delete block '{block_name(entry)}'", lambda: self.delete_block(block_name(entry)))
        menu.exec(self.node_palette.tree.viewport().mapToGlobal(pos))

    def delete_block(self, name: str) -> None:
        self.snapshot()
        self.project.blocks = [b for b in self.project.blocks if b.name != name]
        self.refresh()

    # -- structure ------------------------------------------------------------
    def wrap_selected(self, node_id: str) -> None:
        if not self.selected:
            QMessageBox.information(self, "Wrap", "Select one or more sibling nodes first.")
            return
        m = self.palette.get(node_id)
        defaults = {p.name: p.default for p in m.ports if p.default is not None} if m else {}
        wrapper = (ControlNode if m and m.type == NodeType.CONTROL else DecoratorNode)(
            node_id=node_id, ports=defaults)
        if self._blocked(self.selected):
            return
        before = self.project.model_dump_json()
        if not self.project.mission.wrap(list(self.selected), wrapper):
            QMessageBox.information(self, "Wrap", "The selected nodes must share the same parent.")
            return
        self._commit(before, wrapper.uid)

    def unwrap_selected(self) -> None:
        uid = self._target_uid()
        node, parent = self.project.mission.find(uid) if uid else (None, None)
        if not isinstance(node, (ControlNode, DecoratorNode)) or not isinstance(parent, ControlNode):
            return
        if self._blocked([uid]):
            return
        self.snapshot()
        i = parent.children.index(node)
        parent.children[i:i + 1] = children_of(node)
        self.selected = []
        self.refresh()

    def delete_selected(self) -> None:
        if not self.selected or self._blocked(self.selected):
            return
        self.snapshot()
        for u in list(self.selected):
            self.project.mission.remove(u)
        self.selected = []
        self.refresh()

    def move_selected(self, delta: int) -> None:
        uid = self._target_uid()
        if uid and not self._blocked([uid]):
            before = self.project.model_dump_json()
            if self.project.mission.move(uid, delta):
                self._commit(before, uid)

    def _rename_tree(self) -> None:
        name, ok = QInputDialog.getText(self, "Tree ID", "BehaviorTree ID (the executor builds 'MainTree'):",
                                        text=self.project.mission.tree_id)
        if ok and name.strip():
            self.snapshot()
            self.project.mission.tree_id = name.strip()
            self.refresh()

    def _edit_port_defaults(self) -> None:
        cur = "\n".join(f"{k}={v}" for k, v in self.project.bindings.port_defaults.items())
        text, ok = QInputDialog.getMultiLineText(
            self, "Common port values",
            "Value given to any port with this name when a node is added (name=value per line):", cur)
        if ok:
            self.snapshot()
            pd = {}
            for line in text.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    pd[k.strip()] = v.strip()
            self.project.bindings.port_defaults = pd

    # ======================================================================
    # map interaction
    # ======================================================================
    def _on_hover(self, px: float, py: float) -> None:
        if self.meta is None:
            return
        x, y = self.meta.pixel_to_world(px, py)
        text = f"px ({px:.0f}, {py:.0f})   map ({x:.3f}, {y:.3f}) m"
        if self.project.show_table_frame:
            tx, ty = -x, y
            text += f"   table ({tx:.3f}, {ty:.3f}) m"
        ctx = self.project.rules.resolve(x, y)
        text += f"   {ctx.kind}: {ctx.label}"
        self.coord_label.setText(text)

    def context_at(self, x: float, y: float, ignore_pois: bool = False) -> ClickContext:
        rules = self.project.rules
        if ignore_pois:
            rules = rules.model_copy(update={"pois": []})
        return rules.resolve(x, y)

    def _on_plan_click(self, px: float, py: float, heading: Optional[float], gpos) -> None:
        x, y = self.meta.pixel_to_world(px, py)
        shift = bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)
        self.click_menu(x, y, heading, ignore_pois=shift).exec(gpos)

    def click_menu(self, x: float, y: float, heading: Optional[float] = None,
                   ignore_pois: bool = False) -> QMenu:
        """The menu of allowed actions and blocks at a map point (world metres, heading in radians)."""
        ctx = self.context_at(x, y, ignore_pois=ignore_pois)
        heading_deg = math.degrees(heading) if heading is not None else None
        if heading_deg is None and ctx.kind == "poi":
            heading_deg = self.project.rules.poi(ctx.ref_id).theta_deg
        if heading_deg is None:
            heading_deg = 0.0
        menu = QMenu(self)
        title = menu.addAction(f"{ctx.label}  —  ({ctx.x:.3f}, {ctx.y:.3f}), θ {heading_deg:.0f}°")
        title.setEnabled(False)
        menu.addSeparator()
        if not ctx.allowed_actions:
            a = menu.addAction("No actions allowed here (edit the rules)")
            a.setEnabled(False)
        blocks = {b.name: b for b in self.project.blocks}
        for entry in ctx.allowed_actions:
            if (bname := block_name(entry)) is not None:
                b = blocks.get(bname)
                a = menu.addAction(f"▣ {bname}" if b else f"▣ {bname} (no such block)")
                a.setData(entry)
                a.setEnabled(b is not None)
                if b is not None:
                    a.setToolTip(b.description or bname)
                    a.triggered.connect(lambda _=False, n=bname: self.add_block(n, ctx, heading_deg))
                continue
            m = self.palette.get(entry)
            a = menu.addAction(entry if m else f"{entry} (not in palette)")
            a.setData(entry)
            a.setEnabled(m is not None)
            if m is not None:
                a.setToolTip(model_tooltip(m))
                a.triggered.connect(lambda _=False, n=entry: self.add_step_at(ctx, n, heading_deg))
        menu.setToolTipsVisible(True)
        return menu

    def _on_step_clicked(self, uid: str) -> None:
        self.mission_dock.raise_()
        self.select(uid)

    def move_step(self, uid: str, x: float, y: float, theta_deg: Optional[float] = None,
                  ignore_pois: bool = False) -> None:
        """Put a placed step somewhere else (world metres); its map-bound ports follow."""
        node, _ = self.project.mission.find(uid)
        if not isinstance(node, LeafNode) or self._blocked([uid]):
            self._draw_map()
            return
        ctx = self.context_at(x, y, ignore_pois=ignore_pois)
        theta = theta_deg if theta_deg is not None else (node.location.theta_deg if node.location else None)
        self.snapshot()
        rebind(node, self.palette.get(node.node_id), ctx, self.project.bindings, theta)
        self.selected = [uid]
        self.refresh()

    def _on_step_moved(self, uid: str, px: float, py: float) -> None:
        x, y = self.meta.pixel_to_world(px, py)
        self.move_step(uid, x, y, ignore_pois=bool(QApplication.keyboardModifiers() & Qt.ShiftModifier))

    def _on_step_heading(self, uid: str, heading: float) -> None:
        node, _ = self.project.mission.find(uid)
        if isinstance(node, LeafNode) and node.location:
            ctx = ClickContext(kind=node.location.kind, x=node.location.x, y=node.location.y,
                               ref_id=node.location.ref_id, label="", allowed_actions=[])
            self.snapshot()
            deg = round(math.degrees(heading) % 360.0, 1)
            if deg > 180:
                deg -= 360.0
            rebind(node, self.palette.get(node.node_id), ctx, self.project.bindings, deg)
            self.selected = [uid]
            self.refresh()

    def _shape_from_px(self, pts_px) -> PolygonShape:
        return PolygonShape(points=[tuple(round(v, 4) for v in self.meta.pixel_to_world(px, py))
                                    for px, py in pts_px])

    def _block_names(self) -> list[str]:
        return [b.name for b in self.project.blocks]

    def _new_zone(self, shape) -> None:
        n = len(self.project.rules.zones) + 1
        dlg = ZoneDialog(self.palette, name=f"Zone {n}", parent=self, title="New zone", blocks=self._block_names())
        if dlg.exec():
            self.snapshot()
            name = dlg.name.text().strip() or f"Zone {n}"
            zid = self._unique_zone_id(name)
            self.project.rules.zones.append(Zone(
                id=zid, name=name, shape=shape, color=dlg.color, keep_out=dlg.keep_out.isChecked(),
                priority=dlg.priority.value(), allowed_actions=dlg.checklist.checked()))
            self.refresh(tree=False, inspector=False)

    def _unique_zone_id(self, name: str) -> str:
        base = "".join(c if c.isalnum() else "_" for c in name).strip("_") or "zone"
        ids = {z.id for z in self.project.rules.zones}
        zid, i = base, 2
        while zid in ids:
            zid, i = f"{base}_{i}", i + 1
        return zid

    def _on_polygon(self, pts_px: list) -> None:
        self._new_zone(self._shape_from_px(pts_px))

    def _on_circle(self, cx: float, cy: float, r_px: float) -> None:
        x, y = self.meta.pixel_to_world(cx, cy)
        self._new_zone(CircleShape(center=(round(x, 4), round(y, 4)),
                                   radius=round(r_px * self.meta.resolution, 4)))

    def _on_poi_placed(self, px: float, py: float) -> None:
        x, y = self.meta.pixel_to_world(px, py)
        key, ok = QInputDialog.getText(self, "New POI", "Key (the name the tree uses):")
        if not ok or not key.strip():
            return
        self.snapshot()
        self.project.rules.pois.append(POI(id=key.strip(), x=round(x, 4), y=round(y, 4)))
        self.refresh(tree=False, inspector=False)

    # ======================================================================
    # rules
    # ======================================================================
    def _fill_rules(self) -> None:
        r = self.project.rules
        self.zone_list.clear()
        for z in r.zones:
            it = QListWidgetItem(f"{z.name}  [{z.shape.kind}, prio {z.priority}{', keep out' if z.keep_out else ''}]"
                                 f"  →  {', '.join(z.allowed_actions) or '(none)'}")
            it.setData(Qt.UserRole, z.id)
            self.zone_list.addItem(it)
        self.poi_list.clear()
        for p in r.pois:
            acts = "default" if p.allowed_actions is None else ", ".join(p.allowed_actions) or "(none)"
            it = QListWidgetItem(f"{'⚠ ' if p.note else ''}{p.id}  ({p.x:.3f}, {p.y:.3f})  →  {acts}")
            it.setToolTip(p.note)
            it.setData(Qt.UserRole, p.id)
            self.poi_list.addItem(it)
        self.free_label.setText(", ".join(r.free_space_actions) or "(nothing allowed)")

    def _edit_zone_item(self, item) -> None:
        z = self.project.rules.zone(item.data(Qt.UserRole))
        dlg = ZoneDialog(self.palette, z.name, z.color, z.priority, z.allowed_actions, self,
                         title=f"Zone {z.id}", keep_out=z.keep_out, blocks=self._block_names())
        if dlg.exec():
            self.snapshot()
            z.name = dlg.name.text().strip() or z.name
            z.color = dlg.color
            z.priority = dlg.priority.value()
            z.keep_out = dlg.keep_out.isChecked()
            z.allowed_actions = dlg.checklist.checked()
            self.refresh(tree=False, inspector=False)

    def _delete_zone(self) -> None:
        it = self.zone_list.currentItem()
        if it:
            self.snapshot()
            self.project.rules.zones = [z for z in self.project.rules.zones if z.id != it.data(Qt.UserRole)]
            self.refresh(tree=False, inspector=False)

    def _edit_poi_item(self, item) -> None:
        p = self.project.rules.poi(item.data(Qt.UserRole))
        use_default = p.allowed_actions is None
        dlg = WhitelistDialog(f"Actions at {p.id} (none checked = use the POI default)",
                              self.palette, [] if use_default else p.allowed_actions, self, self._block_names())
        if dlg.exec():
            self.snapshot()
            p.allowed_actions = dlg.result_ids() or None
            self.refresh(tree=False, inspector=False)

    def _delete_poi(self) -> None:
        it = self.poi_list.currentItem()
        if it:
            self.snapshot()
            self.project.rules.pois = [p for p in self.project.rules.pois if p.id != it.data(Qt.UserRole)]
            self.refresh(tree=False, inspector=False)

    def _edit_poi_defaults(self) -> None:
        dlg = WhitelistDialog("Default actions at a POI", self.palette,
                              self.project.rules.poi_default_actions, self, self._block_names())
        if dlg.exec():
            self.snapshot()
            self.project.rules.poi_default_actions = dlg.result_ids()
            self.refresh(tree=False, inspector=False)

    def _edit_free_space(self) -> None:
        dlg = WhitelistDialog("Free-space actions", self.palette,
                              self.project.rules.free_space_actions, self, self._block_names())
        if dlg.exec():
            self.snapshot()
            self.project.rules.free_space_actions = dlg.result_ids()
            self.refresh(tree=False, inspector=False)

    def _on_diag_click(self, item) -> None:
        uid = item.data(Qt.UserRole)
        if uid:
            self.mission_dock.raise_()
            self.select(uid)

    # ======================================================================
    # FastTick / simulation
    # ======================================================================
    def open_in_fasttick(self) -> Optional[list[str]]:
        """Export, then open the result in FastTick. Returns the command, or None."""
        exe = shutil.which("fasttick")
        if exe is None:
            QMessageBox.warning(self, "FastTick", "fasttick is not installed (see github.com/Manos-G/fasttick).")
            return None
        xml = self.export()
        if xml is None:
            return None
        ft = xml.with_suffix(".ftproj")
        cmd = [exe, str(ft if self.project.export.write_ftproj and ft.exists() else xml)]
        spawn(cmd)
        self.statusBar().showMessage(f"FastTick: {cmd[-1]}  (what you save there comes back here)", 10000)
        return cmd

    def _default_sim_cfg(self) -> SimTestConfig:
        if self._sim_cfg is not None:
            return self._sim_cfg
        rp = self._rules_path()
        teams = self._profile().sim.teams if self._profile() else ["blue"]
        return SimTestConfig(profile=str(rp or ""), team_color=teams[0] if teams else "blue")

    def test_in_sim(self) -> None:
        if self._profile() is None:
            QMessageBox.information(self, "Test in sim", "The sim test needs a workspace profile "
                                    "(File > Use workspace profile…) with a sim: section.")
            return
        tid = self._profile().tree_id
        res = tactic_xml(self.project.mission, self.palette, tree_id=tid)
        if res.errors:
            msg = "\n".join(f"• {d.message}" for d in res.errors[:12])
            QMessageBox.warning(self, "Test in sim", f"Fix these first, BT.CPP would refuse the tree:\n{msg}")
            return
        dlg = SimTestDialog(self._default_sim_cfg(), self)
        if not dlg.exec():
            return
        self._sim_cfg = dlg.config()
        res = tactic_xml(self.project.mission, self.palette, self._sim_cfg.run_once, tree_id=tid)
        if not self.preflight_ok(self._sim_cfg, res.xml):
            return
        self.run_sim_test(self._sim_cfg, res.xml)

    def preflight_ok(self, cfg: SimTestConfig, xml: str) -> bool:
        """Tick the tree once in BT.CPP with stand-ins before starting the sim."""
        from .. import btcpp_check
        self._prepare_checker()
        libs = [self.project.resolve(p) for p in self.project.export.library_files]
        tid = cfg.prof.tree_id if cfg.prof else "MainTree"
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ok, out = btcpp_check.preflight(xml, tid, self.palette, [p for p in libs if p.exists()])
        finally:
            QApplication.restoreOverrideCursor()
        if ok:
            return True
        if ok is None:
            self.statusBar().showMessage(f"Pre-flight check skipped: {out}", 10000)
            return True
        r = QMessageBox.warning(
            self, "Test in sim",
            f"BT.CPP throws when it ticks this tree (stand-in nodes, real Scripts):\n\n{out}\n\n"
            "Start the simulation anyway?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return r == QMessageBox.Yes

    def run_sim_test(self, cfg: SimTestConfig, xml: str) -> list:
        """Write the tactic and open the terminals. Returns the started processes."""
        if probs := problems(cfg):
            QMessageBox.warning(self, "Test in sim", "\n".join(probs))
            return []
        cfg.tactic_path.write_text(xml)
        downloads = Path.home() / "Downloads"
        if downloads.is_dir():
            (downloads / "point2bt_sim_commands.txt").write_text(commands_text(cfg))
        procs = []
        if cfg.start_sim:
            procs.append(open_terminal("Point2BT sim", "sim.sh", sim_script(cfg)))
        procs.append(open_terminal(f"Point2BT test {cfg.tactic}", "run_test.sh", runner_script(cfg)))
        if any(p is None for p in procs):
            QMessageBox.warning(self, "Test in sim", "No terminal program found (gnome-terminal). "
                                "Run the commands in ~/Downloads/point2bt_sim_commands.txt by hand.")
        self.statusBar().showMessage(
            f"Wrote {cfg.tactic_path}; the sim and the test runner open in new terminals", 15000)
        return procs

    # ======================================================================
    # live view and dry run
    # ======================================================================
    def watch_live(self, host: str = "localhost", port: int = 1667) -> None:
        if self.live_worker is not None:
            self.live_worker.stop()
        self._clear_live()
        self.live_worker = LiveWorker(host, port, self)
        self.live_worker.treeChanged.connect(self._on_live_tree)
        self.live_worker.statusChanged.connect(self._on_live_status)
        self.live_worker.stateChanged.connect(self._on_live_state)
        self.live_worker.start()
        self.stop_live_act.setEnabled(True)
        self.live_label.setText(f"● connecting to {host}:{port}…")

    def watch_live_dialog(self) -> None:
        last = settings().value("live_address", "localhost:1667")
        text, ok = QInputDialog.getText(
            self, "Watch live", "Executor address, host:port (the robot's IP for the real robot):", text=last)
        if not ok or not text.strip():
            return
        host, _, port = text.strip().rpartition(":")
        try:
            port_n = int(port)
        except ValueError:
            host, port_n = text.strip(), 1667
        settings().setValue("live_address", f"{host or 'localhost'}:{port_n}")
        self.dry.stop()
        self.watch_live(host or "localhost", port_n)

    def stop_live(self) -> None:
        if self.live_worker is not None:
            self.live_worker.stop()
            self.live_worker = None
        self.dry.stop()
        self.dry_timer.stop()
        self._clear_live()
        self.live_label.setText("")
        self.stop_live_act.setEnabled(False)
        self._paint_live_tree()
        self._draw_map()

    def _clear_live(self) -> None:
        self.live_tree = None
        self.live_map, self._live_raw, self.live_status = {}, {}, {}
        self._live_t0 = None

    def _on_live_tree(self, tree) -> None:
        self.live_tree = tree
        self.live_map = live_match(self.project.mission, tree)
        self._live_raw, self.live_status, self._live_t0 = {}, {}, None
        self._show_live()

    def _on_live_status(self, st: dict) -> None:
        self._live_raw = st
        self.live_status = mission_status(st, self.live_map)
        if self._live_t0 is None and any(base_status(v) != 0 for v in st.values()):
            self._live_t0 = time.time()
        self._show_live()

    def _on_live_state(self, text: str) -> None:
        self._live_state = text
        if self.live_worker is not None:
            self.live_label.setText(f"● {text}")

    def running_steps(self) -> list[tuple[int, LeafNode]]:
        return [(i, s) for i, s in enumerate(self.project.mission.spatial_steps(), start=1)
                if self.live_status.get(s.uid) == RUNNING]

    def _show_live(self) -> None:
        self._paint_live_tree()
        self._draw_map()
        if self.live_tree is None:
            return
        run = self.running_steps()
        t = f" · {time.time() - self._live_t0:.1f} s" if self._live_t0 else ""
        where = ", ".join(f"{i}. {s.node_id}" for i, s in run) or "-"
        matched = len(set(self.live_map.values()))
        self.live_label.setText(f"● {self.live_tree.main_tree} ▶ {where}{t}")
        self.live_label.setToolTip(f"{getattr(self, '_live_state', '')}\n{matched} mission nodes matched "
                                   "to the running tree")

    def _paint_live_steps(self) -> None:
        container = strategy_node(self.project.mission) or self.project.mission.root
        by_uid = {c.uid: c for c in container.children}
        for i in range(self.steps_list.count()):
            item = self.steps_list.item(i)
            node = by_uid.get(item.data(Qt.UserRole))
            if node is None:
                continue
            sts = [self.live_status[n.uid] for n, _, _ in _walk(node) if n.uid in self.live_status]
            st = RUNNING if RUNNING in sts else self.live_status.get(node.uid, sts[0] if sts else None)
            if st is None or base_status(st) not in LIVE_COLORS:
                item.setBackground(QBrush())
            else:
                c = QColor(LIVE_COLORS[base_status(st)])
                c.setAlpha(60 if st >= 10 else 140)
                item.setBackground(QBrush(c))

    def _paint_live_tree(self) -> None:
        self._paint_live_steps()
        it = QTreeWidgetItemIterator(self.tree)
        while it.value():
            item = it.value()
            st = self.live_status.get(item.data(0, Qt.UserRole))
            if st is None or base_status(st) not in LIVE_COLORS:
                item.setBackground(0, QBrush())
                item.setToolTip(1, item.toolTip(1).split("\nlive: ")[0])
            else:
                c = QColor(LIVE_COLORS[base_status(st)])
                c.setAlpha(60 if st >= 10 else 130)
                item.setBackground(0, QBrush(c))
                item.setToolTip(1, item.toolTip(1).split("\nlive: ")[0] + f"\nlive: {status_text(st)}")
            it += 1

    def _prepare_checker(self) -> None:
        """The first check compiles the BT.CPP checker: say so instead of freezing silently."""
        from .. import btcpp_check
        if btcpp_check.needs_build():
            self.statusBar().showMessage("Preparing the BT.CPP checker (first time only, about 30 s)…")
            QApplication.setOverrideCursor(Qt.WaitCursor)
            QApplication.processEvents()
            try:
                btcpp_check.build_checker()
            except Exception as ex:  # noqa: BLE001  (reported by the caller's own check)
                self.statusBar().showMessage(f"Could not build the BT.CPP checker: {ex}", 10000)
            finally:
                QApplication.restoreOverrideCursor()

    def dry_run(self) -> bool:
        """Play the mission in BT.CPP here, with a publisher the live view watches."""
        res = compile_mission(self.project.mission, self.palette, models=self.project.export.models,
                              rules=self.project.rules)
        if res.errors:
            msg = "\n".join(f"• {d.message}" for d in res.errors[:12])
            QMessageBox.warning(self, "Dry run", f"Fix these first, BT.CPP would refuse the tree:\n{msg}")
            return False
        self._prepare_checker()
        speed = settings().value("dry_speed", 1, int) or 1
        dm = dry_mission(self.project.mission, self.times, self.project.timing, self.palette, speed)
        xml = compile_mission(dm, self.palette, models=self.project.export.models, rules=self.project.rules).xml
        libs = [self.project.resolve(p) for p in self.project.export.library_files]
        try:
            self.dry.start(xml, dm.tree_id, stub_list_timed(self.palette, self.project.timing, speed),
                           [p for p in libs if p.exists()], DRY_PORT)
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "Dry run", f"Cannot start the dry run:\n{ex}")
            return False
        self._dry_done = False
        self.watch_live("localhost", DRY_PORT)
        self.dry_timer.start()
        self.statusBar().showMessage(
            f"Dry run at {speed}×: stand-in nodes, each step takes its estimated time "
            "(Run > Stop to end it)", 10000)
        return True

    def _check_dry(self) -> None:
        out = self.dry.output()
        if "FAIL:" in out:
            self.dry_timer.stop()
            msg = out.split("FAIL:", 1)[1].strip()
            self.stop_live()
            QMessageBox.warning(self, "Dry run", f"BT.CPP refused the tree:\n\n{msg}")
        elif "TICK:" in out and not self._dry_done:
            self._dry_done = True
            self.dry_timer.stop()
            result = out.split("TICK:", 1)[1].split()[0]
            t = f" after {time.time() - self._live_t0:.1f} s" if self._live_t0 else ""
            self.statusBar().showMessage(f"Dry run finished: {result}{t}. The colours stay until "
                                         "Run > Stop.", 20000)
            if self.live_worker is not None:
                self._live_state = f"dry run finished: {result}{t}"
        elif not self.dry.running():
            self.dry_timer.stop()

    # ======================================================================
    # files, autosave, watching the project file
    # ======================================================================
    def _autosave_path(self) -> Path:
        if self.project.path is not None:
            return self.project.path.with_name(self.project.path.name + ".autosave")
        return CACHE / f"untitled{PROJECT_SUFFIX}.autosave"

    def _autosave(self) -> Optional[Path]:
        if not self._dirty:
            return None
        p = self._autosave_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(self.project.model_dump_json(indent=2))
        except OSError:
            return None
        return p

    def _drop_autosave(self) -> None:
        try:
            self._autosave_path().unlink()
        except OSError:
            pass

    def _export_file(self) -> Optional[Path]:
        xp = self.project.export.xml_path
        return self.project.resolve(xp) if xp else None

    def _watch(self) -> None:
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())
        if self.project.path is not None and self.project.path.exists():
            self.watcher.addPath(str(self.project.path))
        xp = self._export_file()
        if xp is not None and xp.exists():
            self.watcher.addPath(str(xp))
        for f in self._rules_files():
            if f.exists():
                self.watcher.addPath(str(f))

    # -- the rules file (point2bt.yaml in the robot repo) ---------------------
    def _rules_path(self) -> Optional[Path]:
        return self.project.resolve(self.project.rules_file) if self.project.rules_file else None

    def _profile(self) -> Optional[Profile]:
        rp = self._rules_path()
        try:
            return Profile.load(rp) if rp is not None else None
        except Exception:  # noqa: BLE001  (reported by _load_rules_file)
            return None

    def _rules_files(self) -> list[Path]:
        """The profile and the files it names that change what the window shows."""
        rp = self._rules_path()
        if rp is None:
            return []
        out = [rp]
        prof = self._profile()
        if prof is not None:
            for rel in [prof.positions.file, prof.blocks, prof.match.frame, prof.nav2_params] + prof.libraries:
                if rel and (f := prof.resolve(rel)) is not None:
                    out.append(f)
        return out

    def _attach_rules_file(self) -> None:
        """A project whose node libraries sit in a workspace with a profile picks it up."""
        if self.project.rules_file:
            return
        f = profile_of([self.project.resolve(p) for p in self.project.palette_files])
        if f is not None:
            self.project.rules_file = self.project.relative(f) if self.project.path else str(f)

    def _load_rules_file(self) -> bool:
        rp = self._rules_path()
        if rp is None:
            self.advanced_ports = list(ADVANCED_PORTS)
            self.rules_src_label.setText("Rules are kept in this project (File > Use workspace profile… "
                                         "to take them from a workspace's point2bt.yaml instead).")
            return False
        try:
            notes = apply_rules_file(self.project.rules, rp, self.project.mission.spatial_steps())
            rf = Profile.load(rp)
            refresh_project(self.project, rf)
            self.advanced_ports = list(rf.advanced_ports) if rf.advanced_ports is not None else list(ADVANCED_PORTS)
        except Exception as ex:  # noqa: BLE001  (bad YAML while someone is typing)
            self.rules_src_label.setText(f"<b>⚠ {rp.name}:</b> {ex}<br>Using the rules from before.")
            return False
        self.rules_src_label.setText(f"<b>Workspace:</b> {rf.title}<br><b>Rules come from</b> {rp}<br>"
                                     f"Edit that file to change them; "
                                     f"Point2BT re-reads it when it is saved. {'; '.join(notes)}")
        return True

    def _on_rules_changed(self, path: str) -> None:
        if not Path(path).exists():  # replaced by an editor: it comes back in a moment
            QTimer.singleShot(300, lambda: self._on_rules_changed(path) if Path(path).exists() else None)
            return
        ok = self._load_rules_file()
        if ok:
            self._reload_assets()
        self._watch()
        self.refresh(inspector=False)
        self.statusBar().showMessage(f"Re-read the rules from {Path(path).name}" if ok
                                     else f"{Path(path).name} has an error (see the Rules tab)", 8000)

    def rules_file_dialog(self) -> None:
        start = str(self._rules_path() or Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "Workspace profile", start, "point2bt.yaml (*.yaml *.yml)")
        if not path:
            return
        self.snapshot()
        self.project.rules_file = self.project.relative(path) if self.project.path else path
        if self._load_rules_file():
            self._reload_assets()
            self._remember_profile(Path(path))
        self._watch()
        self.refresh()

    def _read_export(self) -> Optional[str]:
        xp = self._export_file()
        try:
            return xp.read_text() if xp is not None else None
        except OSError:
            return None

    def _on_export_changed(self, path: str) -> None:
        """The exported XML was saved by another program (FastTick): bring it back."""
        if not Path(path).exists():  # replaced by an editor: it comes back in a moment
            QTimer.singleShot(300, lambda: self._on_export_changed(path) if Path(path).exists() else None)
            return
        self._watch()
        text = self._read_export()
        if text is None or text == self._export_seen:
            return
        ours = compile_mission(self.project.mission, self.palette, models=self.project.export.models,
                               rules=self.project.rules).xml
        if self._export_seen is not None and ours != self._export_seen:
            r = QMessageBox.question(
                self, "Tree changed in another program",
                f"{Path(path).name} was saved by another program (FastTick?), and you changed the "
                "mission here since the last export.\n\nLoad the file? (Undo brings your version back.)",
                QMessageBox.Yes | QMessageBox.No)
            if r != QMessageBox.Yes:
                self._export_seen = text
                return
        try:
            ids = tree_ids(path)
            tid = self.project.mission.tree_id if self.project.mission.tree_id in ids else None
            summary = self.import_bt(path, tid, "replace", keep_locations=True)
        except Exception as ex:  # noqa: BLE001  (half-written file, bad XML)
            self.statusBar().showMessage(f"Could not load the changed {Path(path).name}: {ex}", 10000)
            return
        self._export_seen = text
        self.statusBar().showMessage(f"Loaded the changes saved in {Path(path).name} · {summary} "
                                     "(Ctrl+Z undoes)", 15000)

    def _on_file_changed(self, path: str) -> None:
        xp = self._export_file()
        if xp is not None and Path(path) == xp:
            self._on_export_changed(path)
            return
        if Path(path) in self._rules_files():
            self._on_rules_changed(path)
            return
        if time.time() < self._ignore_fs_until or self.project.path is None:
            self._watch()
            return
        if not Path(path).exists():  # replaced by an editor: it comes back in a moment
            QTimer.singleShot(300, lambda: self._on_file_changed(path) if Path(path).exists() else None)
            return
        if self._dirty:
            r = QMessageBox.question(
                self, "Project changed on disk",
                f"{Path(path).name} was changed by another program.\n"
                "Reload it (your unsaved changes here are lost)?", QMessageBox.Yes | QMessageBox.No)
            if r != QMessageBox.Yes:
                self._watch()
                return
        self.reload_from_disk()

    def reload_from_disk(self) -> None:
        path = self.project.path
        self.open_project(path, offer_autosave=False)
        self.statusBar().showMessage(f"Reloaded {path.name}: it changed on disk", 8000)

    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save the project first?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save_project()
        if r == QMessageBox.Discard:
            self._drop_autosave()
            return True
        return False

    def closeEvent(self, e) -> None:
        if not self._confirm_discard():
            e.ignore()
            return
        self.stop_live()
        s = settings()
        s.setValue("geometry", self.saveGeometry())
        s.setValue("window_state", self.saveState())
        e.accept()

    def _reset_history(self) -> None:
        self._undo.clear()
        self._redo.clear()
        self._dirty = False

    def open_guide(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        guide = Path(__file__).resolve().parents[2] / "docs" / "USER_GUIDE.md"
        if guide.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(guide)))
        else:
            QDesktopServices.openUrl(QUrl("https://github.com/Marianthi5/Point2BT/blob/main/docs/USER_GUIDE.md"))

    def start_screen(self, first: bool = False) -> Optional[tuple[str, str]]:
        """Show the start screen and do what was picked. Returns the choice."""
        from .start import StartScreen
        if not first and not self._confirm_discard():
            return None
        recent = [p for p in settings().value("recent", [], list) or [] if Path(p).exists()]
        dlg = StartScreen(recent, self.known_profiles(), self)
        dlg.exec()
        choice = dlg.choice
        dlg.deleteLater()  # Qt owns it: a Python wrapper left alive crashes at exit
        if choice is None:
            return None
        kind, arg = choice
        self._dirty = False  # already asked above
        if kind == "new":
            self.new_strategy(arg, ask=False)  # "" = the user picks a point2bt.yaml
        elif kind == "open":
            self.open_project_dialog()
        elif kind == "recent":
            try:
                self.open_project(arg)
            except Exception as ex:  # noqa: BLE001
                QMessageBox.critical(self, "Open", f"Cannot open {arg}:\n{ex}")
        elif kind == "empty":
            self.new_project()
        return choice

    def new_project(self) -> None:
        if self._confirm_discard():
            self.project = Project()
            self._reset_history()
            self._apply_project()

    def known_profiles(self) -> list[Path]:
        """Workspace profiles used before, then the ones found next to Point2BT."""
        seen = [Path(p) for p in settings().value("profiles", [], list) or [] if Path(p).is_file()]
        for p in workspace.find_profiles(workspace.search_roots()):
            if p not in seen:
                seen.append(p)
        return seen

    def _remember_profile(self, path: Path) -> None:
        path = Path(path).resolve()
        old = [p for p in settings().value("profiles", [], list) or [] if Path(p) != path]
        settings().setValue("profiles", [str(path)] + old[:7])

    def new_strategy(self, profile: Optional[str | Path] = None, ask: bool = True) -> bool:
        """A new project from a workspace profile: None = ask which (when there are several),
        "" = pick the point2bt.yaml file."""
        if ask and not self._confirm_discard():
            return False
        if profile is None:
            found = self.known_profiles()
            if len(found) == 1:
                profile = found[0]
            elif found:
                labels = [f"{_profile_title(p)}   ({p})" for p in found]
                pick, ok = QInputDialog.getItem(self, "New strategy", "Workspace:", labels + ["Other…"], 0, False)
                if not ok:
                    return False
                profile = found[labels.index(pick)] if pick in labels else None
            if profile is None:
                path, _ = QFileDialog.getOpenFileName(self, "The workspace's point2bt.yaml", str(Path.home()),
                                                      "point2bt.yaml (*.yaml *.yml)")
                if not path:
                    return False
                profile = path
        try:
            self.project, strategy = workspace.new_project(profile)
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "New strategy", f"Cannot use {profile}:\n{ex}")
            return False
        self._remember_profile(Path(profile))
        self._reset_history()
        self._apply_project()
        self.select(strategy)
        self.statusBar().showMessage("New strategy: click the table to add steps", 10000)
        return True


    def open_project(self, path: str | Path, offer_autosave: bool = True) -> None:
        self.project = Project.load(path)
        self._reset_history()
        auto = self._autosave_path()
        if offer_autosave and auto.exists() and auto.stat().st_mtime > Path(path).stat().st_mtime:
            r = QMessageBox.question(self, "Autosave", f"There are newer unsaved changes from {time.ctime(auto.stat().st_mtime)}"
                                     ".\nRestore them?", QMessageBox.Yes | QMessageBox.No)
            if r == QMessageBox.Yes:
                restored = Project.model_validate_json(auto.read_text())
                restored._path = self.project.path
                self.project = restored
                self._dirty = True
            else:
                self._drop_autosave()
        self._apply_project()
        self._remember(self.project.path)

    def open_project_dialog(self) -> None:
        if not self._confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open project", "",
                                              f"Point2BT project (*{PROJECT_SUFFIX});;JSON (*.json)")
        if path:
            try:
                self.open_project(path)
            except Exception as ex:  # noqa: BLE001
                QMessageBox.critical(self, "Open", f"Cannot open {path}:\n{ex}")

    def _write(self, path: Optional[str] = None) -> None:
        self._ignore_fs_until = time.time() + 1.5
        old_auto = self._autosave_path()
        self.project.save(path)
        try:
            old_auto.unlink()
        except OSError:
            pass
        self._dirty = False
        self._watch()
        self._remember(self.project.path)
        self._title()

    def save_project(self) -> bool:
        if self.project.path is None:
            return self.save_project_as()
        self._write()
        self.statusBar().showMessage(f"Saved {self.project.path}", 4000)
        return True

    def save_project_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, "Save project", f"{self.project.name}{PROJECT_SUFFIX}",
                                              f"Point2BT project (*{PROJECT_SUFFIX})")
        if not path:
            return False
        if not path.endswith(PROJECT_SUFFIX):
            path += PROJECT_SUFFIX
        self._write(path)
        return True

    def load_map_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load map", "",
                                              "Map (*.yaml *.yml *.png *.pgm *.jpg *.jpeg)")
        if not path:
            return
        try:
            if path.endswith((".yaml", ".yml")):
                MapMeta.from_yaml(path)  # fail early on a bad file
                self.snapshot()
                self.project.map_yaml = self.project.relative(path)
                self.project.map = None
            else:
                dlg = RawMapDialog(self)
                if not dlg.exec():
                    return
                res, origin = dlg.values()
                meta = MapMeta.from_image(path, res, origin)
                meta.image = self.project.relative(path)
                self.snapshot()
                self.project.map_yaml = ""
                self.project.map = meta
            self.meta = self.project.load_map()
            self.map.set_map(self.meta)
            self.refresh()
        except Exception as ex:  # noqa: BLE001
            QMessageBox.critical(self, "Map", f"Cannot load {path}:\n{ex}")

    def import_palette_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Import node palette", "",
                                                "TreeNodesModel / BT library (*.xml);;JSON (*.json)")
        if not paths:
            return
        try:
            for p in paths:
                Palette.load(p)
        except Exception as ex:  # noqa: BLE001
            QMessageBox.critical(self, "Palette", f"Cannot read the palette:\n{ex}")
            return
        self.snapshot()
        for p in paths:
            rel = self.project.relative(p)
            if rel not in self.project.palette_files:
                self.project.palette_files.append(rel)
        self.palette = self.project.build_palette()
        self.refresh()

    def import_positions_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "positions.yaml", "", "YAML (*.yaml *.yml)")
        if not path:
            return
        import yaml
        data = yaml.safe_load(Path(path).read_text()) or {}
        sources = ["positions"] + [g for g, v in (data.get("groups") or {}).items() if isinstance(v, dict)]
        src, ok = QInputDialog.getItem(self, "Source", "Which points:", sources, 0, False)
        if not ok:
            return
        pois = workspace.read_points(path, src, flip_x=self.project.show_table_frame)
        self.snapshot()
        keep = {p.id: p for p in self.project.rules.pois}
        for p in pois:
            if p.id in keep:  # keep the whitelist the user set
                p.allowed_actions = keep[p.id].allowed_actions
            keep[p.id] = p
        self.project.rules.pois = list(keep.values())
        self.refresh()

    def import_bt_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import behavior tree", "", "BT XML (*.xml)")
        if not path:
            return
        try:
            ids, main = tree_ids(path)
        except Exception as ex:  # noqa: BLE001
            QMessageBox.critical(self, "Import", f"Cannot read {path}:\n{ex}")
            return
        if not ids:
            QMessageBox.warning(self, "Import", "The file has no <BehaviorTree>.")
            return
        tree_id = ids[0] if len(ids) == 1 else None
        if tree_id is None:
            start = ids.index(main) if main in ids else 0
            tree_id, ok = QInputDialog.getItem(self, "Import", "Which tree:", ids, start, False)
            if not ok:
                return
        mode = "replace"
        if self.project.mission.root.children:
            box = QMessageBox(QMessageBox.Question, "Import",
                              "The mission already has steps. Replace it, or insert the imported "
                              "tree at the selected node?", parent=self)
            rep_btn = box.addButton("Replace", QMessageBox.AcceptRole)
            ins_btn = box.addButton("Insert at selection", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() not in (rep_btn, ins_btn):
                return
            mode = "replace" if box.clickedButton() is rep_btn else "insert"
        try:
            self.import_bt(path, tree_id, mode)
        except Exception as ex:  # noqa: BLE001
            QMessageBox.critical(self, "Import", f"Cannot import {tree_id}:\n{ex}")

    def import_bt(self, path: str | Path, tree_id: Optional[str] = None, mode: str = "replace",
                  keep_locations: bool = False) -> str:
        """Load a tree into the mission ("replace" or "insert" at the selection). Returns a summary.

        ``keep_locations``: the file is our own export edited elsewhere, so steps whose
        ports don't say where they are keep their old map spot."""
        mission, info = import_tree(path, self.palette, tree_id)
        self.snapshot()
        added_models = False
        if info.unknown_nodes and info.has_models:
            rel = self.project.relative(path)
            if rel not in self.project.palette_files:  # its TreeNodesModel describes them
                self.project.palette_files.append(rel)
                self.palette = self.project.build_palette()
                added_models = True
                mission, info = import_tree(path, self.palette, info.tree_id)
        info.placed = place_steps(mission, self.project.bindings, self.project.rules)
        if keep_locations and mode == "replace":
            info.placed += carry_locations(self.project.mission, mission)
        if mode == "insert":
            node = mission.root if not info.wrapped_root else mission.root.children[0]
            self.project.mission.insert(node, self._target_uid())
            self.selected = [node.uid]
        else:
            self.project.mission = mission
            self.selected = []
        self.refresh()
        notes = [f"Imported {info.tree_id}: {info.placed} step(s) placed on the map"]
        if added_models:
            notes.append("its node models were added to the palette")
        if info.unknown_nodes:
            notes.append(f"unknown nodes: {', '.join(info.unknown_nodes)} (import their palette)")
        if info.other_trees:
            notes.append(f"other trees in the file not imported: {', '.join(info.other_trees)}")
        if info.wrapped_root:
            notes.append("its root was put under a Sequence")
        summary = "; ".join(notes)
        self.statusBar().showMessage(summary, 15000)
        return summary

    def _default_export_name(self) -> str:
        """With a profile: <start point>_<project>.xml in its tactics folder (next to the
        team's tactics, which the executor loads by name); else <tree ID>.xml."""
        prof = self._profile()
        tdir = prof.resolve(prof.tactics_dir) if prof else None
        if tdir is not None and tdir.is_dir():
            start = self.project.timing.start_poi
            stem = self.project.path.name.replace(PROJECT_SUFFIX, "") if self.project.path else "strategy"
            name = stem if not start or stem.startswith(start) else f"{start}_{stem}"
            return str(tdir / f"{name}.xml")
        return f"{self.project.mission.tree_id}.xml"

    def export(self, ask: bool = False) -> Optional[Path]:
        res = compile_mission(self.project.mission, self.palette, models=self.project.export.models,
                              rules=self.project.rules)
        if res.errors:
            msg = "\n".join(f"• {d.message}" for d in res.errors[:12])
            r = QMessageBox.warning(self, "Export", f"BT.CPP will refuse this tree:\n{msg}\n\nExport anyway?",
                                    QMessageBox.Yes | QMessageBox.No)
            if r != QMessageBox.Yes:
                return None
        xml_path = self.project.export.xml_path
        if ask or not xml_path:
            start = str(self.project.resolve(xml_path)) if xml_path else self._default_export_name()
            chosen, _ = QFileDialog.getSaveFileName(self, "Export BT XML", start, "BT XML (*.xml)")
            if not chosen:
                return None
            self.snapshot()
            self.project.export.xml_path = self.project.relative(chosen) if self.project.path else chosen
        out = write_export(self.project, res)
        self._export_seen = self._read_export()
        self._watch()
        self.statusBar().showMessage(f"Exported {', '.join(str(p) for p in out)}", 6000)
        return out[0]


def _profile_title(path: Path) -> str:
    try:
        return Profile.load(path).title
    except Exception:  # noqa: BLE001
        return Path(path).parent.name


def _menu_action(menu: QMenu, text: str, slot) -> QAction:
    """menu.addAction(text, slot) without PySide's overload guessing (it can pick a stale object)."""
    a = QAction(text, menu)
    a.triggered.connect(lambda *_: slot())
    menu.addAction(a)
    return a


def _walk(node: AnyNode):
    stack = [(node, None, 0)]
    while stack:
        n, parent, depth = stack.pop()
        yield n, parent, depth
        for c in reversed(children_of(n)):
            stack.append((c, n, depth + 1))


def startup(win: MainWindow, arg: Optional[str]) -> None:
    """Open the argument, else show the start screen (or, if it is turned off,
    the last project, else a new strategy when exactly one workspace is found)."""
    if arg:
        win.open_project(arg)
        return
    if settings().value("show_start", True, bool):
        win.start_screen(first=True)
        return
    recent = [p for p in settings().value("recent", [], list) or [] if Path(p).exists()]
    for path in recent[:1]:
        try:
            win.open_project(path)
            return
        except Exception:  # noqa: BLE001
            pass
    found = win.known_profiles()
    if len(found) == 1:
        win.new_strategy(found[0], ask=False)
