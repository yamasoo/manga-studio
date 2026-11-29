"""角色圖鑑與自動說話者：把 Magi 偵測到的角色臉依相似度分組、讓使用者替每組命名，再自動填說話者。

純 NumPy＋Pillow，不依賴 PyTorch。Magi 本身只在選配的獨立環境裡跑（見 c2t/magi_env.py 與 tools/magi_worker.py），
跑完把每頁的偵測結果寫到 works/<作品>/magi/：

    detections.json   {"pages": {"6": {"size": [w, h], "texts": [[x0,y0,x1,y1]...],
                                          "characters": [[x0,y0,x1,y1]...], "assoc": [[文字索引, 角色索引]...]}}}
    emb_p006.npy      該頁每個角色臉的特徵向量（N×D，已正規化）
    faces/p006_c0.jpg 該頁第 0 個角色的裁切圖
    labels.json       {"6:0": "小春", "6:3": "__skip__"}  使用者命名（以「頁:角色索引」為鍵）
"""
import json
from pathlib import Path

import numpy as np

from . import speaker_match, typeset

SKIP = "__skip__"
DEFAULT_THRESHOLD = 0.72
STRICTNESS = {"strict": 0.80, "normal": DEFAULT_THRESHOLD, "loose": 0.64}


def magi_dir(work_root):
    return Path(work_root) / "magi"


def face_path(work_root, pno, ci):
    return magi_dir(work_root) / "faces" / ("p%03d_c%d.jpg" % (int(pno), int(ci)))


def load_detections(work_root):
    p = magi_dir(work_root) / "detections.json"
    if not p.is_file():
        return {"pages": {}}
    data = json.loads(p.read_text(encoding="utf-8"))
    data.setdefault("pages", {})
    return data


