"""連體對話框自動拆框。

CTD 偵測常把「兩個連在一起的對話框」（中間只有一段細腰相連）當成同一個文字框，
OCR 與嵌字就會把兩段台詞混在一起。這裡在偵測完之後檢查每個框：

1. 把框內的文字像素（CTD 文字遮罩）當作白底，找出框所在的白色對話框（typeset.find_bubble）。
2. 對話框的距離轉換只保留「離邊界夠遠」的部分（> 最大內切半徑 × 比例），
   凸的單一泡泡（圓、橢圓）不管比例多少都只有一塊；有細腰的連體泡泡會斷成兩塊以上。
3. 每個文字像素分給最近的那一塊；至少兩塊各分到夠多的文字，才依各塊文字的範圍拆成新框。

只用到 numpy／OpenCV，不 import 介面層。
"""
from . import typeset

# 至少要有這個比例的文字落在一塊裡，那一塊才算有台詞
MIN_SHARE = 0.15
# 細腰的寬度上限：斷開時的門檻（最大內切半徑的比例），越小代表腰越細才拆
NECK_FRACS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.75)
# 每一塊本身也要像個泡泡：它的最大內切半徑至少是整體的這個比例
MIN_LOBE_RADIUS = 0.6


def _seeds(box_text, box):
    """找泡泡用的起點：整個框，再來是框裡各團文字（由大到小）。
    連體泡泡的合併框常常有一角落在泡泡外，用整個框找不到，從其中一團字找就找得到。"""
    import numpy as np
    import cv2
    x0, y0, x1, y1 = box
    yield box
    k = max(3, int(min(x1 - x0, y1 - y0) * 0.08) | 1)
    merged = cv2.dilate(box_text.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    n, _lab, stats, _c = cv2.connectedComponentsWithStats(merged, connectivity=8)
    for i in sorted(range(1, n), key=lambda i: -stats[i][4])[:4]:
        sx, sy, sw, sh, _a = stats[i]
        if sw >= 8 and sh >= 8:
            yield (x0 + sx, y0 + sy, x0 + sx + sw, y0 + sy + sh)


def _bubble_with_text(gray, text_mask, box, box_text, total_box):
    """回傳 (泡泡, 泡泡座標系裡屬於原框的文字遮罩)；泡泡要涵蓋框裡至少 60% 的文字。"""
    import numpy as np
    x0, y0, x1, y1 = box
    filled = None
    for seed in _seeds(box_text, box):
        for img in ("plain", "filled"):
            if img == "filled":
                # 字太密時把文字像素當白底再找。不先填：文字遮罩有外擴，貼近框線時會蓋掉框線，白底漏到泡泡外
                if filled is None:
                    filled = gray.copy()
                    filled[text_mask > 0] = 255
                bub = typeset.find_bubble(filled, seed)
            else:
                bub = typeset.find_bubble(gray, seed)
            if bub is None:
                continue
            comp, ox, oy = bub
            text = np.zeros_like(comp)
            ax0, ay0 = max(x0, ox), max(y0, oy)
            ax1, ay1 = min(x1, ox + comp.shape[1]), min(y1, oy + comp.shape[0])
            if ax1 <= ax0 or ay1 <= ay0:
                continue
            text[ay0 - oy:ay1 - oy, ax0 - ox:ax1 - ox] = box_text[ay0 - y0:ay1 - y0, ax0 - x0:ax1 - x0]
            text &= comp
            if text.sum() >= 0.6 * total_box:
                return bub, text
            break
    return None, None


def split_box(gray, text_mask, box_px):
    """box_px＝(x0, y0, x1, y1) 像素座標。回傳拆好的框清單（不用拆時只有原框一個）。

    gray：整頁灰階（uint8 numpy）；text_mask：同尺寸的文字遮罩（>0 為文字）。"""
    import numpy as np
    import cv2

    ph, pw = gray.shape[:2]
    x0, y0, x1, y1 = [int(round(v)) for v in box_px]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(pw, x1), min(ph, y1)
    if x1 - x0 < 16 or y1 - y0 < 16:
        return [box_px]
    box_text = text_mask[y0:y1, x0:x1] > 0
    total_box = int(box_text.sum())
    if total_box < 30:
        return [box_px]
    bub, text = _bubble_with_text(gray, text_mask, (x0, y0, x1, y1), box_text, total_box)
    if bub is None:
        return [box_px]
    comp, ox, oy = bub
    total = int(text.sum())

    dist = cv2.distanceTransform(np.pad(comp, 1).astype(np.uint8), cv2.DIST_L2, 5)[1:-1, 1:-1]
    peak = float(dist.max())
    if peak < 6:
        return [box_px]
    for frac in NECK_FRACS:
        n, cores = cv2.connectedComponents((dist > peak * frac).astype(np.uint8), connectivity=8)
        if n - 1 < 2:
            continue
        # 太小的塊（尖角、尾巴）不算泡泡
        lobes = [k for k in range(1, n) if float(dist[cores == k].max()) >= peak * MIN_LOBE_RADIUS]
        if len(lobes) < 2:
            continue
        far = np.stack([cv2.distanceTransform((cores != k).astype(np.uint8), cv2.DIST_L2, 5) for k in lobes])
        owner = np.argmin(far, axis=0)
        groups = []
        for i in range(len(lobes)):
            sel = text & (owner == i)
            cnt = int(sel.sum())
            if cnt >= MIN_SHARE * total:
                ys, xs = np.nonzero(sel)
                groups.append((int(xs.min()) + ox, int(ys.min()) + oy, int(xs.max()) + 1 + ox, int(ys.max()) + 1 + oy))
        if len(groups) < 2:
            continue
        out = []
        for gx0, gy0, gx1, gy1 in groups:
            gx0, gy0, gx1, gy1 = max(x0, gx0), max(y0, gy0), min(x1, gx1), min(y1, gy1)
            if gx1 - gx0 >= 8 and gy1 - gy0 >= 8:
                out.append((gx0, gy0, gx1, gy1))
        if len(out) >= 2:
            return out
    return [box_px]


def split_boxes_1000(gray, text_mask, boxes_1000):
    """CTD 的 0–1000 框（[ymin, xmin, ymax, xmax]）逐一檢查拆框。

    回傳 (新的框清單, joined)；joined 是 [(原框, [拆出來的框...])]，給「對齊既有台詞」時辨認用。"""
    ph, pw = gray.shape[:2]
    out, joined = [], []
    for b in boxes_1000:
        px = (b[1] * pw / 1000.0, b[0] * ph / 1000.0, b[3] * pw / 1000.0, b[2] * ph / 1000.0)
        parts = split_box(gray, text_mask, px)
        if len(parts) < 2:
            out.append(list(b))
            continue
        kids = []
        for x0, y0, x1, y1 in parts:
            kids.append([
                max(0, min(1000, int(round(y0 * 1000.0 / ph)))),
                max(0, min(1000, int(round(x0 * 1000.0 / pw)))),
                max(0, min(1000, int(round(y1 * 1000.0 / ph)))),
                max(0, min(1000, int(round(x1 * 1000.0 / pw)))),
            ])
        out.extend(kids)
        joined.append((list(b), kids))
    return out, joined
