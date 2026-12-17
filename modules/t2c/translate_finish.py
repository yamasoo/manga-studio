"""漫畫翻譯與嵌字（translate）的可選「組版後處理」。

翻譯／嵌字專案預設不做組版後處理（project.yaml 的 finish 預設 mode=off）。
使用者在組版測試頁把設定存進這部作品後（finish.mode=screentone／palette 或有 stylize 畫風），
譯嵌輸出就會先對底圖套用完，再交給 c2t typeset 畫上譯文（文字保持清晰）。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PIL import Image


def finish_active(fin) -> bool:
    from . import finish as finish_mod
    return ((fin.get("mode") in ("screentone", "palette") and float(fin.get("blend", 1.0)) > 0.0)
            or finish_mod.stylize.active(fin.get("style")))


def _finish_for(folder):
    try:
        from studio.t2c_adapter import UnifiedT2CProject
        from . import compose
        proj = UnifiedT2CProject(Path(folder))
    except Exception:
        return None, None
    try:
        fin = compose.auto_finish(proj)
    except ValueError:
        fin = None
    return proj, fin


def _masks(proj, base_path, fin):
    """分區遮罩（人物／深度／部件）；拿不到就空著（apply_finish 會整張套主設定）。"""
    from . import finish as finish_mod, regions as regions_mod
    kinds = finish_mod.needed_masks(fin)
    if not kinds:
        return {}
    out = {}
    for kind in kinds:
        try:
            mask = regions_mod.get_mask(proj, base_path, kind)
        except Exception:
            mask = None
        if mask is None:
            if kind == "person":
                return {}
            continue
        out[kind] = mask
    return out


def render_page_png(folder, page, base_path, ocr_data, *, reading="rtl", clean_base=False):
    """回傳譯嵌完成頁的 PNG bytes。

    專案沒有啟用組版後處理（finish 預設 off）時，和原本直接呼叫 c2t typeset 完全一樣。
    有啟用時：先對底圖（無字底圖或原圖）套 finish，再交給 typeset 畫字。
    """
    from modules.c2t import typeset
    proj, fin = _finish_for(folder)
    if fin is None or not finish_active(fin):
        return typeset.render_page_png_bytes(base_path, ocr_data, reading=reading, clean_base=clean_base)

    from . import finish as finish_mod
    with Image.open(base_path) as src:
        img = src.convert("RGB")
    masks = _masks(proj, Path(base_path), fin)
    done = finish_mod.apply_finish(img, fin, **masks)
    fd, tmp = tempfile.mkstemp(suffix=".png", prefix="t2c_finish_")
    os.close(fd)
    try:
        done.save(tmp, format="PNG")
        return typeset.render_page_png_bytes(tmp, ocr_data, reading=reading, clean_base=clean_base)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