def save_detections(work_root, data):
    d = magi_dir(work_root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "detections.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / "detections.json")


def load_labels(work_root):
    p = magi_dir(work_root) / "labels.json"
    if not p.is_file():
        return {}
    return {str(k): str(v) for k, v in json.loads(p.read_text(encoding="utf-8")).items()}


def save_labels(work_root, labels):
    d = magi_dir(work_root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "labels.json.tmp"
    tmp.write_text(json.dumps(labels, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(d / "labels.json")


def load_prefs(work_root):
    """角色圖鑑偏好（目前只有分組嚴格度），一鍵完成自動填說話者時沿用。"""
    p = magi_dir(work_root) / "prefs.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def save_prefs(work_root, prefs):
    d = magi_dir(work_root)
    d.mkdir(parents=True, exist_ok=True)
    merged = {**load_prefs(work_root), **prefs}
    (d / "prefs.json").write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")


def load_embeddings(work_root, data=None):
    """回傳 (keys, 矩陣)：keys 為 "頁:角色索引"，矩陣每列一張臉（已 L2 正規化）。"""
    data = data or load_detections(work_root)
    keys, rows = [], []
    for pkey in sorted(data["pages"], key=int):
        p = magi_dir(work_root) / ("emb_p%03d.npy" % int(pkey))
        if not p.is_file():
            continue
        emb = np.load(p)
        n = len(data["pages"][pkey].get("characters") or [])
        for ci in range(min(n, len(emb))):
            keys.append("%s:%d" % (int(pkey), ci))
            rows.append(emb[ci])
    if not rows:
        return [], np.zeros((0, 1), dtype=np.float32)
    mat = np.asarray(rows, dtype=np.float32)
    mat /= np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-6)
    return keys, mat


def cluster(mat, threshold=DEFAULT_THRESHOLD, passes=3):
    """依餘弦相似度分組：先逐一歸到最像的組（不夠像就開新組），再重算中心重新分配幾輪，
    最後把中心夠像的組合併。回傳每張臉的組別編號（0 起算，依組大小由大到小排）。"""
    n = len(mat)
    if n == 0:
        return np.zeros(0, dtype=int)
    labels = np.full(n, -1, dtype=int)
    cents = []
    for i in range(n):
        if cents:
            sims = np.asarray(cents) @ mat[i]
            j = int(sims.argmax())
            if sims[j] >= threshold:
                labels[i] = j
                c = cents[j] * 0.0
                members = mat[labels == j]
                c = members.mean(axis=0)
                cents[j] = c / max(np.linalg.norm(c), 1e-6)
                continue
        labels[i] = len(cents)
        cents.append(mat[i].copy())
    for _ in range(passes):
        cmat = np.asarray(cents)
        sims = mat @ cmat.T
        best = sims.argmax(axis=1)
        new = np.where(sims[np.arange(n), best] >= threshold, best, -1)
        # 不夠像任何中心的臉自成一組
        nxt = cmat.shape[0]
        for i in np.nonzero(new < 0)[0]:
            new[i] = nxt
            nxt += 1
        labels = new
        uniq = np.unique(labels)
        remap = {u: k for k, u in enumerate(uniq)}
        labels = np.array([remap[v] for v in labels])
        cents = []
        for k in range(len(uniq)):
            c = mat[labels == k].mean(axis=0)
            cents.append(c / max(np.linalg.norm(c), 1e-6))
    # 合併中心很像的組
    merged = True
    while merged and len(cents) > 1:
        merged = False
        cmat = np.asarray(cents)
        sims = cmat @ cmat.T
        np.fill_diagonal(sims, -1)
        a, b = np.unravel_index(int(sims.argmax()), sims.shape)
        if sims[a, b] >= threshold:
            labels[labels == b] = a
            uniq = np.unique(labels)
            remap = {u: k for k, u in enumerate(uniq)}
            labels = np.array([remap[v] for v in labels])
            cents = []
            for k in range(len(uniq)):
                c = mat[labels == k].mean(axis=0)
                cents.append(c / max(np.linalg.norm(c), 1e-6))
            merged = True
    sizes = np.bincount(labels)
    order = np.argsort(-sizes, kind="stable")
    rank = np.empty_like(order)
    rank[order] = np.arange(len(order))
    return rank[labels]


def build_groups(keys, mat, labels, user_labels, threshold=DEFAULT_THRESHOLD):
    """整理成畫面用的分組：每組的成員、名字（成員中多數的命名）、中心向量。
    同名的組會合併成一組；使用者標成「略過」的組 name 為 SKIP。"""
    groups = {}
    for idx, (key, lab) in enumerate(zip(keys, labels)):
        groups.setdefault(int(lab), []).append(idx)
    out = []
    for lab, idxs in groups.items():
        names = [user_labels.get(keys[i]) for i in idxs if user_labels.get(keys[i])]
        name = max(set(names), key=names.count) if names else ""
        out.append({"members": idxs, "name": name})
    # 同名合併
    by_name, final = {}, []
    for g in out:
        if g["name"] and g["name"] != SKIP and g["name"] in by_name:
            by_name[g["name"]]["members"] += g["members"]
            continue
        if g["name"] and g["name"] != SKIP:
            by_name[g["name"]] = g
        final.append(g)
    for g in final:
        c = mat[g["members"]].mean(axis=0)
        g["centroid"] = c / max(np.linalg.norm(c), 1e-6)
        sims = mat[g["members"]] @ g["centroid"]
        order = np.argsort(-sims)
        g["members"] = [g["members"][i] for i in order]   # 最像中心的臉排前面，當代表圖
        g["keys"] = [keys[i] for i in g["members"]]
        g["sims"] = [float(sims[i]) for i in order]
        g["pages"] = sorted({int(k.split(":")[0]) for k in g["keys"]})
    final.sort(key=lambda g: (g["name"] in ("", SKIP), -len(g["members"])))
    return final


def assign_names(keys, mat, groups, threshold=DEFAULT_THRESHOLD):
    """每張臉 → (名字, 信心, 需要確認)。沒命名的組會找最像的已命名組，夠像就猜、標成待確認。"""
    named = [g for g in groups if g["name"] and g["name"] != SKIP]
    cents = np.asarray([g["centroid"] for g in named]) if named else None
    out = {}
    for g in groups:
        for idx in g["members"]:
            v = mat[idx]
            if g["name"] == SKIP:
                out[keys[idx]] = (None, 0.0, False)
                continue
            if g["name"]:
                sim = float(v @ g["centroid"])
                runner = 0.0
                if cents is not None and len(named) > 1:
                    others = [float(v @ h["centroid"]) for h in named if h is not g]
                    runner = max(others) if others else 0.0
                review = sim < threshold or (sim - runner) < 0.05
                out[keys[idx]] = (g["name"], sim, review)
                continue
            if cents is not None:
                sims = cents @ v
                j = int(sims.argmax())
                if sims[j] >= threshold - 0.08:
                    out[keys[idx]] = (named[j]["name"], float(sims[j]), True)
                    continue
            out[keys[idx]] = (None, 0.0, False)
    return out


def page_speakers(page_det, pno, face_names):
    """本頁每個 Magi 文字框的 (說話者, 需要確認)。"""
    texts = page_det.get("texts") or []
    speakers = [None] * len(texts)
    review = [False] * len(texts)
    for pair in page_det.get("assoc") or []:
        try:
            ti, ci = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not (0 <= ti < len(texts)):
            continue
        name, _sim, rv = face_names.get("%d:%d" % (int(pno), ci), (None, 0.0, False))
        if name and not speakers[ti]:
            speakers[ti] = name
            review[ti] = rv
    return speakers, review


def apply_to_page(doc, page_det, pno, face_names, overwrite=False):
    """把說話者寫進本頁 OCR items（預設只填空白的）。回傳 (改了幾個, 其中待確認幾個)。"""
    items = [it for _pi, _ii, it in typeset.iter_items(doc)]
    speakers, review = page_speakers(page_det, pno, face_names)
    w, h = page_det.get("size") or (1000, 1000)
    boxes = [tuple(float(v) for v in b[:4]) for b in page_det.get("texts") or []]
    # 把 Magi 文字框索引當成「名字」傳進去，配對後再查說話者與確認旗標
    got = speaker_match.match_speakers(items, (w, h), boxes, [str(i) for i in range(len(boxes))])
    changed = flagged = 0
    for it, g in zip(items, got):
        if it.get("kind") in ("mask", "sfx", "sign", "narration") or g["speaker"] is None:
            continue
        mi = int(g["speaker"])
        name = speakers[mi]
        if not name:
            continue
        if it.get("speaker") and not overwrite:
            continue
        if it.get("speaker") == name and not it.get("speaker_review"):
            continue
        it["speaker"] = name
        rv = bool(review[mi] or g["score"] < 0.5)
        if rv:
            it["speaker_review"] = True
            flagged += 1
        else:
            it.pop("speaker_review", None)
        changed += 1
    return changed, flagged


def context_crop(page_image, page_det, ci, max_side=900):
    """角色放大檢視：裁出角色周圍（含附近對白）的一塊，紅框標角色、藍框標判定是他說的台詞。回傳 JPEG bytes。"""
    import io

    from PIL import Image, ImageDraw

    chars = page_det.get("characters") or []
    if not (0 <= int(ci) < len(chars)):
        raise IndexError("沒有這個角色")
    im = Image.open(page_image).convert("RGB")
    W, H = im.size
    sw, sh = (page_det.get("size") or [W, H])[:2]
    sx, sy = W / float(sw or W), H / float(sh or H)

    def px(b):
        return [b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy]

    box = px(chars[int(ci)])
    texts = page_det.get("texts") or []
    said = [px(texts[t]) for t, c in (page_det.get("assoc") or []) if int(c) == int(ci) and 0 <= int(t) < len(texts)]
    bw, bh = box[2] - box[0], box[3] - box[1]
    pad = max(bw, bh, min(W, H) * 0.15)
    x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
    for t in said:   # 把他說的台詞也框進來（但不要超過整頁）
        x0, y0, x1, y1 = min(x0, t[0] - 20), min(y0, t[1] - 20), max(x1, t[2] + 20), max(y1, t[3] + 20)
    x0, y0, x1, y1 = int(max(0, x0)), int(max(0, y0)), int(min(W, x1)), int(min(H, y1))
    draw = ImageDraw.Draw(im)
    lw = max(3, int(min(W, H) / 250))
    for t in said:
        draw.rectangle(t, outline=(40, 110, 220), width=lw)
    draw.rectangle(box, outline=(220, 40, 40), width=lw)
    crop = im.crop((x0, y0, x1, y1))
    crop.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    crop.save(buf, "JPEG", quality=85)
    return buf.getvalue()
