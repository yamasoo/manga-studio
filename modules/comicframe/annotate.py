"""疊框預覽:把偵測到的格子與對話框畫在原圖上,存成 PNG。介面凍結,實作由 io-core 填。

一律用 Pillow 畫(不用 cv2.putText):框線與數字要照縮放後的尺寸重算才看得清楚,
而且字型找不到時可以退回 `ImageFont.load_default()`,不會讓整條流程炸掉。
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .errors import AnnotateError

# 每個 slot 一種顏色,依 slot 循環;深色為主,疊在掃描圖上才看得出來。
PALETTE = (
    (214, 40, 57),
    (13, 110, 253),
    (25, 135, 84),
    (253, 126, 20),
    (111, 66, 193),
    (32, 178, 170),
    (214, 51, 132),
    (150, 110, 0),
)
_FONT_CANDIDATES = (
    "msyh.ttc",
    "arialbd.ttf",
    "arial.ttf",
    "segoeuib.ttf",
    "DejaVuSans-Bold.ttf",
    "DejaVuSans.ttf",
)


def render_overlay(image_path, panels, dest, *, max_side: int = 1400, reading: str = "rtl") -> Path:
    """原圖 + panels(分鏡檔的 panels 陣列)→ 疊框 PNG。

    每一格畫外框、左上角寫 id 與 slot、依閱讀順序用不同顏色的框;對話框畫細框 + 編號。
    字要看得清楚(框線至少 2px、縮放後仍然可讀),長邊縮到 max_side 以內。回傳 dest。
    """
    source = Path(image_path)
    if reading not in ("rtl", "ltr"):
        raise AnnotateError("reading 只能是 rtl/ltr,收到 %r" % (reading,))
    limit = int(max_side)
    if limit < 64:
        raise AnnotateError("max_side 太小(%d),至少要 64" % limit)
    try:
        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
    except (Image.UnidentifiedImageError, ValueError) as error:
        raise AnnotateError("%s 不是能讀的圖片:%s" % (source.name, error))
    except OSError as error:
        raise AnnotateError("讀不到頁面圖 %s:%s" % (source.name, error))

    image = _fit(image, limit)
    width, height = image.size
    draw = ImageDraw.Draw(image)
    font = _font(_font_size(width, height))
    stroke = max(2, int(round(min(width, height) * 0.0024)))
    thin = max(1, stroke // 2)

    for index, panel in enumerate(panels or [], 1):
        if not isinstance(panel, dict):
            continue
        try:
            slot = int(panel.get("slot") or index)
        except (TypeError, ValueError):
            slot = index
        color = PALETTE[(slot - 1) % len(PALETTE)]
        rect = _pixels(panel.get("box"), width, height)
        if rect is None:
            continue
        draw.rectangle(rect, outline=color, width=stroke)
        label = "%s / slot %d" % (panel.get("id") or ("k%d" % slot), slot)
        _label(draw, label, font, rect[0], rect[1], color, width, height)
        for number, bubble in enumerate(panel.get("bubbles") or [], 1):
            if not isinstance(bubble, dict):
                continue
            inner = _pixels(bubble.get("box"), width, height)
            if inner is None:
                continue
            draw.rectangle(inner, outline=color, width=thin)
            _label(draw, "k%d-%d" % (slot, number), font, inner[0], inner[3] + 1, color, width, height)

    target = _png_path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        image.save(target, format="PNG")
    except OSError as error:
        raise AnnotateError("存不了疊框圖 %s:%s" % (target.name, error))
    return target


# ---------------------------------------------------------------- 內部工具


def _fit(image: Image.Image, limit: int) -> Image.Image:
    """長邊縮到 limit 以內(不放大)。"""
    width, height = image.size
    longest = max(width, height)
    if longest <= limit:
        return image
    scale = limit / float(longest)
    size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
    return image.resize(size, Image.LANCZOS)


def _font_size(width: int, height: int) -> int:
    return max(11, min(26, int(round(min(width, height) * 0.022))))


def _font(size: int):
    """系統字型找不到就退回 Pillow 的內建字型,絕不讓疊圖失敗。"""
    for name in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _pixels(box, width: int, height: int):
    """頁面正規化 box → 像素 [x0, y0, x1, y1];退化或壞掉回 None。"""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(value) for value in box)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (x0, y0, x1, y1)):
        return None
    left = min(max(int(round(x0 * width)), 0), width - 1)
    top = min(max(int(round(y0 * height)), 0), height - 1)
    right = min(max(int(round(x1 * width)), left + 1), width - 1)
    bottom = min(max(int(round(y1 * height)), top + 1), height - 1)
    if right - left < 2 or bottom - top < 2:
        return None
    return [left, top, right, bottom]


def _label(draw, text: str, font, x: int, y: int, color, width: int, height: int) -> None:
    """在 (x, y) 畫一個色塊標籤,字用對比色,並夾在圖內。"""
    try:
        box = draw.textbbox((0, 0), text, font=font)
    except (ValueError, OSError):
        return
    pad = 3
    text_w = box[2] - box[0]
    text_h = box[3] - box[1]
    left = min(max(int(x), 0), max(0, width - text_w - 2 * pad))
    top = min(max(int(y), 0), max(0, height - text_h - 2 * pad))
    draw.rectangle([left, top, left + text_w + 2 * pad, top + text_h + 2 * pad], fill=color)
    luminance = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    ink = (0, 0, 0) if luminance > 165 else (255, 255, 255)
    draw.text((left + pad - box[0], top + pad - box[1]), text, font=font, fill=ink)


def _png_path(dest) -> Path:
    target = Path(dest)
    if target.suffix.lower() != ".png":
        target = target.with_suffix(".png")
    return target
