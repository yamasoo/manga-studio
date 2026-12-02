"""切格:一頁圖 → 面板矩形。介面凍結,實作由 cv-core 填。

主線是「長框線 + 被框線圍住的白色內部」:漫畫的框線是頁面上最長、最黑的直線,
用方向性開運算只留下這種線,框線畫出來的封閉區域就是每一格的內部 —— 細到 3 px 的
框間格、貼著頁面邊緣的出血頁都切得動,因為我們不靠白邊寬度。

沒有框線的頁面(整頁插畫、無框頁)才退回舊的「白邊遞迴 XY-cut」,由 gutter 參數控制。

歪斜的掃描檔會先轉正(deskew)再切:整頁轉 3° 就讓長框線的開運算一條都抓不到,
不轉正的話會靜默退回「整頁一格」—— 看起來正常、其實全錯。轉正只在估計角度
≥ min_skew_deg 時才做,做完把矩形用反矩陣轉回原圖座標。
"""
from __future__ import annotations

import cv2
import numpy as np

from .errors import DetectError
from .geom import Rect, overlap_ratio

# config.example.json 裡 detect.gutter 的預設值:detect_page 沒收到 gutter 時用這一份。
DEFAULT_GUTTER = {"ink_threshold": 0.02, "min_gutter_px": 6, "max_depth": 14}
# config.example.json 裡 detect.frame 的預設值:主線(長框線)與歪斜校正的旋鈕。
DEFAULT_FRAME = {"line_ratio": 0.12, "dilate_px": 3, "min_extent": 0.9,
                 "enable_deskew": True, "max_skew_deg": 8.0, "min_skew_deg": 0.3}
# 切完之後丟掉「佔頁面面積不到這個比例」的碎片。
MIN_PANEL_RATIO = 0.015
# 一片區塊至少要有這麼多像素寬/高,更細的是畫框線的殘屑。
MIN_PART_PX = 8
# 「幾乎沒有墨」的門檻係數:真正的白邊墨量是 0,而一條橫過面板的列一定會穿過畫框線,
# 墨量至少是線寬的兩三倍。用 ink_threshold 的一個零頭當容差,細框線才不會被當成白邊。
_QUIET_SCALE = 0.1
# 框線墨量佔頁面的比例低於這個值 → 這一頁沒有框線,走白邊後備切法。
_NO_FRAME_RATIO = 0.0005
# Otsu 的門檻往暗側收這麼多:框線是頁面上最黑的一群,中間調(網點、灰階插畫線)不算。
_INK_CAP = 0.9
# Otsu 在純黑白頁上會回 0(兩個峰值之間每一點的類間變異都同分,OpenCV 取最小值),
# 收 0.9 會變成「一個墨點都沒有」。用這個下限當固定門檻。
_INK_FLOOR = 32.0
# 白色元件自己佔不滿 bbox 的邊緣(覆蓋率不到這個比例)就往內收掉。
_TRIM_COVER = 0.5
# 白色元件貼著頁面邊界、bbox 填充率又低於這個值 → 那是頁面白邊+格間白邊連成的一片。
_BACKGROUND_FILL = 0.5
# 兩個 bbox 的 overlap_ratio 超過這個值就當成同一格,留下大的。
_DUPLICATE_OVERLAP = 0.85
# dilate_px 只是補框線缺口,開這麼大的核心已經會吃掉格子本身了。
_MAX_DILATE = 25
# 估歪斜角用的縮圖長邊;縮圖只影響角度解析度,0.1° 已經足夠(dilate 會吸收殘量)。
_DESKEW_MAX_SIDE = 480
# 粗掃 0.5°、細掃 0.1°。
_DESKEW_STEP = 0.5
_DESKEW_FINE = 0.1
# 估角度前先只留下直線結構:40 px 的線在 5° 內只歪 3.5 px,還留得住;插畫與網點會被濾掉,
# 投影曲線才有明確的極值(否則整頁插畫的投影到處一樣高,argmax 會亂跳)。
_DESKEW_STRUCTURE_PX = 40

_OPEN_H = np.ones((1, 3), np.uint8)   # 橫向 3 px 開運算:吃掉孤立小點,留下橫線
_OPEN_V = np.ones((3, 1), np.uint8)   # 縱向 3 px 開運算:吃掉孤立小點,留下直線
_BOX3 = np.ones((3, 3), np.float32) / 9.0


