"""閱讀順序:一堆矩形 → 日式(右→左)或西式(左→右)的閱讀序。介面凍結,實作由 cv-core 填。"""
from __future__ import annotations

from .errors import OrderError
from .geom import Rect

READINGS = ("rtl", "ltr")


def reading_order(rects, reading: str = "rtl") -> list[Rect]:
    """先分「列」(y 有重疊的算同一列),列內再依 reading 左右排序,列與列之間由上而下。

    reading 不是 rtl/ltr 時丟 OrderError。輸入順序不影響輸出:同樣的矩形一定排出同樣的順序。
    """
    if reading not in READINGS:
        raise OrderError("reading 只能是 rtl 或 ltr,收到 %r" % (reading,))
    out: list[Rect] = []
    for band in row_bands(list(rects)):
        if reading == "rtl":
            band = sorted(band, key=lambda rect: (-rect.x1, rect.y, rect.x, rect.w, rect.h))
        else:
            band = sorted(band, key=lambda rect: (rect.x, rect.y, rect.x1, rect.w, rect.h))
        out.extend(band)
    return out


def row_bands(rects, *, overlap: float = 0.5) -> list[list[Rect]]:
    """把矩形分成一列一列(由上而下)。給 reading_order 用,也可以單獨測試。

    同一列的判準:y 方向重疊 ÷ 兩者較矮的高度 >= overlap。先依 (y, x) 排序再歸列,
    所以同樣的矩形(不管傳進來的順序)一定得到同樣的分列。
    """
    try:
        want = float(overlap)
    except (TypeError, ValueError):
        raise OrderError("overlap 要是 0–1 之間的數字,收到 %r" % (overlap,))
    if not 0.0 <= want <= 1.0:
        raise OrderError("overlap 要在 0–1 之間,收到 %r" % (overlap,))

    items = sorted(list(rects), key=lambda rect: (rect.y, rect.x, rect.w, rect.h))
    bands: list[dict] = []
    for rect in items:
        for band in bands:
            top = max(band["y0"], rect.y)
            bottom = min(band["y1"], rect.y1)
            shorter = min(band["y1"] - band["y0"], rect.h)
            if shorter > 0 and (bottom - top) / shorter >= want:
                band["y0"] = min(band["y0"], rect.y)
                band["y1"] = max(band["y1"], rect.y1)
                band["rects"].append(rect)
                break
        else:
            bands.append({"y0": rect.y, "y1": rect.y1, "rects": [rect]})
    bands.sort(key=lambda band: (band["y0"], min(rect.x for rect in band["rects"])))
    return [band["rects"] for band in bands]
