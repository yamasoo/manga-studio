"""FastAPI 路由共用輔助（設定、專案目錄、錯誤轉換、背景任務）。"""
from __future__ import annotations

import io
import logging
import threading
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

from PIL import Image

from fekit import ApiError

from studio import config as studio_config
from studio import jobs as studio_jobs
from studio import project as studio_project

ROOT = studio_config.ROOT
CONFIG_PATH = studio_config.DEFAULT_CONFIG_PATH
runner = studio_jobs.runner
log = logging.getLogger(__name__)


def cfg() -> dict:
    return studio_config.load_config(CONFIG_PATH)


def library() -> Path:
    return studio_config.library_dir(cfg(), ROOT)


def models_dir() -> Path:
    return studio_config.models_dir(cfg(), ROOT)


def project_dir(pid: str) -> Path:
    try:
        return studio_project.project_dir(library(), pid)
    except studio_project.ProjectError as err:
        raise ApiError(404, str(err), "project_not_found")


_THUMBS: "OrderedDict[tuple, bytes]" = OrderedDict()
_THUMBS_MAX = 400
_THUMBS_LOCK = threading.Lock()


def thumbnail_bytes(path, w: int) -> bytes:
    """回傳寬 w 的 JPEG 縮圖（記憶體 LRU 快取；原圖的 mtime 變了就重做）。"""
    path = Path(path)
    w = max(64, min(int(w), 1600))
    key = (str(path), path.stat().st_mtime_ns, w)
    with _THUMBS_LOCK:
        data = _THUMBS.get(key)
        if data is not None:
            _THUMBS.move_to_end(key)
    if data is None:
        with Image.open(path) as img:
            img.draft("RGB", (w, w * 4))
            img = img.convert("RGB")
            img.thumbnail((w, w * 4), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            data = buf.getvalue()
        with _THUMBS_LOCK:
            _THUMBS[key] = data
            while len(_THUMBS) > _THUMBS_MAX:
                _THUMBS.popitem(last=False)
    return data


def thumbnail_response(path, w: int):
    """回傳圖片縮圖的 FastAPI Response（image/jpeg，瀏覽器 private 快取 1 小時）。"""
    from fastapi.responses import Response

    try:
        data = thumbnail_bytes(path, w)
    except OSError as err:
        raise ApiError(400, "讀不了圖 %s（%s）" % (Path(path).name, err), "bad_image")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@contextmanager
def guard(code: str = "internal_error", status: int = 400):
    """把未預期的例外轉成 API 錯誤。檔案不存在→404、權限不足→403，其餘用呼叫端給的 status；全部寫 log。"""
    try:
        yield
    except ApiError:
        raise
    except FileNotFoundError as err:
        log.warning("guard(%s) 找不到檔案：%s", code, err, exc_info=True)
        raise ApiError(404, str(err), code)
    except PermissionError as err:
        log.warning("guard(%s) 權限不足：%s", code, err, exc_info=True)
        raise ApiError(403, str(err), code)
    except Exception as err:
        log.warning("guard(%s) 捕捉到例外：%s", code, err, exc_info=True)
        raise ApiError(status, str(err), code)
