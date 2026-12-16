"""章節產物依賴狀態 API（build/deps/chNNN.json）。唯讀回報，不重生任何檔案。"""
from __future__ import annotations

from fastapi import APIRouter, Body
from fekit import ApiError

from modules.t2c import deps

from .common import body_project, guard, project as open_project

router = APIRouter(prefix="/api/deps", tags=["deps"])


@router.get("")
def deps_status(project: str = "", chapter: int = 1):
    proj = open_project(project)
    with guard("deps_failed"):
        return deps.check(proj, chapter)


@router.post("/lock")
def deps_lock(body: dict = Body(...)):
    """鎖定或解除鎖定一個章節產物（scenes／plan／script／storyboard）。"""
    proj = body_project(body)
    with guard("deps_failed"):
        stage = str(body.get("stage") or "")
        chapter = int(body.get("chapter") or 0)
        if not chapter:
            raise ApiError(400, "缺少章號", "bad_chapter")
        try:
            entry = deps.set_lock(proj, chapter, stage, bool(body.get("locked", True)))
        except ValueError as error:
            raise ApiError(400, str(error), "bad_stage")
        return {"locked": bool(entry.get("locked")), "stage": stage, "chapter": chapter, "deps": deps.check(proj, chapter)}
