"""FastAPI 路由共用輔助（設定、專案目錄、錯誤轉換、背景任務）。"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path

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
