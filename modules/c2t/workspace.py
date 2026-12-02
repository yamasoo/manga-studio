"""作品工作區管理：works/<id>/work.json、pages/pNNN.png、ocr/pNNN.json。"""
import json
import re
import time
from pathlib import Path

from . import ingest, ocr

_ID_RE = re.compile(r"[^a-z0-9_-]+")


class WorkspaceError(Exception):
    pass


def _slug(title, works_dir):
    raw = _ID_RE.sub("_", str(title or "").strip().lower()).strip("_-")
    base = raw[:32] if raw else ("comic_%d" % int(time.time()))
    cand = base
    i = 2
    while (works_dir / cand).exists():
        cand = "%s_%d" % (base, i)
        i += 1
    return cand


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def work_dir(works_dir, work_id):
    wid = str(work_id or "").strip()
    if not wid or "/" in wid or "\\" in wid or ".." in wid:
        raise WorkspaceError("不合法的作品 ID：%r" % (work_id,))
    d = (Path(works_dir) / wid).resolve()
    base = Path(works_dir).resolve()
    if base not in d.parents:
        raise WorkspaceError("路徑超出 works 目錄")
    return d


def create_work(works_dir, source_path, *, title="", source_lang="日文",
                target_lang="繁體中文（台灣用語）", reading="rtl", pdf_dpi=180):
    works_dir = Path(works_dir)
    works_dir.mkdir(parents=True, exist_ok=True)
    src = Path(str(source_path or "").strip())
    final_title = str(title or "").strip() or src.stem or src.name
    wid = _slug(final_title, works_dir)
    root = works_dir / wid
    pages = ingest.ingest_source(src, root / "pages", pdf_dpi=pdf_dpi)
    meta = {
        "id": wid,
        "title": final_title,
        "source_path": str(src),
        "source_lang": str(source_lang or "日文"),
        "target_lang": str(target_lang or "繁體中文（台灣用語）"),
        "reading": "ltr" if str(reading).lower() == "ltr" else "rtl",
        "created_at": int(time.time()),
        "pages": pages,
    }
    _write_json(root / "work.json", meta)
    return meta


def list_works(works_dir):
    works_dir = Path(works_dir)
    if not works_dir.is_dir():
        return []
    out = []
    for p in sorted(works_dir.iterdir()):
        meta_path = p / "work.json"
        if not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        ocr_dir = p / "ocr"
        done = len(list(ocr_dir.glob("p*.json"))) if ocr_dir.is_dir() else 0
        ren_dir = p / "rendered"
        ren_done = len(list(ren_dir.glob("p*.png"))) if ren_dir.is_dir() else 0
        out.append({
            "id": meta.get("id", p.name),
            "title": meta.get("title", p.name),
            "page_count": len(meta.get("pages") or []),
            "ocr_done": done,
            "rendered_done": ren_done,
            "source_lang": meta.get("source_lang", "日文"),
            "target_lang": meta.get("target_lang", "繁體中文（台灣用語）"),
            "reading": meta.get("reading", "rtl"),
            "created_at": meta.get("created_at", 0),
        })
    out.sort(key=lambda x: -x.get("created_at", 0))
    return out


def read_work(works_dir, work_id):
    root = work_dir(works_dir, work_id)
    meta_path = root / "work.json"
    if not meta_path.is_file():
        raise WorkspaceError("找不到作品：%s" % work_id)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    ocr_dir = root / "ocr"
    done_pages = set()
    if ocr_dir.is_dir():
        for f in ocr_dir.glob("p*.json"):
            m = re.match(r"p(\d+)\.json$", f.name)
            if m:
                done_pages.add(int(m.group(1)))
    meta["ocr_done_pages"] = sorted(done_pages)
    clean_dir = root / "clean"
    clean_pages = set()
    if clean_dir.is_dir():
        for f in clean_dir.glob("p*.png"):
            m = re.match(r"p(\d+)\.png$", f.name)
            if m:
                clean_pages.add(int(m.group(1)))
    meta["clean_done_pages"] = sorted(clean_pages)
    rendered_dir = root / "rendered"
    rendered_pages = set()
    if rendered_dir.is_dir():
        for f in rendered_dir.glob("p*.png"):
            m = re.match(r"p(\d+)\.png$", f.name)
            if m:
                rendered_pages.add(int(m.group(1)))
    meta["rendered_done_pages"] = sorted(rendered_pages)
    return meta


def page_image_path(works_dir, work_id, page_no):
    root = work_dir(works_dir, work_id)
    path = root / "pages" / ("p%03d.png" % int(page_no))
    if not path.is_file():
        raise WorkspaceError("找不到第 %d 頁圖片" % int(page_no))
    return path


def page_clean_path(works_dir, work_id, page_no):
    root = work_dir(works_dir, work_id)
    return root / "clean" / ("p%03d.png" % int(page_no))


def page_mask_path(works_dir, work_id, page_no):
    root = work_dir(works_dir, work_id)
    return root / "mask" / ("p%03d.png" % int(page_no))


def page_rendered_path(works_dir, work_id, page_no):
    root = work_dir(works_dir, work_id)
    return root / "rendered" / ("p%03d.png" % int(page_no))


def page_base_image_path(works_dir, work_id, page_no, *, use_clean=True):
    """優先回傳 LaMa 無痕擦字底圖（若存在且啟用），否則回傳原圖；回傳 (path, is_clean)。"""
    orig = page_image_path(works_dir, work_id, page_no)
    if use_clean:
        clean = page_clean_path(works_dir, work_id, page_no)
        if clean.is_file():
            return clean, True
    return orig, False


def read_page_ocr(works_dir, work_id, page_no):
    root = work_dir(works_dir, work_id)
    path = root / "ocr" / ("p%03d.json" % int(page_no))
    if not path.is_file():
        return {"page": int(page_no), "scene": "", "panels": [], "exists": False}
    data = json.loads(path.read_text(encoding="utf-8"))
    norm = ocr.normalize_page_result(data, page_no)
    norm["exists"] = True
    return norm


def save_page_ocr(works_dir, work_id, page_no, raw_data):
    root = work_dir(works_dir, work_id)
    if not (root / "work.json").is_file():
        raise WorkspaceError("找不到作品：%s" % work_id)
    norm = ocr.normalize_page_result(raw_data, page_no)
    _write_json(root / "ocr" / ("p%03d.json" % int(page_no)), norm)
    norm["exists"] = True
    return norm


def all_pages_ocr(works_dir, work_id):
    meta = read_work(works_dir, work_id)
    return meta, [read_page_ocr(works_dir, work_id, p["page"]) for p in (meta.get("pages") or [])]
