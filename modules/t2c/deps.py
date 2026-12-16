"""章節產物的依賴指紋（build/deps/chNNN.json）。

每個產物記錄來源與上游內容的 sha256：

    {"schema_version": 1,
     "output_hash": "...", "source_hash": "...", "upstream_hashes": {...}, "recorded_at": "..."}

比對採內容 hash，不看 mtime。上游改了、或產物被手改過，都只是在讀取時回報狀態，
不會自動重生任何檔案。沒有記錄的既有產物標成 untracked（舊成品不影響）。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from . import outline

SCHEMA_VERSION = 1
STAGES = ("scenes", "plan", "script", "storyboard")
# stage -> (產物指紋名稱, 其他上游名稱)
STAGE_INPUTS = {
    "scenes": ("scenes", ("source", "book", "world", "chapter_outline", "volume")),
    "plan": ("plan", ("source", "book", "world", "chapter_outline", "volume", "scenes")),
    "script": ("script", ("source", "book", "world", "chapter_outline", "volume", "plan")),
    "storyboard": ("storyboard", ("source", "book", "world", "chapter_outline", "volume", "plan", "script")),
}
LABELS = {
    "source": "原著", "book": "書本企劃", "world": "世界觀", "chapter_outline": "章綱",
    "volume": "卷綱", "scenes": "切對話", "plan": "改編規劃", "script": "劇本", "storyboard": "分鏡",
}
_MISSING = "missing"


def deps_path(project, chapter):
    return project.root / "build" / "deps" / ("ch%03d.json" % int(chapter))


def _hash_bytes(data: bytes) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _file_hash(path) -> str | None:
    try:
        return _hash_bytes(path.read_bytes()) if path is not None and path.is_file() else None
    except OSError:
        return None


def _stage_path(project, stage, chapter):
    getters = {
        "scenes": project.read_scenes_path,
        "plan": project.read_plan_path,
        "script": project.read_script_path,
        "storyboard": project.read_storyboard_path,
    }
    return getters[stage](chapter)


def _volume_path(project, chapter):
    co = outline.load_chapter_outline(project, chapter)
    if not co or co.get("volume") is None:
        return None
    return outline.volume_path(project, co["volume"])


def fingerprints(project, chapter) -> dict:
    """這一章所有相關產物目前的內容指紋。"""
    source = project.source_path(chapter)
    return {
        "source": _file_hash(source),
        "book": _file_hash(outline.book_path(project)),
        "world": _file_hash(outline.world_path(project)),
        "chapter_outline": _file_hash(outline.chapter_outline_path(project, chapter)),
        "volume": _file_hash(_volume_path(project, chapter)),
        "scenes": _file_hash(_stage_path(project, "scenes", chapter)),
        "plan": _file_hash(_stage_path(project, "plan", chapter)),
        "script": _file_hash(_stage_path(project, "script", chapter)),
        "storyboard": _file_hash(_stage_path(project, "storyboard", chapter)),
    }


def load(project, chapter) -> dict:
    path = deps_path(project, chapter)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(project, chapter, data):
    path = deps_path(project, chapter)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def record(project, chapter, stage) -> dict:
    """產物寫出後記錄它的指紋（output_hash 加上當時的上游指紋）。"""
    chapter = int(chapter)
    if stage not in STAGE_INPUTS:
        raise ValueError("unknown stage: %s" % stage)
    output_key, inputs = STAGE_INPUTS[stage]
    fps = fingerprints(project, chapter)
    data = load(project, chapter)
    data["schema_version"] = SCHEMA_VERSION
    data["chapter"] = chapter
    outputs = data.setdefault("outputs", {})
    entry = {
        "schema_version": SCHEMA_VERSION,
        "output_hash": fps.get(output_key),
        "source_hash": fps.get("source"),
        "upstream_hashes": {name: fps.get(name) for name in inputs},
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    outputs[stage] = entry
    _save(project, chapter, data)
    return entry


def is_locked(project, chapter, stage) -> bool:
    """這個章節產物是否被使用者鎖定（鎖定期間不得被重新生成覆蓋）。"""
    data = load(project, chapter)
    outputs = data.get("outputs") if isinstance(data.get("outputs"), dict) else {}
    entry = outputs.get(stage) if isinstance(outputs.get(stage), dict) else None
    return bool(entry and entry.get("locked"))


def set_lock(project, chapter, stage, locked=True) -> dict:
    """鎖定／解除鎖定一個章節產物。還沒有指紋記錄的先記一份目前的指紋再鎖定。"""
    chapter = int(chapter)
    if stage not in STAGE_INPUTS:
        raise ValueError("unknown stage: %s" % stage)
    data = load(project, chapter)
    outputs = data.setdefault("outputs", {})
    if not isinstance(outputs.get(stage), dict):
        record(project, chapter, stage)
        data = load(project, chapter)
        outputs = data.setdefault("outputs", {})
    outputs[stage]["locked"] = bool(locked)
    data.setdefault("schema_version", SCHEMA_VERSION)
    data.setdefault("chapter", chapter)
    _save(project, chapter, data)
    return outputs[stage]


def check(project, chapter) -> dict:
    """回報每個階段的狀態：ok／stale（列出變了的上游）／hand_edited／missing／untracked。"""
    chapter = int(chapter)
    data = load(project, chapter)
    outputs = data.get("outputs") if isinstance(data.get("outputs"), dict) else {}
    fps = fingerprints(project, chapter)
    result = {}
    for stage in STAGES:
        output_key, inputs = STAGE_INPUTS[stage]
        recorded = outputs.get(stage) if isinstance(outputs.get(stage), dict) else None
        current = fps.get(output_key)
        if not recorded:
            result[stage] = {"state": "untracked" if current else "missing", "reasons": [], "locked": False}
            continue
        if current is None:
            result[stage] = {"state": "missing", "reasons": ["產物檔案不存在"], "locked": bool(recorded.get("locked"))}
            continue
        reasons = []
        if recorded.get("source_hash") != fps.get("source"):
            reasons.append("原著")
        old_up = recorded.get("upstream_hashes") if isinstance(recorded.get("upstream_hashes"), dict) else {}
        for name in inputs:
            if name == "source" or name == "book" or name == "world" or name == "chapter_outline" or name == "volume":
                continue
            if old_up.get(name) != fps.get(name):
                reasons.append(LABELS.get(name, name))
        # 所有輸入（含設定類）都用 chapter_outline / world 等名稱比對
        for name in ("book", "world", "chapter_outline", "volume"):
            if name in inputs and old_up.get(name) != fps.get(name):
                label = LABELS.get(name, name)
                if label not in reasons:
                    reasons.append(label)
        if reasons:
            result[stage] = {"state": "stale", "reasons": reasons}
        elif recorded.get("output_hash") != current:
            result[stage] = {"state": "hand_edited", "reasons": ["產物在上次生成後被手改過"]}
        else:
            result[stage] = {"state": "ok", "reasons": []}
        result[stage]["locked"] = bool(recorded.get("locked"))
    fresh = fingerprints(project, chapter)
    result["source_changed"] = _source_changed(data, fresh)
    return {"chapter": chapter, "stages": result}


def _source_changed(data, fps) -> bool:
    outputs = data.get("outputs") if isinstance(data.get("outputs"), dict) else {}
    old = {o.get("source_hash") for o in outputs.values() if isinstance(o, dict) and o.get("source_hash")}
    return bool(old) and fps.get("source") not in old