def detect_page(image, *, gutter: dict | None = None, frame: dict | None = None) -> list[Rect]:
    """回傳這一頁的面板矩形,順序不重要(pipeline 會用 order.reading_order 重排)。

    image 是 ingest.load_image() 的 BGR ndarray;矩形是像素座標、已 clip 在頁面內。
    gutter 可覆寫設定檔 detect.gutter 的內容(ink_threshold / min_gutter_px / max_depth),
    只在這一頁沒有框線時才用得到。
    frame 是設定檔 detect.frame(line_ratio / dilate_px / min_extent / enable_deskew /
    max_skew_deg / min_skew_deg),主線與歪斜校正的旋鈕。
    一張都切不出來時回傳清單裡的「整頁」矩形,不要回空清單。

    歪斜校正:先用墨色遮罩估出「把頁面轉正需要幾度」——對墨色裡的直線結構(40 px 的
    方向性開運算)在 ±max_skew_deg 內逐一旋轉,取「每列墨量相加後的變異數」最大的角度;
    框線轉正時整條線的墨會疊在同一列上,投影最尖銳。粗掃 0.5°、再細掃 0.1°。
    角度不到 min_skew_deg 就當作沒歪(直接走原路徑,不多做一次插值),否則用
    warpAffine 把整頁轉正、空白處填白,切完再用反矩陣把矩形轉回原圖座標(取四角的外接
    矩形,寧可多包一點也不漏掉任何一格內容)。
    """
    gray = _gray(image)
    height, width = int(gray.shape[0]), int(gray.shape[1])
    if width < 8 or height < 8:
        raise DetectError("頁面太小(%dx%d),沒辦法切格" % (width, height))
    opts = _gutter_options(gutter)
    frame_opts = _frame_options(frame)

    ink = _frame_ink(gray)
    angle = 0.0
    if frame_opts["enable_deskew"]:
        angle = _skew_angle(ink, frame_opts["max_skew_deg"])
        if abs(angle) < frame_opts["min_skew_deg"]:
            angle = 0.0
    if angle == 0.0:
        return _page_rects(gray, ink, width, height, opts, frame_opts)

    matrix = cv2.getRotationMatrix2D((width / 2.0, height / 2.0), angle, 1.0)
    upright = cv2.warpAffine(gray, matrix, (width, height), flags=cv2.INTER_LINEAR, borderValue=255)
    rects = _page_rects(upright, _frame_ink(upright), width, height, opts, frame_opts)
    return _map_back(rects, cv2.invertAffineTransform(matrix), width, height)


def _page_rects(gray, ink, width: int, height: int, opts: dict, frame_opts: dict) -> list[Rect]:
    """一張(可能已轉正的)灰階頁 → 面板矩形。主線是長框線,後援是白邊 XY-cut。"""
    # 主線:框線用 Otsu(往暗側收)而不是局部均值,2 px 的細框線才不會被平均值洗掉。
    lines = _frame_lines(ink, frame_opts, width, height)
    if float(lines.mean()) >= _NO_FRAME_RATIO:
        panels = _panels_inside(lines, width, height, frame_opts)
        if panels:
            panels.sort(key=lambda rect: (rect.y, rect.x, rect.w, rect.h))
            return panels
    # 後備:整頁插畫/無框頁 —— 沒有框線可圍,只能靠白邊切。
    return _from_gutters(_ink(gray, ink_threshold=opts["ink_threshold"]), width, height, opts)


def _skew_angle(ink, max_deg: float) -> float:
    """估歪斜角(度),回傳「把頁面轉正所需要的角度」;正值 = 逆時針。

    做法:墨色先過 40 px 的方向性開運算只留直線結構(縮到長邊 480 px 再算,角度解析度
    由 0.1° 的細掃決定),對每個候選角度用 warpAffine 轉一次、把每列墨量相加,
    取投影變異數最大的角度:框線轉正時整條線的墨疊在同一列,投影最尖銳。
    """
    height, width = int(ink.shape[0]), int(ink.shape[1])
    if max_deg <= 0.0:
        return 0.0
    kernel_h = np.ones((1, _DESKEW_STRUCTURE_PX), np.uint8)
    kernel_v = np.ones((_DESKEW_STRUCTURE_PX, 1), np.uint8)
    structure = cv2.bitwise_or(cv2.morphologyEx(ink, cv2.MORPH_OPEN, kernel_h),
                               cv2.morphologyEx(ink, cv2.MORPH_OPEN, kernel_v))
    if not structure.any():
        return 0.0
    scale = min(1.0, _DESKEW_MAX_SIDE / float(max(height, width)))
    if scale < 1.0:
        structure = cv2.resize(structure,
                               (max(8, int(round(width * scale))), max(8, int(round(height * scale)))),
                               interpolation=cv2.INTER_AREA)
    small_h, small_w = int(structure.shape[0]), int(structure.shape[1])
    center = (small_w / 2.0, small_h / 2.0)

    def score(angle: float) -> float:
        matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
        turned = cv2.warpAffine(structure, matrix, (small_w, small_h),
                                flags=cv2.INTER_NEAREST, borderValue=0)
        return float(turned.sum(axis=1, dtype=np.float64).var())

    coarse = np.arange(-max_deg, max_deg + _DESKEW_STEP * 0.5, _DESKEW_STEP)
    best = float(max(coarse, key=score))
    fine = np.arange(best - _DESKEW_STEP, best + _DESKEW_STEP + _DESKEW_FINE * 0.5, _DESKEW_FINE)
    return float(max(fine, key=score))


