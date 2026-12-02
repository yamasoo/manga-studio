"""矩形與座標。分鏡檔的座標一律是「頁面正規化」0–1、原點左上。

pixel 矩形用 Rect(整數),存檔用 box [x0, y0, x1, y1](浮點,5 位小數)。
"""
from __future__ import annotations

from dataclasses import dataclass

NDIGITS = 5


@dataclass(frozen=True)
class Rect:
    """左上角 + 寬高,單位是來源圖片的像素。"""

    x: int
    y: int
    w: int
    h: int

    @property
    def x1(self) -> int:
        return self.x + self.w

    @property
    def y1(self) -> int:
        return self.y + self.h

    @property
    def area(self) -> int:
        return max(0, self.w) * max(0, self.h)

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    def as_list(self) -> list[int]:
        return [int(self.x), int(self.y), int(self.w), int(self.h)]

    def clip(self, size) -> "Rect":
        """裁進 (width, height) 之內;完全在外面就回面積 0 的矩形。"""
        width, height = int(size[0]), int(size[1])
        x0 = max(0, min(int(self.x), width))
        y0 = max(0, min(int(self.y), height))
        x1 = max(x0, min(int(self.x1), width))
        y1 = max(y0, min(int(self.y1), height))
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def box(self, size) -> list[float]:
        """換成頁面正規化的 [x0, y0, x1, y1]。"""
        width, height = int(size[0]), int(size[1])
        if width <= 0 or height <= 0:
            raise ValueError("頁面尺寸不合理:%rx%r" % (size[0], size[1]))
        return [
            round(self.x / width, NDIGITS),
            round(self.y / height, NDIGITS),
            round(self.x1 / width, NDIGITS),
            round(self.y1 / height, NDIGITS),
        ]


def box_to_px(box, size) -> Rect:
    """頁面正規化的 [x0, y0, x1, y1] → 像素 Rect。"""
    width, height = int(size[0]), int(size[1])
    x0, y0, x1, y1 = check_box(box)
    return Rect(
        int(round(x0 * width)),
        int(round(y0 * height)),
        int(round((x1 - x0) * width)),
        int(round((y1 - y0) * height)),
    )


def check_box(box) -> list[float]:
    """驗證並回傳 0–1 的 [x0, y0, x1, y1];不合格就丟 ValueError。"""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        raise ValueError("box 要是一個 4 個數字的陣列:%r" % (box,))
    try:
        values = [float(v) for v in box]
    except (TypeError, ValueError):
        raise ValueError("box 裡面只能放數字:%r" % (box,))
    x0, y0, x1, y1 = values
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        raise ValueError("box 要滿足 0<=x0<x1<=1、0<=y0<y1<=1:%r" % (box,))
    return values


def overlap_ratio(a: Rect, b: Rect) -> float:
    """交集面積 ÷ 兩者較小的面積。1.0 代表小的完全被大的包住。"""
    ix = max(0, min(a.x1, b.x1) - max(a.x, b.x))
    iy = max(0, min(a.y1, b.y1) - max(a.y, b.y))
    inter = ix * iy
    small = min(a.area, b.area)
    return inter / small if small else 0.0


def iou(a: Rect, b: Rect) -> float:
    ix = max(0, min(a.x1, b.x1) - max(a.x, b.x))
    iy = max(0, min(a.y1, b.y1) - max(a.y, b.y))
    inter = ix * iy
    union = a.area + b.area - inter
    return inter / union if union else 0.0


def union(rects) -> Rect:
    """把一堆矩形包成一個;空清單會丟 ValueError。"""
    items = list(rects)
    if not items:
        raise ValueError("沒有矩形可以合併")
    x0 = min(r.x for r in items)
    y0 = min(r.y for r in items)
    x1 = max(r.x1 for r in items)
    y1 = max(r.y1 for r in items)
    return Rect(x0, y0, x1 - x0, y1 - y0)
