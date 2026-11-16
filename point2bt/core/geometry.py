"""Map metadata (ROS map_server YAML) and pixel <-> world conversion."""
from __future__ import annotations

import math
from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class MapMeta(BaseModel):
    """ROS map_server metadata plus the image size.

    World frame = the ROS ``map`` frame, metres. Pixel frame = image pixels,
    origin at the top-left corner, ``py`` pointing down. Pixel coordinates are
    continuous: pixel (0, 0) covers [0, 1) x [0, 1).
    """

    image: str = Field(description="Image path, relative to the YAML file or absolute")
    resolution: float = Field(gt=0, description="Metres per pixel")
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    width_px: int = Field(gt=0)
    height_px: int = Field(gt=0)
    negate: int = 0
    occupied_thresh: float = 0.65
    free_thresh: float = 0.25

    # -- conversion -------------------------------------------------------
    def pixel_to_world(self, px: float, py: float) -> tuple[float, float]:
        ox, oy, yaw = self.origin
        lx = px * self.resolution
        ly = (self.height_px - py) * self.resolution
        c, s = math.cos(yaw), math.sin(yaw)
        return ox + c * lx - s * ly, oy + s * lx + c * ly

    def world_to_pixel(self, x: float, y: float) -> tuple[float, float]:
        ox, oy, yaw = self.origin
        dx, dy = x - ox, y - oy
        c, s = math.cos(yaw), math.sin(yaw)
        lx = c * dx + s * dy
        ly = -s * dx + c * dy
        return lx / self.resolution, self.height_px - ly / self.resolution

    def world_yaw_to_pixel_angle(self, yaw_rad: float) -> float:
        """Heading in the world frame -> angle in the image (radians, y down)."""
        return -(yaw_rad - self.origin[2])

    def world_bounds(self) -> tuple[float, float, float, float]:
        corners = [self.pixel_to_world(px, py)
                   for px in (0, self.width_px) for py in (0, self.height_px)]
        xs, ys = zip(*corners)
        return min(xs), min(ys), max(xs), max(ys)

    # -- loading ----------------------------------------------------------
    @classmethod
    def from_yaml(cls, yaml_path: str | Path) -> "MapMeta":
        yaml_path = Path(yaml_path)
        data = yaml.safe_load(yaml_path.read_text())
        image = Path(data["image"])
        if not image.is_absolute():
            image = (yaml_path.parent / image).resolve()
        w, h = image_size(image)
        origin = tuple(float(v) for v in data.get("origin", (0, 0, 0)))
        if len(origin) == 2:
            origin = (*origin, 0.0)
        return cls(
            image=str(image), resolution=float(data["resolution"]), origin=origin,
            width_px=w, height_px=h, negate=int(data.get("negate", 0)),
            occupied_thresh=float(data.get("occupied_thresh", 0.65)),
            free_thresh=float(data.get("free_thresh", 0.25)),
        )

    @classmethod
    def from_image(cls, image_path: str | Path, resolution: float = 0.05,
                   origin: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> "MapMeta":
        """An image without YAML: the caller supplies resolution and origin."""
        image_path = Path(image_path).resolve()
        w, h = image_size(image_path)
        return cls(image=str(image_path), resolution=resolution, origin=origin,
                   width_px=w, height_px=h)


def image_size(path: Path) -> tuple[int, int]:
    """Width and height of a PNG/JPG/PGM, read from the header only."""
    from PIL import Image  # Pillow reads PGM too; imported lazily

    with Image.open(path) as im:
        return im.size
