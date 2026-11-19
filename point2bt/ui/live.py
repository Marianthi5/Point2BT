"""The live-view worker thread and the dry-run process."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from ..core.live import LiveClient, LiveError, LiveTree
from .launchers import CACHE

POLL_S = 0.1


class LiveWorker(QThread):
    """Polls a Groot2 publisher; reconnects on its own when the executor restarts."""

    treeChanged = Signal(object)    # LiveTree
    statusChanged = Signal(object)  # {live uid: status}
    stateChanged = Signal(str)      # human-readable connection state

    def __init__(self, host: str, port: int, parent=None):
        super().__init__(parent)
        self.host, self.port = host, port
        self._stop = False

    def stop(self) -> None:
        self._stop = True
        self.wait(3000)

    def run(self) -> None:
        try:
            client = LiveClient(self.host, self.port, timeout_ms=800)
        except Exception as e:  # noqa: BLE001  (pyzmq missing, bad host)
            self.stateChanged.emit(f"cannot connect: {e}")
            return
        uuid: Optional[bytes] = None
        last: Optional[dict] = None
        waiting = False
        try:
            while not self._stop:
                try:
                    if uuid is None:
                        tree: LiveTree = client.full_tree()
                        uuid = tree.uuid
                        self.treeChanged.emit(tree)
                        self.stateChanged.emit(f"connected to {self.host}:{self.port}, tree {tree.main_tree}")
                        waiting = False
                    tree_uuid, st = client.status()
                    if tree_uuid != uuid:  # a new tree was loaded
                        uuid = None
                        continue
                    if st != last:
                        last = st
                        self.statusChanged.emit(st)
                except LiveError:
                    if not waiting:
                        self.stateChanged.emit(f"waiting for a tree on {self.host}:{self.port}…")
                        waiting = True
                    uuid = None
                    time.sleep(0.5)
                    continue
                time.sleep(POLL_S)
        finally:
            client.close()


class DryRun:
    """The checker binary running the tree with timed stand-ins and a publisher."""

    def __init__(self):
        self.proc: Optional[subprocess.Popen] = None
        self.log = CACHE / "dryrun.log"

    def start(self, xml_text: str, tree_id: str, stubs: str, libs: list[Path], port: int) -> None:
        from ..btcpp_check import build_checker, find_prefix
        self.stop()
        binary = build_checker()
        if binary is None:
            raise FileNotFoundError("BT.CPP 4 or CMake not found")
        CACHE.mkdir(parents=True, exist_ok=True)
        xml, models = CACHE / "dryrun.xml", CACHE / "dryrun_nodes.txt"
        xml.write_text(xml_text)
        models.write_text(stubs)
        cmd = [str(binary), "--models", str(models), "--xml", str(xml), "--tree", tree_id,
               "--serve", str(port), "--hold-ms", "600000"]
        for lib in libs:
            cmd += ["--lib", str(lib)]
        env = dict(os.environ)
        env["LD_LIBRARY_PATH"] = f"{find_prefix()}/lib:{env.get('LD_LIBRARY_PATH', '')}"
        self.proc = subprocess.Popen(cmd, stdout=self.log.open("w"), stderr=subprocess.STDOUT,
                                     env=env, start_new_session=True)

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def output(self) -> str:
        try:
            return self.log.read_text()
        except OSError:
            return ""

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()  # our own child, by its handle
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
