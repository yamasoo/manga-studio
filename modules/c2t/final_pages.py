"""譯嵌定稿頁的交付直通：T2C 頁面分頁／QA 閘門／匯出用。

漫畫翻譯專案沒有 T2C 分鏡時，把 translate/rendered 的成品頁當成定稿頁面：
不經原著→劇本→分鏡→出圖→組版，只做成品頁清單、交付前提醒與打包。
分鏡偵測只是軟提醒（逐格檢查用），不是定稿交付的必要條件。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

_PAGE_RE = re.compile(r"^p(\d+)\.png$", re.I)


def source_pages(folder) -> list[tuple[int, Path]]:
    """原圖清單（source/pages/pNNN.png），和翻譯模組的頁表同一份順序。"""
    pages_dir = Path(folder) / "source" / "pages"
    if not pages_dir.is_dir():
        return []
    out = []
    for p in pages_dir.glob("p*.png"):
        m = _PAGE_RE.match(p.name)
        if m:
            out.append((int(m.group(1)), p))
    out.sort(key=lambda x: x[0])
    return out


def rendered_path(folder, page: int) -> Path:
    return Path(folder) / "translate" / "rendered" / ("p%03d.png" % int(page))


def ocr_path(folder, page: int) -> Path:
    return Path(folder) / "translate" / "ocr" / ("p%03d.json" % int(page))


def _count_items(ocr_file: Path):
    """OCR 條目數；檔案不存在回傳 None。"""
    if not ocr_file.is_file():
        return None
    try:
        data = json.loads(ocr_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    total = 0
    for panel in (data or {}).get("panels") or []:
        total += len(panel.get("items") or [])
    return total


def available(folder) -> bool:
    """這部專案有「翻譯與嵌字」的東西可直通：已有成品頁，或已有 OCR／擦字產物。"""
    folder = Path(folder)
    if any(rendered_path(folder, n).is_file() for n, _p in source_pages(folder)):
        return True
    for sub in ("ocr", "clean"):
        d = folder / "translate" / sub
        if d.is_dir() and any(d.iterdir()):
            return True
    return False


def mode_for(proj, chapter) -> bool:
    """這一章要不要走「定稿成品直通」：第 1 章＝整本、沒有 T2C 分鏡、有翻譯成品。"""
    try:
        n = int(chapter)
    except (TypeError, ValueError):
        return False
    if n != 1:
        return False
    try:
        if Path(proj.read_storyboard_path(n)).is_file():
            return False
    except (AttributeError, OSError, TypeError):
        return False
    return available(Path(proj.root))


def pages(folder) -> list[dict]:
    """定稿成品頁清單：[{page, png（專案相對路徑，沒有成品是空字串）, mtime, ocr}]。"""
    folder = Path(folder)
    rows = []
    for n, _src in source_pages(folder):
        ren = rendered_path(folder, n)
        rows.append({
            "page": n,
            "png": ("translate/rendered/" + ren.name) if ren.is_file() else "",
            "mtime": ren.stat().st_mtime if ren.is_file() else 0,
            "ocr": _count_items(ocr_path(folder, n)),
        })
    return rows


def page_size(folder) -> list[int]:
    """成品頁的像素尺寸（第一張有的圖）；用於頁面預覽的比例。"""
    from PIL import Image

    folder = Path(folder)
    for n, src in source_pages(folder):
        for cand in (rendered_path(folder, n), src):
            if not cand.is_file():
                continue
            try:
                with Image.open(cand) as img:
                    return [int(img.size[0]), int(img.size[1])]
            except OSError:
                continue
    return [0, 0]


def _frames_warning(folder: Path, page_nos: list[int]) -> list[dict]:
    """分鏡偵測只是軟提醒：沒有或沒涵蓋到的頁不列入逐格檢查，不擋定稿交付。"""
    path = folder / "frames" / "detected" / "ch001.json"
    if not path.is_file():
        return [{"stage": "frames", "code": "frames_missing", "page": None,
                 "message": "還沒做分鏡偵測：分鏡檢視與逐格檢查未啟用（定稿交付不受影響；要用的話到「分鏡切格偵測」跑一次）"}]
    try:
        board = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [{"stage": "frames", "code": "frames_broken", "page": None,
                 "message": "分鏡偵測檔讀不了：分鏡檢視與逐格檢查未啟用（定稿交付不受影響）"}]
    got = {int(p.get("page") or 0) for p in board.get("pages") or []}
    missing = [n for n in page_nos if n not in got]
    if missing:
        shown = "、".join(str(n) for n in missing[:8]) + ("…" if len(missing) > 8 else "")
        return [{"stage": "frames", "code": "frames_partial", "page": None,
                 "message": "分鏡偵測還沒涵蓋第 %s 頁：這幾頁不列入逐格檢查（定稿交付不受影響）" % shown}]
    return []


def qa(folder, page=None) -> dict:
    """定稿成品頁的交付前檢查：成品頁缺了才擋；OCR 空頁與分鏡偵測只是提醒。"""
    folder = Path(folder)
    blockers, warnings = [], []
    rows = pages(folder)
    if page is not None:
        rows = [r for r in rows if r["page"] == int(page)]
        if not rows:
            blockers.append({"stage": "pages", "page": int(page), "code": "missing_page",
                             "message": "第 %d 頁不存在（source/pages 沒有這張原圖）" % int(page)})
    if not rows and page is None:
        blockers.append({"stage": "pages", "page": None, "code": "missing_page",
                         "message": "專案沒有原圖（source/pages 是空的），沒有定稿成品頁"})
    for r in rows:
        if not r["png"]:
            blockers.append({"stage": "pages", "page": r["page"], "code": "missing_page",
                             "message": "第 %d 頁還沒有定稿成品（找不到 translate/rendered/p%03d.png）：請到「漫畫翻譯與嵌字」重新嵌字" % (r["page"], r["page"])})
    for r in rows:
        if not r["png"]:
            continue
        if r["ocr"] is None:
            warnings.append({"stage": "delivery", "page": r["page"], "code": "no_ocr",
                             "message": "第 %d 頁找不到 OCR 檔（translate/ocr/p%03d.json）：可能還沒辨識" % (r["page"], r["page"])})
        elif r["ocr"] == 0:
            warnings.append({"stage": "delivery", "page": r["page"], "code": "no_text",
                             "message": "第 %d 頁沒有辨識到任何文字（可能漏辨識；是無字頁就忽略）" % r["page"]})
    if page is None and rows:
        warnings.extend(_frames_warning(folder, [r["page"] for r in rows]))
    return {"ready": not blockers, "blockers": blockers, "warnings": warnings}


def _meta(folder: Path, page=None) -> dict:
    title = ""
    try:
        from studio import project as studio_project
        title = str((studio_project.read_meta(folder) or {}).get("title") or "").strip()
    except (OSError, ValueError):
        pass
    parts = [title, "第 1 章"] + (["第 %d 頁" % int(page)] if page else [])
    return {"work": title, "chapter": 1, "chapter_title": "", "language": "zh-TW",
            "title": "　".join(p for p in parts if p)}


def export_book(folder, fmt="pdf", page=None, single=False, override=False, quality=None):
    """把定稿成品頁打包成 PDF／CBZ／純 PNG ZIP，寫到 <專案>/out/；回傳 (Path, 提醒清單)。

    成品頁缺了不能 override（和 T2C 的 missing_page 一樣）；目前沒有可 override 的阻擋。
    """
    from modules.t2c import export as t2c_export

    folder = Path(folder)
    fmt = str(fmt or "").lower()
    if fmt not in ("pdf", "cbz", "zip"):
        raise t2c_export.ExportError("格式要是 pdf、cbz、zip，目前是 %r" % (fmt,))
    gate = qa(folder, page=page)
    if gate["blockers"]:
        lines2 = ["交付前 QA 檢查未通過，已停止輸出："] + ["- " + row["message"] for row in gate["blockers"]]
        lines2.append("成品頁缺了請先到「漫畫翻譯與嵌字」重新嵌字（這個不能 override）。")
        raise t2c_export.ExportError("\n".join(lines2))
    rows = pages(folder)
    if page is not None:
        rows = [r for r in rows if r["page"] == int(page)]
    items = [(r["page"], folder / r["png"]) for r in rows]
    target = folder / "out" / ("ch%03d%s.%s" % (1, ("_p%03d" % int(page)) if page else "", fmt))
    meta = _meta(folder, page=page)
    if fmt == "pdf":
        path = t2c_export.build_pdf([p for _, p in items], target, meta, quality=quality, spread=not single)
    elif fmt == "cbz":
        path = t2c_export.build_cbz(items, target, meta)
    else:
        path = t2c_export.build_zip(items, target)
    warnings = [row["message"] for row in gate["warnings"]]
    return path, warnings
