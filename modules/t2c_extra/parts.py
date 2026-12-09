"""人物內部分「皮膚／頭髮／衣服」（網點分區第 3 階段，選用）：在人物遮罩範圍內依顏色分群。

需要：pip install numpy opencv-python-headless（MS 的 requirements 已經有）。不需要額外模型；
有臉框偵測模型時會用臉的位置取膚色樣本、在臉的上方找頭髮，準確很多。

這是啟發式做法，不是語意分割：同色的衣服和頭髮、膚色系的衣服都可能分錯。
分錯時到作品的 build/regions/ 把 *.parts.png 用色票的四個顏色修正（黑＝非人物、膚色＝皮膚、
棕＝頭髮、藍＝衣服），存回同一個檔名即可。

輸出 L 圖，值 0＝非人物、1＝皮膚、2＝頭髮、3＝衣服。本檔不 import t2c。
"""

SKIN, HAIR, CLOTHES = 1, 2, 3


def available():
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


def _lab(rgb):
    import cv2
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype("float32")


def _skin_rule(rgb):
    """沒有臉框時的膚色規則：YCrCb 常用範圍；亮度下限拉高，避免深棕色頭髮被當成皮膚。"""
    import cv2
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    y, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    return (y > 100) & (cr >= 133) & (cr <= 178) & (cb >= 77) & (cb <= 135)


def _near(lab, ref, ab_tol, l_lo, l_hi):
    """色相／彩度接近 ref（ab 距離），亮度允許往暗一大段（陰影）、往亮一小段（高光）。"""
    import numpy as np
    dab = np.sqrt((lab[..., 1] - ref[1]) ** 2 + (lab[..., 2] - ref[2]) ** 2)
    return (dab < ab_tol) & (lab[..., 0] > ref[0] - l_lo) & (lab[..., 0] < ref[0] + l_hi)


def _dominant(lab_pixels, k=3):
    """一群像素裡最大的那一類顏色（Lab 中心）。"""
    import cv2
    import numpy as np
    pts = lab_pixels.reshape(-1, 3).astype("float32")
    if len(pts) < k * 4:
        return np.median(pts, axis=0) if len(pts) else None
    if len(pts) > 20000:
        pts = pts[np.random.default_rng(0).choice(len(pts), 20000, replace=False)]
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centers = cv2.kmeans(pts, k, None, crit, 2, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.ravel(), minlength=k)
    return centers[int(counts.argmax())]


def _keep_touching(mask, seed):
    """只留和 seed 區域相連的連通塊（避免把同色的衣服當成頭髮）。"""
    import cv2
    import numpy as np
    n, comp = cv2.connectedComponents(mask.astype("uint8"), connectivity=8)
    if n <= 1:
        return mask
    ids = np.unique(comp[seed & mask])
    ids = ids[ids > 0]
    return np.isin(comp, ids)


def _clean(mask, min_area):
    """去掉小碎塊、補小洞。"""
    import cv2
    import numpy as np
    m = mask.astype("uint8")
    kernel = np.ones((3, 3), np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, kernel)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, kernel)
    n, comp, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    keep = np.zeros(n, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_area
    return keep[comp]


def split(image, person, faces=None):
    """image：PIL RGB；person：PIL L（255＝人物）；faces：[比例框 [x0,y0,x1,y1], …] 或 None。→ PIL L（0..3）。"""
    import numpy as np
    from PIL import Image
    rgb = np.asarray(image.convert("RGB"))
    h, w = rgb.shape[:2]
    pm = np.asarray(person.convert("L").resize((w, h))) >= 128
    labels = np.zeros((h, w), np.uint8)
    if not pm.any():
        return Image.fromarray(labels, "L")
    lab = _lab(rgb)
    min_area = max(16, int(pm.sum() * 0.002))
    boxes = []
    for f in faces or []:
        x0, y0, x1, y1 = f
        bx = [int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)]
        if bx[2] - bx[0] > 4 and bx[3] - bx[1] > 4:
            boxes.append(bx)

    # ---- 皮膚：有臉就取臉頰樣本當參考色，沒有就用 YCrCb 規則
    skin = np.zeros((h, w), bool)
    refs = []
    for x0, y0, x1, y1 in boxes:
        fw, fh = x1 - x0, y1 - y0
        cheek = (slice(y0 + int(fh * 0.55), y0 + int(fh * 0.85)), slice(x0 + int(fw * 0.25), x1 - int(fw * 0.25)))
        sample = lab[cheek][pm[cheek]]
        if len(sample) >= 8:
            refs.append(np.median(sample, axis=0))
    if refs:
        for ref in refs:
            skin |= _near(lab, ref, ab_tol=13.0, l_lo=55.0, l_hi=25.0)
    else:
        skin = _skin_rule(rgb)
    skin &= pm
    skin = _clean(skin, min_area)

    # ---- 頭髮：臉的上方（沒有臉就人物外框頂端）那一帶最多的非膚色顏色，且要和那一帶相連
    ys, xs = np.nonzero(pm)
    band = np.zeros((h, w), bool)
    if boxes:
        for x0, y0, x1, y1 in boxes:
            fw, fh = x1 - x0, y1 - y0
            band[max(0, y0 - int(fh * 0.6)):min(h, y0 + int(fh * 0.2)),
                 max(0, x0 - int(fw * 0.3)):min(w, x1 + int(fw * 0.3))] = True
    else:
        top, bottom = ys.min(), ys.max()
        band[top:top + max(2, int((bottom - top) * 0.15)), :] = True
    band &= pm & ~skin
    hair = np.zeros((h, w), bool)
    if band.sum() >= min_area:
        ref = _dominant(lab[band])
        if ref is not None:
            hair = _near(lab, ref, ab_tol=12.0, l_lo=40.0, l_hi=40.0) & pm & ~skin
            hair = _keep_touching(hair, band)
            hair = _clean(hair, min_area)

    labels[pm] = CLOTHES
    labels[hair] = HAIR
    labels[skin] = SKIN
    return Image.fromarray(labels, "L")
