"""Check an exported tree with the real BehaviorTree.CPP 4 (tools/btcpp_check).

    python -m point2bt.btcpp_check project.point2bt.json [--tick]

Builds the checker on first use (needs CMake and BT.CPP, e.g. /opt/ros/jazzy).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from .core.palette import NodeType, Palette

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "tools" / "btcpp_check"
BUILD = SRC / "build"
BINARY = BUILD / "btcpp_check"
PREFIXES = [os.environ.get("BTCPP_PREFIX", ""), "/opt/ros/jazzy", "/usr/local", "/usr"]


def find_prefix() -> Optional[str]:
    for p in PREFIXES:
        if p and (Path(p) / "share" / "behaviortree_cpp" / "cmake").is_dir():
            return p
    return None


def needs_build() -> bool:
    """True if the next check first compiles the checker (half a minute, once)."""
    return not (BINARY.exists() and BINARY.stat().st_mtime >= (SRC / "btcpp_check.cpp").stat().st_mtime) \
        and find_prefix() is not None


def build_checker() -> Optional[Path]:
    """Path to the checker binary, building it if needed; None if BT.CPP is missing."""
    if BINARY.exists() and BINARY.stat().st_mtime >= (SRC / "btcpp_check.cpp").stat().st_mtime:
        return BINARY
    prefix = find_prefix()
    if prefix is None or shutil.which("cmake") is None:
        return None
    subprocess.run(["cmake", "-S", str(SRC), "-B", str(BUILD), f"-DCMAKE_PREFIX_PATH={prefix}"],
                   check=True, capture_output=True)
    subprocess.run(["cmake", "--build", str(BUILD), "-j4"], check=True, capture_output=True)
    return BINARY


def stub_list(palette: Palette) -> str:
    """The node list for the checker: every custom Action and Condition with its ports."""
    tag = {"input": "i", "output": "o", "inout": "b"}
    lines = []
    for m in palette.custom():
        if m.type not in (NodeType.ACTION, NodeType.CONDITION):
            continue
        ports = " ".join(f"{tag[p.direction]}:{p.name}" for p in m.ports)
        lines.append(f"{m.type.value} {m.id} {ports}".rstrip())
    return "\n".join(lines) + "\n"


def check(xml: Path, tree_id: str, palette: Palette, libs: list[Path] = (),
          tick: bool = False, timeout: int = 60) -> tuple[bool, str]:
    """Load ``xml`` (and ``libs``) with BT.CPP. Returns (ok, checker output)."""
    binary = build_checker()
    if binary is None:
        raise FileNotFoundError("BT.CPP 4 or CMake not found; set BTCPP_PREFIX")
    env = dict(os.environ)
    prefix = find_prefix()
    env["LD_LIBRARY_PATH"] = f"{prefix}/lib:{env.get('LD_LIBRARY_PATH', '')}"
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(stub_list(palette))
        models = f.name
    try:
        cmd = [str(binary), "--models", models, "--xml", str(xml), "--tree", tree_id]
        for lib in libs:
            cmd += ["--lib", str(lib)]
        if tick:
            cmd.append("--tick")
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
        out = (r.stdout + r.stderr).strip()
        return r.returncode == 0, out
    finally:
        os.unlink(models)


def main(argv: list[str] | None = None) -> int:
    from .core.compiler import compile_mission
    from .core.project import Project

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project")
    ap.add_argument("--tick", action="store_true", help="also tick the tree once with stub nodes")
    args = ap.parse_args(argv)
    proj = Project.load(args.project)
    pal = proj.build_palette()
    res = compile_mission(proj.mission, pal, models=proj.export.models, rules=proj.rules)
    for d in res.diagnostics:
        print(f"{d.level}: {d.message}")
    with tempfile.TemporaryDirectory() as td:
        xml = Path(td) / f"{proj.mission.tree_id}.xml"
        xml.write_text(res.xml)
        ok, out = check(xml, proj.mission.tree_id, pal,
                        [proj.resolve(p) for p in proj.export.library_files], args.tick)
    print(out)
    return 0 if ok else 1


def preflight(xml_text: str, tree_id: str, palette: Palette, libs: list[Path],
              timeout: int = 60) -> tuple[Optional[bool], str]:
    """Load and tick the tree once with stand-in nodes (Scripts and _skipIf run for real).

    Returns (True, out) if BT.CPP is happy, (False, out) if it throws, (None, why) if
    the check could not run (no BT.CPP, or the tick did not end in time).
    """
    try:
        if build_checker() is None:
            return None, "BT.CPP 4 / CMake not found, the check was skipped"
    except subprocess.CalledProcessError as e:
        return None, f"could not build the checker: {e}"
    with tempfile.TemporaryDirectory() as td:
        xml = Path(td) / "preflight.xml"
        xml.write_text(xml_text)
        try:
            return check(xml, tree_id, palette, list(libs), tick=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return None, f"the stand-in tick did not end within {timeout} s (long Delays?), check skipped"


if __name__ == "__main__":
    sys.exit(main())
