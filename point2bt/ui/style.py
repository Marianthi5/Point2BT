"""Themes, settings and the small drawn icons of the toolbar."""
from __future__ import annotations

import os

from PySide6.QtCore import QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication

THEMES = ("system", "light", "dark")


def settings() -> QSettings:
    """App settings; ``POINT2BT_SETTINGS`` points them at a file (used by the tests)."""
    path = os.environ.get("POINT2BT_SETTINGS")
    if path:
        return QSettings(path, QSettings.IniFormat)
    return QSettings("Point2BT", "Point2BT")


def apply_theme(app: QApplication, theme: str) -> None:
    app.setStyle("Fusion")
    if theme == "dark":
        p = QPalette()
        base, alt, text, mid = QColor("#1e1f22"), QColor("#2b2d31"), QColor("#e6e6e6"), QColor("#3a3c42")
        for role, c in [(QPalette.Window, alt), (QPalette.WindowText, text), (QPalette.Base, base),
                        (QPalette.AlternateBase, alt), (QPalette.ToolTipBase, alt), (QPalette.ToolTipText, text),
                        (QPalette.Text, text), (QPalette.Button, mid), (QPalette.ButtonText, text),
                        (QPalette.BrightText, QColor("#ff6b6b")), (QPalette.Highlight, QColor("#3b82f6")),
                        (QPalette.HighlightedText, QColor("#ffffff")), (QPalette.Link, QColor("#60a5fa")),
                        (QPalette.PlaceholderText, QColor("#8b8d93"))]:
            p.setColor(role, c)
        p.setColor(QPalette.Disabled, QPalette.Text, QColor("#7a7c82"))
        p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#7a7c82"))
        p.setColor(QPalette.Disabled, QPalette.WindowText, QColor("#7a7c82"))
        app.setPalette(p)
    elif theme == "light":
        app.setPalette(app.style().standardPalette())
    else:
        app.setPalette(QPalette())


def is_dark() -> bool:
    app = QApplication.instance()
    return app is not None and app.palette().color(QPalette.Window).lightness() < 128


def icon(name: str) -> QIcon:
    """Simple line icons drawn with the current text colour."""
    size = 32
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    fg = QApplication.palette().color(QPalette.WindowText) if QApplication.instance() else QColor("#222")
    accent = QColor("#3b82f6")
    pen = QPen(fg, 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    r = QRectF(5, 5, 22, 22)
    if name == "plan":
        path = QPainterPath(QPointF(6, 26))
        path.lineTo(14, 14)
        path.lineTo(20, 20)
        path.lineTo(27, 7)
        p.drawPath(path)
        p.setBrush(accent)
        for x, y in [(6, 26), (14, 14), (20, 20), (27, 7)]:
            p.drawEllipse(QPointF(x, y), 2.6, 2.6)
    elif name == "polygon":
        p.setBrush(QColor(59, 130, 246, 70))
        p.drawPolygon(QPolygonF([QPointF(6, 24), QPointF(10, 7), QPointF(25, 9), QPointF(27, 22), QPointF(15, 27)]))
    elif name == "circle":
        p.setBrush(QColor(59, 130, 246, 70))
        p.drawEllipse(r)
        p.drawPoint(QPointF(16, 16))
    elif name == "poi":
        path = QPainterPath(QPointF(16, 28))
        path.cubicTo(5, 17, 6, 5, 16, 5)
        path.cubicTo(26, 5, 27, 17, 16, 28)
        p.setBrush(QColor(16, 185, 129, 90))
        p.drawPath(path)
        p.drawEllipse(QPointF(16, 13), 3.5, 3.5)
    elif name == "fit":
        for (x, y, dx, dy) in [(5, 5, 1, 1), (27, 5, -1, 1), (5, 27, 1, -1), (27, 27, -1, -1)]:
            p.drawLine(QPointF(x, y), QPointF(x + 7 * dx, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + 7 * dy))
    elif name == "export":
        p.drawLine(QPointF(16, 5), QPointF(16, 20))
        p.drawLine(QPointF(10, 14), QPointF(16, 20))
        p.drawLine(QPointF(22, 14), QPointF(16, 20))
        p.drawLine(QPointF(6, 22), QPointF(6, 27))
        p.drawLine(QPointF(6, 27), QPointF(26, 27))
        p.drawLine(QPointF(26, 27), QPointF(26, 22))
    elif name == "tree":
        p.setBrush(accent)
        for x, y in [(16, 7), (9, 24), (23, 24)]:
            p.drawRect(QRectF(x - 4, y - 3, 8, 6))
        p.drawLine(QPointF(16, 10), QPointF(16, 16))
        p.drawLine(QPointF(9, 16), QPointF(23, 16))
        p.drawLine(QPointF(9, 16), QPointF(9, 21))
        p.drawLine(QPointF(23, 16), QPointF(23, 21))
    elif name == "play":
        p.setBrush(QColor("#16a34a"))
        p.setPen(QPen(QColor("#16a34a"), 2))
        p.drawPolygon(QPolygonF([QPointF(9, 6), QPointF(26, 16), QPointF(9, 26)]))
    elif name == "mirror":
        p.setPen(QPen(fg, 2, Qt.DashLine))
        p.drawLine(QPointF(16, 4), QPointF(16, 28))
        p.setPen(pen)
        p.setBrush(QColor("#2563eb"))
        p.drawPolygon(QPolygonF([QPointF(13, 10), QPointF(5, 16), QPointF(13, 22)]))
        p.setBrush(QColor("#eab308"))
        p.drawPolygon(QPolygonF([QPointF(19, 10), QPointF(27, 16), QPointF(19, 22)]))
    elif name == "dry":
        p.setPen(QPen(QColor("#16a34a"), 2.2, Qt.DashLine))
        p.drawPolygon(QPolygonF([QPointF(9, 6), QPointF(26, 16), QPointF(9, 26)]))
    elif name == "live":
        p.setBrush(QColor("#f59e0b"))
        p.setPen(QPen(QColor("#f59e0b"), 2))
        p.drawEllipse(QPointF(16, 16), 3.5, 3.5)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(fg, 2.4, Qt.SolidLine, Qt.RoundCap))
        for rad in (8, 13):
            box = QRectF(16 - rad, 16 - rad, 2 * rad, 2 * rad)
            p.drawArc(box, 35 * 16, 110 * 16)
            p.drawArc(box, 215 * 16, 110 * 16)
    elif name == "undo":
        path = QPainterPath(QPointF(9, 13))
        path.arcTo(QRectF(9, 8, 18, 16), 90 + 90, -270)
        p.drawPath(path)
        p.drawLine(QPointF(9, 13), QPointF(5, 9))
        p.drawLine(QPointF(9, 13), QPointF(13, 10))
    else:
        p.drawEllipse(r)
    p.end()
    return QIcon(pm)
