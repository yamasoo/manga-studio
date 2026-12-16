"""原版 text2comics 互動拖曳嵌字 API（/api/info、/api/letter/plan、art.png、preview.jpg、save）。"""
from __future__ import annotations

import json
import threading
from collections import OrderedDict
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Body
from fastapi.responses import Response
from fekit import ApiError

from modules.t2c import __version__ as T2C_VERSION
from modules.t2c import compose, letter
from modules.t2c.compile import CompileError, compile_chapter
from modules.t2c.project import ProjectError
from modules.t2c.workspace import sample_has_renders

from . import common

router = APIRouter()

_ART: OrderedDict = OrderedDict()
_ART_MAX = 6
_LOCK = threading.Lock()
_SETTINGS: dict = {}


@router.get("/api/info")
def info():
    return {"version": T2C_VERSION, "sample": str(common.SAMPLE), "sample_renders": sample_has_renders(common.SAMPLE)}


def _lettering():
    try:
        cfg = common.config()
        key = json.dumps(cfg.get("lettering") or {}, sort_keys=True)
        if key not in _SETTINGS:
            _SETTINGS.clear()
            _SETTINGS[key] = letter.Settings.from_config(cfg.get("lettering"))
        return _SETTINGS[key]
    except (letter.LetterError, FileNotFoundError) as error:
        raise ApiError(400, str(error), "no_font")


def _open(project_dir, chapter, page_no):
    try:
        project = common.project(project_dir or str(common.SAMPLE))
        storyboard = project.load_storyboard(chapter)
        page = compose.find_page(storyboard, page_no)
        compile_chapter(project, storyboard, only_page=page_no)
        picks = compose.load_picks(project, chapter)
    except (ProjectError, CompileError, compose.ComposeError) as error:
        raise ApiError(400, str(error), "bad_project")
    return project, storyboard, page, picks


def _art(project, chapter, page, pages_data, picks):
    infos, _ = compose.page_panels(project, chapter, page, pages_data, picks)
    fin_key = json.dumps(compose.auto_finish(project), sort_keys=True)
    key = (
        str(project.root),
        chapter,
        page["page"],
        fin_key,
        str(page.get("bg") or ""),
        tuple(
            (
                str(i["source"]),
                i["source"].stat().st_mtime if i["source"] else 0,
                tuple(i["window"]),
                json.dumps(i["panel"].get("effect"), sort_keys=True),
                i["panel"].get("border"),
            )
            for i in infos
        ),
    )
    with _LOCK:
        if key in _ART:
            _ART.move_to_end(key)
            return _ART[key]
    canvas, warnings = compose.compose_page(project, chapter, page, pages_data, picks)
    with _LOCK:
        _ART[key] = (canvas, warnings)
        while len(_ART) > _ART_MAX:
            _ART.popitem(last=False)
    return canvas, warnings


def _draft(project, chapter, page, panels):
    if panels is not None and not isinstance(panels, dict):
        raise ApiError(400, "panels 要是 {格 id: 微調}", "bad_letters")
    try:
        letters = letter.load_letters(project, chapter)
        if panels is None:
            return letters
        ids = {p.get("id") or "p%03d_k%d" % (page["page"], p["slot"]) for p in page.get("panels") or []}
        unknown = sorted(set(panels) - ids)
        if unknown:
            raise ApiError(400, "第 %s 頁沒有這些格：%s" % (page["page"], "、".join(unknown)), "bad_letters")
        for pid in ids:
            letters.pop(pid, None)
        for pid, entry in panels.items():
            letters[pid] = letter.check_panel_letters(pid, entry)
        return letters
    except letter.LetterError as error:
        raise ApiError(400, str(error), "bad_letters")


def _render(project, chapter, page, picks, letters, guides=False):
    pages_data = project.pages()
    settings = _lettering()
    art, art_warnings = _art(project, chapter, page, pages_data, picks)
    try:
        canvas, plan, warnings = compose.render_page(
            project, chapter, page, pages_data, picks,
            lettering=settings, letters=letters, guides=guides, art=art,
        )
    except (compose.ComposeError, letter.LetterError) as error:
        raise ApiError(400, str(error), "letter_failed")
    plan["warnings"] = settings.notes + art_warnings + plan["warnings"]
    return canvas, plan


def _png(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return Response(buffer.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


def _jpeg(image):
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=88)
    return Response(buffer.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _page_numbers(storyboard):
    return [int(p["page"]) for p in storyboard.get("pages") or []]


@router.get("/api/letter/plan")
def letter_plan(project: str = "", chapter: int = 1, page: int = 1):
    proj, storyboard, pg, picks = _open(project, chapter, page)
    letters = _draft(proj, chapter, pg, None)
    _, plan = _render(proj, chapter, pg, picks, letters)
    ids = [p["id"] for p in plan["panels"]]
    return {
        "project": str(proj.root),
        "chapter": chapter,
        "page": page,
        "pages": _page_numbers(storyboard),
        "plan": plan,
        "letters": {pid: letter.clean_entry(letters[pid]) for pid in ids if pid in letters},
    }


@router.post("/api/letter/plan")
def letter_plan_draft(body: dict = Body(...)):
    chapter, page = int(body.get("chapter", 1)), int(body.get("page", 1))
    proj, _, pg, picks = _open(body.get("project", ""), chapter, page)
    _, plan = _render(proj, chapter, pg, picks, _draft(proj, chapter, pg, body.get("panels")))
    return {"plan": plan}


@router.get("/api/letter/art.png")
def letter_art(project: str = "", chapter: int = 1, page: int = 1):
    proj, _, pg, picks = _open(project, chapter, page)
    return _png(_art(proj, chapter, pg, proj.pages(), picks)[0])


@router.get("/api/letter/preview.jpg")
def letter_preview(project: str = "", chapter: int = 1, page: int = 1, draft: str = "", guides: bool = False):
    proj, _, pg, picks = _open(project, chapter, page)
    try:
        panels = json.loads(draft) if draft else None
    except json.JSONDecodeError:
        raise ApiError(400, "draft 不是合法的 JSON", "bad_letters")
    canvas, _ = _render(proj, chapter, pg, picks, _draft(proj, chapter, pg, panels), guides=guides)
    return _jpeg(canvas)


@router.post("/api/letter/save")
def letter_save(body: dict = Body(...)):
    chapter, page = int(body.get("chapter", 1)), int(body.get("page", 1))
    proj, _, pg, picks = _open(body.get("project", ""), chapter, page)
    letters = _draft(proj, chapter, pg, body.get("panels") or {})
    canvas, plan = _render(proj, chapter, pg, picks, letters)
    path = letter.save_letters(proj, chapter, letters)
    out = compose.save_page(canvas, compose.pages_dir(proj, chapter) / ("p%03d.png" % page), proj.pages())
    return {"letters": str(path), "page_png": str(out), "warnings": plan["warnings"]}
