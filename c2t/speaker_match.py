"""把外部模型（例如 Magi v2）找到的「文字框 → 說話者」對到我們自己的 OCR 文字框上。

純 Python，不依賴 PyTorch；Magi 本身只在 tools/magi_trial.py 的獨立環境裡跑。
"""


def bbox1000_to_px(bbox, width, height):
    """[ymin, xmin, ymax, xmax]（0–1000）→ (x0, y0, x1, y1) 像素。"""
    y0, x0, y1, x1 = bbox
    return (x0 * width / 1000.0, y0 * height / 1000.0, x1 * width / 1000.0, y1 * height / 1000.0)


def iou(a, b):
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    iw = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    ih = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / area if area > 0 else 0.0


def overlap_ratio(small, big):
    """small 有多少比例落在 big 裡（Magi 的框常比 CTD 小或大，單用 IoU 會漏）。"""
    sx0, sy0, sx1, sy1 = small
    bx0, by0, bx1, by1 = big
    iw = max(0.0, min(sx1, bx1) - max(sx0, bx0))
    ih = max(0.0, min(sy1, by1) - max(sy0, by0))
    area = (sx1 - sx0) * (sy1 - sy0)
    return (iw * ih) / area if area > 0 else 0.0


def match_speakers(items, page_size, magi_boxes, magi_speakers, *, min_score=0.3):
    """items：本頁 OCR items（含 bbox 0–1000）；magi_boxes：像素 xyxy；magi_speakers：同長度的名字（None＝不確定）。

    回傳與 items 等長的 [{"speaker": str|None, "score": float}]，每個 Magi 框最多配給一個 item。
    """
    width, height = page_size
    pairs = []
    for ii, item in enumerate(items):
        bbox = item.get("bbox")
        if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4):
            continue
        ours = bbox1000_to_px(bbox, width, height)
        for mi, mb in enumerate(magi_boxes):
            score = max(iou(ours, mb), overlap_ratio(mb, ours), overlap_ratio(ours, mb) * 0.8)
            if score >= min_score:
                pairs.append((score, ii, mi))
    pairs.sort(reverse=True)
    out = [{"speaker": None, "score": 0.0} for _ in items]
    used_items, used_magi = set(), set()
    for score, ii, mi in pairs:
        if ii in used_items or mi in used_magi:
            continue
        used_items.add(ii)
        used_magi.add(mi)
        name = magi_speakers[mi] if mi < len(magi_speakers) else None
        out[ii] = {"speaker": name or None, "score": round(score, 3)}
    return out
