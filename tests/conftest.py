import os
from pathlib import Path

import pytest
from PIL import Image

from point2bt.core.palette import Palette

ROOT = Path(__file__).resolve().parent.parent
GENERIC = ROOT / "examples" / "generic"
EUROBOT_WS = Path(os.environ.get(
    "EUROBOT_WS", ROOT.parent / "Eurobot_Main_Robot_2027")).resolve()
EUROBOT_BT = EUROBOT_WS / "ros_ws/src/custom_btcpp/behavior_trees"

EUROBOT_PROFILE = EUROBOT_WS / "ros_ws/src/custom_btcpp/config/point2bt.yaml"

needs_eurobot = pytest.mark.skipif(not EUROBOT_BT.is_dir() or not EUROBOT_PROFILE.is_file(),
                                   reason=f"Eurobot workspace not found at {EUROBOT_WS}")


@pytest.fixture
def palette() -> Palette:
    pal = Palette.with_builtins()
    pal.merge(Palette.load(GENERIC / "palette.json"))
    return pal


@pytest.fixture
def map_yaml(tmp_path) -> Path:
    """A 200 x 100 px map, 5 cm/px, origin (-1, -2)."""
    Image.new("L", (200, 100), 255).save(tmp_path / "map.pgm")
    (tmp_path / "map.yaml").write_text(
        "image: map.pgm\nresolution: 0.05\norigin: [-1.0, -2.0, 0.0]\n"
        "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\n")
    return tmp_path / "map.yaml"
