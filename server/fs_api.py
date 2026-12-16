"""唯讀檔案瀏覽 API：GET /api/fs/list，供前端 filepicker 選擇資料夾／檔案。

只讀不寫；路徑必須是絕對路徑且不可含 `..` 段。本機工具需要瀏覽整個磁碟（Windows 可切換磁碟機），
請求仍受 fekit LocalGuard 的 Host 檢查保護。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import APIRouter

from fekit import ApiError

router = APIRouter(prefix="/api/fs", tags=["fs"])

_FILE_ATTRIBUTE_HIDDEN = 0x2
_FILE_ATTRIBUTE_SYSTEM = 0x4


def _home_dir() -> str:
    try:
        return str(Path.home())
    except Exception:
        return os.path.expanduser("~")


def _roots() -> list[str]:
    """Windows 回傳目前存在的邏輯磁碟根目錄；其他系統回傳 /。"""
    if sys.platform == "win32":
        try:
            import ctypes

            mask = ctypes.windll.kernel32.GetLogicalDrives()
            drives = ["%s:\\" % chr(ord("A") + i) for i in range(26) if mask & (1 << i)]
            if drives:
                return drives
        except Exception:
            pass
        anchor = Path(_home_dir()).anchor
        return [anchor or "C:\\"]
    return ["/"]


def _parse_exts(text: str) -> tuple[str, ...]:
    exts: list[str] = []
    for part in str(text or "").split(","):
        part = part.strip().lower()
        if not part:
            continue
        if not part.startswith("."):
            part = "." + part
        if part not in exts:
            exts.append(part)
    return tuple(exts)


def _hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith("."):
        return True
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & _FILE_ATTRIBUTE_HIDDEN or attrs & _FILE_ATTRIBUTE_SYSTEM)


def _has_parent_ref(raw: str) -> bool:
    return any(part == ".." for part in raw.replace("\\", "/").split("/"))


def _parent_of(path: str) -> str | None:
    up = os.path.dirname(path)
    return up if up and up != path else None


def _resolve_dir(raw: str) -> str:
    """指到檔案時退回所在資料夾；路徑不存在時退回最接近的既有資料夾。"""
    path = os.path.normpath(raw)
    while not os.path.isdir(path):
        up = os.path.dirname(path)
        if up == path or not up:
            raise ApiError(404, "找不到這個資料夾。", "not_found")
        path = up
    return path


@router.get("/list")
def list_dir(path: str = "", mode: str = "dir", exts: str = ""):
    if mode not in ("dir", "file"):
        raise ApiError(400, "mode 只能是 dir 或 file。", "bad_param")
    raw = str(path or "").strip()
    if "\0" in raw:
        raise ApiError(400, "路徑含有不合法的字元。", "bad_path")
    if not raw:
        raw = _home_dir()
    if not os.path.isabs(raw):
        raise ApiError(400, "請提供完整路徑（例如 E:\\dev）。", "bad_path")
    if _has_parent_ref(raw):
        raise ApiError(400, "路徑不可包含「..」。", "bad_path")

    target = _resolve_dir(raw)
    allowed = _parse_exts(exts)
    entries: list[dict] = []
    try:
        with os.scandir(target) as scan:
            for entry in scan:
                try:
                    if _hidden(entry):
                        continue
                    full = os.path.join(target, entry.name)
                    if entry.is_dir():
                        entries.append({"name": entry.name, "path": full, "is_dir": True})
                    elif mode == "file" and (not allowed or entry.name.lower().endswith(allowed)):
                        try:
                            size = entry.stat().st_size
                        except OSError:
                            size = None
                        entries.append({"name": entry.name, "path": full, "is_dir": False, "size": size})
                except OSError:
                    continue
    except OSError as exc:
        raise ApiError(400, "讀不到這個資料夾：%s" % (exc.strerror or "沒有權限"), "unreadable") from None

    entries.sort(key=lambda item: (not item["is_dir"], item["name"].casefold(), item["name"]))
    return {
        "path": target,
        "parent": _parent_of(target),
        "sep": os.sep,
        "home": _home_dir(),
        "roots": _roots(),
        "entries": entries,
    }
