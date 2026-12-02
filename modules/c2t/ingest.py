"""漫畫匯入：支援 CBZ、ZIP、PDF（選配 pypdfium2 或 pymupdf）與圖片資料夾。

將所有頁面依自然排序（p2 排在 p10 前面）統一輸出為 works/<id>/pages/pNNN.png。
"""
import re
import zipfile
from io import BytesIO
from pathlib import Path

from PIL import Image

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
_NUM_RE = re.compile(r"(\d+)")


class IngestError(Exception):
    """匯入漫畫檔失敗的繁體中文錯誤訊息。"""


def natural_key(name):
    return [int(part) if part.isdigit() else part.lower() for part in _NUM_RE.split(str(name))]


def _save_page(img, dest_path):
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest_path, format="PNG")
    return {"file": dest_path.name, "width": img.size[0], "height": img.size[1]}


def _ingest_zip(src_path, pages_dir):
    try:
        zf = zipfile.ZipFile(src_path, "r")
    except (OSError, zipfile.BadZipFile) as err:
        raise IngestError("打不開壓縮檔 %s：%s" % (src_path.name, err)) from err
    with zf:
        names = [
            n for n in zf.namelist()
            if not n.endswith("/")
            and not Path(n).name.startswith(".")
            and "__MACOSX" not in Path(n).parts
            and Path(n).suffix.lower() in IMAGE_EXTS
        ]
        names.sort(key=natural_key)
        if not names:
            raise IngestError("壓縮檔 %s 裡面找不到任何圖片（支援 PNG/JPG/WebP）" % src_path.name)
        pages = []
        for idx, member in enumerate(names, 1):
            raw = zf.read(member)
            try:
                with Image.open(BytesIO(raw)) as img:
                    img.load()
                    info = _save_page(img, pages_dir / ("p%03d.png" % idx))
            except OSError as err:
                raise IngestError("第 %d 頁（%s）不是有效的圖片：%s" % (idx, member, err)) from err
            info["page"] = idx
            info["source"] = member
            pages.append(info)
        return pages


def _ingest_folder(src_dir, pages_dir):
    files = [
        p for p in src_dir.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in IMAGE_EXTS
    ]
    files.sort(key=lambda p: natural_key(p.name))
    if not files:
        raise IngestError("資料夾 %s 裡面找不到任何圖片" % src_dir)
    pages = []
    for idx, path in enumerate(files, 1):
        try:
            with Image.open(path) as img:
                img.load()
                info = _save_page(img, pages_dir / ("p%03d.png" % idx))
        except OSError as err:
            raise IngestError("第 %d 頁（%s）讀不了：%s" % (idx, path.name, err)) from err
        info["page"] = idx
        info["source"] = path.name
        pages.append(info)
    return pages


def _ingest_pdf(src_path, pages_dir, dpi=180):
    # 優先嘗試 pypdfium2，其次 pymupdf (fitz)
    try:
        import pypdfium2 as pdfium  # type: ignore
    except ImportError:
        pdfium = None
    if pdfium is not None:
        pdf = pdfium.PdfDocument(str(src_path))
        pages = []
        scale = float(dpi) / 72.0
        for idx in range(len(pdf)):
            page = pdf[idx]
            bitmap = page.render(scale=scale)
            pil = bitmap.to_pil()
            info = _save_page(pil, pages_dir / ("p%03d.png" % (idx + 1)))
            info["page"] = idx + 1
            info["source"] = "%s#p%d" % (src_path.name, idx + 1)
            pages.append(info)
        if not pages:
            raise IngestError("PDF %s 沒有任何頁面" % src_path.name)
        return pages

    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None
    if fitz is not None:
        doc = fitz.open(str(src_path))
        pages = []
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        for idx, page in enumerate(doc, 1):
            pix = page.get_pixmap(matrix=mat, alpha=False)
            pil = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            info = _save_page(pil, pages_dir / ("p%03d.png" % idx))
            info["page"] = idx
            info["source"] = "%s#p%d" % (src_path.name, idx)
            pages.append(info)
        if not pages:
            raise IngestError("PDF %s 沒有任何頁面" % src_path.name)
        return pages

    raise IngestError("匯入 PDF 需要安裝 pypdfium2 或 pymupdf：請執行 pip install pypdfium2")


def ingest_source(source_path, pages_dir, pdf_dpi=180):
    """匯入 CBZ／ZIP／PDF 或圖片資料夾 → pages_dir/pNNN.png，回傳頁面資訊清單。"""
    src = Path(str(source_path or "").strip())
    if not src.exists():
        raise IngestError("找不到來源檔案或資料夾：%s" % source_path)
    pages_dir = Path(pages_dir)
    pages_dir.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        return _ingest_folder(src, pages_dir)
    ext = src.suffix.lower()
    if ext in (".cbz", ".zip"):
        return _ingest_zip(src, pages_dir)
    if ext == ".pdf":
        return _ingest_pdf(src, pages_dir, dpi=pdf_dpi)
    if ext in IMAGE_EXTS:
        with Image.open(src) as img:
            img.load()
            info = _save_page(img, pages_dir / "p001.png")
            info["page"] = 1
            info["source"] = src.name
            return [info]
    raise IngestError("不支援的格式「%s」（支援 .cbz、.zip、.pdf、單張圖片或圖片資料夾）" % ext)
