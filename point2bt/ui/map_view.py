"""The map canvas: pan/zoom, clicks, zone drawing and the mission overlay."""
from __future__ import annotations

import math
from enum import Enum
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap,
                           QPolygonF, QTransform)
from PySide6.QtWidgets import (QGraphicsEllipseItem, QGraphicsItem, QGraphicsPathItem,
                               QGraphicsPixmapItem, QGraphicsScene, QGraphicsSimpleTextItem,
                               QGraphicsView)

from ..core.geometry import MapMeta
from ..core.mission import LeafNode
from ..core.zones import CircleShape, PolygonShape, RuleSet

DRAG_HEADING_PX = 12  # a press-drag longer than this sets the heading


class Mode(Enum):
    PLAN = "plan"
    POLYGON = "polygon"
    CIRCLE = "circle"
    POI = "poi"


def _cosmetic(color: str | QColor, width: float = 2.0, style=Qt.SolidLine) -> QPen:
    pen = QPen(QColor(color), width, style)
    pen.setCosmetic(True)
    return pen


class _Marker(QGraphicsEllipseItem):
    """A dot with a fixed on-screen size."""

    def __init__(self, x: float, y: float, r: float, fill: str, outline: str = "#111"):
        super().__init__(-r, -r, 2 * r, 2 * r)
        self.setPos(x, y)
        self.setBrush(QBrush(QColor(fill)))
        self.setPen(_cosmetic(outline, 1.5))
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)


class _Label(QGraphicsSimpleTextItem):
    """Text with a fixed on-screen size, on an optional light plate."""

    def __init__(self, text: str, x: float, y: float, color: str = "#111",
                 bold: bool = False, size: int = 9, dx: float = 6, dy: float = -18,
                 plate: bool = True):
        super().__init__(text)
        f = QFont()
        f.setPointSize(size)
        f.setBold(bold)
        self.setFont(f)
        self.setBrush(QBrush(QColor(color)))
        self.plate = plate
        self.setPos(x, y)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setTransform(self.transform().translate(dx, dy))

    def boundingRect(self) -> QRectF:
        return super().boundingRect().adjusted(-2, 0, 2, 0)

    def paint(self, painter, option, widget=None) -> None:
        if self.plate:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 200))
            painter.drawRoundedRect(self.boundingRect(), 3, 3)
        super().paint(painter, option, widget)