def _map_back(rects, inverse, width: int, height: int) -> list[Rect]:
    """把轉正後座標系裡的矩形用反矩陣轉回原圖,取四角的外接矩形。"""
    out: list[Rect] = []
    for rect in rects:
        corners = np.array([[rect.x, rect.y], [rect.x1, rect.y],
                            [rect.x1, rect.y1], [rect.x, rect.y1]], np.float32)
        moved = corners @ inverse[:, :2].T + inverse[:, 2]
        x0 = int(np.floor(float(moved[:, 0].min())))
        y0 = int(np.floor(float(moved[:, 1].min())))
        x1 = int(np.ceil(float(moved[:, 0].max())))
        y1 = int(np.ceil(float(moved[:, 1].max())))
        clipped = Rect(x0, y0, x1 - x0, y1 - y0).clip((width, height))
        if clipped.area > 0:
            out.append(clipped)
    if not out:
        return [Rect(0, 0, width, height)]
    out.sort(key=lambda rect: (rect.y, rect.x, rect.w, rect.h))
    return out


def ink_mask(image, *, ink_threshold: float = 0.35):
    """灰階 → 墨色遮罩(uint8 0/1 的 numpy 陣列)。給 detect 與 bubbles 共用。

    ink_threshold 是「局部墨色密度」門檻:先用 3x3 均值(低通)估計每一點附近的墨量,
    平均後仍然比 255*(1-ink_threshold) 暗的才算墨。網點(半調)的密度低於門檻就會被洗掉,
    2 px 以上的實線與實心黑則留得住。之後再用橫/縱開運算清掉孤立的雜點。
    """
    return _ink(_gray(image), ink_threshold=ink_threshold)


def _frame_ink(gray):
    """框線用的墨色遮罩:Otsu 門檻往暗側收。只留頁面上最黑的一群,網點與灰階插畫線不算。"""
    level, _binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    level = max(_INK_FLOOR, float(level) * _INK_CAP)
    return (gray < level).astype(np.uint8)


def _frame_lines(ink, frame_opts: dict, width: int, height: int):
    """長框線:橫向留「夠長的橫線」、縱向留「夠長的直線」,再 dilate 補缺口。"""
    kx = max(20, int(round(width * frame_opts["line_ratio"])))
    ky = max(20, int(round(height * frame_opts["line_ratio"])))
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, kx), np.uint8))
    vert = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((ky, 1), np.uint8))
    mask = cv2.bitwise_or(horiz, vert)
    dilate = int(frame_opts["dilate_px"])
    if dilate > 1:
        mask = cv2.dilate(mask, np.ones((dilate, dilate), np.uint8))
    return mask


def _panels_inside(lines, width: int, height: int, frame_opts: dict) -> list[Rect]:
    """框線之外的白色連通元件 = 每一格的內部;頁面白邊與格間白邊連成的那一片要濾掉。"""
    free = (1 - lines).astype(np.uint8)
    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(free, connectivity=4)
    page_area = float(width * height)
    min_area = MIN_PANEL_RATIO * page_area
    min_extent = float(frame_opts["min_extent"])
    found: list[Rect] = []
    for index in range(1, count):
        x, y, w, h, area = (int(value) for value in stats[index])
        if w <= 0 or h <= 0 or area < min_area:
            continue
        box = Rect(x, y, w, h)
        # 蓋住幾乎整頁的白,是把所有面板包起來的那圈頁面白邊,不是任何一格。
        if w >= min_extent * width and h >= min_extent * height:
            continue
        # 出血頁的格子也會貼齊頁面邊界,所以貼邊本身不是罪;又要貼邊又要稀疏才算白邊。
        if (x <= 0 or y <= 0 or x + w >= width or y + h >= height) and area < _BACKGROUND_FILL * box.area:
            continue
        rect = _trim(labels[y:y + h, x:x + w] == index, box).clip((width, height))
        if rect.area <= 0 or rect.area < min_area:
            continue
        found.append(rect)
    return _dedupe(found)


