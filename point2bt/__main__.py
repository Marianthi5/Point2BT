"""``python -m point2bt [project.point2bt.json]``"""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="point2bt", description=__doc__)
    ap.add_argument("project", nargs="?", help="a .point2bt.json project to open")
    args = ap.parse_args(argv)

    from PySide6.QtWidgets import QApplication

    from .core.project import Project
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Point2BT")
    app.setStyle("Fusion")
    win = MainWindow(Project.load(args.project) if args.project else None)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
