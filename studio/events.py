"""即時同步用的專案指紋與外部任務登記。

revision(root)：專案裡會影響畫面的檔案（分鏡、劇本、視覺聖經、選圖、出圖、頁面…）的 mtime／數量指紋。
外部（CLI、AI Agent）改檔或出圖後指紋就會變；前端比對指紋決定要不要重新載入（有未存編輯時暫緩）。

external tasks：CLI 開始長任務時在 <專案>/.studio/external/<id>.json 登記、結束時更新，網頁的任務浮窗
透過 /api/system/events 看得到「外部任務進行中」。只用標準函式庫。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from pathlib import Path

WATCH = ("comic.json", "project.yaml", "storyboard", "script", "scenes", "plan", "source", "bible", "build", "renders", "pages",
         "letters", "picks.json", "create", "translate", "frames", "out")
SKIP = {".studio", "__pycache__", ".git"}
MAX_ENTRIES = 20000
EXTERNAL_DIR = (".studio", "external")
STALE_SECONDS = 6 * 3600            # 超過這麼久沒更新的「進行中」視為殘留，不再顯示


def revision(root) -> str:
    """專案指紋（短字串）。沒有專案或讀不到回空字串。"""
    root = Path(root) if root else None
    if root is None or not root.is_dir():
        return ""
    h = hashlib.sha1()
    seen = 0
    for name in WATCH:
        base = root / name
        stack = [base]
        while stack and seen < MAX_ENTRIES:
            path = stack.pop()
            try:
                st = path.stat()
            except OSError:
                continue
            seen += 1
            h.update(("%s|%d|%d\n" % (path.relative_to(root).as_posix(), st.st_mtime_ns, st.st_size if path.is_file() else 0)).encode("utf-8", "replace"))
            if path.is_dir():
                try:
                    with os.scandir(path) as it:
                        stack.extend(Path(e.path) for e in it if e.name not in SKIP)
                except OSError:
                    pass
    return h.hexdigest()[:16]


def _ext_dir(root) -> Path:
    return Path(root).joinpath(*EXTERNAL_DIR)


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def external_start(root, title: str, kind: str = "cli") -> str:
    """登記一個外部任務，回傳任務 id。"""
    tid = "ext-" + uuid.uuid4().hex[:10]
    _write(_ext_dir(root) / (tid + ".json"), {"id": tid, "kind": kind, "title": title, "status": "running", "note": "",
                                              "started_at": time.time(), "updated_at": time.time()})
    return tid


def external_update(root, tid: str, status: str | None = None, note: str | None = None) -> None:
    path = _ext_dir(root) / (tid + ".json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if status:
        data["status"] = status
    if note is not None:
        data["note"] = note
    data["updated_at"] = time.time()
    _write(path, data)


def external_tasks(root, keep_finished_seconds: int = 60) -> list[dict]:
    """進行中的外部任務，加上剛結束（keep_finished_seconds 內）的，讓網頁來得及顯示結果。順便清掉舊檔。"""
    folder = _ext_dir(root)
    out, now = [], time.time()
    if not folder.is_dir():
        return out
    for path in folder.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        age = now - float(data.get("updated_at") or 0)
        if data.get("status") == "running":
            if age > STALE_SECONDS:
                continue
        elif age > keep_finished_seconds:
            if age > 3600:
                try:
                    path.unlink()
                except OSError:
                    pass
            continue
        out.append(data)
    return sorted(out, key=lambda d: d.get("started_at") or 0)
