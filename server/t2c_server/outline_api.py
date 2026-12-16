"""書本企劃、卷綱、章綱與世界觀 API（story/、outline/、bible/world.yaml）。

路由前綴 /api/outline；每個端點都帶 project（統一路徑或舊 t2c 專案路徑）。
"""
from __future__ import annotations

from fastapi import APIRouter, Body

from modules.t2c import outline as t2c_outline
from modules.t2c import workspace

from .common import body_project, guard, project as open_project

router = APIRouter(prefix="/api/outline", tags=["outline"])


def _payload(body, key):
    if not isinstance(body, dict):
        return {}
    data = body.get(key)
    return data if isinstance(data, dict) else {k: v for k, v in body.items() if k != "project"}


@router.get("/overview")
def outline_overview(project: str = ""):
    proj = open_project(project)
    with guard("outline_failed"):
        outlines = t2c_outline.list_chapter_outlines(proj)
        volumes = t2c_outline.list_volumes(proj)
        allocated = {c["no"] for v in volumes for c in (v.get("chapters") or [])}
        chapters = sorted(set(workspace.chapter_numbers(proj)) | set(outlines) | allocated)
        return {
            "book": t2c_outline.load_book(proj),
            "book_fields": list(t2c_outline.BOOK_FIELDS),
            "volumes": volumes,
            "outlines": outlines,
            "world": t2c_outline.load_world(proj),
            "chapters": chapters,
        }


@router.get("/book")
def get_book(project: str = ""):
    proj = open_project(project)
    with guard("outline_failed"):
        return {"book": t2c_outline.load_book(proj), "book_fields": list(t2c_outline.BOOK_FIELDS)}


@router.post("/book")
def post_book(body: dict = Body(...)):
    proj = body_project(body)
    with guard("outline_failed"):
        return {"book": t2c_outline.save_book(proj, _payload(body, "book"))}


@router.post("/volume")
def post_volume(body: dict = Body(...)):
    proj = body_project(body)
    raw = _payload(body, "volume")
    with guard("outline_failed"):
        no = body.get("no") or raw.get("no") or raw.get("volume")
        return {"volume": t2c_outline.save_volume(proj, no, raw), "volumes": t2c_outline.list_volumes(proj)}


@router.post("/volume/delete")
def delete_volume(body: dict = Body(...)):
    proj = body_project(body)
    with guard("outline_failed"):
        removed = t2c_outline.delete_volume(proj, body.get("no"))
        return {"removed": removed, "volumes": t2c_outline.list_volumes(proj)}


@router.post("/chapter")
def post_chapter(body: dict = Body(...)):
    proj = body_project(body)
    raw = _payload(body, "outline")
    with guard("outline_failed"):
        chapter = body.get("chapter") or raw.get("chapter")
        return {"outline": t2c_outline.save_chapter_outline(proj, chapter, raw),
                "outlines": t2c_outline.list_chapter_outlines(proj)}


@router.post("/chapter/delete")
def delete_chapter(body: dict = Body(...)):
    proj = body_project(body)
    with guard("outline_failed"):
        removed = t2c_outline.delete_chapter_outline(proj, body.get("chapter"))
        return {"removed": removed, "outlines": t2c_outline.list_chapter_outlines(proj)}


@router.get("/world")
def get_world(project: str = ""):
    proj = open_project(project)
    with guard("outline_failed"):
        return {"world": t2c_outline.load_world(proj)}


@router.post("/world")
def post_world(body: dict = Body(...)):
    proj = body_project(body)
    with guard("outline_failed"):
        return {"world": t2c_outline.save_world(proj, _payload(body, "world"))}
