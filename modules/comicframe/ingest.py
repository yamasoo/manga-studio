"""匯入:ZIP / 資料夾 / 使用者選的一堆圖 → 一串排序好的頁面。介面凍結,實作由 io-core 填。

約定:
  · PageFile.index 是 1 開始的頁碼,PageFile.name 是「專案內相對路徑」(例如 pages/p001.png)。
  · 正規化過的頁面一律存成 PNG(Pillow 讀不進的模式先轉 RGB/RGBA),之後偵測只讀這一份。
  · 輸出一律落在 <folder>/pages/pNNN.png:folder 當成專案根目錄(或暫存根目錄),
    檔名只由頁碼決定,所以 ZIP 裡同名不同資料夾的圖不會互相蓋掉。
"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .errors import IngestError

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")

IMAGE_DIR_NAME = "pages"
_DIGITS = re.compile(r"(\d+)")
_SKIP_DIRS = frozenset({"__macosx"})
_SKIP_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
_TALL_MODES = ("I", "I;16", "I;16B", "I;16L", "I;16N", "F")
_ALPHA_MODES = ("RGBA", "LA", "PA", "La", "RGBa")


@dataclass(frozen=True)
class PageFile:
    """一頁的來源檔。index 從 1 開始,name 是專案內相對路徑。"""

    index: int
    name: str
    path: Path


def natural_key(text: str) -> tuple:
    """檔名自然排序:page2 排在 page10 前面。

    把字串切成「文字 / 數字段」交替的片段,數字段轉成整數再比,
    於是 p001 < p002 < p010,而不是字典序的 p001 < p010 < p002。
    """
    parts = []
    for chunk in _DIGITS.split(str(text)):
        if not chunk:
            continue
        if chunk.isdigit():
            parts.append((0, int(chunk), ""))
        else:
            parts.append((1, 0, chunk.casefold()))
    return tuple(parts)


def is_image_name(text: str) -> bool:
    """副檔名是不是圖片(不分大小寫)。"""
    return Path(str(text)).suffix.lower() in IMAGE_SUFFIXES


def list_images(folder) -> list[Path]:
    """列出資料夾裡的圖片檔(不遞迴),自然排序。"""
    root = Path(folder)
    if not root.is_dir():
        raise IngestError("找不到資料夾:%s" % root)
    items = [item for item in root.iterdir() if item.is_file() and is_image_name(item.name)]
    items.sort(key=lambda item: natural_key(item.name))
    return items


def capture(folder, *, max_pages: int = 400) -> list[PageFile]:
    """資料夾 → 已正規化的 PageFile 清單。超過 max_pages 丟 IngestError。

    圖片從 folder 根目錄讀(不遞迴),正規化後寫進 folder/pages/pNNN.png。
    """
    items = list_images(folder)
    if not items:
        raise IngestError("資料夾裡沒有圖片:%s" % Path(folder))
    _check_max(len(items), max_pages, "資料夾")
    return _normalize_all(items, folder)


def extract(zip_path, folder, *, max_pages: int = 400) -> list[PageFile]:
    """ZIP/CBZ → 解到 folder 並正規化成 PNG → PageFile 清單。

    ZIP 裡的路徑要壓平(取 basename),資料夾項目與 __MACOSX 之類要跳過;
    完全沒有圖片時丟 IngestError(訊息要說「這個 ZIP 裡沒有圖片」)。
    """
    source = Path(zip_path)
    try:
        with zipfile.ZipFile(source) as archive:
            return _extract_zip(archive, folder, max_pages)
    except zipfile.BadZipFile as error:
        raise IngestError("%s 不是合法的 ZIP:%s" % (source.name, error))
    except OSError as error:
        raise IngestError("讀不到 ZIP %s:%s" % (source.name, error))


def store_upload(data: bytes, folder, *, filename: str = "upload", max_pages: int = 400) -> list[PageFile]:
    """上傳的單一檔案(bytes)→ PageFile 清單(自己判斷是 ZIP 還是單張圖)。"""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise IngestError("上傳的內容要是 bytes,收到 %r" % (type(data),))
    blob = bytes(data)
    if not blob:
        raise IngestError("上傳的檔案是空的:%s" % filename)
    if _looks_like_zip(blob):
        try:
            with zipfile.ZipFile(BytesIO(blob)) as archive:
                return _extract_zip(archive, folder, max_pages)
        except zipfile.BadZipFile as error:
            raise IngestError("%s 不是合法的 ZIP:%s" % (filename, error))
    image = _open_image(BytesIO(blob), filename)
    try:
        dest_dir = _dest_dir(folder)
        target = _save_normalized(image, dest_dir / "p001.png")
    finally:
        image.close()
    return [PageFile(1, _relative_name(target), target)]


def normalize_image(source, dest) -> Path:
    """任意來源圖 → 存成 dest.PNG(RGBA/CMYK/16-bit/EXIF 旋轉都處理掉)。"""
    origin = Path(source)
    try:
        with Image.open(origin) as image:
            return _save_normalized(image, _png_path(dest))
    except (Image.UnidentifiedImageError, ValueError) as error:
        raise IngestError("%s 不是能讀的圖片:%s" % (origin.name, error))
    except OSError as error:
        raise IngestError("讀不到圖片 %s:%s" % (origin.name, error))


def load_image(path):
    """讀成 BGR uint8 的 numpy 陣列(cv2.imread 的順序)。"""
    origin = Path(path)
    try:
        raw = np.fromfile(str(origin), dtype=np.uint8)
    except OSError as error:
        raise IngestError("讀不到圖片 %s:%s" % (origin.name, error))
    if raw.size == 0:
        raise IngestError("讀不到圖片 %s:檔案是空的" % origin.name)
    image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if image is None:
        raise IngestError("%s 不是能讀的圖片" % origin.name)
    return image


def image_size(path) -> tuple[int, int]:
    """(寬, 高),不解整張圖。"""
    origin = Path(path)
    try:
        with Image.open(origin) as image:
            return int(image.width), int(image.height)
    except (Image.UnidentifiedImageError, ValueError) as error:
        raise IngestError("%s 不是能讀的圖片:%s" % (origin.name, error))
    except OSError as error:
        raise IngestError("讀不到圖片 %s:%s" % (origin.name, error))


# ---------------------------------------------------------------- 內部工具


def _looks_like_zip(blob: bytes) -> bool:
    return blob[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def _check_max(count: int, max_pages: int, where: str) -> None:
    limit = int(max_pages)
    if limit > 0 and count > limit:
        raise IngestError("%s裡有 %d 張圖,超過每章上限 %d 頁" % (where, count, limit))


def _dest_dir(folder) -> Path:
    target = Path(folder) / IMAGE_DIR_NAME
    target.mkdir(parents=True, exist_ok=True)
    return target


def _png_path(dest) -> Path:
    target = Path(dest)
    if target.suffix.lower() != ".png":
        target = target.with_suffix(".png")
    return target


def _relative_name(target: Path) -> str:
    return "%s/%s" % (IMAGE_DIR_NAME, target.name)


def _open_image(stream, label: str) -> Image.Image:
    try:
        image = Image.open(stream)
        image.load()
    except (Image.UnidentifiedImageError, ValueError) as error:
        raise IngestError("%s 不是能讀的圖片:%s" % (label, error))
    except OSError as error:
        raise IngestError("%s 讀不出來:%s" % (label, error))
    return image


def _to_eight_bit(image: Image.Image) -> Image.Image:
    """16-bit / 浮點灰階 → 8-bit L。不先壓下來,存成 PNG 會是一張黑圖。"""
    array = np.asarray(image, dtype=np.float32)
    top = float(array.max()) if array.size else 0.0
    if top <= 1.0:
        array = array * 255.0
    elif top > 255.0:
        array = array / (top / 255.0)
    return Image.fromarray(np.clip(array, 0, 255).astype(np.uint8), mode="L")


def _save_normalized(image: Image.Image, target) -> Path:
    """正規化一張已開好的圖並存成 PNG,回傳實際寫出的路徑。"""
    prepared = ImageOps.exif_transpose(image) or image
    if prepared.mode in _TALL_MODES:
        prepared = _to_eight_bit(prepared)
    mode = prepared.mode
    if mode in _ALPHA_MODES or (mode == "P" and "transparency" in prepared.info):
        prepared = prepared.convert("RGBA")
    else:
        prepared = prepared.convert("RGB")
    path = _png_path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        prepared.save(path, format="PNG")
    except OSError as error:
        raise IngestError("存不了 PNG %s:%s" % (path.name, error))
    return path


def _zip_entries(archive: zipfile.ZipFile) -> list:
    """ZIP 裡真正要當頁面的圖片項目,已依自然排序排好。"""
    entries = []
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        if info.is_dir() or name.endswith("/"):
            continue
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if not parts:
            continue
        if any(part.casefold() in _SKIP_DIRS for part in parts[:-1]):
            continue
        base = parts[-1]
        if base.startswith("._") or base.casefold() in _SKIP_NAMES:
            continue
        if not is_image_name(base):
            continue
        entries.append((name, info))
    entries.sort(key=lambda item: natural_key(item[0]))
    return entries


def _extract_zip(archive: zipfile.ZipFile, folder, max_pages: int) -> list[PageFile]:
    entries = _zip_entries(archive)
    if not entries:
        raise IngestError("這個 ZIP 裡沒有圖片")
    _check_max(len(entries), max_pages, "這個 ZIP")
    dest_dir = _dest_dir(folder)
    pages = []
    for index, (name, info) in enumerate(entries, 1):
        try:
            data = archive.read(info)
        except (KeyError, OSError, RuntimeError, zipfile.BadZipFile) as error:
            raise IngestError("ZIP 裡的 %s 讀不出來:%s" % (name, error))
        image = _open_image(BytesIO(data), name)
        try:
            target = _save_normalized(image, dest_dir / ("p%03d.png" % index))
        finally:
            image.close()
        pages.append(PageFile(index, _relative_name(target), target))
    return pages


def _normalize_all(sources, folder) -> list[PageFile]:
    dest_dir = _dest_dir(folder)
    pages = []
    for index, source in enumerate(sources, 1):
        target = normalize_image(source, dest_dir / ("p%03d.png" % index))
        pages.append(PageFile(index, _relative_name(target), target))
    return pages
