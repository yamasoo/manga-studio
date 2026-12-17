"""原始漫畫頁匯入核心（上傳檔案／本機路徑共用）。

- 支援 ZIP／CBZ、單張圖片／圖片資料夾、PDF（需 pypdfium2 或 pymupdf）。
- 上限（config 的 import.max_pages／max_upload_mb／max_expanded_mb）：頁數、上傳量、解壓後總量。
- 先驗證再寫檔；頁號接在既有最大頁號之後（不覆蓋）；失敗或停止時整批回滾。
- 逐頁處理（一次只留一頁在記憶體）；傳 checkpoint／progress 可接背景任務。
"""
from __future__ import annotations

import io
import re
import threading
import zipfile
from pathlib import Path

from PIL import Image

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
_NUM_RE = re.compile(r"(\d+)")
_IMPORT_LOCK = threading.RLock()


class PageImportError(Exception):
    """匯入失敗（→ 400）。"""


class PageImportTooLarge(PageImportError):
    """超過大小上限（→ 413）。"""


def natural_key(name):
    return [int(part) if part.isdigit() else part.lower() for part in _NUM_RE.split(str(name))]


def _positive_int(value, default):
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return max(1, int(default))


def import_limits(cfg=None):
    """讀 config 的 import 段；max_expanded_mb 沒寫時預設 max_upload_mb 的 4 倍。"""
    import_cfg = (cfg or {}).get("import")
    section = import_cfg if isinstance(import_cfg, dict) else {}
    max_pages = _positive_int(section.get("max_pages"), 400)
    max_mb = _positive_int(section.get("max_upload_mb"), 300)
    max_expanded_mb = _positive_int(section.get("max_expanded_mb"), max_mb * 4)
    return {"max_pages": max_pages, "max_upload_mb": max_mb, "max_expanded_mb": max_expanded_mb,
            "max_upload_bytes": max_mb * 1024 * 1024, "max_expanded_bytes": max_expanded_mb * 1024 * 1024}


def _page_index(path):
    digits = re.sub(r"\D", "", Path(path).stem)
    return int(digits) if digits else 0


def _norm_sources(sources):
    out = []
    for item in sources or []:
        if isinstance(item, dict):
            p = Path(str(item.get("path") or ""))
            name = str(item.get("name") or p.name)
        else:
            p = Path(str(item))
            name = p.name
        out.append({"path": p, "name": name})
    return out


def _pdf_open(path):
    try:
        import pypdfium2 as pdfium  # type: ignore
        return "pdfium", pdfium.PdfDocument(str(path))
    except ImportError:
        pass
    try:
        import fitz  # type: ignore
        return "fitz", fitz.open(str(path))
    except ImportError:
        raise PageImportError("匯入 PDF 需要安裝 pypdfium2 或 pymupdf：請執行 pip install pypdfium2")


def _pdf_close(doc):
    close = getattr(doc, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _pdf_count(path):
    try:
        kind, doc = _pdf_open(path)
    except PageImportError:
        raise
    except Exception as err:
        raise PageImportError("PDF 讀不了 %s：%s" % (Path(path).name, err))
    try:
        return len(doc)
    finally:
        _pdf_close(doc)


def _pdf_render(path, page_no, dpi=180):
    try:
        kind, doc = _pdf_open(path)
    except PageImportError:
        raise
    except Exception as err:
        raise PageImportError("PDF 讀不了 %s：%s" % (Path(path).name, err))
    try:
        if kind == "pdfium":
            page = doc[page_no - 1]
            bitmap = page.render(scale=float(dpi) / 72.0)
            return bitmap.to_pil()
        import fitz  # type: ignore
        page = doc[page_no - 1]
        pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72.0, dpi / 72.0), alpha=False)
        return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    except PageImportError:
        raise
    except Exception as err:
        raise PageImportError("第 %d 頁 PDF 算圖失敗（%s）：%s" % (page_no, Path(path).name, err))
    finally:
        _pdf_close(doc)


def _image_members(archive):
    infos = []
    for info in archive.infolist():
        name = info.filename
        if info.is_dir() or Path(name).name.startswith(".") or "__MACOSX" in Path(name).parts:
            continue
        if Path(name).suffix.lower() in IMAGE_EXTS:
            infos.append(info)
    infos.sort(key=lambda info: natural_key(info.filename))
    return infos


def collect_entries(sources):
    """展開成頁面清單（不讀圖檔內容）：[{origin, kind, path, member?, page?, declared?}]。"""
    entries = []
    for src in _norm_sources(sources):
        p, name = src["path"], src["name"]
        if not p.exists():
            raise PageImportError("找不到檔案或資料夾：%s" % (name or p))
        if p.is_dir():
            files = [f for f in p.iterdir()
                     if f.is_file() and not f.name.startswith(".") and f.suffix.lower() in IMAGE_EXTS]
            files.sort(key=lambda f: natural_key(f.name))
            if not files:
                raise PageImportError("資料夾 %s 裡面找不到任何圖片" % name)
            entries.extend({"origin": f.name, "kind": "file", "path": f} for f in files)
            continue
        ext = p.suffix.lower()
        if ext in (".zip", ".cbz"):
            try:
                with zipfile.ZipFile(p) as zf:
                    members = _image_members(zf)
            except (OSError, zipfile.BadZipFile) as err:
                raise PageImportError("壓縮檔毀損：%s（%s）" % (name, err))
            if not members:
                raise PageImportError("壓縮檔 %s 裡面找不到任何圖片（支援 PNG/JPG/WebP）" % name)
            entries.extend({"origin": info.filename, "kind": "archive", "path": p,
                            "member": info.filename, "declared": int(info.file_size or 0)} for info in members)
            continue
        if ext == ".pdf":
            count = _pdf_count(p)
            if count <= 0:
                raise PageImportError("PDF %s 沒有任何頁面" % name)
            entries.extend({"origin": "%s#p%d" % (name, i), "kind": "pdf", "path": p, "page": i}
                           for i in range(1, count + 1))
            continue
        if ext in IMAGE_EXTS:
            entries.append({"origin": name, "kind": "file", "path": p, "declared": p.stat().st_size})
            continue
        raise PageImportError("不支援的檔案格式：%s" % name)
    return entries