def _trim(block, box: Rect) -> Rect:
    """把 bbox 收斂到元件真正佔滿的那塊矩形:邊緣被拉出去的細觸手(白邊滲進來)往內收掉。"""
    if block.size == 0:
        return box
    rows = np.flatnonzero(block.mean(axis=1) >= _TRIM_COVER)
    cols = np.flatnonzero(block.mean(axis=0) >= _TRIM_COVER)
    if rows.size == 0 or cols.size == 0:
        return box
    y0, y1 = int(rows[0]), int(rows[-1]) + 1
    x0, x1 = int(cols[0]), int(cols[-1]) + 1
    return Rect(box.x + x0, box.y + y0, x1 - x0, y1 - y0)


def _dedupe(rects: list[Rect]) -> list[Rect]:
    """重疊超過門檻就當成同一格;先放大到小,所以留下來的永遠是大的那個。"""
    kept: list[Rect] = []
    for rect in sorted(rects, key=lambda item: item.area, reverse=True):
        if any(overlap_ratio(rect, other) > _DUPLICATE_OVERLAP for other in kept):
            continue
        kept.append(rect)
    return kept


def _from_gutters(ink, width: int, height: int, opts: dict) -> list[Rect]:
    """後備:白邊遞迴 XY-cut。沒有框線的頁面(整頁一張圖)會原樣回一整格。"""
    leaves: list[Rect] = []
    _cut(ink, Rect(0, 0, width, height), 0, opts, leaves)

    page_area = float(width * height)
    kept: list[Rect] = []
    for leaf in leaves:
        rect = _tight(ink, leaf).clip((width, height))
        if rect.area <= 0 or rect.area < MIN_PANEL_RATIO * page_area:
            continue
        if any(overlap_ratio(rect, other) >= 0.9 for other in kept):
            continue
        kept.append(rect)
    if not kept:
        return [Rect(0, 0, width, height)]
    kept.sort(key=lambda rect: (rect.y, rect.x, rect.w, rect.h))
    return kept


def _ink(gray, *, ink_threshold: float = 0.35):
    try:
        threshold = float(ink_threshold)
    except (TypeError, ValueError):
        raise DetectError("ink_threshold 要是 0–1 之間的數字,收到 %r" % (ink_threshold,))
    if not 0.0 < threshold < 1.0:
        raise DetectError("ink_threshold 要在 0–1 之間,收到 %r" % (threshold,))
    smooth = cv2.filter2D(gray, -1, _BOX3)
    dark = (smooth < 255.0 * (1.0 - threshold)).astype(np.uint8)
    if not dark.any():
        return dark
    horiz = cv2.morphologyEx(dark, cv2.MORPH_OPEN, _OPEN_H)
    vert = cv2.morphologyEx(dark, cv2.MORPH_OPEN, _OPEN_V)
    return cv2.bitwise_or(horiz, vert)


