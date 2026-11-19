"""The ``.point2bt.json`` project file. Paths in it are relative to the file."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .bindings import BindingConfig
from .blocks import Block
from .compiler import CompileResult, ftproj_json
from .geometry import MapMeta
from .mission import Mission
from .palette import Palette
from .timing import TimingConfig
from .zones import RuleSet

PROJECT_SUFFIX = ".point2bt.json"


class ExportSettings(BaseModel):
    xml_path: str = Field("", description="Where the tree XML goes")
    models: Literal["used", "all", "none"] = "used"
    write_ftproj: bool = True
    library_files: list[str] = Field(
        default_factory=list, description="SubTree libraries the tree needs (go in the .ftproj)")
    model_files: list[str] = Field(
        default_factory=list, description="TreeNodesModel files (go in the .ftproj)")


class Project(BaseModel):
    format: Literal["point2bt"] = "point2bt"
    version: int = 1
    name: str = "Untitled"
    map_yaml: str = Field("", description="ROS map_server YAML")
    map: Optional[MapMeta] = Field(None, description="Used when there is no YAML")
    palette_files: list[str] = Field(default_factory=list)
    rules: RuleSet = Field(default_factory=RuleSet)
    bindings: BindingConfig = Field(default_factory=BindingConfig)
    mission: Mission = Field(default_factory=Mission)
    export: ExportSettings = Field(default_factory=ExportSettings)
    show_table_frame: bool = Field(
        False, description="Also show Eurobot table coordinates (x_table = -x_map)")
    blocks: list[Block] = Field(default_factory=list)
    timing: TimingConfig = Field(default_factory=TimingConfig)
    rules_file: str = Field(
        "", description="YAML with the click rules (point2bt.yaml in the robot repo); read on open and on change")
    mirror_x: Optional[float] = Field(
        None, description="Mirror line x (map frame) for the other-team preview; Eurobot: -1.5")

    # set on load/save, not stored
    _path: Optional[Path] = None

    @property
    def path(self) -> Optional[Path]:
        return self._path

    @property
    def base_dir(self) -> Path:
        return self._path.parent if self._path else Path.cwd()

    def resolve(self, p: str) -> Path:
        q = Path(os.path.expanduser(p))
        return q if q.is_absolute() else (self.base_dir / q).resolve()

    def relative(self, p: str | Path) -> str:
        p = Path(p).resolve()
        try:
            return os.path.relpath(p, self.base_dir.resolve())
        except ValueError:  # other drive on Windows
            return str(p)

    # -- derived ----------------------------------------------------------
    def load_map(self) -> Optional[MapMeta]:
        if self.map_yaml:
            return MapMeta.from_yaml(self.resolve(self.map_yaml))
        if self.map is not None:
            m = self.map.model_copy()
            m.image = str(self.resolve(m.image))
            return m
        return None

    def build_palette(self) -> Palette:
        pal = Palette.with_builtins()
        for f in self.palette_files:
            pal.merge(Palette.load(self.resolve(f)))
        return pal

    # -- io ---------------------------------------------------------------
    @classmethod
    def load(cls, path: str | Path) -> "Project":
        path = Path(path).resolve()
        proj = cls.model_validate_json(path.read_text())
        proj._path = path
        return proj

    def save(self, path: Optional[str | Path] = None) -> Path:
        if path is not None:
            new = Path(path).resolve()
            if self._path and new.parent != self._path.parent:
                self._rebase(new.parent)
            self._path = new
        if self._path is None:
            raise ValueError("No path to save to")
        self._relativize()
        self._path.write_text(self.model_dump_json(indent=2) + "\n")
        return self._path

    def _relativize(self) -> None:
        """Absolute paths (a new project) become relative to the project file."""
        def rel(p: str) -> str:
            if p and os.path.isabs(p):
                try:
                    return os.path.relpath(p, self.base_dir)
                except ValueError:
                    return p
            return p
        self.map_yaml = rel(self.map_yaml)
        self.rules_file = rel(self.rules_file)
        if self.map is not None:
            self.map.image = rel(self.map.image)
        self.palette_files = [rel(p) for p in self.palette_files]
        self.export.xml_path = rel(self.export.xml_path)
        self.export.library_files = [rel(p) for p in self.export.library_files]
        self.export.model_files = [rel(p) for p in self.export.model_files]

    def _rebase(self, new_dir: Path) -> None:
        """Keep relative paths pointing at the same files after Save As."""
        fix = lambda p: os.path.relpath(self.resolve(p), new_dir) if p else p  # noqa: E731
        self.map_yaml = fix(self.map_yaml)
        self.rules_file = fix(self.rules_file)
        if self.map is not None:
            self.map.image = fix(self.map.image)
        self.palette_files = [fix(p) for p in self.palette_files]
        self.export.xml_path = fix(self.export.xml_path)
        self.export.library_files = [fix(p) for p in self.export.library_files]
        self.export.model_files = [fix(p) for p in self.export.model_files]


def write_export(project: Project, res: CompileResult) -> list[Path]:
    """Write the XML (and the .ftproj next to it). Returns the written paths."""
    xml_path = project.resolve(project.export.xml_path)
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    xml_path.write_text(res.xml)
    out = [xml_path]
    if project.export.write_ftproj:
        ft = xml_path.with_suffix(".ftproj")
        ft.write_text(ftproj_json(
            xml_path.stem, ft, xml_path,
            [project.resolve(p) for p in project.export.library_files],
            [project.resolve(p) for p in project.export.model_files]))
        out.append(ft)
    return out
