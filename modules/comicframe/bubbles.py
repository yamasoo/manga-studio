"""對話框:面板內找「白底被墨線圍起來」的區域。介面凍結,實作由 cv-core 填。

不做 OCR —— 文字一律留空(已定決策,見 docs/02_API合約.md 第 2 節)。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from . import detect
from .errors import BubbleError
from .geom import Rect, iou

SPEECH = "speech"
NARRATION = "narration"
SHOUT = "shout"

# 「貼角落」的容差:外框中心離面板邊界不到面板短邊的這個比例就算貼邊。
_CORNER = 0.25


@dataclass(frozen=True)
class Bubble:
    """box 是頁面像素座標,kind 取 storyboard.BUBBLE_KINDS 裡的值。"""

    box: Rect
    kind: str = "speech"


def detect_bubbles(image, panel: Rect, *, enabled: bool = True, min_ratio: float = 0.0012,
                   max_ratio: float = 0.12, min_fill: float = 0.55) -> list[Bubble]:
    """在 panel 範圍內找對話框;座標要換回整頁像素(不是面板內相對座標)。

    kind 只要分得出 speech / narration / shout 就夠,分不出來給 speech。
    找不到就回空清單。enabled=False 時直接回空清單。
    """
    if not enabled:
        return []
    if not isinstance(panel, Rect):
        raise BubbleError("panel 要是一個 geom.Rect,收到 %r" % (type(panel).__name__,))
    array = np.asarray(image)
    if array.ndim not in (2, 3) or array.size == 0:
        raise BubbleError("頁面圖要是一張 ndarray,收到 %r" % (type(image).__name__,))
    height, width = int(array.shape[0]), int(array.shape[1])
    area_clip = panel.clip((width, height))
    if area_clip.w < 8 or area_clip.h < 8:
        return []

    crop = np.ascontiguousarray(array[area_clip.y:area_clip.y1, area_clip.x:area_clip.x1])
    white = (1 - detect.ink_mask(crop)).astype(np.uint8)
    try:
        # CCOMP:對話框的白是「面板底色那塊白裡面的一個洞裡面的一塊白」,
        # RETR_EXTERNAL 會把它們全部吃掉,所以用兩層階層再自己挑外緣。
        contours, hierarchy = cv2.findContours(white, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    except cv2.error as error:  # pragma: no cover - 只有 OpenCV 自己被弄壞才會走到
        raise BubbleError("對話框偵測失敗(面板 %r):%s" % (panel, error))
    parents = [int(item[3]) for item in hierarchy[0]] if hierarchy is not None else [-1] * len(contours)

    crop_w, crop_h = int(crop.shape[1]), int(crop.shape[0])
    panel_area = float(area_clip.area)
    found: list[Bubble] = []
    for index, contour in enumerate(contours):
        if parents[index] != -1:   # 洞的邊界(黑線/文字),不是白色區塊本身
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if w < 8 or h < 8:
            continue
        # 貼著面板邊界的白是面板底色(或頁面白邊),不是對話框。
        if x <= 1 or y <= 1 or x + w >= crop_w - 1 or y + h >= crop_h - 1:
            continue
        area = float(cv2.contourArea(contour))
        bbox_area = float(w * h)
        if area <= 0.0 or bbox_area <= 0.0:
            continue
        if area / bbox_area < float(min_fill):
            continue
        ratio = area / panel_area
        if not (float(min_ratio) <= ratio <= float(max_ratio)):
            continue
        box = Rect(area_clip.x + int(x), area_clip.y + int(y), int(w), int(h)).clip((width, height))
        if box.w < 8 or box.h < 8:
            continue
        found.append(Bubble(box, _kind(contour, area, (w, h), (crop_w, crop_h))))

    found.sort(key=lambda item: (item.box.y, item.box.x, item.box.w, item.box.h))
    unique: list[Bubble] = []
    for item in found:
        if not any(iou(item.box, kept.box) >= 0.9 for kept in unique):
            unique.append(item)
    return unique


def _kind(contour, area: float, bbox: tuple, panel_size: tuple) -> str:
    """形狀分類:尖角多邊形 → shout;方形白區 → 貼角落是 narration、否則是 speech;其餘近圓 → speech。"""
    width, height = bbox
    fill = area / float(width * height)
    perimeter = float(cv2.arcLength(contour, True))
    circularity = 4.0 * math.pi * area / (perimeter * perimeter) if perimeter > 0.0 else 0.0
    hull_area = float(cv2.contourArea(cv2.convexHull(contour)))
    solidity = area / hull_area if hull_area > 0.0 else 0.0
    if solidity < 0.86:
        return SHOUT
    if fill >= 0.90:
        return NARRATION if _near_corner(contour, panel_size) else SPEECH
    if circularity >= 0.62:
        return SPEECH
    return SPEECH if fill >= 0.66 else SHOUT


def _near_corner(contour, panel_size: tuple) -> bool:
    width, height = panel_size
    x, y, w, h = cv2.boundingRect(contour)
    cx, cy = x + w / 2.0, y + h / 2.0
    margin = _CORNER * min(width, height)
    return min(cx, cy, width - cx, height - cy) <= margin
