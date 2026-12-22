"""漫畫翻譯、無痕擦字與嵌字 API（掛載 modules.c2t 至統一 comic.json 專案結構）。"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body
from fastapi.responses import FileResponse, PlainTextResponse, Response

from fekit import ApiError

from modules.c2t import cast as c2t_cast
from modules.c2t import export as c2t_export
from modules.c2t import glossary as c2t_glossary
from modules.c2t import magi_env as c2t_magi
from modules.c2t import ocr as c2t_ocr
from modules.c2t import psd as c2t_psd
from modules.c2t import typeset as c2t_typeset
from modules.c2t import vision_local, vlm
from studio import config as studio_config
from studio import llama_mgr, models_mgr
from studio import project as studio_project

from . import common

router = APIRouter(prefix="/api/translate", tags=["translate"])

_PAGE_RE = re.compile(r"^p(\d+)\.png$", re.I)


def _page_list(folder: Path) -> list[tuple[int, Path]]:
    pages_dir = folder / "source" / "pages"
    if not pages_dir.is_dir():
        return []
    out = []
    for p in sorted(pages_dir.glob("p*.png")):
        m = _PAGE_RE.match(p.name)
        if m:
            out.append((int(m.group(1)), p))
    out.sort(key=lambda x: x[0])
    return out


def _ocr_path(folder: Path, page: int) -> Path:
    return folder / "translate" / "ocr" / ("p%03d.json" % page)


def _mask_path(folder: Path, page: int) -> Path:
    return folder / "translate" / "mask" / ("p%03d.png" % page)


def _clean_path(folder: Path, page: int) -> Path:
    return folder / "translate" / "clean" / ("p%03d.png" % page)


def _rendered_path(folder: Path, page: int) -> Path:
    return folder / "translate" / "rendered" / ("p%03d.png" % page)


def _translated_png(folder, page, base_path, ocr_data, reading, clean_base):
    """譯嵌輸出。專案有啟用組版後處理（project.yaml 的 finish）時先套在底圖，再畫字。"""
    from modules.t2c import translate_finish
    return translate_finish.render_page_png(folder, page, base_path, ocr_data, reading=reading, clean_base=clean_base)


def _read_ocr(folder: Path, page: int) -> dict | None:
    p = _ocr_path(folder, page)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _count_blocks(ocr_data: dict | None) -> int:
    if not isinstance(ocr_data, dict):
        return 0
    total = 0
    for panel in ocr_data.get("panels") or []:
        total += len(panel.get("items") or [])
    return total


_OCR_STATS_CACHE: dict = {}
_OCR_STATS_LOCK = threading.Lock()
_OCR_STATS_MAX = 4000


def _ocr_stats(folder: Path, page: int) -> tuple[bool, int]:
    """(有沒有 OCR 檔, 條目數)；用 (mtime, 大小) 快取，總覽不用每次重讀所有 OCR JSON。"""
    path = _ocr_path(folder, page)
    try:
        st = path.stat()
    except OSError:
        return False, 0
    key = str(path)
    with _OCR_STATS_LOCK:
        hit = _OCR_STATS_CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2], hit[3]
    data = _read_ocr(folder, page)
    has_ocr = data is not None
    count = _count_blocks(data) if has_ocr else 0
    with _OCR_STATS_LOCK:
        _OCR_STATS_CACHE[key] = (st.st_mtime_ns, st.st_size, has_ocr, count)
        if len(_OCR_STATS_CACHE) > _OCR_STATS_MAX:
            for stale in list(_OCR_STATS_CACHE)[: len(_OCR_STATS_CACHE) - _OCR_STATS_MAX]:
                _OCR_STATS_CACHE.pop(stale, None)
    return has_ocr, count


@router.get("/{pid}/overview")
def translate_overview(pid: str):
    folder = common.project_dir(pid)
    pages = []
    for idx, p in _page_list(folder):
        has_ocr, block_count = _ocr_stats(folder, idx)
        ren = _rendered_path(folder, idx)
        pages.append({
            "index": idx,
            "file": p.name,
            "has_ocr": has_ocr,
            "block_count": block_count,
            "has_clean": _clean_path(folder, idx).is_file(),
            "has_rendered": ren.is_file(),
            "mtime": ren.stat().st_mtime if ren.is_file() else 0,
        })
    glossary_count = len(c2t_glossary.load(folder / "bible"))
    return {"pages": pages, "glossary_count": glossary_count}


@router.get("/{pid}/pages/{page}/ocr")
def get_page_ocr(pid: str, page: int):
    folder = common.project_dir(pid)
    data = _read_ocr(folder, page)
    if data is None:
        return {"page": page, "exists": False, "data": {"page": page, "panels": []}}
    return {"page": page, "exists": True, "data": data}


@router.put("/{pid}/pages/{page}/ocr")
def put_page_ocr(pid: str, page: int, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    data = dict(body or {})
    data["page"] = int(page)
    dst = _ocr_path(folder, page)
    studio_project.backup(folder, dst)
    studio_project.write_json_atomic(dst, data)
    return {"ok": True, "page": page, "block_count": _count_blocks(data)}


@router.post("/{pid}/pages/{page}/render")
def render_page_endpoint(pid: str, page: int):
    """依 translate/ocr/pNNN.json 與無字底圖（或原圖）執行繁中嵌字，存檔至 translate/rendered/pNNN.png。"""
    folder = common.project_dir(pid)
    src = folder / "source" / "pages" / ("p%03d.png" % page)
    if not src.is_file():
        raise ApiError(404, "找不到第 %d 頁原圖" % page, "not_found")
    ocr_data = _read_ocr(folder, page)
    if not ocr_data:
        raise ApiError(400, "尚未建立第 %d 頁的 OCR/譯文資料" % page, "no_ocr")

    meta = studio_project.read_meta(folder)
    clean_p = _clean_path(folder, page)
    out_p = _rendered_path(folder, page)
    studio_project.backup(folder, out_p)

    with common.guard("render_failed", 400):
        has_clean = clean_p.is_file()
        png_bytes = _translated_png(folder, page, clean_p if has_clean else src, ocr_data,
                                    str(meta.get("reading") or "rtl"), has_clean)
        studio_project.write_atomic(out_p, png_bytes)

    return {
        "ok": True,
        "page": page,
        "url": "/api/translate/%s/pages/%d/rendered" % (pid, page),
    }


@router.get("/{pid}/pages/{page}/rendered")
def get_rendered_page(pid: str, page: int, w: int = 0):
    """嵌字成品頁；w > 0 時回傳寬 w 的 JPEG 縮圖（卡片檢視用）。"""
    folder = common.project_dir(pid)
    p = _rendered_path(folder, page)
    if not p.is_file():
        raise ApiError(404, "尚未產生第 %d 頁嵌字成品" % page, "not_found")
    if w > 0:
        return common.thumbnail_response(p, w)
    return FileResponse(p, media_type="image/png")


@router.get("/{pid}/pages/{page}/clean")
def get_clean_page(pid: str, page: int):
    folder = common.project_dir(pid)
    p = _clean_path(folder, page)
    if not p.is_file():
        raise ApiError(404, "尚未產生第 %d 頁無字底圖" % page, "not_found")
    return FileResponse(p, media_type="image/png")


def _resolve_c2t_models_dir(cfg: dict) -> Path:
    """依序在 models.dir 與 extra_dirs 中尋找已裝齊 CTD / manga-ocr 的目錄。"""
    candidates = [studio_config.models_dir(cfg, common.ROOT)] + studio_config.extra_model_dirs(cfg, common.ROOT)
    for d in candidates:
        if d.is_dir() and vision_local.models_status(d).get("ocr_ready"):
            return d
    for d in candidates:
        if d.is_dir() and vision_local.models_status(d).get("ready"):
            return d
    return candidates[0]


def _chinese_mode(cfg: dict) -> str:
    raw = str((cfg.get("ocr") or {}).get("opencc") or "s2twp").strip().lower()
    return {"s2twp": "tw", "s2t": "hk", "t2s": "sc", "off": "none", "none": "none"}.get(raw, "tw")


def _ensure_llama_if_needed(job, cfg: dict, prov: dict, mdir: Path) -> str:
    """若使用本機 local_ocr / llama.cpp，自動定位 Sakura/指定模型並依 auto_start 拉起 llama-server。"""
    if not (vlm.is_local_ocr(prov) and vlm.is_local_url(prov.get("base_url") or "")):
        return ""
    linfo = llama_mgr.resolve_config(cfg, mdir)
    # 若 model_path 不在主 models_dir，試著從 models_mgr（含 extra_dirs）找預設 Sakura
    if linfo["using_default_model"] and not Path(linfo["model_path"]).is_file():
        found = models_mgr.find_installed("sakura_1_5b", cfg, common.ROOT)
        if found is not None:
            linfo["model_path"] = str(found)
            cfg = dict(cfg)
            cfg["llama"] = dict(cfg.get("llama") or {}, model_path=str(found))
    if not llama_mgr.probe_alive(linfo["host"], linfo["port"], timeout=0.8) and linfo["auto_start"]:
        if job is not None:
            job.set(note="啟動本機 llama-server 載入翻譯模型…")
        llama_mgr.start(cfg, mdir)
    return str(linfo.get("model_path") or "")


def _run_page_pipeline(folder: Path, page: int, cfg: dict, meta: dict, *, job=None, prev_context: str = "") -> dict:
    src = folder / "source" / "pages" / ("p%03d.png" % page)
    if not src.is_file():
        raise ValueError("找不到第 %d 頁原圖" % page)
    mdir = _resolve_c2t_models_dir(cfg)
    reading = str(meta.get("reading") or "rtl")
    ocr_opts = cfg.get("ocr") or {}

    # 1. OCR ＋ 翻譯（若尚無 OCR 檔）
    ocr_data = _read_ocr(folder, page)
    if ocr_data is None:
        prov = studio_config.get_provider(cfg, stage="translate")
        llama_model_path = _ensure_llama_if_needed(job, cfg, prov, mdir)
        if job is not None:
            job.set(note="第 %d 頁：CTD ＋ manga-ocr 辨識並翻譯…" % page)
        glossary_items = c2t_glossary.load(folder / "bible")
        ocr_data = c2t_ocr.ocr_page(
            prov,
            src,
            page,
            source_lang=meta.get("source_lang") or ocr_opts.get("default_source_lang") or "日文",
            target_lang=meta.get("target_lang") or ocr_opts.get("default_target_lang") or "繁體中文（台灣用語）",
            reading=reading,
            context=prev_context,
            glossary=glossary_items,
            root=common.ROOT,
            models_dir=mdir,
            llama_model_path=llama_model_path,
            chinese_mode=_chinese_mode(cfg),
            fit=ocr_opts.get("fit_length") is not False,
            max_edge=int(ocr_opts.get("max_edge") or 1600),
            jpeg_quality=int(ocr_opts.get("jpeg_quality") or 88),
            should_stop=(lambda: bool(job.stopping)) if job is not None else None,
        )
        ocr_data["page"] = page
        studio_project.write_json_atomic(_ocr_path(folder, page), ocr_data)

    if job is not None:
        job.checkpoint()

    # 2. 無痕擦字（若 CTD + LaMa 就緒且尚無 clean）
    clean_p = _clean_path(folder, page)
    if not clean_p.is_file():
        st = vision_local.models_status(mdir)
        if st.get("ready"):
            if job is not None:
                job.set(note="第 %d 頁：CTD 遮罩＋LaMa 無痕擦字…" % page)
            mask_p = _mask_path(folder, page)
            mask_p.parent.mkdir(parents=True, exist_ok=True)
            clean_p.parent.mkdir(parents=True, exist_ok=True)
            det = vision_local.detect_comic_text(src, mdir, reading=reading)
            det["mask"].save(mask_p, format="PNG")
            vision_local.inpaint_comic_page(src, det["mask"], mdir, out_path=clean_p)
            if det.get("boxes"):
                ocr_data = vision_local.align_boxes_to_ocr(ocr_data, det["boxes"], det.get("joined"))
                studio_project.write_json_atomic(_ocr_path(folder, page), ocr_data)

    if job is not None:
        job.checkpoint()

    # 3. 嵌字成品
    if job is not None:
        job.set(note="第 %d 頁：嵌字並存檔成品圖…" % page)
    out_p = _rendered_path(folder, page)
    has_clean = clean_p.is_file()
    png_bytes = _translated_png(folder, page, clean_p if has_clean else src, ocr_data, reading, has_clean)
    studio_project.write_atomic(out_p, png_bytes)
    return {"page": page, "blocks": _count_blocks(ocr_data), "context": c2t_ocr.page_context(ocr_data)}


def _single_page_job(job, pid: str, page: int):
    folder = common.project_dir(pid)
    job.set(progress=(0, 3), note="處理第 %d 頁…" % page)
    prev_ctx = c2t_ocr.page_context(_read_ocr(folder, page - 1)) if page > 1 else ""
    res = _run_page_pipeline(folder, page, common.cfg(), studio_project.read_meta(folder), job=job, prev_context=prev_ctx)
    job.set(progress=(3, 3), note="第 %d 頁完成" % page)
    return res


def _all_pages_job(job, pid: str, start_page: int | None = None, end_page: int | None = None, force: bool = False):
    folder = common.project_dir(pid)
    cfg = common.cfg()
    meta = studio_project.read_meta(folder)
    pages = _page_list(folder)
    if not pages:
        raise ValueError("專案尚無原圖（source/pages/ 是空的）")
    if start_page is not None:
        pages = [item for item in pages if item[0] >= int(start_page)]
    if end_page is not None:
        pages = [item for item in pages if item[0] <= int(end_page)]
    if not pages:
        raise ValueError("指定頁碼範圍內沒有原圖")
    done = 0
    prev_ctx = ""
    for idx, _p in pages:
        job.checkpoint()
        if not force and _rendered_path(folder, idx).is_file():
            prev_ctx = c2t_ocr.page_context(_read_ocr(folder, idx)) or prev_ctx
            done += 1
            continue
        job.set(progress=(done, len(pages)), note="處理第 %d 頁（%d/%d）…" % (idx, done + 1, len(pages)))
        res = _run_page_pipeline(folder, idx, cfg, meta, job=job, prev_context=prev_ctx)
        prev_ctx = res.get("context") or prev_ctx
        done += 1
    job.set(progress=(len(pages), len(pages)), note="完成（%d 頁）" % len(pages))
    return {"done": done, "total": len(pages)}


@router.post("/{pid}/pages/{page}/pipeline")
def start_page_pipeline(pid: str, page: int):
    common.project_dir(pid)
    job = common.runner.start(_single_page_job, pid, page, kind="translate_page", title="翻譯與嵌字：第 %d 頁" % page)
    return {"job": job.summary()}


@router.post("/{pid}/run-all")
def start_all_pipeline(pid: str, body: Optional[dict] = Body(default=None)):
    common.project_dir(pid)
    data = body or {}
    sp = data.get("start_page")
    ep = data.get("end_page")
    force = bool(data.get("force", False))
    label = "翻譯與嵌字（第 %s–%s 頁）" % (sp, ep) if (sp or ep) else "全書翻譯與嵌字（斷點續跑）"
    job = common.runner.start(_all_pages_job, pid, sp, ep, force, kind="translate_all", title=label)
    return {"job": job.summary()}


def _retranslate_job(job, pid: str, opts: dict):
    folder = common.project_dir(pid)
    cfg = common.cfg()
    meta = studio_project.read_meta(folder)
    reading = str(meta.get("reading") or "rtl")
    ocr_opts = cfg.get("ocr") or {}
    mdir = _resolve_c2t_models_dir(cfg)
    prov = studio_config.get_provider(cfg, stage="translate")
    pages = opts.get("pages")
    start, end = opts.get("start_page"), opts.get("end_page")
    targets = []
    for idx, _p in _page_list(folder):
        if pages is not None and idx not in pages:
            continue
        if start is not None and idx < int(start):
            continue
        if end is not None and idx > int(end):
            continue
        targets.append(idx)
    if not targets:
        raise ValueError("沒有可重新翻譯的頁面")
    llama_model_path = _ensure_llama_if_needed(job, cfg, prov, mdir) if vlm.is_local_ocr(prov) else ""
    glossary_items = c2t_glossary.load(folder / "bible")
    target_lang = (meta.get("target_lang") or ocr_opts.get("default_target_lang")
                   or "繁體中文（台灣用語）")
    chinese_mode = _chinese_mode(cfg)
    job.set(progress=(0, len(targets)), note="重新翻譯 %d 頁（術語表 %d 條）" % (len(targets), len(glossary_items)))
    done = changed = 0
    for page in targets:
        job.checkpoint()
        ocr_data = _read_ocr(folder, page)
        if ocr_data is None:
            done += 1
            continue
        job.set(note="第 %d 頁：重新翻譯（套用術語表）" % page)
        new_data = c2t_ocr.retranslate_page(
            prov, ocr_data, page, target_lang=target_lang, reading=reading,
            root=common.ROOT, should_stop=lambda: bool(job.stopping),
            glossary=glossary_items, llama_model_path=llama_model_path, chinese_mode=chinese_mode,
            fit=ocr_opts.get("fit_length") is not False,
        )
        studio_project.backup(folder, _ocr_path(folder, page))
        studio_project.write_json_atomic(_ocr_path(folder, page), new_data)
        if _rendered_path(folder, page).is_file():
            clean_p = _clean_path(folder, page)
            src_p = folder / "source" / "pages" / ("p%03d.png" % page)
            has_clean = clean_p.is_file()
            png_bytes = _translated_png(folder, page, clean_p if has_clean else src_p, new_data, reading, has_clean)
            studio_project.write_atomic(_rendered_path(folder, page), png_bytes)
        changed += 1
        done += 1
        job.set(progress=(done, len(targets)), note="第 %d/%d 頁完成" % (done, len(targets)))
    return {"done": done, "changed": changed, "total": len(targets), "glossary": len(glossary_items)}


@router.post("/{pid}/retranslate")
def start_retranslate(pid: str, body: Optional[dict] = Body(default=None)):
    """用既有 OCR 原文重新翻譯（不重跑 OCR），套用目前在 bible/glossary.tsv 的術語表；
    已有成品頁的頁面會一併重新嵌字。可傳 pages（清單）或 start_page／end_page；沒給就是全書。"""
    common.project_dir(pid)
    data = body or {}
    pages = data.get("pages")
    if isinstance(pages, list):
        pages = sorted({int(x) for x in pages})
    else:
        pages = None
    opts = {"pages": pages, "start_page": data.get("start_page"), "end_page": data.get("end_page")}
    label = "套用術語表重新翻譯（%d 頁）" % len(pages) if pages else "套用術語表重新翻譯"
    job = common.runner.start(_retranslate_job, pid, opts, kind="translate_retranslate", title=label)
    return {"job": job.summary()}


def _collect_ocr_pages(folder: Path) -> list[dict]:
    out = []
    for idx, _p in _page_list(folder):
        d = _read_ocr(folder, idx)
        if d is not None:
            d = dict(d)
            d.setdefault("page", idx)
            out.append(d)
    return out


@router.get("/{pid}/export/script")
def export_script(pid: str, bilingual: bool = False):
    folder = common.project_dir(pid)
    meta = studio_project.read_meta(folder)
    md = c2t_export.to_script_markdown(meta, _collect_ocr_pages(folder), bilingual=bilingual)
    return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")


@router.get("/{pid}/export/novel")
def export_novel(pid: str):
    folder = common.project_dir(pid)
    meta = studio_project.read_meta(folder)
    txt = c2t_export.to_novel_text(meta, _collect_ocr_pages(folder))
    return PlainTextResponse(txt, media_type="text/plain; charset=utf-8")


@router.get("/{pid}/export/cbz")
def export_cbz(pid: str):
    import io
    import zipfile

    folder = common.project_dir(pid)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx, src_p in _page_list(folder):
            ren = _rendered_path(folder, idx)
            target = ren if ren.is_file() else src_p
            zf.write(target, arcname="p%03d.png" % idx)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.comicbook+zip",
        headers={"Content-Disposition": 'attachment; filename="%s.cbz"' % pid},
    )


@router.get("/{pid}/export/images")
def export_images(pid: str, format: str = "jpg", quality: int = 85):
    """全書成品頁打包成 JPG／PNG 壓縮檔（ZIP）：JPG 壓縮方便分享，PNG 無損。

    已嵌字的頁面用成品頁；還沒嵌字的用原圖代替（和 PDF／CBZ 一致）。
    """
    import io
    import zipfile
    from PIL import Image

    folder = common.project_dir(pid)
    pages = _page_list(folder)
    if not pages:
        raise ApiError(400, "沒有可匯出的頁面", "no_pages")
    fmt = str(format or "jpg").lower()
    if fmt in ("jpg", "jpeg"):
        fmt = "jpg"
    elif fmt != "png":
        raise ApiError(400, "格式要是 jpg 或 png", "bad_fmt")
    quality = max(1, min(95, int(quality or 85)))
    with common.guard("export_failed", 400):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, src_p in pages:
                ren = _rendered_path(folder, idx)
                target = ren if ren.is_file() else src_p
                if fmt == "png":
                    zf.writestr("p%03d.png" % idx, target.read_bytes())
                    continue
                with Image.open(target) as im:
                    out = io.BytesIO()
                    im.convert("RGB").save(out, format="JPEG", quality=quality, optimize=True)
                zf.writestr("p%03d.jpg" % idx, out.getvalue())
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="%s_%s.zip"' % (pid, fmt)},
    )


# ---------------------------------------------------------------------------
# 1. 字體清單 & SVG 嵌字即時預覽／存檔
# ---------------------------------------------------------------------------
@router.get("/fonts")
def list_fonts():
    return {"fonts": [{"id": k, "name": v} for k, v in c2t_typeset.FONT_PRESETS]}


@router.post("/{pid}/pages/{page}/typeset/preview")
def typeset_preview(pid: str, page: int, body: Optional[dict] = Body(default=None)):
    """依傳入的 OCR/排版 JSON 即時預覽嵌字 PNG（不寫檔）。"""
    folder = common.project_dir(pid)
    src = folder / "source" / "pages" / ("p%03d.png" % page)
    if not src.is_file():
        raise ApiError(404, "找不到第 %d 頁原圖" % page, "not_found")
    meta = studio_project.read_meta(folder)
    ocr_data = dict(body or _read_ocr(folder, page) or {"page": page, "panels": []})
    clean_p = _clean_path(folder, page)
    has_clean = clean_p.is_file()
    with common.guard("preview_failed", 400):
        png_bytes = _translated_png(folder, page, clean_p if has_clean else src, ocr_data,
                                    str(meta.get("reading") or "rtl"), has_clean)
    return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/{pid}/pages/{page}/typeset/save")
def typeset_save(pid: str, page: int, body: Optional[dict] = Body(default=None)):
    """儲存 OCR/SVG 排版微調並輸出正式 translate/rendered/pNNN.png。"""
    folder = common.project_dir(pid)
    src = folder / "source" / "pages" / ("p%03d.png" % page)
    if not src.is_file():
        raise ApiError(404, "找不到第 %d 頁原圖" % page, "not_found")
    ocr_data = dict(body or {})
    ocr_data["page"] = int(page)
    ocr_p = _ocr_path(folder, page)
    studio_project.backup(folder, ocr_p)
    studio_project.write_json_atomic(ocr_p, ocr_data)

    meta = studio_project.read_meta(folder)
    clean_p = _clean_path(folder, page)
    has_clean = clean_p.is_file()
    out_p = _rendered_path(folder, page)
    studio_project.backup(folder, out_p)
    with common.guard("save_failed", 400):
        png_bytes = _translated_png(folder, page, clean_p if has_clean else src, ocr_data,
                                    str(meta.get("reading") or "rtl"), has_clean)
        studio_project.write_atomic(out_p, png_bytes)
    return {"ok": True, "page": page, "url": "/api/translate/%s/pages/%d/rendered" % (pid, page)}


# ---------------------------------------------------------------------------
# 2. 術語表 / 說話者統計 / 全書尋找取代
# ---------------------------------------------------------------------------
@router.get("/{pid}/glossary")
def get_glossary(pid: str):
    folder = common.project_dir(pid)
    entries = c2t_glossary.load(folder / "bible")
    return {"entries": entries, "tsv": c2t_glossary.to_tsv(entries)}


@router.put("/{pid}/glossary")
def put_glossary(pid: str, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    data = body or {}
    if isinstance(data.get("text"), str):
        entries = c2t_glossary.parse(data["text"])
    elif isinstance(data.get("entries"), list):
        entries = data["entries"]
    else:
        entries = []
    gdir = folder / "bible"
    gdir.mkdir(parents=True, exist_ok=True)
    studio_project.backup(folder, c2t_glossary.path_for(gdir))
    c2t_glossary.save(gdir, entries)
    return {"ok": True, "count": len(entries), "entries": entries}


@router.get("/{pid}/glossary.tsv")
def download_glossary_tsv(pid: str):
    folder = common.project_dir(pid)
    entries = c2t_glossary.load(folder / "bible")
    return PlainTextResponse(
        c2t_glossary.to_tsv(entries),
        media_type="text/tab-separated-values; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="%s_glossary.tsv"' % pid},
    )


@router.get("/{pid}/speakers")
def list_speakers(pid: str):
    folder = common.project_dir(pid)
    counts: dict[str, int] = {}
    for idx, _p in _page_list(folder):
        doc = _read_ocr(folder, idx)
        if not doc:
            continue
        for panel in doc.get("panels") or []:
            for item in panel.get("items") or []:
                sp = str(item.get("speaker") or "").strip()
                if sp:
                    counts[sp] = counts.get(sp, 0) + 1
    out = [{"name": k, "count": v} for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return {"speakers": out}


@router.post("/{pid}/replace")
def replace_text(pid: str, body: Optional[dict] = Body(default=None)):
    """全書或單頁尋找取代（target: translation / speaker / original）。"""
    folder = common.project_dir(pid)
    data = body or {}
    find_str = str(data.get("find") or "")
    repl_str = str(data.get("replace") or "")
    target = str(data.get("target") or "translation")
    only_page = int(data["page"]) if data.get("page") else None
    if not find_str:
        raise ApiError(400, "請輸入要尋找的文字", "bad_find")
    if target not in ("translation", "speaker", "original"):
        raise ApiError(400, "不合法的取代欄位：%s" % target, "bad_target")

    pages_changed = 0
    hits = 0
    for idx, _p in _page_list(folder):
        if only_page is not None and idx != only_page:
            continue
        doc = _read_ocr(folder, idx)
        if not doc:
            continue
        changed = False
        for panel in doc.get("panels") or []:
            for item in panel.get("items") or []:
                val = str(item.get(target) or "")
                if find_str in val:
                    n = val.count(find_str)
                    item[target] = val.replace(find_str, repl_str)
                    hits += n
                    changed = True
        if changed:
            ocr_p = _ocr_path(folder, idx)
            studio_project.backup(folder, ocr_p)
            studio_project.write_json_atomic(ocr_p, doc)
            pages_changed += 1
    return {"ok": True, "hits": hits, "pages_changed": pages_changed}


# ---------------------------------------------------------------------------
# 3. 單頁／全書一鍵繁簡互換（OpenCC）
# ---------------------------------------------------------------------------
@router.post("/{pid}/convert-chinese")
def convert_chinese_endpoint(pid: str, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    data = body or {}
    mode = str(data.get("mode") or "tw").strip().lower()
    only_page = int(data["page"]) if data.get("page") else None
    if mode not in ("tw", "hk", "sc"):
        raise ApiError(400, "mode 只能是 tw / hk / sc", "bad_mode")

    converted = 0
    for idx, _p in _page_list(folder):
        if only_page is not None and idx != only_page:
            continue
        doc = _read_ocr(folder, idx)
        if not doc:
            continue
        updated = c2t_ocr.convert_page_chinese(doc, mode=mode)
        ocr_p = _ocr_path(folder, idx)
        studio_project.backup(folder, ocr_p)
        studio_project.write_json_atomic(ocr_p, updated)
        converted += 1
    return {"ok": True, "mode": mode, "pages_converted": converted}


# ---------------------------------------------------------------------------
# 4. 角色圖鑑（Magi v2 自動說話者）
# ---------------------------------------------------------------------------
@router.get("/magi/status")
def magi_status():
    c = common.cfg()
    mdir = _resolve_c2t_models_dir(c)
    return c2t_magi.status(mdir, cfg=c)


def _magi_install_job(job):
    c = common.cfg()
    mdir = studio_config.models_dir(c, common.ROOT)
    steps = c2t_magi.install_steps(mdir)
    for idx, (desc, cmd) in enumerate(steps, 1):
        job.checkpoint()
        job.set(progress=(idx - 1, len(steps)), note="安裝 Magi v2（%d/%d）：%s" % (idx, len(steps), desc))
        rc, tail = c2t_magi.run_streaming(
            cmd,
            env=c2t_magi.child_env(mdir),
            on_line=lambda line: job.say(line, "dim"),
            should_stop=lambda: bool(job.stopping),
        )
        if rc != 0:
            raise RuntimeError("%s 失敗（rc=%d）：%s" % (desc, rc, "\n".join(tail[-5:])))
    c2t_magi.write_marker(mdir)
    job.set(progress=(len(steps), len(steps)), note="Magi v2 安裝完成")
    return {"installed": True}


@router.post("/magi/install")
def start_magi_install():
    job = common.runner.start(_magi_install_job, kind="magi_install", title="安裝自動說話者元件（Magi v2 CPU）")
    return {"job": job.summary()}


def _cast_root(folder: Path) -> Path:
    d = folder / "translate" / "cast"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _magi_detect_job(job, pid: str, start_page: int, end_page: int):
    import tempfile

    folder = common.project_dir(pid)
    c = common.cfg()
    mdir = _resolve_c2t_models_dir(c)
    st = c2t_magi.status(mdir, cfg=c)
    if not st.get("ready"):
        raise RuntimeError("尚未安裝 Magi v2 或未設定 magi.python，請先安裝或指定 PyTorch Python 環境")

    pages = [(idx, p) for idx, p in _page_list(folder) if start_page <= idx <= end_page]
    if not pages:
        raise ValueError("指定頁碼範圍內沒有原圖")

    croot = _cast_root(folder)
    job_spec = {
        "work_root": str(croot),
        "pages": [{"page": idx, "path": str(p)} for idx, p in pages],
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(job_spec, tf, ensure_ascii=False)
        spec_path = Path(tf.name)
    try:
        cmd = c2t_magi.worker_command(mdir, spec_path, common.ROOT, cfg=c)
        job.set(note="Magi v2 偵測角色（第 %d–%d 頁）…" % (start_page, end_page))
        rc, tail = c2t_magi.run_streaming(
            cmd,
            env=c2t_magi.child_env(mdir),
            on_line=lambda line: job.say(line, "dim"),
            should_stop=lambda: bool(job.stopping),
        )
        if rc != 0:
            raise RuntimeError("Magi v2 偵測失敗（rc=%d）：%s" % (rc, "\n".join(tail[-5:])))
    finally:
        spec_path.unlink(missing_ok=True)
    return {"pages": len(pages)}


@router.post("/{pid}/cast/detect")
def start_cast_detect(pid: str, body: Optional[dict] = Body(default=None)):
    common.project_dir(pid)
    data = body or {}
    sp = int(data.get("start_page") or 1)
    ep = int(data.get("end_page") or 20)
    job = common.runner.start(_magi_detect_job, pid, sp, ep, kind="magi_detect", title="偵測角色臉（第 %d–%d 頁）" % (sp, ep))
    return {"job": job.summary()}


@router.get("/{pid}/cast")
def get_cast(pid: str, strictness: str = "normal"):
    folder = common.project_dir(pid)
    croot = _cast_root(folder)
    data = c2t_cast.load_detections(croot)
    if not data or not data.get("pages"):
        return {"detected": False, "groups": [], "pages_count": 0}
    labels = c2t_cast.load_labels(croot)
    _keys, _mat, groups, threshold = c2t_cast.group_faces(croot, data=data, strictness=strictness, labels=labels)
    out_groups = []
    for g in groups:
        out_groups.append({
            "id": g.get("id"),
            "name": g.get("name", ""),
            "members": [
                {
                    "key": m,
                    "face_url": "/api/translate/%s/cast/face/%s/%s" % (pid, m.split(":")[0], m.split(":")[1]),
                }
                for m in (g.get("members") or [])
            ],
        })
    return {"detected": True, "pages_count": len(data.get("pages") or {}), "threshold": threshold, "groups": out_groups}


@router.get("/{pid}/cast/face/{pno}/{ci}")
def get_cast_face(pid: str, pno: int, ci: int):
    folder = common.project_dir(pid)
    fp = c2t_cast.face_path(_cast_root(folder), pno, ci)
    if not fp.is_file():
        raise ApiError(404, "找不到角色縮圖", "not_found")
    return FileResponse(fp, media_type="image/jpeg")


@router.post("/{pid}/cast/label")
def label_cast(pid: str, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    data = body or {}
    keys = data.get("keys") or []
    name = str(data.get("name") or "").strip()
    croot = _cast_root(folder)
    labels = c2t_cast.load_labels(croot)
    for k in keys:
        if name:
            labels[str(k)] = name
        else:
            labels.pop(str(k), None)
    c2t_cast.save_labels(croot, labels)
    return {"ok": True, "updated": len(keys)}


@router.post("/{pid}/cast/apply")
def apply_cast(pid: str, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    data = body or {}
    overwrite = bool(data.get("overwrite", False))
    strictness = str(data.get("strictness") or "normal")
    croot = _cast_root(folder)
    det = c2t_cast.load_detections(croot)
    if not det or not det.get("pages"):
        raise ApiError(400, "尚未偵測角色，請先按「偵測角色」", "no_cast")
    labels = c2t_cast.load_labels(croot)
    keys, mat, groups, threshold = c2t_cast.group_faces(croot, data=det, strictness=strictness, labels=labels)
    face_names = c2t_cast.assign_names(keys, mat, groups, threshold=threshold)
    changed_total = 0
    review_total = 0
    for pno_str, page_det in (det.get("pages") or {}).items():
        pno = int(pno_str)
        doc = _read_ocr(folder, pno)
        if not doc:
            continue
        ch, rev = c2t_cast.apply_to_page(doc, page_det, pno, face_names, overwrite=overwrite)
        if ch:
            ocr_p = _ocr_path(folder, pno)
            studio_project.backup(folder, ocr_p)
            studio_project.write_json_atomic(ocr_p, doc)
            changed_total += ch
            review_total += rev
    return {"ok": True, "changed": changed_total, "review": review_total}


# ---------------------------------------------------------------------------
# 5. 分層 PSD（單頁 / 整本 ZIP）與整本 PDF 匯出
# ---------------------------------------------------------------------------
def _build_page_psd_bytes(folder: Path, page: int, meta: dict) -> bytes:
    import io
    from PIL import Image

    src = folder / "source" / "pages" / ("p%03d.png" % page)
    if not src.is_file():
        raise FileNotFoundError("找不到第 %d 頁原圖" % page)
    clean_p = _clean_path(folder, page)
    has_clean = clean_p.is_file()
    ocr_data = _read_ocr(folder, page) or {"page": page, "panels": []}
    reading = str(meta.get("reading") or "rtl")

    text_layers: list = []
    composite = c2t_typeset.render_page(
        clean_p if has_clean else src,
        ocr_data,
        reading=reading,
        clean_base=has_clean,
        layers=text_layers,
    )
    layers = []
    with Image.open(src) as orig_im:
        layers.append({"name": "原圖", "image": orig_im.convert("RGBA"), "left": 0, "top": 0})
    if has_clean:
        with Image.open(clean_p) as clean_im:
            layers.append({"name": "無字底圖", "image": clean_im.convert("RGBA"), "left": 0, "top": 0})
    layers.extend(text_layers)

    buf = io.BytesIO()
    c2t_psd.write_psd(buf, composite, layers)
    return buf.getvalue()


@router.get("/{pid}/pages/{page}/psd")
def export_page_psd(pid: str, page: int):
    folder = common.project_dir(pid)
    meta = studio_project.read_meta(folder)
    with common.guard("psd_failed", 400):
        raw = _build_page_psd_bytes(folder, page, meta)
    return Response(
        content=raw,
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="%s_p%03d.psd"' % (pid, page)},
    )


@router.get("/{pid}/export/psd-zip")
def export_book_psd_zip(pid: str, start_page: int = 1, end_page: int = 9999):
    import io
    import zipfile

    folder = common.project_dir(pid)
    meta = studio_project.read_meta(folder)
    pages = [(idx, p) for idx, p in _page_list(folder) if start_page <= idx <= end_page]
    if not pages:
        raise ApiError(400, "沒有可匯出的頁面", "no_pages")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, _p in pages:
            zf.writestr("p%03d.psd" % idx, _build_page_psd_bytes(folder, idx, meta))
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="%s_psd.zip"' % pid},
    )


@router.get("/{pid}/export/pdf")
def export_book_pdf(pid: str):
    import io
    from PIL import Image

    folder = common.project_dir(pid)
    pages = _page_list(folder)
    if not pages:
        raise ApiError(400, "沒有可匯出的頁面", "no_pages")
    imgs = []
    for idx, src_p in pages:
        ren = _rendered_path(folder, idx)
        target = ren if ren.is_file() else src_p
        with Image.open(target) as im:
            imgs.append(im.convert("RGB").copy())
    buf = io.BytesIO()
    imgs[0].save(buf, format="PDF", save_all=True, append_images=imgs[1:])
    return Response(
        content=buf.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="%s.pdf"' % pid},
    )
