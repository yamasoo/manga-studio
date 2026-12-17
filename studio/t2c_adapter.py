"""將統一 comic.json 專案資料夾適配為 modules.t2c.project.Project 介面。

canonical 位置（寫入一律寫這裡）：
- comic.json -> self.config（另併入既有 project.yaml 的 t2c 設定）
- source/novel/chNNN.txt／.md -> 原著
- create/{scenes,plan,script,storyboard}/ -> 各階段輸出
- bible/{characters,locations}/ -> self.characters / self.locations

舊書（統一專案以前由相容層寫在根目錄 source/、plan/ 的檔案）仍可讀：讀取時先找 canonical，
找不到才退回根目錄舊檔。不搬檔、不做轉換。
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from modules.t2c import project as t2c_project
from modules.t2c import styles
from studio import project as studio_project


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


class UnifiedT2CProject(t2c_project.Project):
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        meta = studio_project.read_meta(self.root)
        yml = _read_yaml(self.root / "project.yaml")
        cfg = dict(yml)
        cfg["title"] = meta.get("title") or cfg.get("title") or self.root.name
        cfg["reading"] = meta.get("reading") or cfg.get("reading") or "rtl"
        if str(meta.get("comfy_profile") or "").strip():
            cfg["comfy_profile"] = str(meta["comfy_profile"]).strip()
        if meta.get("layout"):
            cfg["layout"] = meta["layout"]
        raw_preset = str(cfg.get("style_preset") or "").strip()
        if raw_preset:
            cfg["style_preset"] = styles.preset_from_legacy(raw_preset) or raw_preset
        else:
            cfg["style_preset"] = styles.preset_from_legacy(meta.get("style")) or styles.default_name()
        if styles.preset_from_legacy(cfg.get("style")) is not None:
            cfg.pop("style", None)          # 舊相容層寫的 style: mono 不是畫風描述
        self.config = cfg
        chars_dir = self.root / "bible" / "characters"
        locs_dir = self.root / "bible" / "locations"
        self.characters = t2c_project._load_cards(chars_dir, "角色") if chars_dir.is_dir() else {}
        self.locations = t2c_project._load_cards(locs_dir, "地點") if locs_dir.is_dir() else {}
        self._pages = None
        self._layout_info = None

    # --- canonical 位置 --------------------------------------------------------
    def _unified(self, *parts):
        return self.root / "create" / Path(*parts)

    def source_dir(self):
        return self.root / "source" / "novel"

    def source_write_path(self, chapter: int) -> Path:
        return self.source_dir() / ("ch%03d.txt" % int(chapter))

    def source_path(self, chapter: int):
        found = [base / ("ch%03d%s" % (int(chapter), ext))
                 for base in (self.source_dir(), self.root / "source")
                 for ext in (".txt", ".md")]
        found = [cand for cand in found if cand.is_file()]
        if not found:
            return None
        # 新舊位置都有時以較新的檔案為準（舊書用舊介面改過的內容不會被舊副本蓋掉）
        return max(found, key=lambda p: p.stat().st_mtime)

    def plan_dir(self):
        return self._unified("plan")

    def scenes_dir(self):
        return self._unified("scenes")

    def script_dir(self):
        return self._unified("script")

    def storyboard_dir(self):
        return self._unified("storyboard")

    def chapter_dirs(self):
        return [
            self.source_dir(), self.plan_dir(), self.script_dir(), self.storyboard_dir(),
            self.root / "source", self.root / "plan", self.root / "script", self.root / "storyboard",
        ]

    def source_dirs(self):
        return [self.source_dir(), self.root / "source"]

    def storyboard_dirs(self):
        return [self.storyboard_dir(), self.root / "storyboard"]

    def plan_dirs(self):
        return [self.plan_dir(), self.root / "plan"]

    # --- 寫入路徑（canonical） -------------------------------------------------
    def scenes_path(self, chapter: int) -> Path:
        return self.scenes_dir() / ("ch%03d.json" % int(chapter))

    def plan_path(self, chapter: int) -> Path:
        return self.plan_dir() / ("ch%03d.json" % int(chapter))

    def script_path(self, chapter: int) -> Path:
        return self.script_dir() / ("ch%03d.md" % int(chapter))

    def storyboard_path(self, chapter: int) -> Path:
        return self.storyboard_dir() / ("ch%03d.json" % int(chapter))

    # --- 讀取路徑（canonical 優先，舊根目錄檔案仍可讀） -----------------------
    def _read_prefer(self, primary: Path, legacy: Path) -> Path:
        if not primary.is_file():
            return legacy if legacy.is_file() else primary
        if not legacy.is_file():
            return primary
        return primary if primary.stat().st_mtime >= legacy.stat().st_mtime else legacy

    def read_scenes_path(self, chapter: int) -> Path:
        return self._read_prefer(self.scenes_path(chapter), self.root / "scenes" / ("ch%03d.json" % int(chapter)))

    def read_plan_path(self, chapter: int) -> Path:
        return self._read_prefer(self.plan_path(chapter), self.root / "plan" / ("ch%03d.json" % int(chapter)))

    def read_script_path(self, chapter: int) -> Path:
        return self._read_prefer(self.script_path(chapter), self.root / "script" / ("ch%03d.md" % int(chapter)))

    def read_storyboard_path(self, chapter: int) -> Path:
        return self._read_prefer(self.storyboard_path(chapter), self.root / "storyboard" / ("ch%03d.json" % int(chapter)))

    def load_storyboard(self, chapter: int) -> dict:
        path = self.read_storyboard_path(chapter)
        if not path.is_file():
            raise t2c_project.ProjectError("找不到分鏡：%s" % path)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as err:
            raise t2c_project.ProjectError("%s 不是合法的 JSON：%s" % (path, err))

    # --- 輸出資料夾（沿用統一位置） -------------------------------------------
    def build_dir(self) -> Path:
        return self.root / "create" / "build"

    def renders_dir(self) -> Path:
        return self.root / "create" / "renders"

    def pages_dir(self) -> Path:
        return self.root / "create" / "composed"
