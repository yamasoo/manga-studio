"""分鏡切格與偵測 API（掛載 modules.comicframe 至統一 comic.json 專案結構）。"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body
from fastapi.responses import FileResponse
from PIL import Image

from fekit import ApiError

from modules.comicframe import annotate, detect_model, export_t2c, ingest, pipeline, storyboard
from studio import models_mgr
from studio import project as studio_project

from . import common

router = APIRouter(prefix="/api/frames", tags=["frames"])

_PAGE_RE = re.compile(r"^p(\d+)\.png$", re.I)
_BLEED_EPS = 0.025


def _parse_page_spec(spec, available: list[int]) -> list[int]:
    """解析挑頁規格（list[int] 或字串如 '6, 12-15'）；空白代表全部可用頁。"""
    if not spec:
        return list(available)
    avail_set = set(available)
    chosen: set[int] = set()
    if isinstance(spec, list):
        for v in spec:
            try:
                n = int(v)
                if n in avail_set:
                    chosen.add(n)
            except (TypeError, ValueError):
                continue
    else:
        for tok in re.split(r"[,，、\s]+", str(spec).strip()):
            if not tok:
                continue
            m = re.match(r"^(\d+)\s*[-–~]\s*(\d+)$", tok)
            if m:
                lo, hi = int(m.group(1)), int(m.group(2))
                if lo > hi:
                    lo, hi = hi, lo
                for n in range(lo, hi + 1):
                    if n in avail_set:
                        chosen.add(n)
            elif tok.isdigit():
                n = int(tok)
                if n in avail_set:
                    chosen.add(n)
    return sorted(chosen)


def _panel_norm_box(panel: dict, page_w: int, page_h: int) -> list[float]:
    """把 comicframe panel 轉成 [x0, y0, x1, y1]（0–1 比例）。"""
    box = panel.get("box")
    if isinstance(box, list) and len(box) == 4:
        return [max(0.0, min(1.0, float(v))) for v in box]
    b = panel.get("bbox")
    if isinstance(b, list) and len(b) == 4 and page_w > 0 and page_h > 0:
        x, y, w, h = [float(v) for v in b]
        return [
            max(0.0, min(1.0, x / page_w)),
            max(0.0, min(1.0, y / page_h)),
            max(0.0, min(1.0, (x + w) / page_w)),
            max(0.0, min(1.0, (y + h) / page_h)),
        ]
    return [0.0, 0.0, 1.0, 1.0]


def _detect_bleed_and_layers(panels: list[dict], page_w: int, page_h: int) -> list[dict]:
    """替每個偵測到的格子自動標記出血邊（bleed）與疊格圖層（z / halo_px）。"""
    boxes = [_panel_norm_box(p, page_w, page_h) for p in panels]
    areas = [max(1e-6, (b[2] - b[0]) * (b[3] - b[1])) for b in boxes]
    enriched = []
    for idx, (panel, box) in enumerate(zip(panels, boxes)):
        x0, y0, x1, y1 = box
        bleed = []
        if x0 <= _BLEED_EPS:
            bleed.append("left")
        if y0 <= _BLEED_EPS:
            bleed.append("top")
        if x1 >= 1.0 - _BLEED_EPS:
            bleed.append("right")
        if y1 >= 1.0 - _BLEED_EPS:
            bleed.append("bottom")

        # 偵測是否為疊在大格之上的畫中畫小格（IoA >= 0.65 且面積明顯小於外格）
        z = 0
        for j, obox in enumerate(boxes):
            if j == idx or areas[j] <= areas[idx] * 1.4:
                continue
            ix0, iy0 = max(x0, obox[0]), max(y0, obox[1])
            ix1, iy1 = min(x1, obox[2]), min(y1, obox[3])
            if ix1 > ix0 and iy1 > iy0:
                inter = (ix1 - ix0) * (iy1 - iy0)
                if inter / areas[idx] >= 0.65:
                    z = 1
                    break

        item = dict(panel)
        item["norm_box"] = [round(v, 4) for v in box]
        item["bleed"] = bleed
        item["z"] = z
        enriched.append(item)
    return enriched


def _slug_for_key(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    if s:
        return s[:16]
    return hashlib.sha1(str(text or "work").encode("utf-8")).hexdigest()[:6]


def _list_source_page_files(folder: Path) -> list[ingest.PageFile]:
    pages_dir = folder / "source" / "pages"
    if not pages_dir.is_dir():
        return []
    out: list[ingest.PageFile] = []
    for p in sorted(pages_dir.glob("p*.png")):
        m = _PAGE_RE.match(p.name)
        if not m:
            continue
        idx = int(m.group(1))
        out.append(ingest.PageFile(index=idx, name="source/pages/" + p.name, path=p))
    out.sort(key=lambda item: item.index)
    return out


def _detect_job(job, pid: str, chapter: int, pages_spec=None):
    folder = common.project_dir(pid)
    meta = studio_project.read_meta(folder)
    c = common.cfg()
    detect_cfg = c.get("detect") or {}
    preview_cfg = c.get("preview") or {}

    all_pages = _list_source_page_files(folder)
    if not all_pages:
        raise ValueError("專案尚未匯入原圖（source/pages/ 是空的）")

    picked_nos = _parse_page_spec(pages_spec, [pf.index for pf in all_pages])
    if not picked_nos:
        raise ValueError("沒有符合條件的頁碼可偵測（共 %d 頁）" % len(all_pages))
    picked_set = set(picked_nos)
    pages = [pf for pf in all_pages if pf.index in picked_set]

    engine = str(detect_cfg.get("engine") or "auto").lower()
    model_cfg = detect_cfg.get("model") or {}
    model_id = str(model_cfg.get("id") or "rtdetrv4-x-manga109s")
    model_conf = float(model_cfg.get("conf") or 0.5)

    detector = None
    provider_used = "cv"
    if engine != "cv":
        found = models_mgr.find_installed(model_id, c, common.ROOT)
        if found is not None:
            job.set(note="載入分鏡偵測模型 %s…" % model_id)
            detector = detect_model.Detector(found)
            provider_used = (detector.providers[0] if getattr(detector, "providers", None) else "CPUExecutionProvider")
            job.say("偵測引擎：%s（%s），共挑 %d 頁" % (model_id, provider_used, len(pages)))
        elif engine == "model":
            raise ValueError("已強制指定 model 引擎，但尚未下載 %s（請到模型中心下載）" % model_id)

    board = pipeline.build_chapter(
        pages,
        chapter=chapter,
        reading=str(meta.get("reading") or c.get("reading") or "rtl"),
        source={"type": "comic-studio", "project_id": pid},
        min_panel_ratio=float(detect_cfg.get("min_panel_ratio") or 0.01),
        max_panels=int(detect_cfg.get("max_panels") or 12),
        bubble_opts=detect_cfg.get("bubbles") or {"enabled": True},
        gutter=detect_cfg.get("gutter"),
        frame=detect_cfg.get("frame"),
        detector=detector,
        model_conf=model_conf,
        job=job,
    )

    # 若為挑頁偵測，與既有 chNNN.json 合併保留先前已拆過的頁面
    dst = folder / "frames" / "detected" / ("ch%03d.json" % chapter)
    if pages_spec and dst.is_file():
        try:
            old_board = json.loads(dst.read_text(encoding="utf-8"))
            merged = {int(pg.get("page") or 0): pg for pg in (old_board.get("pages") or []) if pg.get("page")}
            for pg in board.get("pages") or []:
                merged[int(pg.get("page") or 0)] = pg
            board["pages"] = [merged[k] for k in sorted(merged)]
        except Exception:
            pass

    studio_project.backup(folder, dst)
    storyboard.save(board, dst)

    # 產生疊框預覽圖至 frames/overlays/（只重畫本次偵測的頁）
    overlays_dir = folder / "frames" / "overlays"
    overlays_dir.mkdir(parents=True, exist_ok=True)
    max_side = int(preview_cfg.get("max_side") or 1400)
    reading = str(meta.get("reading") or c.get("reading") or "rtl")
    page_lookup = {pf.index: pf.path for pf in pages}
    for pg in board.get("pages") or []:
        pno = int(pg.get("page") or 0)
        src_img_path = page_lookup.get(pno)
        if not src_img_path:
            continue
        out_path = overlays_dir / ("p%03d.png" % pno)
        annotate.render_overlay(src_img_path, pg.get("panels") or [], out_path, max_side=max_side, reading=reading)

    return {
        "chapter": chapter,
        "pages": len(pages),
        "total_detected_pages": len(board.get("pages") or []),
        "engine_used": "model" if detector is not None else "cv",
        "provider_used": provider_used,
        "file": dst.name,
    }


@router.post("/{pid}/detect")
def start_detect(pid: str, body: Optional[dict] = Body(default=None)):
    common.project_dir(pid)
    data = body or {}
    chapter = int(data.get("chapter") or 1)
    if chapter < 1 or chapter > 9999:
        raise ApiError(400, "章號必須介於 1–9999", "bad_chapter")
    pages_spec = data.get("pages")
    label = "分鏡切格偵測（第 %d 章%s）" % (
        chapter,
        "・挑頁" if pages_spec else "",
    )
    job = common.runner.start(
        _detect_job, pid, chapter, pages_spec, kind="frames_detect", title=label
    )
    return {"job": job.summary()}


@router.get("/{pid}/chapters/{chapter}")
def get_chapter_frames(pid: str, chapter: int):
    folder = common.project_dir(pid)
    path = folder / "frames" / "detected" / ("ch%03d.json" % chapter)
    if not path.is_file():
        return {"detected": False, "chapter": chapter, "pages": []}
    board = json.loads(path.read_text(encoding="utf-8"))
    pages_out = []
    for pg in board.get("pages") or []:
        pno = int(pg.get("page") or 0)
        pg_id = "p%03d" % pno
        size = pg.get("size") or [1000, 1400]
        pw, ph = int(size[0] or 1000), int(size[1] or 1400)
        raw_panels = pg.get("panels") or []
        enriched_panels = _detect_bleed_and_layers(raw_panels, pw, ph)
        bubbles = []
        for panel in raw_panels:
            bubbles.extend(panel.get("bubbles") or [])
        pages_out.append({
            "id": pg_id,
            "page": pno,
            "size": [pw, ph],
            "panels": enriched_panels,
            "bubbles": bubbles,
            "has_bleed": any(bool(p.get("bleed")) for p in enriched_panels),
            "has_overlap": any(int(p.get("z") or 0) > 0 for p in enriched_panels),
            "overlay_url": "/api/frames/%s/overlays/%s.png" % (pid, pg_id),
        })
    return {"detected": True, "chapter": chapter, "pages": pages_out, "raw": board}


@router.post("/{pid}/export-template")
def export_page_as_template(pid: str, body: Optional[dict] = Body(default=None)):
    """將指定拆格頁轉成人類可讀且符合 t2c 規格的版型模板（命名：N格-序號-來自《作品名》pNNN）。"""
    folder = common.project_dir(pid)
    meta = studio_project.read_meta(folder)
    data = body or {}
    chapter = int(data.get("chapter") or 1)
    page_no = int(data.get("page") or 0)
    if page_no < 1:
        raise ApiError(400, "請指定要匯出的頁碼", "bad_page")

    src = folder / "frames" / "detected" / ("ch%03d.json" % chapter)
    if not src.is_file():
        raise ApiError(404, "尚未偵測第 %d 章的分鏡" % chapter, "not_detected")
    board = json.loads(src.read_text(encoding="utf-8"))
    pg = next((x for x in (board.get("pages") or []) if int(x.get("page") or 0) == page_no), None)
    if pg is None:
        raise ApiError(404, "找不到第 %d 頁的拆格資料" % page_no, "not_found")

    size = pg.get("size") or [1000, 1400]
    pw, ph = int(size[0] or 1000), int(size[1] or 1400)
    panels = _detect_bleed_and_layers(pg.get("panels") or [], pw, ph)
    if not panels:
        raise ApiError(400, "第 %d 頁沒有偵測到任何格子" % page_no, "empty_panels")

    # 允許前端覆寫各格 bleed / z
    overrides = data.get("overrides") or {}
    tpl_boxes: list[list[float]] = []
    tpl_bleeds: list[list[str]] = []
    tpl_layers: list[int] = []
    for idx, p in enumerate(panels):
        tpl_boxes.append(p["norm_box"])
        ov = overrides.get(str(idx)) if isinstance(overrides, dict) else None
        bl = ov.get("bleed") if isinstance(ov, dict) and "bleed" in ov else p.get("bleed") or []
        zv = int(ov.get("z")) if isinstance(ov, dict) and "z" in ov else int(p.get("z") or 0)
        tpl_bleeds.append([e for e in bl if e in ("left", "top", "right", "bottom")])
        tpl_layers.append(zv)

    n_panels = len(tpl_boxes)
    work_title = str(meta.get("title") or pid).strip()
    tpl_dir = folder / "frames" / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    lib_file = tpl_dir / "templates.json"
    existing_local = json.loads(lib_file.read_text(encoding="utf-8")) if lib_file.is_file() else {"templates": {}}
    local_tpls = existing_local.get("templates") if isinstance(existing_local.get("templates"), dict) else {}

    # 計算同格數序號（01, 02, ...）
    same_n = sum(1 for v in local_tpls.values() if isinstance(v, dict) and len(v.get("panels") or []) == n_panels)
    seq = same_n + 1

    has_bleed = any(tpl_bleeds)
    has_overlap = any(z > 0 for z in tpl_layers)
    tags = []
    if has_bleed:
        tags.append("出血")
    if has_overlap:
        tags.append("疊格")
    suffix = "（%s）" % "・".join(tags) if tags else ""

    display_name = str(data.get("name") or "").strip() or (
        "%d格-%02d-來自《%s》p%03d%s" % (n_panels, seq, work_title, page_no, suffix)
    )
    tpl_key = str(data.get("key") or "").strip() or (
        "p%d_%02d_%s_p%03d" % (n_panels, seq, _slug_for_key(work_title), page_no)
    )
    tpl_key = re.sub(r"[^a-z0-9_-]+", "_", tpl_key.lower()).strip("_-") or ("p%d_p%03d" % (n_panels, page_no))

    tpl_obj: dict = {
        "name": display_name,
        "panels": tpl_boxes,
    }
    if has_bleed:
        tpl_obj["bleed"] = tpl_bleeds
    if has_overlap:
        tpl_obj["layers"] = tpl_layers

    # 存進本專案版型紀錄
    local_tpls[tpl_key] = tpl_obj
    studio_project.write_json_atomic(lib_file, {"templates": local_tpls})

    # 若指定目標小說轉漫專案，同步寫入該專案的 layouts/custom.json（t2c 原生可用）
    target_pid = str(data.get("target_project_id") or "").strip()
    saved_to_target = None
    if target_pid:
        from modules.t2c import workspace as t2c_ws
        from server.t2c_server.common import project as open_t2c_project
        target_folder = common.project_dir(target_pid)
        t2c_proj = open_t2c_project(target_folder)
        with common.guard("save_template_failed", 400):
            t2c_ws.save_custom_templates(t2c_proj, {"templates": {tpl_key: tpl_obj}})
        saved_to_target = target_pid

    return {
        "ok": True,
        "key": tpl_key,
        "name": display_name,
        "template": tpl_obj,
        "saved_to_target": saved_to_target,
        "file": str(lib_file),
    }


@router.get("/{pid}/templates")
def list_exported_templates(pid: str):
    folder = common.project_dir(pid)
    lib_file = folder / "frames" / "templates" / "templates.json"
    if not lib_file.is_file():
        return {"templates": []}
    data = json.loads(lib_file.read_text(encoding="utf-8"))
    out = []
    for key, tpl in (data.get("templates") or {}).items():
        if isinstance(tpl, dict):
            out.append({"key": key, **tpl})
    return {"templates": out}


@router.get("/{pid}/overlays/{filename}")
def get_overlay(pid: str, filename: str):
    folder = common.project_dir(pid)
    target = studio_project.safe_path(folder, "frames", "overlays", filename)
    if not target.is_file():
        raise ApiError(404, "找不到疊框圖：%s" % filename, "not_found")
    return FileResponse(target, media_type="image/png")


@router.post("/{pid}/to-storyboard")
def export_to_create_storyboard(pid: str, body: Optional[dict] = Body(default=None)):
    """將 frames/detected/chNNN.json 一鍵轉存成 create/storyboard/chNNN.json（供小說轉漫使用）。"""
    folder = common.project_dir(pid)
    chapter = int((body or {}).get("chapter") or 1)
    src = folder / "frames" / "detected" / ("ch%03d.json" % chapter)
    if not src.is_file():
        raise ApiError(404, "尚未偵測第 %d 章的分鏡" % chapter, "not_detected")
    board = json.loads(src.read_text(encoding="utf-8"))
    warnings: list[str] = []
    with common.guard("export_failed", 400):
        t2c_board = export_t2c.to_text2comics(board, warnings=warnings)
    dst = folder / "create" / "storyboard" / ("ch%03d.json" % chapter)
    studio_project.backup(folder, dst)
    studio_project.write_json_atomic(dst, t2c_board)
    return {
        "ok": True,
        "chapter": chapter,
        "file": dst.name,
        "pages": len(t2c_board.get("pages") or []),
        "warnings": warnings,
    }
