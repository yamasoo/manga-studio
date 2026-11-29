"""Magi v2 子程序工作者：在「另一個裝了 torch 的 Python」裡執行，只用 CPU、只讀本機模型檔。

主程式（c2t.magi）用 subprocess 啟動本檔，參數是一個 JSON 檔：
    {"model_dir": "...", "threads": 0, "pages": [{"page": 6, "image": "...png"}, ...]}
每處理完一頁就在 stdout 印一行 JSON：
    {"event": "loaded", "seconds": 2.4, "torch": "2.x", "threads": 8}
    {"event": "page", "page": 6, "seconds": 3.1, "result": {...}}
    {"event": "done"}
    {"event": "error", "message": "..."}
本檔刻意不 import c2t 其他模組，避免把主程式的相依帶進這個環境。
"""
import json
import os
import sys
import time
import warnings

# 不讓 c2t/ 底下的同名模組（settings、export…）蓋掉這個 Python 環境裡的套件
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != _HERE]


def _emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _to_1000(box, w, h):
    """Magi 的 [x1, y1, x2, y2]（像素）→ 本專案的 [ymin, xmin, ymax, xmax]（0–1000）。"""
    x1, y1, x2, y2 = [float(v) for v in box]

    def c(v, size):
        return max(0, min(1000, int(round(v * 1000.0 / size))))

    return [c(min(y1, y2), h), c(min(x1, x2), w), c(max(y1, y2), h), c(max(x1, x2), w)]


def load_model(model_dir, threads=0):
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    warnings.filterwarnings("ignore")
    import torch
    from transformers import AutoConfig, AutoModel
    from transformers.utils import logging as hf_logging

    hf_logging.set_verbosity_error()
    if threads and threads > 0:
        torch.set_num_threads(int(threads))
    cfg = AutoConfig.from_pretrained(model_dir, trust_remote_code=True, local_files_only=True)
    # 只要偵測＋角色嵌入：關掉 TrOCR（英文 OCR，也省得去抓 microsoft/trocr-base-printed），
    # 並且不讓 timm 另外下載 ImageNet 的 ResNet 權重（骨幹權重本來就在 Magi 的檔案裡）。
    cfg.disable_ocr = True
    if getattr(cfg, "detection_model_config", None) is not None:
        cfg.detection_model_config.use_pretrained_backbone = False
    model = AutoModel.from_pretrained(model_dir, config=cfg, trust_remote_code=True, local_files_only=True)
    model = model.to("cpu").eval()
    return model, torch


def predict_page(model, torch, image_path):
    import numpy as np
    from PIL import Image

    with Image.open(image_path) as im:
        arr = np.array(im.convert("L").convert("RGB"))
    h, w = arr.shape[:2]
    with torch.no_grad():
        res = model.predict_detections_and_associations([arr])[0]
        emb = model.predict_crop_embeddings([arr], [res["characters"]])[0]
        emb = torch.nn.functional.normalize(emb, p=2, dim=1) if emb.shape[0] else emb
    return {
        "width": w,
        "height": h,
        "texts": [_to_1000(b, w, h) for b in res["texts"]],
        "characters": [_to_1000(b, w, h) for b in res["characters"]],
        "panels": [_to_1000(b, w, h) for b in res["panels"]],
        "text_character": [[int(a), int(b)] for a, b in res["text_character_associations"]],
        "is_essential_text": [bool(v) for v in res["is_essential_text"]],
        "page_clusters": [int(v) for v in res["character_cluster_labels"]],
        "embeddings": [[round(float(x), 5) for x in row] for row in emb.cpu().tolist()],
    }


def main(argv):
    if len(argv) < 2:
        _emit({"event": "error", "message": "用法：magi_worker.py <job.json>"})
        return 2
    try:
        with open(argv[1], encoding="utf-8") as fh:
            job = json.load(fh)
        t0 = time.time()
        model, torch = load_model(job["model_dir"], int(job.get("threads") or 0))
        _emit({"event": "loaded", "seconds": round(time.time() - t0, 1),
               "torch": torch.__version__, "threads": torch.get_num_threads()})
        for page in job.get("pages") or []:
            t1 = time.time()
            result = predict_page(model, torch, page["image"])
            _emit({"event": "page", "page": int(page["page"]), "seconds": round(time.time() - t1, 1), "result": result})
        _emit({"event": "done"})
        return 0
    except Exception as err:  # noqa: BLE001 — 子程序要把任何錯誤回報給主程式
        _emit({"event": "error", "message": "%s: %s" % (type(err).__name__, err)})
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