def _gray(image):
    array = np.asarray(image)
    if array.ndim == 2:
        plane = array
    elif array.ndim == 3 and array.shape[2] in (3, 4):
        plane = cv2.cvtColor(np.ascontiguousarray(array[:, :, :3]), cv2.COLOR_BGR2GRAY)
    else:
        raise DetectError("頁面圖的形狀看不懂(要 2 維或 3 維 BGR 的 ndarray),收到 %r" % (array.shape,))
    if plane.size == 0:
        raise DetectError("頁面圖是空的,沒辦法切格")
    if plane.dtype != np.uint8:
        plane = np.clip(plane, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(plane)


def _gutter_options(gutter) -> dict:
    opts = dict(DEFAULT_GUTTER)
    if gutter:
        if not isinstance(gutter, dict):
            raise DetectError("gutter 要是一個 dict,收到 %r" % (type(gutter).__name__,))
        for key in opts:
            value = gutter.get(key)
            if value is not None:
                opts[key] = value
    try:
        opts["ink_threshold"] = float(opts["ink_threshold"])
        opts["min_gutter_px"] = max(1, int(opts["min_gutter_px"]))
        opts["max_depth"] = max(0, int(opts["max_depth"]))
    except (TypeError, ValueError):
        raise DetectError("detect.gutter 的設定不是數字:%r" % (opts,))
    if not 0.0 < opts["ink_threshold"] < 1.0:
        raise DetectError("detect.gutter.ink_threshold 要在 0–1 之間,收到 %r" % (opts["ink_threshold"],))
    return opts


def _frame_options(frame) -> dict:
    """detect.frame 的旋鈕;容忍 None、空 dict、以及設定檔裡 _說明 這種額外的鍵。"""
    opts = dict(DEFAULT_FRAME)
    if frame:
        if not isinstance(frame, dict):
            raise DetectError("frame 要是一個 dict,收到 %r" % (type(frame).__name__,))
        for key in opts:
            value = frame.get(key)
            if value is not None:
                opts[key] = value
    want = opts["enable_deskew"]
    if isinstance(want, str):
        opts["enable_deskew"] = want.strip().lower() not in ("", "0", "false", "no", "off")
    else:
        opts["enable_deskew"] = bool(want)
    try:
        opts["line_ratio"] = float(opts["line_ratio"])
        opts["dilate_px"] = min(_MAX_DILATE, max(0, int(opts["dilate_px"])))
        opts["min_extent"] = float(opts["min_extent"])
        opts["max_skew_deg"] = float(opts["max_skew_deg"])
        opts["min_skew_deg"] = float(opts["min_skew_deg"])
    except (TypeError, ValueError):
        raise DetectError("detect.frame 的設定不是數字:%r" % (opts,))
    if not 0.0 < opts["line_ratio"] <= 1.0:
        raise DetectError("detect.frame.line_ratio 要在 0–1 之間,收到 %r" % (opts["line_ratio"],))
    if not 0.0 < opts["min_extent"] <= 1.0:
        raise DetectError("detect.frame.min_extent 要在 0–1 之間,收到 %r" % (opts["min_extent"],))
    if not 0.0 < opts["max_skew_deg"] <= 45.0:
        raise DetectError("detect.frame.max_skew_deg 要在 0–45 之間,收到 %r" % (opts["max_skew_deg"],))
    if not 0.0 <= opts["min_skew_deg"] <= opts["max_skew_deg"]:
        raise DetectError("detect.frame.min_skew_deg 要在 0–max_skew_deg 之間,收到 %r" % (opts["min_skew_deg"],))
    return opts


def _cut(ink, rect: Rect, depth: int, opts: dict, out: list) -> None:
    """遞迴 XY 切:先橫切,橫切不動再縱切;切到極限或切不動就留下來當一格。"""
    if depth >= opts["max_depth"] or rect.w < 2 * MIN_PART_PX or rect.h < 2 * MIN_PART_PX:
        out.append(rect)
        return
    block = ink[rect.y:rect.y1, rect.x:rect.x1]
    rows = _split(block.sum(axis=1), rect.w, opts)
    if rows:
        for start, stop in rows:
            _cut(ink, Rect(rect.x, rect.y + start, rect.w, stop - start), depth + 1, opts, out)
        return
    cols = _split(block.sum(axis=0), rect.h, opts)
    if cols:
        for start, stop in cols:
            _cut(ink, Rect(rect.x + start, rect.y, stop - start, rect.h), depth + 1, opts, out)
        return
    out.append(rect)


def _split(counts, extent: int, opts: dict) -> list[tuple[int, int]]:
    """把「白邊(墨量幾乎為 0 的連續列/行)」切掉,回傳留下來的區段;切不動就回空清單。

    extent 是這一刀垂直方向的長度(橫切時是寬),容差跟著它縮放。
    """
    limit = max(1.0, opts["ink_threshold"] * _QUIET_SCALE * max(1, int(extent)))
    blank = counts <= limit
    length = int(blank.size)
    gutter = opts["min_gutter_px"]
    parts: list[tuple[int, int]] = []
    start = 0
    index = 0
    while index < length:
        if not blank[index]:
            index += 1
            continue
        stop = index
        while stop < length and blank[stop]:
            stop += 1
        if stop - index >= gutter:
            if index > start:
                parts.append((start, index))
            start = stop
        index = stop
    if start < length:
        parts.append((start, length))
    parts = [(a, b) for a, b in parts if b - a >= MIN_PART_PX]
    return parts if len(parts) > 1 else []


def _tight(ink, rect: Rect) -> Rect:
    """把區塊收斂到它裡面真正的墨跡外框(白邊去掉);區塊內一片空白就原樣保留。"""
    block = ink[rect.y:rect.y1, rect.x:rect.x1]
    if not block.any():
        return rect
    rows = np.flatnonzero(block.any(axis=1))
    cols = np.flatnonzero(block.any(axis=0))
    x0 = rect.x + int(cols[0])
    y0 = rect.y + int(rows[0])
    x1 = rect.x + int(cols[-1]) + 1
    y1 = rect.y + int(rows[-1]) + 1
    return Rect(x0, y0, x1 - x0, y1 - y0)
