"""小說轉漫畫與視覺聖經完整 API（掛載 modules.t2c 至統一 comic.json 專案結構）。

涵蓋原 text2comics 核心功能：
- 視覺聖經：角色/地點卡片列表、讀寫、新建、草稿確認入庫
- 分鏡版型：本書所有可用版型模板與格子座標
- 章節七階段：原著、切對話(annotate)、規劃(plan)、劇本(script)、分鏡(storyboard)、編譯、組版出頁、PDF/CBZ 匯出
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body
from fastapi.responses import FileResponse

from fekit import ApiError, JobStopped

from modules.c2t import final_pages as c2t_final
from modules.t2c import adapt as t2c_adapt
from modules.t2c import bible as t2c_bible
from modules.t2c import comfy as t2c_comfy
from modules.t2c import compile as t2c_compile
from modules.t2c import compose as t2c_compose
from modules.t2c import export as t2c_export
from modules.t2c import llm as t2c_llm
from modules.t2c import render as t2c_render
from studio import config as studio_config
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject

from . import common
from .t2c_server.common import chapter as t2c_chapter, project as t2c_project

router = APIRouter(prefix="/api/create", tags=["create"])

_CH_RE = re.compile(r"^ch(\d+)\.(txt|md|json)$", re.I)
_STAGE_MAP = {
    "annotate": "adapt",
    "plan": "adapt",
    "script": "script",
    "storyboard": "storyboard",
}
_STAGE_LABELS = {
    "annotate": "切對話",
    "plan": "改編規劃",
    "script": "漫畫劇本",
    "storyboard": "分鏡生成",
}


def _discover_chapters(folder: Path) -> list[int]:
    nums: set[int] = set()
    for sub in (
        folder / "source" / "novel",
        folder / "create" / "scenes",
        folder / "create" / "plan",
        folder / "create" / "script",
        folder / "create" / "storyboard",
    ):
        if not sub.is_dir():
            continue
        for p in sub.iterdir():
            m = _CH_RE.match(p.name)
            if m:
                nums.add(int(m.group(1)))
    return sorted(nums)


@router.get("/{pid}/overview")
def create_overview(pid: str):
    folder = common.project_dir(pid)
    with common.guard("t2c_load_failed", 400):
        proj = UnifiedT2CProject(folder)

    chapters = []
    for ch in _discover_chapters(folder):
        src_p = proj.source_path(ch)
        scn_p = proj.scenes_path(ch)
        pln_p = proj.plan_path(ch)
        scr_p = proj.script_path(ch)
        sb_p = proj.storyboard_path(ch)
        panel_count = 0
        page_count = 0
        if sb_p.is_file():
            try:
                sb = json.loads(sb_p.read_text(encoding="utf-8"))
                page_count = len(sb.get("pages") or [])
                for pg in sb.get("pages") or []:
                    panel_count += len(pg.get("panels") or [])
            except Exception:
                pass
        comp_dir = proj.pages_dir() / ("ch%03d" % ch)
        comp_flat = list(proj.pages_dir().glob("ch%03d_*.png" % ch)) if proj.pages_dir().is_dir() else []
        comp_sub = list(comp_dir.glob("p*.png")) if comp_dir.is_dir() else []
        chapters.append({
            "chapter": ch,
            "has_novel": src_p is not None,
            "novel_chars": len(src_p.read_text(encoding="utf-8")) if src_p else 0,
            "has_scenes": scn_p.is_file(),
            "has_plan": pln_p.is_file(),
            "has_script": scr_p.is_file(),
            "has_storyboard": sb_p.is_file(),
            "page_count": page_count,
            "panel_count": panel_count,
            "composed_count": len(comp_sub) + len(comp_flat),
            "has_composed": bool(comp_sub or comp_flat),
        })

    characters = [
        {"id": cid, "name": str(card.get("name") or cid), "look_en": str(card.get("look_en") or "")}
        for cid, card in sorted(proj.characters.items())
    ]
    locations = [
        {"id": lid, "name": str(card.get("name") or lid), "look_en": str(card.get("look_en") or "")}
        for lid, card in sorted(proj.locations.items())
    ]
    return {"chapters": chapters, "characters": characters, "locations": locations}


# ---------------------------------------------------------------------------
# 視覺聖經（Bible）
# ---------------------------------------------------------------------------
@router.get("/{pid}/bible")
def get_bible(pid: str):
    folder = common.project_dir(pid)
    with common.guard("bible_load_failed", 400):
        proj = UnifiedT2CProject(folder)

    def _list_cards(kind: str, drafts: bool = False):
        d = t2c_bible.cards_dir(proj, kind, drafts=drafts)
        out = []
        if not d.is_dir():
            return out
        for path, meta, issues in t2c_bible.read_cards(d):
            cid = str((meta or {}).get("id") or path.stem)
            out.append({
                "id": cid,
                "kind": kind,
                "draft": drafts,
                "name": str((meta or {}).get("name") or cid),
                "look_en": str((meta or {}).get("look_en") or ""),
                "file": path.name,
                "issues": [str(x) for x in issues],
            })
        return out

    return {
        "characters": _list_cards("character", False),
        "locations": _list_cards("location", False),
        "draft_characters": _list_cards("character", True),
        "draft_locations": _list_cards("location", True),
    }


@router.get("/{pid}/bible/{kind}/{cid}")
def get_bible_card(pid: str, kind: str, cid: str, draft: bool = False):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    d = t2c_bible.cards_dir(proj, kind, drafts=draft)
    target = studio_project.safe_path(d, cid + ".md")
    if not target.is_file():
        raise ApiError(404, "找不到設定卡：%s" % cid, "not_found")
    return {"id": cid, "kind": kind, "draft": draft, "markdown": target.read_text(encoding="utf-8")}


@router.put("/{pid}/bible/{kind}/{cid}")
def put_bible_card(pid: str, kind: str, cid: str, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    data = body or {}
    draft = bool(data.get("draft", False))
    md = str(data.get("markdown") or "")
    d = t2c_bible.cards_dir(proj, kind, drafts=draft)
    d.mkdir(parents=True, exist_ok=True)
    target = studio_project.safe_path(d, cid + ".md")
    studio_project.backup(folder, target)
    studio_project.write_atomic(target, md)
    return {"ok": True, "id": cid, "file": target.name}


@router.post("/{pid}/bible/new", status_code=201)
def create_bible_card(pid: str, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    data = body or {}
    kind = "location" if str(data.get("kind")) == "location" else "character"
    cid = re.sub(r"[^a-z0-9_-]+", "_", str(data.get("id") or "").strip().lower()).strip("_")
    name = str(data.get("name") or cid).strip()
    look_en = str(data.get("look_en") or "").strip() or ("A manga character named " + cid if kind == "character" else "A manga location")
    if not cid:
        raise ApiError(400, "請輸入英文 ID（a-z, 0-9, _）", "bad_id")
    d = t2c_bible.cards_dir(proj, kind, drafts=False)
    d.mkdir(parents=True, exist_ok=True)
    target = studio_project.safe_path(d, cid + ".md")
    if target.exists():
        raise ApiError(409, "設定卡已存在：%s" % cid, "exists")
    md = "---\nid: %s\nname: %s\nlook_en: %s\nstatus: confirmed\n---\n\n# %s\n\n" % (cid, name, look_en, name)
    studio_project.write_atomic(target, md)
    return {"ok": True, "id": cid, "kind": kind}


@router.post("/{pid}/bible/accept")
def accept_bible_draft(pid: str, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    data = body or {}
    cid = str(data.get("id") or "").strip()
    kind = str(data.get("kind") or "character")
    if not cid:
        raise ApiError(400, "請指定草稿 ID", "bad_id")
    with common.guard("accept_failed", 400):
        t2c_bible.accept(proj, [cid], kind=kind, force=bool(data.get("force", False)))
    return {"ok": True, "id": cid}


# ---------------------------------------------------------------------------
# 分鏡版型（Layouts）
# ---------------------------------------------------------------------------
@router.get("/{pid}/layouts")
def get_layouts(pid: str):
    folder = common.project_dir(pid)
    with common.guard("layout_failed", 400):
        proj = UnifiedT2CProject(folder)
        pages_data = proj.pages()
        info = proj.layout_info()
    return {
        "page": pages_data.get("page") or {},
        "templates": pages_data.get("templates") or {},
        "layout_info": info,
    }


# ---------------------------------------------------------------------------
# 章節七階段（原著 / 切對話 / 規劃 / 劇本 / 分鏡 / 出圖 / 頁面）
# ---------------------------------------------------------------------------
@router.get("/{pid}/chapters/{chapter}/detail")
def get_chapter_detail(pid: str, chapter: int):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    src_p = proj.source_path(chapter)
    scn_p = proj.scenes_path(chapter)
    pln_p = proj.plan_path(chapter)
    scr_p = proj.script_path(chapter)
    sb_p = proj.storyboard_path(chapter)

    def _read_json(p: Path):
        if not p.is_file():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    # 候選圖（同時相容 renders/chNNN 與 create/renders/chNNN）與目前挑圖 picks
    renders = []
    seen_files = set()
    for rel_dir in ("renders/ch%03d" % chapter, "create/renders/ch%03d" % chapter):
        rdir = folder / rel_dir
        if not rdir.is_dir():
            continue
        for img in sorted(rdir.glob("*.png")):
            if img.name in seen_files:
                continue
            seen_files.add(img.name)
            renders.append({
                "file": img.name,
                "panel_id": img.name.split("_s")[0],
                "url": "/api/create/%s/image?rel=%s/%s" % (pid, rel_dir, img.name),
            })

    picks = t2c_compose.load_picks(proj, chapter)

    composed = []
    for rel_dir in ("create/composed/ch%03d" % chapter, "pages/ch%03d" % chapter, "create/composed"):
        cdir = folder / rel_dir
        if not cdir.is_dir():
            continue
        imgs = sorted(cdir.glob("*.png"))
        if imgs:
            for img in imgs:
                composed.append({"file": img.name, "url": "/api/create/%s/image?rel=%s/%s" % (pid, rel_dir, img.name)})
            break

    c = common.cfg()
    comfy_cfg = c.get("comfy") or {}
    profiles_meta = {
        k: {
            "kind": (v or {}).get("kind", "moss"),
            "default_preset": (v or {}).get("default_preset", "final"),
            "presets": list(((v or {}).get("presets") or {}).keys()),
        }
        for k, v in (comfy_cfg.get("profiles") or {}).items()
        if isinstance(v, dict) and not str(k).startswith("_")
    }

    return {
        "chapter": chapter,
        "source": src_p.read_text(encoding="utf-8") if src_p else "",
        "scenes": _read_json(scn_p),
        "plan": _read_json(pln_p),
        "script": scr_p.read_text(encoding="utf-8") if scr_p.is_file() else "",
        "storyboard": _read_json(sb_p),
        "renders": renders,
        "picks": picks,
        "composed": composed,
        "comfy": {
            "default_profile": proj.comfy_profile() or comfy_cfg.get("default_profile") or "moss",
            "profiles": profiles_meta,
        },
    }


@router.put("/{pid}/chapters/{chapter}/plan")
def put_chapter_plan(pid: str, chapter: int, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    dst = proj.plan_path(chapter)
    studio_project.backup(folder, dst)
    studio_project.write_json_atomic(dst, body or {})
    return {"ok": True, "file": dst.name}


@router.put("/{pid}/chapters/{chapter}/script")
def put_chapter_script(pid: str, chapter: int, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    dst = proj.script_path(chapter)
    studio_project.backup(folder, dst)
    studio_project.write_atomic(dst, str((body or {}).get("text") or ""))
    return {"ok": True, "file": dst.name}


@router.get("/{pid}/chapters/{chapter}/storyboard")
def get_storyboard(pid: str, chapter: int):
    folder = common.project_dir(pid)
    p = folder / "create" / "storyboard" / ("ch%03d.json" % chapter)
    if not p.is_file():
        raise ApiError(404, "找不到第 %d 章的分鏡檔" % chapter, "not_found")
    return {"chapter": chapter, "storyboard": json.loads(p.read_text(encoding="utf-8"))}


@router.put("/{pid}/chapters/{chapter}/storyboard")
def put_storyboard(pid: str, chapter: int, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    data = dict(body or {})
    data["chapter"] = int(chapter)
    dst = folder / "create" / "storyboard" / ("ch%03d.json" % chapter)
    studio_project.backup(folder, dst)
    studio_project.write_json_atomic(dst, data)
    return {"ok": True, "chapter": chapter, "file": dst.name}


class _Reporter:
    """將 Adapter 的 on_event / on_delta 即時串流送到右側任務面板（展開可見思考與撰寫內容）。"""

    def __init__(self, job):
        self.job, self.seg, self.count, self.streaming = job, None, 0, False

    def close(self):
        if self.seg:
            self.job.end(self.seg)
            self.seg = None

    def delta(self, text: str):
        if self.seg and text:
            if not self.streaming:
                self.streaming = True
                self.job.set(phase="streaming")
            self.job.write(self.seg, text)

    def event(self, ev: dict):
        job, kind = self.job, ev.get("kind")
        if kind == "call":
            self.close()
            self.count += 1
            self.seg = "m%d" % self.count
            st = _STAGE_LABELS.get(ev.get("stage"), ev.get("stage") or "生成")
            label = "%s %s%s" % (st, ev.get("label", ""), "（第 %d 次回修）" % ev["attempt"] if ev.get("attempt") else "")
            job.begin(self.seg, label)
            self.streaming = False
            job.set(phase="waiting", note=label)
        elif kind == "fix":
            self.close()
            errs = ev.get("errors") or []
            job.say("驗證沒過（%d 個問題），回給模型修：" % len(errs), "warn")
            for e in errs[:8]:
                job.say("  - %s" % e, "warn")
        elif kind == "retry":
            job.say("重試 %d：%s（等 %.0f 秒）" % (ev.get("attempt", 1), ev.get("error", ""), float(ev.get("wait", 0))), "warn")
        elif kind == "page":
            self.close()
            job.say("✓ %s 第 %d 頁通過" % (_STAGE_LABELS.get(ev.get("stage"), ev.get("stage")), ev.get("page", 0)))
        elif kind == "saved":
            self.close()
            job.say("已存檔：%s" % ev.get("path", ""))


def _adapt_job(job, pid: str, chapter: int, stage: str, want_pages: int | None, force: bool):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    cfg = common.cfg()
    rep = _Reporter(job)

    def prov_for(stage_key: str):
        p = studio_config.get_provider(cfg, stage=stage_key)
        p["api_key"] = studio_config.get_secret(p.get("key_env", ""), common.ROOT, provider_id=p.get("id", ""))
        return p

    prov = prov_for(_STAGE_MAP.get(stage, "adapt"))
    job.say("%s：使用 %s（%s）" % (_STAGE_LABELS.get(stage, stage), prov.get("name") or prov.get("id"), prov.get("model") or "預設"))

    ad = t2c_adapt.Adapter(
        proj,
        prov_for=prov_for,
        should_stop=lambda: bool(job.stopping),
        on_event=rep.event,
        on_delta=rep.delta,
    )
    try:
        if stage == "annotate":
            _, report = ad.run_annotate(chapter, "", force)
            res = {"stage": stage, "report": report}
        elif stage == "plan":
            plan = ad.run_plan(chapter, want_pages, "", force)
            res = {"stage": stage, "pages": len(plan.get("pages") or [])}
        elif stage == "script":
            _, report = ad.run_script(chapter, None, force)
            res = {"stage": stage, "report": report}
        else:
            board = ad.run_storyboard(chapter, None, force)
            res = {"stage": "storyboard", "pages": len(board.get("pages") or [])}
    except t2c_llm.Cancelled:
        rep.close()
        raise JobStopped()
    finally:
        rep.close()
    return res


def _render_job(
    job,
    pid: str,
    chapter: int,
    profile: str | None,
    preset: str | None,
    panel_id: str | None,
    force: bool,
    more: int = 0,
    candidates: int | None = None,
    seed: int | None = None,
    page: int | None = None,
):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    cfg = common.cfg()
    prof = t2c_render.resolve_profile(cfg, proj, profile)
    default_profile = t2c_comfy.default_profile_name(cfg)
    chosen, _, default_preset = t2c_render.resolve_preset(cfg, preset, prof)

    use_candidates = int(candidates) if (candidates and not more and seed is None) else None
    jobs = t2c_render.chapter_jobs(proj, chapter, page=page, panel=panel_id or None, candidates=use_candidates)
    if not jobs:
        raise ValueError("找不到要出圖的分鏡格")

    overwrite = bool(force)
    if more and int(more) > 0:
        t2c_render.plan_more(proj, chapter, jobs, int(more), chosen, default_preset, prof["name"], default_profile)
    elif seed is not None:
        for j in jobs:
            j["run_seeds"] = [int(seed)]
        overwrite = True

    seeds_of = {j["id"]: (j["run_seeds"] if "run_seeds" in j else (j.get("seeds") or [1])) for j in jobs}
    for j in jobs:
        job.item(j["id"], label="%s（%d 張）" % (j["id"], len(seeds_of[j["id"]])), state="pending")
    left = {k: len(v) for k, v in seeds_of.items()}
    total = sum(left.values())
    job.set(progress=(0, total), note="送交 ComfyUI 出圖（%s / %s，共 %d 張）…" % (prof["name"], chosen or "預設", total))

    def on_event(ev):
        kind = ev.get("kind")
        if kind == "start":
            job.item(ev["id"], state="running")
            sz = ev.get("size") or (0, 0)
            job.set(phase="streaming", note="%s seed %s（%dx%d）" % (ev["id"], ev.get("seed"), sz[0], sz[1]))
            return
        left[ev["id"]] = max(0, left.get(ev["id"], 1) - 1)
        job.set(progress=(ev.get("done", 0), ev.get("total", total)))
        if kind == "skip":
            job.say("略過（已存在）%s" % ev.get("file", ""), "dim")
        else:
            job.say("✓ 已出圖：%s" % ev.get("file", ""))
        if left[ev["id"]] <= 0:
            job.item(ev["id"], state="done")

    try:
        t2c_render.render_jobs(
            proj, chapter, jobs, cfg,
            preset_name=chosen or None,
            force=overwrite,
            should_stop=lambda: bool(job.stopping),
            on_event=on_event,
            profile_name=prof["name"],
        )
    except t2c_render.Cancelled:
        raise JobStopped()
    return {"chapter": chapter, "panels": len(jobs), "total": total}


@router.post("/{pid}/chapters/{chapter}/render")
def start_render(pid: str, chapter: int, body: Optional[dict] = Body(default=None)):
    common.project_dir(pid)
    data = body or {}
    profile = str(data.get("profile") or "").strip() or None
    preset = str(data.get("preset") or "").strip() or None
    panel_id = str(data.get("panel_id") or "").strip() or None
    force = bool(data.get("force", False))
    more = int(data.get("more") or 0)
    candidates = int(data["candidates"]) if data.get("candidates") else None
    seed = int(data["seed"]) if data.get("seed") is not None and str(data["seed"]).strip() != "" else None
    page = int(data["page"]) if data.get("page") else None
    if panel_id and more:
        suffix = "（%s +%d張）" % (panel_id, more)
    elif panel_id:
        suffix = "（%s）" % panel_id
    elif page and more:
        suffix = "（第 %d 頁每格 +%d張）" % (page, more)
    elif page:
        suffix = "（第 %d 頁）" % page
    else:
        suffix = "（整章）"
    job = common.runner.start(
        _render_job, pid, chapter, profile, preset, panel_id, force, more, candidates, seed, page,
        kind="t2c_render",
        title="第 %d 章 · ComfyUI 出圖%s" % (chapter, suffix),
    )
    return {"job": job.summary()}


@router.get("/{pid}/chapters/{chapter}/panel-prompt")
def get_panel_prompt(pid: str, chapter: int, panel: str = "", profile: str = ""):
    """取得單格編譯後的正／負向提示詞與目前手動覆寫內容。"""
    folder = common.project_dir(pid)
    panel_id = str(panel or "").strip()
    if not panel_id:
        raise ApiError(400, "請指定 panel ID", "bad_panel")
    proj = UnifiedT2CProject(folder)
    cfg = common.cfg()
    with common.guard("prompt_failed", 400):
        board = proj.load_storyboard(chapter)
        target = None
        for pg in board.get("pages") or []:
            for item in pg.get("panels") or []:
                item_id = item.get("id") or "p%03d_k%s" % (int(pg.get("page") or 0), item.get("slot"))
                if item_id == panel_id:
                    target = item
                    break
        if target is None:
            raise ApiError(404, "分鏡裡找不到格：%s" % panel_id, "not_found")
        prof = t2c_render.resolve_profile(cfg, proj, profile or None)
        compiled_jobs = t2c_compile.compile_chapter(proj, board)
        job_spec = next((j for j in compiled_jobs if j.get("id") == panel_id), None)
        prompt_text = ""
        if job_spec:
            raw_p = job_spec.get("prompt")
            prompt_text = json.dumps(raw_p, ensure_ascii=False, indent=2) if isinstance(raw_p, (dict, list)) else str(raw_p or "")
        return {
            "panel": panel_id,
            "profile": prof.get("name", ""),
            "kind": prof.get("kind", "moss"),
            "compiled_prompt": prompt_text,
            "negative": str(prof.get("negative") or ""),
            "edit": target.get("prompt") if isinstance(target.get("prompt"), dict) else {},
        }


@router.post("/{pid}/chapters/{chapter}/panel-prompt")
def save_panel_prompt(pid: str, chapter: int, body: Optional[dict] = Body(default=None)):
    """儲存單格提示詞微調（add / negative_add / replace / negative_replace）至分鏡檔。"""
    folder = common.project_dir(pid)
    data = body or {}
    panel_id = str(data.get("panel") or "").strip()
    edit = data.get("edit")
    if not panel_id or not isinstance(edit, dict):
        raise ApiError(400, "請指定 panel 與 edit 物件", "bad_request")
    proj = UnifiedT2CProject(folder)
    with common.guard("prompt_save_failed", 400):
        clean = t2c_compile.prompt_edit({"prompt": edit})
        board = proj.load_storyboard(chapter)
        target = None
        for pg in board.get("pages") or []:
            for item in pg.get("panels") or []:
                item_id = item.get("id") or "p%03d_k%s" % (int(pg.get("page") or 0), item.get("slot"))
                if item_id == panel_id:
                    target = item
                    break
        if target is None:
            raise ApiError(404, "分鏡裡找不到格：%s" % panel_id, "not_found")
        if clean:
            target["prompt"] = clean
        else:
            target.pop("prompt", None)
        dst = proj.storyboard_path(chapter)
        studio_project.backup(folder, dst)
        studio_project.write_json_atomic(dst, board)
    return get_panel_prompt(pid, chapter, panel=panel_id, profile=str(data.get("profile") or ""))


@router.delete("/{pid}/chapters/{chapter}/renders/{filename}")
def delete_panel_render(pid: str, chapter: int, filename: str):
    """刪除單張候選圖（同時檢查 renders/chNNN 與 create/renders/chNNN）。"""
    folder = common.project_dir(pid)
    removed = False
    for rel_dir in ("renders/ch%03d" % chapter, "create/renders/ch%03d" % chapter):
        target = studio_project.safe_path(folder, rel_dir, filename)
        if target.is_file():
            target.unlink()
            removed = True
    if not removed:
        raise ApiError(404, "找不到候選圖：%s" % filename, "not_found")
    return {"ok": True, "removed": filename}


@router.post("/{pid}/chapters/{chapter}/pick")
def pick_panel_render(pid: str, chapter: int, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    data = body or {}
    panel_id = str(data.get("panel_id") or "").strip()
    image = str(data.get("image") or "").strip()
    if not panel_id or not image:
        raise ApiError(400, "請指定 panel_id 與 image", "bad_pick")
    picks = t2c_compose.load_picks(proj, chapter)
    picks[panel_id] = t2c_compose.check_pick(panel_id, {"image": image})
    t2c_compose.save_picks(proj, chapter, picks)
    return {"ok": True, "panel_id": panel_id, "image": image}


@router.post("/{pid}/chapters/{chapter}/adapt")
def start_adapt_stage(pid: str, chapter: int, body: Optional[dict] = Body(default=None)):
    common.project_dir(pid)
    data = body or {}
    stage = str(data.get("stage") or "plan").lower()
    if stage not in _STAGE_MAP:
        raise ApiError(400, "未知的階段：%s" % stage, "bad_stage")
    want_pages = int(data["want_pages"]) if data.get("want_pages") else None
    force = bool(data.get("force", True))
    job = common.runner.start(
        _adapt_job, pid, chapter, stage, want_pages, force,
        kind="t2c_" + stage,
        title="第 %d 章 · %s" % (chapter, _STAGE_LABELS[stage]),
    )
    return {"job": job.summary()}


@router.post("/{pid}/chapters/{chapter}/compile")
def compile_storyboard(pid: str, chapter: int):
    """檢查並編譯第 N 章分鏡（驗證結構並產生每格 prompt 清單）。"""
    folder = common.project_dir(pid)
    with common.guard("compile_failed", 400):
        proj = UnifiedT2CProject(folder)
        sb = proj.load_storyboard(chapter)
        compiled = t2c_compile.compile_chapter(proj, sb)
        out_path = proj.build_dir() / ("ch%03d_compiled.json" % chapter)
        studio_project.backup(folder, out_path)
        studio_project.write_json_atomic(out_path, compiled)
    return {
        "ok": True,
        "chapter": chapter,
        "panels": len(compiled.get("panels") or []) if isinstance(compiled, dict) else len(compiled),
        "file": out_path.name,
    }


def _compose_job(job, pid: str, chapter: int):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    cfg = common.cfg()
    sb = proj.load_storyboard(chapter)
    out_dir = proj.pages_dir() / ("ch%03d" % chapter)
    out_dir.mkdir(parents=True, exist_ok=True)
    job.set(note="第 %d 章：組版與嵌字輸出…" % chapter)
    t2c_compose.compose_chapter(proj, chapter, sb, out_dir=out_dir, lettering=cfg.get("lettering"))
    return {"chapter": chapter, "out_dir": str(out_dir)}


@router.post("/{pid}/chapters/{chapter}/compose")
def start_compose(pid: str, chapter: int):
    common.project_dir(pid)
    job = common.runner.start(_compose_job, pid, chapter, kind="t2c_compose", title="第 %d 章 · 組版與嵌字" % chapter)
    return {"job": job.summary()}


@router.get("/{pid}/chapters/{chapter}/export/{fmt}")
def export_chapter_file(pid: str, chapter: int, fmt: str, page: int = 0, single: bool = False, override: bool = False):
    folder = common.project_dir(pid)
    proj = UnifiedT2CProject(folder)
    if fmt not in ("pdf", "cbz", "zip"):
        raise ApiError(400, "格式必須是 pdf / cbz / zip", "bad_fmt")
    with common.guard("export_failed", 400):
        out_path, _warnings = t2c_export.export_chapter(proj, chapter, fmt, page=int(page) or None,
                                                         spread=not single, override=bool(override))
    return FileResponse(out_path, filename=out_path.name)


@router.get("/qa-gate")
def chapter_qa_gate(project: str = "", chapter: int = 1, page: int = 0):
    """交付前 QA 閘門（頁面分頁用）：project 可傳專案路徑或 ID；回傳 {ready, blockers, warnings}。
    沒有 T2C 分鏡但有翻譯定稿成品頁時，改用成品頁的檢查（第 1 章＝整本）。"""
    with common.guard("qa_gate_failed", 400):
        proj = t2c_project(project)
        n = t2c_chapter(chapter)
        if c2t_final.mode_for(proj, n):
            return c2t_final.qa(proj.root, page=int(page) or None)
        return t2c_export.qa_gate(proj, n, page=int(page) or None)


@router.get("/export/{fmt}")
def export_chapter_by_project(project: str = "", chapter: int = 1, fmt: str = "pdf", page: int = 0,
                              single: bool = False, override: bool = False):
    """頁面分頁下載：project 可傳專案路徑或 ID；QA 阻擋要 override=1 才照樣輸出。"""
    fmt = str(fmt or "").lower()
    if fmt not in ("pdf", "cbz", "zip"):
        raise ApiError(400, "格式必須是 pdf / cbz / zip", "bad_fmt")
    with common.guard("export_failed", 400):
        proj = t2c_project(project)
        n = t2c_chapter(chapter)
        if c2t_final.mode_for(proj, n):
            out_path, _warnings = c2t_final.export_book(proj.root, fmt, page=int(page) or None,
                                                        single=bool(single), override=bool(override))
        else:
            out_path, _warnings = t2c_export.export_chapter(proj, n, fmt, page=int(page) or None,
                                                            spread=not single, override=bool(override))
    return FileResponse(out_path, filename=out_path.name)


@router.get("/{pid}/image")
def get_create_image(pid: str, rel: str = ""):
    folder = common.project_dir(pid)
    target = studio_project.safe_path(folder, rel)
    if not target.is_file():
        raise ApiError(404, "找不到圖片：%s" % rel, "not_found")
    return FileResponse(target, media_type="image/png")
