"""統一專案 API：作品櫃列表、建立、讀取、更新、刪除、匯入原圖／原著小說、舊專案無損遷移。"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Body, File, UploadFile
from fastapi.responses import FileResponse, Response
from PIL import Image
from starlette.concurrency import run_in_threadpool

from fekit import ApiError

from modules.c2t import page_import as c2t_page_import
from studio import migrate as studio_migrate
from studio import project as studio_project

from . import common

router = APIRouter(prefix="/api/projects", tags=["projects"])

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
NOVEL_EXTS = {".txt", ".md"}


@router.get("")
def list_projects():
    lib = common.library()
    return {
        "projects": studio_project.list_projects(lib),
        "library": str(lib),
    }


@router.get("/find")
def find_project(ns: str = ""):
    """t2x-suite 深連結用：用 Novel Studio 書資料夾名或完整路徑找專案。

    沒找到時回 suggest_path（傳進來的是完整路徑就用它；只給資料夾名時試 T2X_LIBRARY_DIR），
    前端拿去預填「從 Novel Studio 匯入」。
    """
    key = str(ns or "").strip()
    hits = studio_project.find_by_ns(common.library(), key) if key else []
    suggest = ""
    if key and not hits:
        p = Path(key)
        if p.is_absolute():
            suggest = str(p)
        else:
            lib = os.environ.get("T2X_LIBRARY_DIR", "").strip()
            if lib and (Path(lib) / key).is_dir():
                suggest = str(Path(lib) / key)
    return {"projects": hits, "suggest_path": suggest}


@router.post("", status_code=201)
def create_project(body: Optional[dict] = Body(default=None)):
    data = body or {}
    c = common.cfg()
    with common.guard("create_failed", 400):
        proj = studio_project.create_project(
            common.library(),
            str(data.get("title") or data.get("name") or "").strip(),
            kind=str(data.get("kind") or ""),
            reading=str(data.get("reading") or c.get("reading") or "rtl"),
            source_lang=str(data.get("source_lang") or (c.get("ocr") or {}).get("default_source_lang") or "日文"),
            target_lang=str(data.get("target_lang") or (c.get("ocr") or {}).get("default_target_lang") or "繁體中文（台灣用語）"),
            style=str(data.get("style") or "jp_bw"),
            comfy_profile=str(data.get("comfy_profile") or ""),
        )
    return {"project": proj}


@router.post("/import-legacy", status_code=201)
def import_legacy_project(body: Optional[dict] = Body(default=None)):
    data = body or {}
    src = str(data.get("source_dir") or "").strip()
    if not src:
        raise ApiError(400, "請輸入舊專案資料夾路徑", "bad_path")
    with common.guard("migrate_failed", 400):
        result = studio_migrate.import_legacy(
            common.library(), Path(src), title_override=str(data.get("title") or ""),
        )
    return result


@router.post("/import-ns", status_code=201)
def import_novel_studio_project(body: Optional[dict] = Body(default=None)):
    """從 Novel Studio（NS）書籍目錄唯讀匯入正文定稿並建立小說轉漫專案。"""
    data = body or {}
    src = str(data.get("source_dir") or "").strip()
    if not src:
        raise ApiError(400, "請選擇 Novel Studio 書籍資料夾路徑", "bad_path")
    with common.guard("import_ns_failed", 400):
        result = studio_migrate.import_novel_studio(
            common.library(),
            Path(src),
            title_override=str(data.get("title") or ""),
            style=str(data.get("style") or "jp_bw"),
            reading=str(data.get("reading") or "rtl"),
        )
    return result


@router.post("/from-sample", status_code=201)
def create_from_sample(body: Optional[dict] = Body(default=None)):
    """複製內建範例《屋頂的便當》建立新專案。"""
    sample_dir = common.ROOT / "examples" / "sample_comic"
    if not sample_dir.is_dir():
        raise ApiError(404, "找不到範例專案 examples/sample_comic", "not_found")
    title = str((body or {}).get("title") or "").strip() or "屋頂的便當（範例）"
    with common.guard("sample_failed", 400):
        result = studio_migrate.import_legacy(common.library(), sample_dir, title_override=title)
    return result


@router.get("/{pid}")
def get_project(pid: str):
    folder = common.project_dir(pid)
    return {"project": studio_project.project_summary(folder)}


@router.get("/{pid}/cover")
def get_project_cover(pid: str):
    folder = common.project_dir(pid)
    cover = studio_project.find_cover(folder)
    if cover is None:
        raise ApiError(404, "專案尚無封面圖", "no_cover")
    return FileResponse(cover, media_type="image/png")


@router.patch("/{pid}")
def patch_project(pid: str, body: Optional[dict] = Body(default=None)):
    folder = common.project_dir(pid)
    with common.guard("update_failed", 400):
        proj = studio_project.update_meta(folder, body or {})
    return {"project": proj}


@router.delete("/{pid}")
def delete_project(pid: str):
    with common.guard("delete_failed", 400):
        studio_project.delete_project(common.library(), pid)
    return {"ok": True}


def _natural_key(text: str):
    """page2 排在 page10 前：文字段與數字段分開比。"""
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", str(text))]


def _page_index(path: Path) -> int:
    digits = re.sub(r"\D", "", path.stem)
    return int(digits) if digits else 0


def _import_limits() -> tuple[int, int]:
    cfg = common.cfg() or {}
    section = cfg.get("import") if isinstance(cfg.get("import"), dict) else {}
    try:
        max_pages = int(section.get("max_pages") or 400)
    except (TypeError, ValueError):
        max_pages = 400
    try:
        max_mb = int(section.get("max_upload_mb") or 300)
    except (TypeError, ValueError):
        max_mb = 300
    return max(1, max_pages), max(1, max_mb)


async def _read_upload_limited(item: UploadFile, limit_bytes: int, label: str) -> bytes:
    chunks, total = [], 0
    while True:
        chunk = await item.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit_bytes:
            await item.close()
            raise ApiError(413, "檔案超過上傳上限：%s" % label, "too_large")
        chunks.append(chunk)
    await item.close()
    return b"".join(chunks)


def _cleanup_old_uploads(upload_dir: Path) -> None:
    """清掉一天前的匯入暫存資料夾（中途關掉服務留下的）。"""
    cutoff = time.time() - 24 * 3600
    try:
        for d in upload_dir.glob("import_*"):
            try:
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    except OSError:
        pass


def _run_import(folder: str, sources: list, job=None) -> dict:
    """共用匯入核心＋錯誤對應（過大 413、其餘 400）；job 有給就接進度與停止。"""
    def progress(done, total, origin):
        if job is not None:
            job.set(progress=(done, total), note=("第 %d/%d 頁：%s" % (done, total, origin)) if origin else "準備匯入…")

    try:
        return c2t_page_import.import_pages(
            folder, sources, cfg=common.cfg(),
            checkpoint=(job.checkpoint if job is not None else None),
            progress=(progress if job is not None else None),
        )
    except c2t_page_import.PageImportTooLarge as err:
        raise ApiError(413, str(err), "too_large")
    except c2t_page_import.PageImportError as err:
        raise ApiError(400, str(err), "import_failed")


def _import_job(job, folder: str, sources: list, tmpdir: Optional[str] = None) -> dict:
    """背景任務：匯入完（成功／失敗／停止）都清掉上傳暫存資料夾。"""
    try:
        return _run_import(folder, sources, job)
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


async def _spool_upload(item: UploadFile, dst: Path, remaining: int, label: str) -> int:
    """把上傳檔以 1 MB 分塊寫到暫存檔（不整包放記憶體）；超過 remaining 就 413。"""
    total = 0
    with open(dst, "wb") as out:
        while True:
            chunk = await item.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > remaining:
                await item.close()
                raise ApiError(413, "檔案超過上傳上限：%s" % label, "too_large")
            out.write(chunk)
    await item.close()
    return total


@router.post("/{pid}/source/pages")
async def upload_source_pages(pid: str, files: Optional[List[UploadFile]] = File(default=None),
                              background: bool = False):
    """匯入原始漫畫頁（圖片或 ZIP/CBZ）至 source/pages/pNNN.png（翻譯與分鏡共用）。

    上傳先以分塊串流到 .studio/uploads 暫存（總量上限 import.max_upload_mb），再交給共用匯入核心：
    解壓後總量 import.max_expanded_mb、頁數 import.max_pages；頁序自然排序、新頁號接在最大頁號之後、
    不覆蓋既有頁；中途失敗或停止整批回滾。background=true 時回傳背景任務（可在任務面板看進度／停止）。
    """
    folder = common.project_dir(pid)
    if not files:
        raise ApiError(400, "請選擇圖片或 ZIP/CBZ 檔案", "no_files")
    limits = c2t_page_import.import_limits(common.cfg())
    upload_dir = folder / ".studio" / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_old_uploads(upload_dir)
    tmpdir = Path(tempfile.mkdtemp(prefix="import_", dir=str(upload_dir)))
    sources = []
    total = 0
    try:
        for i, item in enumerate(files):
            name = Path((item.filename or "upload").strip()).name or "upload"
            dst = tmpdir / ("up%03d%s" % (i, Path(name).suffix.lower()))
            total += await _spool_upload(item, dst, limits["max_upload_bytes"] - total, name)
            sources.append({"path": str(dst), "name": name})
    except BaseException:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    if background:
        job = common.runner.start(_import_job, str(folder), sources, str(tmpdir),
                                  kind="import_pages", title="匯入原圖（%d 個檔）" % len(sources))
        return {"job": job.summary()}
    try:
        return await run_in_threadpool(_run_import, str(folder), sources)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


@router.post("/{pid}/source/pages-path")
def import_source_pages_from_path(pid: str, body: Optional[dict] = Body(default=None)):
    """從本機資料夾、CBZ、ZIP 或 PDF 路徑直接匯入原圖至 source/pages/。

    和上傳共用同一套上限與規則（不覆蓋既有頁、失敗回滾）；
    body.background=true 時回傳背景任務（可在任務面板看進度／停止）。
    """
    folder = common.project_dir(pid)
    data = body or {}
    src = str(data.get("source_path") or "").strip()
    if not src:
        raise ApiError(400, "請輸入漫畫檔案（.cbz/.zip/.pdf）或圖片資料夾路徑", "bad_path")
    p = Path(src)
    if not p.exists():
        raise ApiError(400, "找不到來源檔案或資料夾：%s" % src, "bad_path")
    if data.get("background"):
        job = common.runner.start(_import_job, str(folder), [str(p)], None,
                                  kind="import_pages", title="從路徑匯入原圖：%s" % p.name)
        return {"job": job.summary()}
    return _run_import(str(folder), [str(p)])


@router.get("/{pid}/source/pages")
def list_source_pages(pid: str):
    folder = common.project_dir(pid)
    pages_dir = folder / "source" / "pages"
    items = []
    if pages_dir.is_dir():
        for p in sorted(pages_dir.glob("p*.png")):
            items.append({"file": p.name, "url": "/api/projects/%s/source/pages/%s" % (pid, p.name)})
    return {"pages": items}


@router.get("/{pid}/source/pages/{filename}")
def get_source_page(pid: str, filename: str, w: int = 0):
    """原圖；w > 0 時回傳寬 w 的 JPEG 縮圖（卡片檢視用）。"""
    folder = common.project_dir(pid)
    target = studio_project.safe_path(folder, "source", "pages", filename)
    if not target.is_file():
        raise ApiError(404, "找不到原圖：%s" % filename, "not_found")
    if w > 0:
        return common.thumbnail_response(target, w)
    return FileResponse(target, media_type="image/png")


@router.post("/{pid}/source/novel")
def save_source_novel(pid: str, body: Optional[dict] = Body(default=None)):
    """寫入原著小說章節至 source/novel/chNNN.txt（覆蓋前自動備份）。"""
    folder = common.project_dir(pid)
    data = body or {}
    chapter = int(data.get("chapter") or 1)
    text = str(data.get("text") or "")
    if chapter < 1 or chapter > 9999:
        raise ApiError(400, "章號必須介於 1–9999", "bad_chapter")
    dst = folder / "source" / "novel" / ("ch%03d.txt" % chapter)
    studio_project.backup(folder, dst)
    studio_project.write_atomic(dst, text)
    return {"chapter": chapter, "file": dst.name, "chars": len(text), "project": studio_project.project_summary(folder)}


@router.post("/{pid}/source/novel-import")
async def import_novel_book(
    pid: str,
    files: Optional[List[UploadFile]] = File(default=None),
    preview_only: bool = False,
    mode: str = "chapter",
    conflict: str = "skip",
    numbering: str = "auto",
    start: Optional[int] = None,
    remove_stale: bool = False,
    lang: str = "zh-TW",
    convert: bool = False,
    preface_as_chapter: bool = False,
    preface_title: str = "",
):
    """整本小說匯入切章（支援 .txt / .md / .docx），可先 preview_only=true 預覽章節再實際寫入。

    實際寫入走 importer.commit（章名會寫進章節開頭；覆蓋前備份到 build/import/backup/）：
    conflict＝skip（預設，既有章節略過）／overwrite（備份後覆蓋）／append（接在既有章節之後）。
    remove_stale=true 才會移除這次匯入沒包含的舊章節（append 模式不適用）。
    """
    import tempfile
    from modules.t2c import importer as t2c_importer

    folder = common.project_dir(pid)
    if not files:
        raise ApiError(400, "請選擇 .txt / .md / .docx 小說檔案", "no_files")
    conflict = str(conflict or "skip")
    if conflict not in t2c_importer.CONFLICT_CHOICES:
        raise ApiError(400, "重複匯入的處理方式只能是 %s（目前是 %r）"
                       % ("、".join(t2c_importer.CONFLICT_CHOICES), conflict), "bad_conflict")

    opts = {
        "mode": mode,
        "conflict": conflict,
        "numbering": numbering,
        "lang": lang,
        "convert": bool(convert),
        "preface_as_chapter": bool(preface_as_chapter),
    }
    if start is not None:
        opts["start"] = start
    if preface_title:
        opts["preface_title"] = preface_title

    max_pages, max_mb = _import_limits()
    limit_bytes = max_mb * 1024 * 1024
    with tempfile.TemporaryDirectory() as td:
        saved_paths = []
        total_bytes = 0
        for idx, item in enumerate(files, 1):
            fname = Path(item.filename or ("book_%d.txt" % idx)).name
            raw = await _read_upload_limited(item, limit_bytes, fname)
            total_bytes += len(raw)
            if total_bytes > limit_bytes:
                raise ApiError(413, "上傳總量超過上限（%d MB）" % max_mb, "too_large")
            p = Path(td) / fname
            p.write_bytes(raw)
            saved_paths.append(p)

        with common.guard("novel_import_failed", 400):
            if preview_only:
                planned = t2c_importer.plan(saved_paths, opts)
                chapters_preview = [
                    {"no": ch["no"], "title": ch["title"], "chars": ch["chars"]}
                    for ch in planned.get("chapters") or []
                ]
                return {"preview": True, "chapters": chapters_preview,
                        "warnings": planned.get("warnings") or [],
                        "numbered_by_title": planned.get("numbered_by_title"),
                        "renumbered": planned.get("renumbered"),
                        "mapping": planned.get("mapping") or [],
                        "conflict": conflict, "remove_stale": bool(remove_stale)}
            if not (folder / "project.yaml").is_file():
                studio_project.write_t2c_settings(folder, studio_project.read_meta(folder))
            result = t2c_importer.commit(
                folder, saved_paths,
                dict(opts, dest="source/novel", remove_stale=bool(remove_stale)),
            )

    written = result["written"]
    chapters_written = [{"no": w["no"], "title": w["title"], "chars": w["chars"]} for w in written]
    return {
        "preview": False,
        "written": len(written),
        "written_chapters": written,
        "skipped": result["skipped"],
        "replaced": result["replaced"],
        "removed": result["removed"],
        "backups": result["backups"],
        "removed_backups": result["removed_backups"],
        "mapping": result["mapping"],
        "conflict": conflict,
        "chapters": chapters_written,
        "warnings": result["warnings"],
        "project": studio_project.project_summary(folder),
    }
