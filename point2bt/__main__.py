"""``python -m point2bt [project.point2bt.json]``"""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="point2bt", description=__doc__)
    ap.add_argument("project", nargs="?",
                    help="a .point2bt.json project (default: the last one, else a new Eurobot project)")
    args = ap.parse_args(argv)

    from PySide6.QtWidgets import QApplication

    from .ui.main_window import MainWindow, startup
    from .ui.style import apply_theme, settings

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Point2BT")
    app.setOrganizationName("Point2BT")
    apply_theme(app, settings().value("theme", "system"))
    win = MainWindow()
    win.show()
    startup(win, args.project)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
