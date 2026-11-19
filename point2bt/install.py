"""Put Point2BT in the app menu (and build the BT.CPP checker).

    python -m point2bt.install            # app-menu entry + icon + ~/.local/bin/point2bt
    python -m point2bt.install --remove   # take them away again
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ASSET = Path(__file__).parent / "assets" / "point2bt.svg"
DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
DESKTOP = DATA / "applications" / "point2bt.desktop"
ICON = DATA / "icons/hicolor/scalable/apps/point2bt.svg"
BIN = Path.home() / ".local/bin/point2bt"


def launcher() -> Path:
    """The ``point2bt`` script of this Python (the venv)."""
    exe = Path(sys.executable).with_name("point2bt")
    if not exe.exists():
        raise FileNotFoundError(f"{exe} missing: run `pip install -e .` in this venv first")
    return exe


def desktop_entry(exe: Path) -> str:
    return f"""[Desktop Entry]
Type=Application
Name=Point2BT
GenericName=Behavior tree planner
Comment=Plan the match on the table and export a BehaviorTree.CPP tree
Exec={exe} %f
Icon=point2bt
Terminal=false
Categories=Development;Robotics;
StartupWMClass=point2bt
"""


def install(build: bool = True) -> list[str]:
    done = []
    exe = launcher()
    DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    DESKTOP.write_text(desktop_entry(exe))
    done.append(f"app-menu entry {DESKTOP}")
    ICON.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ASSET, ICON)
    done.append(f"icon {ICON}")
    BIN.parent.mkdir(parents=True, exist_ok=True)
    if BIN.is_symlink() or not BIN.exists():
        if BIN.is_symlink():
            BIN.unlink()
        BIN.symlink_to(exe)
        done.append(f"command {BIN} (if ~/.local/bin is on PATH)")
    if build:
        from .btcpp_check import build_checker, find_prefix
        try:
            done.append(f"BT.CPP checker {build_checker()}" if find_prefix()
                        else "BT.CPP 4 not found: dry run and pre-flight checks stay off")
        except Exception as e:  # noqa: BLE001
            done.append(f"BT.CPP checker not built: {e}")
    return done


def remove() -> list[str]:
    done = []
    for p in (DESKTOP, ICON):
        if p.exists():
            p.unlink()
            done.append(f"removed {p}")
    if BIN.is_symlink():
        BIN.unlink()
        done.append(f"removed {BIN}")
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--no-build", action="store_true", help="skip building the BT.CPP checker")
    a = ap.parse_args(argv)
    for line in (remove() if a.remove else install(not a.no_build)):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
