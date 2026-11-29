"""Magi v2 角色偵測工作程式：只在選配的 Magi 獨立環境（models/magi/venv）裡執行，主程式不 import 它。

用法（由 manga-studio 自動呼叫）：
    HF_HOME=models/magi/hf <magi venv python> tools/magi_worker.py --job job.json

job.json：{"out_dir": ".../works/<作品>/magi", "pages": [{"page": 6, "image": ".../pages/p006.png"}, ...]}
每處理完一頁輸出一行 JSON 進度（{"page": 6, "done": 1, "total": 20}），結果寫入 out_dir：
    detections.json（合併既有頁面）、emb_p006.npy／head_p006.npy（整個角色框／頭部的特徵 N×768，已正規化）、faces/p006_c0.jpg（臉部裁切圖）

Magi v2（ragavsachdeva/magiv2）授權僅限個人、研究、非商業用途。
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path


def log(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def load_gray_rgb(path):
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        return np.array(im.convert("L").convert("RGB"))


def clamp_box(b, w, h):
    x0, y0, x1, y1 = [float(v) for v in b[:4]]
    x0, x1 = max(0.0, min(x0, w)), max(0.0, min(x1, w))
    y0, y1 = max(0.0, min(y0, h)), max(0.0, min(y1, h))
    return [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]


def head_box(b):
    """角色框上方的正方形（頭部＋肩膀），讓同一角色不同姿勢、不同構圖的特徵比較一致。"""
    x0, y0, x1, y1 = [float(v) for v in b[:4]]
    w, h = x1 - x0, y1 - y0
    side = min(w, h)
    cx = (x0 + x1) / 2
    return [cx - side / 2, y0, cx + side / 2, y0 + side]


def to_vecs(emb, n):
    import numpy as np
    vec = np.asarray(emb.cpu().numpy() if hasattr(emb, "cpu") else emb, dtype=np.float32).reshape(n, -1) \
        if n else np.zeros((0, 768), dtype=np.float32)
    if len(vec):
        vec /= np.maximum(np.linalg.norm(vec, axis=1, keepdims=True), 1e-6)
    return vec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="ragavsachdeva/magiv2", help="模型 repo id（從 HF_HOME 快取離線載入）或本機資料夾")
    ap.add_argument("--job", required=True)
    ap.add_argument("--batch", type=int, default=4)
    args = ap.parse_args()
    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    out_dir = Path(job["out_dir"])
    (out_dir / "faces").mkdir(parents=True, exist_ok=True)

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    import numpy as np
    import torch
    from PIL import Image
    from transformers import AutoModel

    torch.set_num_threads(max(1, (os.cpu_count() or 4) - 1))
    t0 = time.perf_counter()
    model = AutoModel.from_pretrained(args.model, trust_remote_code=True, local_files_only=True).eval()
    log({"event": "loaded", "seconds": round(time.perf_counter() - t0, 1)})

    det_path = out_dir / "detections.json"
    data = json.loads(det_path.read_text(encoding="utf-8")) if det_path.is_file() else {"pages": {}}
    data.setdefault("pages", {})
    pages = job.get("pages") or []
    total = len(pages)
    for start in range(0, total, max(1, args.batch)):
        chunk = pages[start:start + args.batch]
        imgs = [load_gray_rgb(p["image"]) for p in chunk]
        with torch.no_grad():
            results = model.predict_detections_and_associations(imgs)
            char_boxes = [r.get("characters") or [] for r in results]
            has = any(len(b) for b in char_boxes)
            embs = model.predict_crop_embeddings(imgs, char_boxes) if has else [[] for _ in imgs]
            heads = model.predict_crop_embeddings(imgs, [[head_box(b) for b in bs] for bs in char_boxes]) \
                if has else [[] for _ in imgs]
        for p, img, res, emb, hemb in zip(chunk, imgs, results, embs, heads):
            h, w = img.shape[:2]
            pno = int(p["page"])
            chars = [clamp_box(b, w, h) for b in res.get("characters") or []]
            np.save(out_dir / ("emb_p%03d.npy" % pno), to_vecs(emb, len(chars)))
            np.save(out_dir / ("head_p%03d.npy" % pno), to_vecs(hemb, len(chars)))
            for ci, (x0, y0, x1, y1) in enumerate(chars):
                x0, y0 = int(x0), int(y0)
                x1, y1 = max(x0 + 10, int(x1)), max(y0 + 10, int(y1))
                crop = Image.fromarray(img[y0:y1, x0:x1])
                crop.thumbnail((256, 256))
                crop.save(out_dir / "faces" / ("p%03d_c%d.jpg" % (pno, ci)), quality=85)
            data["pages"][str(pno)] = {
                "size": [w, h],
                "texts": [clamp_box(b, w, h) for b in res.get("texts") or []],
                "characters": chars,
                "assoc": [[int(a), int(b)] for a, b in (res.get("text_character_associations") or [])],
                "page_clusters": [int(c) for c in (res.get("character_cluster_labels") or [])],
                "essential": [bool(e) for e in (res.get("is_essential_text") or [])],
            }
            log({"page": pno, "done": start + chunk.index(p) + 1, "total": total,
                 "characters": len(chars), "texts": len(data["pages"][str(pno)]["texts"])})
        tmp = det_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(det_path)
    log({"event": "finished", "seconds": round(time.perf_counter() - t0, 1)})


if __name__ == "__main__":
    main()