class MapView(QGraphicsView):
    mouseMoved = Signal(float, float)              # pixel coords
    planClicked = Signal(float, float, object, object)  # px, py, heading_rad|None, global QPoint
    polygonDrawn = Signal(list)                    # [(px, py), ...]
    circleDrawn = Signal(float, float, float)      # cx, cy, r (pixels)
    poiPlaced = Signal(float, float)
    stepClicked = Signal(str)                      # uid
    stepMoved = Signal(str, float, float)          # uid, new pixel position
    stepHeading = Signal(str, float)               # uid, heading (world radians)
    outsideMap = Signal()                          # a click/drop off the map picture

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)  # wheelEvent keeps the cursor point
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.NoDrag)
        # No scrollbars: showing/hiding them on a fit resizes the view and re-fits forever.
        # Panning still moves their (hidden) values.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setBackgroundBrush(QColor("#2b2b2b"))
        self.meta: Optional[MapMeta] = None
        self.mode = Mode.PLAN
        self._pixmap_item: Optional[QGraphicsPixmapItem] = None
        self._overlay: list[QGraphicsItem] = []
        self._draft: list[QGraphicsItem] = []
        self._poly: list[tuple[float, float]] = []
        self._press: Optional[QPointF] = None
        self._pan_from: Optional[QPointF] = None
        self._hover_scene = QPointF()
        self._auto_fit = True  # keep the map fitted until the user zooms or pans
        self._step_hits: list[tuple[str, QPointF, int]] = []  # uid, scene point, screen shift
        self._drag_step: Optional[tuple[str, QPointF, bool]] = None  # uid, start, heading mode
        self._fitting = False

    # -- map --------------------------------------------------------------
    def set_map(self, meta: Optional[MapMeta]) -> None:
        self.meta = meta
        self.scene().clear()
        self._overlay.clear()
        self._draft.clear()
        self._pixmap_item = None
        if meta is None:
            return
        pm = QPixmap(meta.image)
        if pm.isNull():
            raise ValueError(f"Cannot read the map image {meta.image}")
        self._pixmap_item = self.scene().addPixmap(pm)
        self._pixmap_item.setZValue(-10)
        margin = max(pm.width(), pm.height()) * 0.1
        self.scene().setSceneRect(QRectF(pm.rect()).adjusted(-margin, -margin, margin, margin))
        self.fit()

    def fit(self) -> None:
        self._auto_fit = True
        if self._pixmap_item is not None:
            self.fitInView(self._pixmap_item, Qt.KeepAspectRatio)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self._auto_fit and not self._fitting:
            self._fitting = True
            try:
                self.fit()
            finally:
                self._fitting = False

    def w2s(self, x: float, y: float) -> QPointF:
        px, py = self.meta.world_to_pixel(x, y)
        return QPointF(px, py)

    def set_mode(self, mode: Mode) -> None:
        self.mode = mode
        self._clear_draft()
        self._poly.clear()
        self.setCursor(Qt.ArrowCursor if mode == Mode.PLAN else Qt.CrossCursor)

    # -- overlay ----------------------------------------------------------
    def draw_overlay(self, rules: RuleSet, steps: list[LeafNode], selected_uid: Optional[str],
                     show_poi_labels: bool = True, mirror_x: Optional[float] = None,
                     times: Optional[dict] = None, live: Optional[dict] = None) -> None:
        """``live``: step uid -> BT status (live view); colours the steps, rings the running one."""
        sc = self.scene()
        for it in self._overlay:
            sc.removeItem(it)
        self._overlay.clear()
        self._step_hits.clear()
        if self.meta is None:
            return
        add = self._overlay.append

        for z in rules.zones:
            col = QColor(z.color)
            fill = QColor(col)
            fill.setAlpha(55)
            if isinstance(z.shape, PolygonShape):
                poly = QPolygonF([self.w2s(x, y) for x, y in z.shape.points])
                item = sc.addPolygon(poly, _cosmetic(col, 2), QBrush(fill))
                anchor = poly.boundingRect().topLeft()
            else:
                c = self.w2s(*z.shape.center)
                r = z.shape.radius / self.meta.resolution
                item = sc.addEllipse(c.x() - r, c.y() - r, 2 * r, 2 * r, _cosmetic(col, 2), QBrush(fill))
                anchor = QPointF(c.x() - r, c.y() - r)
            if z.keep_out:
                item.setBrush(QBrush(col, Qt.BDiagPattern))
            item.setZValue(1)
            item.setToolTip(f"{z.name}{' (keep out)' if z.keep_out else ''}\n"
                            f"Allowed: {', '.join(z.allowed_actions) or '-'}")
            add(item)
            lab = _Label(z.name, anchor.x(), anchor.y(), color=col.darker(150).name(), bold=True,
                         dx=4, dy=2)
            lab.setZValue(2)
            sc.addItem(lab)
            add(lab)

        for p in rules.pois:
            s = self.w2s(p.x, p.y)
            r_px = p.snap_radius / self.meta.resolution
            ring = sc.addEllipse(s.x() - r_px, s.y() - r_px, 2 * r_px, 2 * r_px,
                                 _cosmetic("#f59e0b" if p.note else "#10b981", 1, Qt.DashLine))
            ring.setZValue(3)
            add(ring)
            dot = _Marker(s.x(), s.y(), 3, "#f59e0b" if p.note else "#10b981")
            dot.setZValue(4)
            dot.setToolTip(f"{p.id}  ({p.x:.3f}, {p.y:.3f}) map\n{p.note}".strip())
            sc.addItem(dot)
            add(dot)
            if show_poi_labels:
                lab = _Label(p.id, s.x(), s.y(), color="#064e3b", bold=True, size=7, dx=5, dy=-15)
                lab.setZValue(4)
                sc.addItem(lab)
                add(lab)

        pts = [self.w2s(s.location.x, s.location.y) for s in steps]
        if mirror_x is not None and pts:
            mpts = [self.w2s(2 * mirror_x - s.location.x, s.location.y) for s in steps]
            if len(mpts) > 1:
                path = QPainterPath(mpts[0])
                for q in mpts[1:]:
                    path.lineTo(q)
                line = QGraphicsPathItem(path)
                line.setPen(_cosmetic("#eab308", 2, Qt.DotLine))
                line.setZValue(5)
                sc.addItem(line)
                add(line)
            for st, q in zip(steps, mpts):
                m = _Marker(q.x(), q.y(), 6, "#fde047", "#854d0e")
                m.setZValue(6)
                m.setToolTip(f"yellow side: {st.node_id}")
                sc.addItem(m)
                add(m)
        if len(pts) > 1:
            path = QPainterPath(pts[0])
            for q in pts[1:]:
                path.lineTo(q)
            line = QGraphicsPathItem(path)
            line.setPen(_cosmetic("#e11d48", 2.5, Qt.DashLine))
            line.setZValue(5)
            sc.addItem(line)
            add(line)
        arrow_len = 0.035 * math.hypot(self.meta.width_px, self.meta.height_px)
        stacked: dict[tuple[int, int], int] = {}
        for i, (st, q) in enumerate(zip(steps, pts), start=1):
            sel = st.uid == selected_uid
            if st.location.theta_deg is not None:
                ang = self.meta.world_yaw_to_pixel_angle(math.radians(st.location.theta_deg))
                tip = QPointF(q.x() + arrow_len * math.cos(ang), q.y() + arrow_len * math.sin(ang))
                arrow = sc.addLine(q.x(), q.y(), tip.x(), tip.y(), _cosmetic("#7c3aed", 3))
                arrow.setZValue(6)
                add(arrow)
            # steps on the same spot sit side by side, so each number stays visible
            key = (round(q.x()), round(q.y()))
            k = stacked.get(key, 0)
            stacked[key] = k + 1
            shift = 20 * k
            fill, outline = ("#facc15", "#111") if sel else ("#e11d48", "#fff")
            ls = live.get(st.uid) if live else None
            if ls is not None:
                fill = {1: "#f59e0b", 2: "#16a34a", 3: "#dc2626", 11: "#fcd34d",
                        12: "#16a34a", 13: "#dc2626"}.get(ls, "#6b7280")
                if ls == 1:
                    halo = _Marker(q.x(), q.y(), 19, "#00000000", "#f59e0b")
                    halo.setPen(_cosmetic("#f59e0b", 4))
                    halo.setTransform(QTransform().translate(shift, 0))
                    halo.setZValue(7)
                    sc.addItem(halo)
                    add(halo)
            elif live:
                fill = "#6b7280"  # not reached yet
            m = _Marker(q.x(), q.y(), 11 if sel else 9, fill, outline)
            m.setTransform(QTransform().translate(shift, 0))
            m.setZValue(7)
            tip = f"{i}. {st.node_id}"
            if times and st.uid in times:
                tip += f"\nends at {times[st.uid].end:.1f} s ({times[st.uid].seconds:.1f} s)"
            m.setToolTip(tip + "\nclick: select · drag: move · Shift+drag: heading")
            self._step_hits.append((st.uid, q, shift))
            sc.addItem(m)
            add(m)
            num = _Label(str(i), q.x(), q.y(), color="#111" if sel else "#fff", bold=True,
                         size=8, dx=(-4 if i < 10 else -7) + shift, dy=-7, plate=False)
            num.setZValue(8)
            sc.addItem(num)
            add(num)

    # -- drafts while drawing ---------------------------------------------
    def _clear_draft(self) -> None:
        for it in self._draft:
            self.scene().removeItem(it)
        self._draft.clear()

    def _draw_poly_draft(self, hover: Optional[QPointF] = None) -> None:
        self._clear_draft()
        if not self._poly:
            return
        pts = [QPointF(x, y) for x, y in self._poly] + ([hover] if hover else [])
        path = QPainterPath(pts[0])
        for q in pts[1:]:
            path.lineTo(q)
        item = self.scene().addPath(path, _cosmetic("#22d3ee", 2, Qt.DashLine))
        item.setZValue(20)
        self._draft.append(item)
        for x, y in self._poly:
            d = _Marker(x, y, 4, "#22d3ee")
            d.setZValue(21)
            self.scene().addItem(d)
            self._draft.append(d)

    def _finish_polygon(self) -> None:
        pts = list(self._poly)
        self._poly.clear()
        self._clear_draft()
        if len(pts) >= 3:
            self.polygonDrawn.emit(pts)

    # -- input ------------------------------------------------------------
    def wheelEvent(self, e) -> None:
        f = 1.0015 ** e.angleDelta().y()
        cur = self.transform().m11()
        if 0.01 < cur * f < 200:
            self._auto_fit = False
            at = e.position()
            before = self.mapToScene(at.toPoint())
            self.scale(f, f)
            # scroll so the point under the cursor stays under it
            d = self.mapFromScene(before) - at.toPoint()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + d.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + d.y())

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MiddleButton or (e.button() == Qt.LeftButton and e.modifiers() & Qt.ControlModifier):
            self._pan_from = e.position()
            self._auto_fit = False
            self.setCursor(Qt.ClosedHandCursor)
            return
        if self.meta is None:
            return
        s = self.mapToScene(e.position().toPoint())
        if e.button() == Qt.LeftButton and not self.inside(s) and not (
                self.mode == Mode.PLAN and self.step_at(e.position())):
            self.outsideMap.emit()  # the table is the only place a step, zone or point can go
            return
        if e.button() == Qt.LeftButton:
            if self.mode == Mode.POLYGON:
                self._poly.append((s.x(), s.y()))
                self._draw_poly_draft()
            elif self.mode == Mode.PLAN and (uid := self.step_at(e.position())):
                self._drag_step = (uid, s, bool(e.modifiers() & Qt.ShiftModifier))
            elif self.mode in (Mode.PLAN, Mode.CIRCLE):
                self._press = s
            elif self.mode == Mode.POI:
                self.poiPlaced.emit(s.x(), s.y())
        elif e.button() == Qt.RightButton and self.mode == Mode.POLYGON:
            self._finish_polygon()

    def mouseDoubleClickEvent(self, e) -> None:
        if self.mode == Mode.POLYGON and e.button() == Qt.LeftButton:
            if self._poly:  # the press of the double click already added a vertex
                self._poly.pop()
            self._finish_polygon()
        else:
            super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._pan_from is not None:
            d = e.position() - self._pan_from
            self._pan_from = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        s = self.mapToScene(e.position().toPoint())
        self._hover_scene = s
        self.mouseMoved.emit(s.x(), s.y())
        if self._drag_step is not None:
            uid, p0, heading = self._drag_step
            self._clear_draft()
            it = self.scene().addLine(p0.x(), p0.y(), s.x(), s.y(),
                                      _cosmetic("#7c3aed" if heading else "#e11d48", 3, Qt.DashLine))
            it.setZValue(20)
            self._draft.append(it)
            if not heading:
                ghost = _Marker(s.x(), s.y(), 9, "#fda4af", "#e11d48")
                ghost.setZValue(21)
                self.scene().addItem(ghost)
                self._draft.append(ghost)
            return
        if self.mode == Mode.POLYGON and self._poly:
            self._draw_poly_draft(s)
        elif self._press is not None:
            self._clear_draft()
            if self.mode == Mode.CIRCLE:
                r = math.hypot(s.x() - self._press.x(), s.y() - self._press.y())
                it = self.scene().addEllipse(self._press.x() - r, self._press.y() - r, 2 * r, 2 * r,
                                             _cosmetic("#22d3ee", 2, Qt.DashLine))
            else:
                it = self.scene().addLine(self._press.x(), self._press.y(), s.x(), s.y(),
                                          _cosmetic("#7c3aed", 3))
            it.setZValue(20)
            self._draft.append(it)

    def mouseReleaseEvent(self, e) -> None:
        if self._pan_from is not None:
            self._pan_from = None
            self.set_mode(self.mode)
            return
        if self._drag_step is not None and e.button() == Qt.LeftButton:
            uid, p0, heading = self._drag_step
            self._drag_step = None
            self._clear_draft()
            s = self.mapToScene(e.position().toPoint())
            moved = (self.mapFromScene(s) - self.mapFromScene(p0)).manhattanLength()
            if moved <= 4:
                self.stepClicked.emit(uid)
            elif heading:
                ang_img = math.atan2(s.y() - p0.y(), s.x() - p0.x())
                self.stepHeading.emit(uid, -ang_img + self.meta.origin[2])
            elif not self.inside(s):
                self.outsideMap.emit()
            else:
                self.stepMoved.emit(uid, s.x(), s.y())
            return
        if self._press is None or e.button() != Qt.LeftButton:
            return
        s = self.mapToScene(e.position().toPoint())
        p0, self._press = self._press, None
        self._clear_draft()
        drag_px = (self.mapFromScene(s) - self.mapFromScene(p0)).manhattanLength()
        if self.mode == Mode.CIRCLE:
            r = math.hypot(s.x() - p0.x(), s.y() - p0.y())
            if drag_px > 4:
                self.circleDrawn.emit(p0.x(), p0.y(), r)
        elif self.mode == Mode.PLAN:
            heading = None
            if drag_px > DRAG_HEADING_PX:
                ang_img = math.atan2(s.y() - p0.y(), s.x() - p0.x())
                heading = -ang_img + self.meta.origin[2]
            self.planClicked.emit(p0.x(), p0.y(), heading, e.globalPosition().toPoint())

    def inside(self, s: QPointF) -> bool:
        """Is a scene point on the map picture?"""
        return self._pixmap_item is not None and self._pixmap_item.boundingRect().contains(s)

    def step_at(self, view_pos) -> Optional[str]:
        """The step marker under a view position (last drawn wins)."""
        for uid, q, shift in reversed(self._step_hits):
            v = self.mapFromScene(q)
            if math.hypot(v.x() + shift - view_pos.x(), v.y() - view_pos.y()) <= 11:
                return uid
        return None

    def keyPressEvent(self, e) -> None:
        if self.mode == Mode.POLYGON and e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._finish_polygon()
        elif e.key() == Qt.Key_Escape:
            self.set_mode(self.mode)
        elif e.key() == Qt.Key_F:
            self.fit()
        else:
            super().keyPressEvent(e)
