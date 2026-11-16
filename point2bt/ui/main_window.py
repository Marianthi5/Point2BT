"""Main window: map + mission tree + rules + live XML."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup, QFont, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QFormLayout,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
                               QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..core import eurobot
from ..core.bindings import make_node, make_step
from ..core.compiler import CompileResult, compile_mission
from ..core.geometry import MapMeta
from ..core.mission import AnyNode, ControlNode, DecoratorNode, LeafNode, children_of
from ..core.palette import NodeType, Palette
from ..core.project import PROJECT_SUFFIX, Project, write_export
from ..core.zones import POI, CircleShape, ClickContext, PolygonShape, Zone
from .dialogs import NodeChooser, RawMapDialog, WhitelistDialog, ZoneDialog, model_tooltip
from .map_view import MapView, Mode

WRAPPERS = ["Sequence", "Fallback", "ReactiveSequence", "ReactiveFallback", "Parallel",
            None, "RetryUntilSuccessful", "Timeout", "Repeat", "Delay", "ForceSuccess",
            "ForceFailure", "Inverter", "RunOnce"]
UNDO_LIMIT = 100


class MainWindow(QMainWindow):
    def __init__(self, project: Optional[Project] = None):
        super().__init__()
        self.resize(1500, 900)
        self.project = project or Project()
        self.palette = Palette.with_builtins()
        self.meta: Optional[MapMeta] = None
        self.selected: list[str] = []
        self._undo: list[str] = []
        self._redo: list[str] = []
        self._dirty = False
        self.last_result: Optional[CompileResult] = None
        self._build_ui()
        self._build_actions()
        self._apply_project()

    # ======================================================================
    # UI
    # ======================================================================
    def _build_ui(self) -> None:
        self.map = MapView()
        self.map.mouseMoved.connect(self._on_hover)
        self.map.planClicked.connect(self._on_plan_click)
        self.map.polygonDrawn.connect(self._on_polygon)
        self.map.circleDrawn.connect(self._on_circle)
        self.map.poiPlaced.connect(self._on_poi_placed)

        # mission tab
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Node", "Ports"])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setColumnWidth(0, 260)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        btns = QHBoxLayout()
        self.add_btn = QPushButton("Add node…")
        self.add_btn.setToolTip("Add a node that needs no map point (condition, SubTree, Script…)")
        self.add_btn.clicked.connect(self.add_node_dialog)
        wrap_btn = QToolButton(text="Wrap in ▾", popupMode=QToolButton.InstantPopup)
        wrap_menu = QMenu(wrap_btn)
        for w in WRAPPERS:
            if w is None:
                wrap_menu.addSeparator()
            else:
                wrap_menu.addAction(w, lambda w=w: self.wrap_selected(w))
        wrap_btn.setMenu(wrap_menu)
        unwrap_btn = QPushButton("Unwrap")
        unwrap_btn.setToolTip("Replace the selected control node/decorator by its children")
        unwrap_btn.clicked.connect(self.unwrap_selected)
        up = QPushButton("↑")
        up.clicked.connect(lambda: self.move_selected(-1))
        down = QPushButton("↓")
        down.clicked.connect(lambda: self.move_selected(1))
        dele = QPushButton("Delete")
        dele.clicked.connect(self.delete_selected)
        for w in (self.add_btn, wrap_btn, unwrap_btn, up, down, dele):
            btns.addWidget(w)
        self.inspector_box = QWidget()
        self.inspector = QFormLayout(self.inspector_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.inspector_box)
        mission_tab = QWidget()
        ml = QVBoxLayout(mission_tab)
        hint = QLabel("Click the map to add a step (drag to set the heading, Shift = ignore POIs). "
                      "New steps go into/after the selected node.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        ml.addWidget(hint)
        split = QSplitter(Qt.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.tree)
        tl.addLayout(btns)
        split.addWidget(top)
        split.addWidget(scroll)
        split.setSizes([520, 280])
        ml.addWidget(split)

        # rules tab
        rules_tab = QWidget()
        rl = QVBoxLayout(rules_tab)
        rl.addWidget(QLabel("<b>Zones</b> (toolbar: draw polygon / circle). Double-click to edit."))
        self.zone_list = QListWidget()
        self.zone_list.itemDoubleClicked.connect(self._edit_zone_item)
        rl.addWidget(self.zone_list)
        zb = QHBoxLayout()
        zdel = QPushButton("Delete zone")
        zdel.clicked.connect(self._delete_zone)
        zb.addWidget(zdel)
        rl.addLayout(zb)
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

        # xml tab
        xml_tab = QWidget()
        xl = QVBoxLayout(xml_tab)
        self.xml_view = QPlainTextEdit(readOnly=True)
        self.xml_view.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.Monospace)
        self.xml_view.setFont(mono)
        self.diag_list = QListWidget()
        self.diag_list.setMaximumHeight(150)
        self.diag_list.itemClicked.connect(self._on_diag_click)
        xl.addWidget(self.xml_view)
        xl.addWidget(QLabel("Checks"))
        xl.addWidget(self.diag_list)

        self.tabs = QTabWidget()
        self.tabs.addTab(mission_tab, "Mission")
        self.tabs.addTab(rules_tab, "Rules")
        self.tabs.addTab(xml_tab, "XML")

        main = QSplitter(Qt.Horizontal)
        main.addWidget(self.map)
        main.addWidget(self.tabs)
        main.setSizes([950, 550])
        self.setCentralWidget(main)
        self.coord_label = QLabel()
        self.statusBar().addPermanentWidget(self.coord_label)

    def _build_actions(self) -> None:
        def act(menu, text, slot, shortcut=None, tip=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            if tip:
                a.setToolTip(tip)
            a.triggered.connect(slot)
            menu.addAction(a)
            return a

        mb = self.menuBar()
        f = mb.addMenu("&File")
        act(f, "New project", self.new_project, QKeySequence.New)
        act(f, "Open project…", self.open_project_dialog, QKeySequence.Open)
        act(f, "Save project", self.save_project, QKeySequence.Save)
        act(f, "Save project as…", self.save_project_as, QKeySequence.SaveAs)
        f.addSeparator()
        act(f, "Load map (YAML or image)…", self.load_map_dialog)
        act(f, "Import node palette (XML/JSON)…", self.import_palette_dialog)
        act(f, "Import POIs from positions.yaml…", self.import_positions_dialog)
        f.addSeparator()
        self.export_act = act(f, "Export BT XML", self.export, "Ctrl+E")
        act(f, "Export BT XML as…", lambda: self.export(ask=True), "Ctrl+Shift+E")
        f.addSeparator()
        act(f, "Quit", self.close, QKeySequence.Quit)

        e = mb.addMenu("&Edit")
        act(e, "Undo", self.undo, QKeySequence.Undo)
        act(e, "Redo", self.redo, QKeySequence.Redo)
        act(e, "Delete node", self.delete_selected, QKeySequence.Delete)
        act(e, "Rename tree…", self._rename_tree)
        act(e, "Common port values…", self._edit_port_defaults)

        tb = self.addToolBar("Tools")
        tb.setMovable(False)
        group = QActionGroup(self)
        self.mode_actions = {}
        for mode, text, tip in [
            (Mode.PLAN, "Plan", "Click to add mission steps"),
            (Mode.POLYGON, "Draw polygon", "Click the corners; double-click, right-click or Enter to finish"),
            (Mode.CIRCLE, "Draw circle", "Press at the centre and drag the radius"),
            (Mode.POI, "Place POI", "Click to place a named point"),
        ]:
            a = QAction(text, self, checkable=True, toolTip=tip)
            a.triggered.connect(lambda _=False, m=mode: self.map.set_mode(m))
            group.addAction(a)
            tb.addAction(a)
            self.mode_actions[mode] = a
        self.mode_actions[Mode.PLAN].setChecked(True)
        tb.addSeparator()
        tb.addAction("Fit (F)", self.map.fit)
        tb.addAction("Export XML", self.export)

    # ======================================================================
    # project state
    # ======================================================================
    def _apply_project(self) -> None:
        try:
            self.palette = self.project.build_palette()
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "Palette", f"Could not load a palette file:\n{ex}")
            self.palette = Palette.with_builtins()
        try:
            self.meta = self.project.load_map()
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "Map", f"Could not load the map:\n{ex}")
            self.meta = None
        self.map.set_map(self.meta)
        self.selected = []
        self.refresh()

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
        if tree:
            self._fill_tree()
        if inspector:
            self._fill_inspector()
        self._fill_rules()
        self._draw_map()
        self._compile()
        self._title()

    def _draw_map(self) -> None:
        if self.meta is not None:
            sel = self.selected[0] if len(self.selected) == 1 else None
            self.map.draw_overlay(self.project.rules, self.project.mission.spatial_steps(), sel)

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
        n_err = len(self.last_result.errors)
        n_warn = len(self.last_result.diagnostics) - n_err
        self.tabs.setTabText(2, f"XML ({n_err}⛔ {n_warn}⚠)" if self.last_result.diagnostics else "XML")

    # ======================================================================
    # mission tree + inspector
    # ======================================================================
    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        mission = self.project.mission
        step_no = {s.uid: i for i, s in enumerate(mission.spatial_steps(), start=1)}
        items: dict[str, QTreeWidgetItem] = {}

        def add(node: AnyNode, parent_item) -> None:
            label = node.node_id
            m = self.palette.get(node.node_id)
            if m and m.type == NodeType.SUBTREE:
                label = f"SubTree: {label}"
            if node.uid in step_no:
                label = f"{step_no[node.uid]}. {label}"
                loc = node.location
                if loc.kind != "free":
                    label += f"  @ {loc.ref_id}"
            if node.name:
                label += f'  "{node.name}"'
            ports = " ".join(f"{k}={v}" for k, v in node.ports.items())
            it = QTreeWidgetItem([label, ports])
            it.setData(0, Qt.UserRole, node.uid)
            it.setToolTip(0, model_tooltip(m))
            it.setToolTip(1, ports)
            if isinstance(node, (ControlNode, DecoratorNode)):
                f = it.font(0)
                f.setBold(True)
                it.setFont(0, f)
            (parent_item.addChild(it) if parent_item else self.tree.addTopLevelItem(it))
            items[node.uid] = it
            for c in children_of(node):
                add(c, it)

        add(mission.root, None)
        top = self.tree.topLevelItem(0)
        if top:
            top.setText(0, f"{mission.tree_id}: {top.text(0)}")
        self.tree.expandAll()
        self.selected = [u for u in self.selected if u in items]
        for u in self.selected:
            items[u].setSelected(True)
        if self.selected:
            self.tree.setCurrentItem(items[self.selected[-1]], 0)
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
        names = [p.name for p in m.ports] if m else []
        names += [k for k in node.ports if k not in names]
        for pname in names:
            p = m.port(pname) if m else None
            ed = QLineEdit(node.ports.get(pname, ""))
            if node.ports.get(pname) == "":
                ed.setPlaceholderText('set to ""')
            elif p is not None and p.default is not None:
                ed.setPlaceholderText(f"default: {p.default}")
            elif p is not None and p.direction == "input" and m.type != NodeType.SUBTREE:
                ed.setPlaceholderText("required")
            if p is not None:
                ed.setToolTip(f"{p.direction} {p.type or 'any'}\n{p.description}".strip())
            ed.editingFinished.connect(lambda w=ed, u=node.uid, k=pname: self._set_port(u, k, w.text()))
            lab = pname if p is None or p.direction == "input" else f"{pname} ({p.direction})"
            self.inspector.addRow(lab, ed)
        if m is None or m.type == NodeType.SUBTREE:
            add_port = QPushButton("Add port / remap…")
            add_port.clicked.connect(lambda _=False, u=node.uid: self._add_port(u))
            self.inspector.addRow(add_port)
        if isinstance(node, LeafNode) and node.location:
            loc = node.location
            text = f"map ({loc.x:.3f}, {loc.y:.3f})"
            if self.project.show_table_frame:
                tx, ty = eurobot.map_to_table(loc.x, loc.y)
                text += f"  table ({tx:.3f}, {ty:.3f})"
            if loc.theta_deg is not None:
                text += f"  θ {loc.theta_deg:.1f}°"
            text += f"  [{loc.kind}{': ' + loc.ref_id if loc.ref_id else ''}]"
            self.inspector.addRow("placed at", QLabel(text))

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

    # -- mission edits --------------------------------------------------------
    def add_leaf(self, step: LeafNode) -> None:
        self.snapshot()
        self.project.mission.insert(step, self._target_uid())
        self.select(step.uid)
        self.refresh(tree=False, inspector=False)

    def add_step_at(self, ctx: ClickContext, node_id: str, heading_deg: Optional[float]) -> LeafNode:
        model = self.palette.get(node_id)
        step = make_step(model, ctx, self.project.bindings, heading_deg)
        self.add_leaf(step)
        return step

    def add_node_dialog(self) -> None:
        dlg = NodeChooser(self.palette, (NodeType.ACTION, NodeType.CONDITION, NodeType.SUBTREE),
                          "Add node", self)
        if dlg.exec() and (node_id := dlg.chosen()):
            self.add_leaf(make_node(self.palette.get(node_id), self.project.bindings))

    def wrap_selected(self, node_id: str) -> None:
        if not self.selected:
            QMessageBox.information(self, "Wrap", "Select one or more sibling nodes first.")
            return
        m = self.palette.get(node_id)
        defaults = {p.name: p.default for p in m.ports if p.default is not None} if m else {}
        wrapper = (ControlNode if m and m.type == NodeType.CONTROL else DecoratorNode)(
            node_id=node_id, ports=defaults)
        before = self.project.model_dump_json()
        if not self.project.mission.wrap(list(self.selected), wrapper):
            QMessageBox.information(self, "Wrap", "The selected nodes must share the same parent.")
            return
        self._undo.append(before)
        self._redo.clear()
        self._dirty = True
        self.select(wrapper.uid)
        self.refresh(tree=False, inspector=False)

    def unwrap_selected(self) -> None:
        uid = self._target_uid()
        node, parent = self.project.mission.find(uid) if uid else (None, None)
        if not isinstance(node, (ControlNode, DecoratorNode)) or not isinstance(parent, ControlNode):
            return
        self.snapshot()
        i = parent.children.index(node)
        parent.children[i:i + 1] = children_of(node)
        self.select(None)
        self.refresh()

    def delete_selected(self) -> None:
        if not self.selected:
            return
        self.snapshot()
        for u in list(self.selected):
            self.project.mission.remove(u)
        self.select(None)
        self.refresh()

    def move_selected(self, delta: int) -> None:
        uid = self._target_uid()
        if uid:
            before = self.project.model_dump_json()
            if self.project.mission.move(uid, delta):
                self._undo.append(before)
                self._redo.clear()
                self._dirty = True
                self.select(uid)
                self.refresh(tree=False, inspector=False)

    def _rename_tree(self) -> None:
        name, ok = QInputDialog.getText(self, "Tree ID", "BehaviorTree ID:",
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
            tx, ty = eurobot.map_to_table(x, y)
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
        """The menu of allowed actions at a map point (world metres, heading in radians)."""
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
        for node_id in ctx.allowed_actions:
            m = self.palette.get(node_id)
            a = menu.addAction(node_id if m else f"{node_id} (not in palette)")
            a.setData(node_id)
            a.setEnabled(m is not None)
            if m is not None:
                a.setToolTip(model_tooltip(m))
                a.triggered.connect(lambda _=False, n=node_id: self.add_step_at(ctx, n, heading_deg))
        menu.setToolTipsVisible(True)
        return menu

    def _shape_from_px(self, pts_px) -> PolygonShape:
        return PolygonShape(points=[tuple(round(v, 4) for v in self.meta.pixel_to_world(px, py))
                                    for px, py in pts_px])

    def _new_zone(self, shape) -> None:
        n = len(self.project.rules.zones) + 1
        dlg = ZoneDialog(self.palette, name=f"Zone {n}", parent=self, title="New zone")
        if dlg.exec():
            self.snapshot()
            name = dlg.name.text().strip() or f"Zone {n}"
            zid = self._unique_zone_id(name)
            self.project.rules.zones.append(Zone(
                id=zid, name=name, shape=shape, color=dlg.color,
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
    # rules tab
    # ======================================================================
    def _fill_rules(self) -> None:
        r = self.project.rules
        self.zone_list.clear()
        for z in r.zones:
            it = QListWidgetItem(f"{z.name}  [{z.shape.kind}, prio {z.priority}]  →  "
                                 f"{', '.join(z.allowed_actions) or '(none)'}")
            it.setData(Qt.UserRole, z.id)
            it.setForeground(Qt.black)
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
                         title=f"Zone {z.id}")
        if dlg.exec():
            self.snapshot()
            z.name = dlg.name.text().strip() or z.name
            z.color = dlg.color
            z.priority = dlg.priority.value()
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
                              self.palette, [] if use_default else p.allowed_actions, self)
        if dlg.exec():
            self.snapshot()
            ids = dlg.result_ids()
            p.allowed_actions = ids or None
            self.refresh(tree=False, inspector=False)

    def _delete_poi(self) -> None:
        it = self.poi_list.currentItem()
        if it:
            self.snapshot()
            self.project.rules.pois = [p for p in self.project.rules.pois if p.id != it.data(Qt.UserRole)]
            self.refresh(tree=False, inspector=False)

    def _edit_poi_defaults(self) -> None:
        dlg = WhitelistDialog("Default actions at a POI", self.palette,
                              self.project.rules.poi_default_actions, self)
        if dlg.exec():
            self.snapshot()
            self.project.rules.poi_default_actions = dlg.result_ids()
            self.refresh(tree=False, inspector=False)

    def _edit_free_space(self) -> None:
        dlg = WhitelistDialog("Free-space actions", self.palette,
                              self.project.rules.free_space_actions, self)
        if dlg.exec():
            self.snapshot()
            self.project.rules.free_space_actions = dlg.result_ids()
            self.refresh(tree=False, inspector=False)

    def _on_diag_click(self, item) -> None:
        uid = item.data(Qt.UserRole)
        if uid:
            self.tabs.setCurrentIndex(0)
            self.select(uid)

    # ======================================================================
    # files
    # ======================================================================
    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save the project first?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save_project()
        return r == QMessageBox.Discard

    def closeEvent(self, e) -> None:
        e.accept() if self._confirm_discard() else e.ignore()

    def new_project(self) -> None:
        if self._confirm_discard():
            self.project = Project()
            self._undo.clear()
            self._redo.clear()
            self._dirty = False
            self._apply_project()

    def open_project(self, path: str | Path) -> None:
        self.project = Project.load(path)
        self._undo.clear()
        self._redo.clear()
        self._dirty = False
        self._apply_project()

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

    def save_project(self) -> bool:
        if self.project.path is None:
            return self.save_project_as()
        self.project.save()
        self._dirty = False
        self._title()
        self.statusBar().showMessage(f"Saved {self.project.path}", 4000)
        return True

    def save_project_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, "Save project", f"{self.project.name}{PROJECT_SUFFIX}",
                                              f"Point2BT project (*{PROJECT_SUFFIX})")
        if not path:
            return False
        if not path.endswith(PROJECT_SUFFIX):
            path += PROJECT_SUFFIX
        self.project.save(path)
        self._dirty = False
        self._title()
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
        pois = eurobot.load_positions(path, source=src)
        self.snapshot()
        keep = {p.id: p for p in self.project.rules.pois}
        for p in pois:
            if p.id in keep:  # keep the whitelist the user set
                p.allowed_actions = keep[p.id].allowed_actions
            keep[p.id] = p
        self.project.rules.pois = list(keep.values())
        self.project.show_table_frame = True
        self.refresh()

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
            start = str(self.project.resolve(xml_path)) if xml_path else f"{self.project.mission.tree_id}.xml"
            chosen, _ = QFileDialog.getSaveFileName(self, "Export BT XML", start, "BT XML (*.xml)")
            if not chosen:
                return None
            self.snapshot()
            self.project.export.xml_path = self.project.relative(chosen)
        out = write_export(self.project, res)
        self.statusBar().showMessage(f"Exported {', '.join(str(p) for p in out)}", 6000)
        return out[0]

