"""FastAPI 路由共用輔助（設定、專案目錄、錯誤轉換、背景任務）。"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from fekit import ApiError

from studio import config as studio_config
from studio import jobs as studio_jobs
from studio import project as studio_project

ROOT = studio_config.ROOT
CONFIG_PATH = studio_config.DEFAULT_CONFIG_PATH
runner = studio_jobs.runner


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
    try:
        yield
    except ApiError:
        raise
    except Exception as err:
        raise ApiError(status, str(err), code)