def _decode_image(raw, where):
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            return img.convert("RGBA" if has_alpha else "RGB")
    except Image.DecompressionBombError as err:
        raise PageImportError("%s 圖片太大（%s）" % (where, err))
    except OSError as err:
        raise PageImportError("%s 不是有效的圖片：%s" % (where, err))


def _save_png(img, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        img.save(tmp, format="PNG")
        tmp.replace(dst)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return dst


def _read_entry_bytes(entry, archives, remaining, max_expanded_mb):
    if entry["kind"] == "archive":
        zf = archives.get(entry["path"])
        if zf is None:
            zf = zipfile.ZipFile(entry["path"])
            archives[entry["path"]] = zf
        try:
            with zf.open(entry["member"]) as handle:
                data = handle.read(max(0, remaining) + 1)
        except (OSError, zipfile.BadZipFile, RuntimeError) as err:
            raise PageImportError("讀不到壓縮檔內容 %s：%s" % (entry["origin"], err))
        if len(data) > remaining:
            raise PageImportTooLarge("解壓後總量超過上限（%d MB）" % max_expanded_mb)
        return data
    p = entry["path"]
    try:
        size = p.stat().st_size
    except OSError as err:
        raise PageImportError("讀不到檔案 %s：%s" % (entry["origin"], err))
    if size > remaining:
        raise PageImportTooLarge("解壓後總量超過上限（%d MB）" % max_expanded_mb)
    data = p.read_bytes()
    if len(data) > remaining:
        raise PageImportTooLarge("解壓後總量超過上限（%d MB）" % max_expanded_mb)
    return data


def import_pages(folder, sources, *, cfg=None, checkpoint=None, progress=None):
    """匯入 sources → <folder>/source/pages/pNNN.png；回傳 {"added", "pages", "project"}。

    sources：路徑，或 {"path", "name"}（上傳暫存檔要帶原始檔名）。
    頁號接在既有最大頁號之後、不覆蓋；超過頁數丟 PageImportError、超過大小丟 PageImportTooLarge；
    中途失敗或停止（checkpoint 丟出例外）會把這次已寫入的頁面檔全部刪掉。
    """
    from studio import project as studio_project

    folder = Path(folder)
    limits = import_limits(cfg)
    sources = _norm_sources(sources)
    if not sources:
        raise PageImportError("沒有選擇檔案")
    stop = checkpoint or (lambda: None)
    emit = progress or (lambda *args: None)

    with _IMPORT_LOCK:
        entries = collect_entries(sources)
        pages_dir = folder / "source" / "pages"
        existing = sorted(pages_dir.glob("p*.png")) if pages_dir.is_dir() else []
        next_idx = max((_page_index(p) for p in existing), default=0) + 1
        if len(existing) + len(entries) > limits["max_pages"]:
            raise PageImportError("頁數超過上限（最多 %d 頁）" % limits["max_pages"])
        declared = sum(int(e.get("declared") or 0) for e in entries)
        if declared > limits["max_expanded_bytes"]:
            raise PageImportTooLarge("解壓後總量超過上限（%d MB）" % limits["max_expanded_mb"])

        total = len(entries)
        emit(0, total, "")
        written, added = [], []
        used = 0
        archives = {}
        try:
            for i, e in enumerate(entries):
                stop()
                if e["kind"] == "pdf":
                    img = _pdf_render(e["path"], e["page"])
                    size_bytes = int(img.size[0]) * int(img.size[1]) * 3
                    if used + size_bytes > limits["max_expanded_bytes"]:
                        raise PageImportTooLarge("解壓後總量超過上限（%d MB）" % limits["max_expanded_mb"])
                else:
                    raw = _read_entry_bytes(e, archives, limits["max_expanded_bytes"] - used, limits["max_expanded_mb"])
                    size_bytes = len(raw)
                    img = _decode_image(raw, "第 %d 頁（%s）" % (i + 1, e["origin"]))
                used += size_bytes
                dst = _save_png(img, pages_dir / ("p%03d.png" % next_idx))
                written.append(dst)
                added.append({"index": next_idx, "file": dst.name, "width": int(img.size[0]),
                              "height": int(img.size[1]), "origin": e["origin"]})
                next_idx += 1
                emit(i + 1, total, e["origin"])
            meta = studio_project.read_meta(folder)
            pages_meta = list(meta.get("pages") or [])
            pages_meta.extend(added)
            studio_project.update_meta(folder, {"pages": pages_meta})
        except BaseException:
            for path in written:
                try:
                    path.unlink()
                except OSError:
                    pass
            raise
        finally:
            for zf in archives.values():
                try:
                    zf.close()
                except OSError:
                    pass
    return {"added": len(added), "pages": added, "project": studio_project.project_summary(folder)}
