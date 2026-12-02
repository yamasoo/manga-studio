"""將統一 comic.json 專案資料夾適配為 modules.t2c.project.Project 介面。

讓 modules.t2c（adapt / bible / compile / check / compose / letter / export）能無痛操作：
- comic.json -> self.config
- source/novel/ -> source_path()
- bible/{characters,locations,drafts}/ -> self.characters / self.locations
- create/{scenes,plan,script,storyboard,build,renders,composed}/ -> 各階段輸出目錄
"""
from __future__ import annotations

import json
from pathlib import Path

from modules.t2c import project as t2c_project
from studio import project as studio_project


class UnifiedT2CProject(t2c_project.Project):
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        meta = studio_project.read_meta(self.root)
        self.config = {
            "title": meta.get("title", self.root.name),
            "reading": meta.get("reading", "rtl"),
            "style": meta.get("style", "jp_bw"),
        }
        if str(meta.get("comfy_profile") or "").strip():
            self.config["comfy_profile"] = str(meta["comfy_profile"]).strip()
        if meta.get("layout"):
            self.config["layout"] = meta["layout"]
        chars_dir = self.root / "bible" / "characters"
        locs_dir = self.root / "bible" / "locations"
        self.characters = t2c_project._load_cards(chars_dir, "角色") if chars_dir.is_dir() else {}
        self.locations = t2c_project._load_cards(locs_dir, "地點") if locs_dir.is_dir() else {}
        self._pages = None
        self._layout_info = None

    def source_path(self, chapter: int) -> Path | None:
        base = self.root / "source" / "novel"
        for ext in (".txt", ".md"):
            cand = base / ("ch%03d%s" % (int(chapter), ext))
            if cand.is_file():
                return cand
        return None

    def scenes_path(self, chapter: int) -> Path:
        return self.root / "create" / "scenes" / ("ch%03d.json" % int(chapter))

    def plan_path(self, chapter: int) -> Path:
        return self.root / "create" / "plan" / ("ch%03d.json" % int(chapter))

    def script_path(self, chapter: int) -> Path:
        return self.root / "create" / "script" / ("ch%03d.md" % int(chapter))

    def storyboard_path(self, chapter: int) -> Path:
        return self.root / "create" / "storyboard" / ("ch%03d.json" % int(chapter))

    def load_storyboard(self, chapter: int) -> dict:
        path = self.storyboard_path(chapter)
        if not path.is_file():
            raise t2c_project.ProjectError("找不到分鏡：%s" % path)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as err:
            raise t2c_project.ProjectError("%s 不是合法的 JSON：%s" % (path, err))

    def build_dir(self) -> Path:
        return self.root / "create" / "build"

    def renders_dir(self) -> Path:
        return self.root / "create" / "renders"

    def pages_dir(self) -> Path:
        return self.root / "create" / "composed"
