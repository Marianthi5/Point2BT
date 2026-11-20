"""Map view: zoom keeps the point under the cursor, clicks off the picture do nothing."""
import os
import tempfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["POINT2BT_SETTINGS"] = os.path.join(tempfile.mkdtemp(), "settings.ini")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent, QWheelEvent  # noqa: E402

from point2bt.core.geometry import MapMeta  # noqa: E402
from point2bt.ui.map_view import MapView  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _view(app, map_yaml):
    v = MapView()
    v.resize(800, 500)
    v.show()
    v.set_map(MapMeta.from_yaml(map_yaml))
    app.processEvents()
    return v


def _wheel(v, pos, dy=240):
    e = QWheelEvent(QPointF(pos), QPointF(v.mapToGlobal(pos)), QPoint(), QPoint(0, dy),
                    Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    v.wheelEvent(e)


@pytest.mark.parametrize("where", [(150, 120), (650, 380), (400, 250)])
def test_zoom_keeps_the_point_under_the_cursor(app, map_yaml, where):
    v = _view(app, map_yaml)
    pos = QPoint(*where)
    before = v.mapToScene(pos)
    for _ in range(4):
        _wheel(v, pos)
    after = v.mapToScene(pos)
    assert v.transform().m11() > 2.5  # it really zoomed
    assert abs(after.x() - before.x()) < 2 and abs(after.y() - before.y()) < 2


def _click(v, pos):
    for kind in (QMouseEvent.MouseButtonPress, QMouseEvent.MouseButtonRelease):
        e = QMouseEvent(kind, QPointF(pos), QPointF(v.mapToGlobal(pos)), Qt.LeftButton,
                        Qt.LeftButton if kind == QMouseEvent.MouseButtonPress else Qt.NoButton, Qt.NoModifier)
        (v.mousePressEvent if kind == QMouseEvent.MouseButtonPress else v.mouseReleaseEvent)(e)


def test_clicks_off_the_picture_place_nothing(app, map_yaml):
    v = _view(app, map_yaml)
    clicks, outside = [], []
    v.planClicked.connect(lambda *a: clicks.append(a))
    v.outsideMap.connect(lambda: outside.append(1))
    inside = v.mapFromScene(QPointF(100, 50))
    off = v.mapFromScene(QPointF(-10, 50))  # in the dark margin left of the picture
    _click(v, off)
    assert clicks == [] and outside == [1]
    _click(v, inside)
    assert len(clicks) == 1
