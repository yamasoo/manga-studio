"""書本企劃、卷綱、章綱與世界觀（story/、outline/、bible/world.yaml）。

- story/book.yaml             書本企劃（logline、主線、主題、基調、世界規則、角色弧線）
- story/volumes/volNNN.yaml   卷綱（卷目標、章號分配、章功能、頁數預算、伏筆與回收）
- outline/chNNN.yaml          章綱（可先於正文存在，和 plan/chNNN.json 分開）
- bible/world.yaml            世界觀設定（世界觀、規則、勢力、備註）

這是新產物。寫入一律走 studio.project 的原子寫入與備份。
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from studio import project as studio_project

BOOK_FIELDS = ("logline", "main_plot", "theme", "tone", "world_rules", "character_arcs")
BOOK_LABELS = {
    "logline": "logline",
    "main_plot": "主線",
    "theme": "主題",
    "tone": "基調",
    "world_rules": "世界規則",
    "character_arcs": "角色弧線",
}
CHAPTER_RE = re.compile(r"^ch(\d{3,})\.ya?ml$")
VOLUME_RE = re.compile(r"^vol(\d{3,})\.ya?ml$")


class OutlineError(Exception):
    """給人看的錯誤訊息。"""


def _root(project) -> Path:
    if isinstance(project, (str, Path)):
        return Path(project).resolve()
    return Path(project.root).resolve()


def book_path(project) -> Path:
    return _root(project) / "story" / "book.yaml"


def volumes_dir(project) -> Path:
    return _root(project) / "story" / "volumes"


def volume_path(project, no) -> Path:
    return volumes_dir(project) / ("vol%03d.yaml" % _int(no, "卷號"))


def outline_dir(project) -> Path:
    return _root(project) / "outline"


def chapter_outline_path(project, chapter) -> Path:
    return outline_dir(project) / ("ch%03d.yaml" % _chapter(chapter))


def world_path(project) -> Path:
    return _root(project) / "bible" / "world.yaml"


def _int(value, label) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise OutlineError("%s 要是正整數：%r" % (label, value))
    if n < 1:
        raise OutlineError("%s 要是正整數：%r" % (label, value))
    return n


def _chapter(value) -> int:
    n = _int(value, "章號")
    if n > 9999:
        raise OutlineError("章號要在 1–9999 之間：%d" % n)
    return n


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "\n".join(_text(v) for v in value if _text(v))
    return str(value).strip()


def _lines(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [line.strip() for line in str(value).splitlines() if line.strip()]


def _load_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as err:
        raise OutlineError("%s 讀不到或格式壞了：%s" % (path.name, err))
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise OutlineError("%s 要是 key: value 的 YAML" % path.name)
    return data


def _save_yaml(path: Path, data: dict, project=None) -> Path:
    root = _root(project) if project is not None else path.parent
    try:
        studio_project.safe_path(root, str(path.relative_to(root)))
    except (ValueError, studio_project.ProjectError):
        raise OutlineError("路徑超出專案目錄：%s" % path)
    if path.is_file():
        studio_project.backup(root, path)
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    studio_project.write_atomic(path, text)
    return path


# ---------------------------------------------------------------------------
# 書本企劃
# ---------------------------------------------------------------------------
def normalize_book(raw) -> dict:
    if raw is None:
        return {"logline": "", "main_plot": "", "theme": "", "tone": "", "world_rules": "", "character_arcs": ""}
    if not isinstance(raw, dict):
        raise OutlineError("書本企劃要是 JSON 物件")
    out = {}
    for key in BOOK_FIELDS:
        out[key] = _text(raw.get(key))
    for key in ("notes",):
        if raw.get(key) not in (None, ""):
            out[key] = _text(raw.get(key))
    return out


def validate_book(data: dict) -> dict:
    missing = [BOOK_LABELS[k] for k in BOOK_FIELDS if not _text(data.get(k))]
    if missing:
        raise OutlineError("書本企劃還缺必填欄位：%s" % "、".join(missing))
    return data


def load_book(project) -> dict:
    data = _load_yaml(book_path(project))
    return normalize_book(data) if data else normalize_book(None)


def save_book(project, raw) -> dict:
    data = validate_book(normalize_book(raw))
    _save_yaml(book_path(project), data, project)
    return data


# ---------------------------------------------------------------------------
# 卷綱
# ---------------------------------------------------------------------------
def _volume_no(value, label="卷號") -> int:
    n = _int(value, label)
    if n > 999:
        raise OutlineError("卷號要在 1–999 之間：%d" % n)
    return n


def normalize_volume(raw, no=None) -> dict:
    if not isinstance(raw, dict):
        raise OutlineError("卷綱要是 JSON 物件")
    num = _volume_no(no if no is not None else raw.get("no") or raw.get("volume"))
    chapters = []
    seen = set()
    for item in raw.get("chapters") or []:
        if isinstance(item, int):
            item = {"no": item}
        if not isinstance(item, dict):
            raise OutlineError("第 %d 卷的章節分配格式不對" % num)
        ch = _chapter(item.get("no") or item.get("chapter"))
        if ch in seen:
            raise OutlineError("第 %d 卷的章號 %d 重複了" % (num, ch))
        seen.add(ch)
        entry = {"no": ch}
        fn = _text(item.get("function"))
        if fn:
            entry["function"] = fn
        budget = item.get("page_budget")
        if budget not in (None, ""):
            entry["page_budget"] = _int(budget, "頁數預算")
        chapters.append(entry)
    out = {
        "no": num,
        "title": _text(raw.get("title")),
        "goal": _text(raw.get("goal")),
        "chapters": sorted(chapters, key=lambda x: x["no"]),
        "foreshadow": _lines(raw.get("foreshadow")),
        "payoff": _lines(raw.get("payoff")),
    }
    if raw.get("notes"):
        out["notes"] = _text(raw.get("notes"))
    return out


def validate_volume(data: dict) -> dict:
    missing = [label for key, label in (("title", "卷名"), ("goal", "卷目標")) if not data.get(key)]
    if missing:
        raise OutlineError("第 %d 卷還缺：%s" % (data["no"], "、".join(missing)))
    return data


def list_volumes(project) -> list:
    folder = volumes_dir(project)
    out = []
    if folder.is_dir():
        for path in sorted(folder.glob("*.yaml"), key=lambda p: p.name):
            m = VOLUME_RE.match(path.name)
            if not m:
                continue
            out.append(normalize_volume(_load_yaml(path), int(m.group(1))))
    return sorted(out, key=lambda v: v["no"])


def load_volume(project, no) -> dict | None:
    path = volume_path(project, no)
    if not path.is_file():
        return None
    return normalize_volume(_load_yaml(path), no)


def save_volume(project, no, raw) -> dict:
    data = validate_volume(normalize_volume(raw, no))
    _save_yaml(volume_path(project, no), data, project)
    return data


def delete_volume(project, no) -> bool:
    path = volume_path(project, no)
    if not path.is_file():
        return False
    path.unlink()
    return True


# ---------------------------------------------------------------------------
# 章綱
# ---------------------------------------------------------------------------
def normalize_chapter_outline(raw, chapter) -> dict:
    if not isinstance(raw, dict):
        raise OutlineError("章綱要是 JSON 物件")
    n = _chapter(chapter)
    vol = raw.get("volume")
    out = {
        "chapter": n,
        "title": _text(raw.get("title")),
        "volume": _int(vol, "卷號") if vol not in (None, "") else None,
        "summary": _text(raw.get("summary")),
        "hook": _text(raw.get("hook")),
        "beats": _lines(raw.get("beats")),
    }
    return out


def validate_chapter_outline(data: dict) -> dict:
    if not data.get("summary") and not data.get("beats"):
        raise OutlineError("第 %d 章章綱至少要填摘要或節拍" % data["chapter"])
    if data.get("volume") is not None and data["volume"] > 999:
        raise OutlineError("卷號要在 1–999 之間：%d" % data["volume"])
    return data


def load_chapter_outline(project, chapter) -> dict | None:
    path = chapter_outline_path(project, chapter)
    if not path.is_file():
        return None
    return normalize_chapter_outline(_load_yaml(path), chapter)


def save_chapter_outline(project, chapter, raw) -> dict:
    data = validate_chapter_outline(normalize_chapter_outline(raw, chapter))
    _save_yaml(chapter_outline_path(project, chapter), data, project)
    return data


def delete_chapter_outline(project, chapter) -> bool:
    path = chapter_outline_path(project, chapter)
    if not path.is_file():
        return False
    path.unlink()
    return True


def list_chapter_outlines(project) -> dict:
    folder = outline_dir(project)
    out = {}
    if folder.is_dir():
        for path in sorted(folder.glob("*.yaml")):
            m = CHAPTER_RE.match(path.name)
            if not m:
                continue
            n = int(m.group(1))
            out[n] = normalize_chapter_outline(_load_yaml(path), n)
    return out


# ---------------------------------------------------------------------------
# 世界觀
# ---------------------------------------------------------------------------
def normalize_world(raw) -> dict:
    if raw is None:
        return {"setting": "", "rules": [], "factions": [], "notes": ""}
    if not isinstance(raw, dict):
        raise OutlineError("世界觀設定要是 JSON 物件")
    factions = []
    for item in raw.get("factions") or []:
        if isinstance(item, str):
            if item.strip():
                factions.append({"name": item.strip(), "summary": ""})
        elif isinstance(item, dict):
            name = _text(item.get("name"))
            if name:
                factions.append({"name": name, "summary": _text(item.get("summary"))})
    return {
        "setting": _text(raw.get("setting")),
        "rules": _lines(raw.get("rules")),
        "factions": factions,
        "notes": _text(raw.get("notes")),
    }


def load_world(project) -> dict:
    data = _load_yaml(world_path(project))
    return normalize_world(data) if data else normalize_world(None)


def save_world(project, raw) -> dict:
    data = normalize_world(raw)
    _save_yaml(world_path(project), data, project)
    return data


# ---------------------------------------------------------------------------
# 提示詞區塊
# ---------------------------------------------------------------------------
def world_block(project) -> str:
    world = load_world(project)
    lines = []
    if world["setting"]:
        lines.append("世界觀：%s" % world["setting"])
    for rule in world["rules"]:
        lines.append("- 規則：%s" % rule)
    for faction in world["factions"]:
        lines.append("- 勢力：%s%s" % (faction["name"], ("｜" + faction["summary"]) if faction["summary"] else ""))
    if world["notes"]:
        lines.append("備註：%s" % world["notes"])
    if not lines:
        return ""
    return "\n".join(["## 世界觀設定（不可違背）"] + lines)


def chapter_outline_block(project, chapter) -> str:
    chapter = _chapter(chapter)
    outline = load_chapter_outline(project, chapter)
    if not outline:
        return ""
    lines = ["## 本章章綱（第 %d 章）" % chapter]
    if outline.get("title"):
        lines.append("章名：%s" % outline["title"])
    if outline.get("volume") is not None:
        vol = load_volume(project, outline["volume"])
        if vol:
            lines.append("所屬卷：第 %d 卷《%s》｜卷目標：%s" % (vol["no"], vol["title"], vol["goal"]))
    if outline.get("summary"):
        lines.append("摘要：%s" % outline["summary"])
    for i, beat in enumerate(outline.get("beats") or [], 1):
        lines.append("%d. %s" % (i, beat))
    if outline.get("hook"):
        lines.append("頁末 hook：%s" % outline["hook"])
    return "\n".join(lines)
