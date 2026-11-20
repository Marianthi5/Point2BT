"""Screenshots for docs/USER_GUIDE.md (needs the Eurobot workspace).

    QT_QPA_PLATFORM=offscreen .venv/bin/python docs/make_screenshots.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["POINT2BT_SETTINGS"] = str(Path(tempfile.mkdtemp()) / "settings.ini")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

OUT = Path(__file__).parent / "guide"


def spin(app, sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        app.processEvents()
        time.sleep(0.02)


def main() -> int:
    app = QApplication(sys.argv[:1])
    from point2bt.ui.main_window import MainWindow
    from point2bt.ui.start import StartScreen
    from point2bt.ui.style import apply_theme, settings
    apply_theme(app, "light")
    from point2bt.core.workspace import find_profiles, search_roots
    profiles = find_profiles(search_roots())
    if not profiles:
        print("No workspace profile (point2bt.yaml) found")
        return 1
    OUT.mkdir(exist_ok=True)
    for name in ("warning", "question", "information"):  # never block on a dialog
        setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.No))

    s = StartScreen(["/home/team/strategies/B1_center.point2bt.json",
                     "/home/team/strategies/defensive.point2bt.json"], profiles)
    s.show()
    spin(app, 0.3)
    s.grab().save(str(OUT / "start.png"))
    s.close()
    s.deleteLater()

    w = MainWindow()
    w.resize(1500, 900)
    w.show()
    w.new_strategy(profiles[0], ask=False)
    w.project._path = Path(tempfile.mkdtemp()) / "guide.point2bt.json"
    spin(app, 0.3)
    poi = w.project.rules.poi
    for block, pid in [("Pick material", "M6"), ("Drop material", "W3"),
                       ("Pick material", "M2"), ("Drop material", "T1")]:
        p = poi(pid)
        w.add_block(block, w.context_at(p.x, p.y))
    w.mission_tabs.setCurrentIndex(0)
    w.select(None)
    w.refresh()
    spin(app, 0.3)

    # the click menu at M1, drawn into the window shot
    p = poi("M1")
    menu = w.click_menu(p.x, p.y)
    pos = w.map.mapTo(w, w.map.mapFromScene(w.map.w2s(p.x, p.y)))
    shot = w.grab()
    menu.adjustSize()
    painter = QPainter(shot)
    painter.drawPixmap(pos + QPoint(8, 8), menu.grab())
    painter.end()
    shot.save(str(OUT / "click_menu.png"))
    w.grab().save(str(OUT / "steps.png"))

    # a problem with a fix button
    mv = w.add_step_at(w.context_at(-1.5, 1.6), "MoveAction", 90.0)
    w._set_port(mv.uid, "speed", "fast")
    w.problems.setCurrentRow(0)
    spin(app, 0.2)
    w.mission_dock.grab().save(str(OUT / "problems.png"))
    w.fix_problem(w.problems.currentItem())

    # advanced ports hidden in the inspector
    w.select(w.project.mission.spatial_steps()[0].uid)
    spin(app, 0.2)
    w.mission_dock.grab().save(str(OUT / "inspector.png"))

    # rules tab
    w.rules_dock.raise_()
    spin(app, 0.2)
    w.rules_dock.grab().save(str(OUT / "rules.png"))
    w.mission_dock.raise_()

    # a dry run, caught half way
    settings().setValue("dry_speed", 5)
    w.select(None)
    if w.dry_run():
        t0 = time.time()
        while time.time() - t0 < 30 and len([s for s in w.live_status.values() if s in (2, 12)]) < 12:
            spin(app, 0.05)
        w.grab().save(str(OUT / "dry_run.png"))
        w.stop_live()
    w._dirty = False
    w.close()
    w.deleteLater()
    app.processEvents()
    print("\n".join(sorted(str(p) for p in OUT.glob("*.png"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
