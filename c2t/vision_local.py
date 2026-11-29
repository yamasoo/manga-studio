"""本機漫畫視覺引擎（ONNX Runtime）：CTD 文字框與遮罩偵測 ＋ LaMa 高解析局部無痕擦字。

參考 BallonsTranslator 與 manga-image-translator 的底層管線：
1. CTD (comictextdetector.pt.onnx)：1024x1024 單次推論同時產出對話框 bbox 與像素級文字 mask。
2. LaMa (lama_fp32.onnx)：依文字遮罩連通區逐塊裁切（含上下文邊距）做 512x512 無痕修補，
   只把 mask 區域貼回原圖，保持非文字區域 100% 原始銳利度。
"""
import math
from collections import OrderedDict
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

MODELS = {
    "ctd": {
        "name": "CTD 漫畫文字偵測（comic-text-detector）",
        "filename": "comictextdetector.pt.onnx",
        "url": "https://huggingface.co/dreMaz/mit_models/resolve/main/comictextdetector.pt.onnx",
        "size_mb": 95,
        "min_bytes": 1024 * 1024,
    },
    "lama": {
        "name": "LaMa 無痕擦字修補（lama_fp32）",
        "filename": "lama_fp32.onnx",
        "url": "https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx",
        "size_mb": 200,
        "min_bytes": 1024 * 1024,
    },
    "manga_ocr_enc": {
        "name": "manga-ocr 視覺編碼器（ONNX）",
        "filename": "manga_ocr_encoder.onnx",
        "url": "https://huggingface.co/onnx-community/manga-ocr-base-ONNX/resolve/main/onnx/encoder_model.onnx",
        "size_mb": 340,
        "min_bytes": 1024 * 1024,
    },
    "manga_ocr_dec": {
        "name": "manga-ocr 文字解碼器（ONNX）",
        "filename": "manga_ocr_decoder.onnx",
        "url": "https://huggingface.co/onnx-community/manga-ocr-base-ONNX/resolve/main/onnx/decoder_model.onnx",
        "size_mb": 500,
        "min_bytes": 1024 * 1024,
    },
    "manga_ocr_dec_kv": {
        "name": "manga-ocr 加速解碼器（KV cache，選配；用 tools/export_manga_ocr_kv.py 產生）",
        "filename": "manga_ocr_decoder_merged.onnx",
        "url": "",
        "size_mb": 120,
        "min_bytes": 1024 * 1024,
        "optional": True,
    },
    "manga_ocr_vocab": {
        "name": "manga-ocr 日文字典（vocab.txt）",
        "filename": "manga_ocr_vocab.txt",
        "url": "https://huggingface.co/kha-white/manga-ocr-base/resolve/main/vocab.txt",
        "size_mb": 1,
        "min_bytes": 1024,
    },
    "sakura_1_5b": {
        "name": "SakuraLLM-1.5B 日翻中模型（Q5_K_S GGUF，預設本機翻譯）",
        "filename": "sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
        "url": "https://huggingface.co/shing3232/Sakura-1.5B-Qwen2.5-v1.0-GGUF-IMX/resolve/main/sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
        "size_mb": 1100,
        "min_bytes": 100 * 1024 * 1024,
    },
}

_SESSIONS = {}
_VOCAB_CACHE = {}


class VisionLocalError(Exception):
    pass


def runtime_available():
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def _require_deps():
    try:
        import cv2
        import numpy as np
        import onnxruntime as ort
        return np, cv2, ort
    except ImportError as err:
        raise VisionLocalError("缺少本機視覺套件（請安裝 numpy、onnxruntime、opencv-python-headless）：%s" % err)


def model_path(models_dir, key):
    info = MODELS.get(key)
    if not info:
        raise VisionLocalError("未知的模型鍵：%s" % key)
    return Path(models_dir) / info["filename"]


def models_status(models_dir):
    models_dir = Path(models_dir)
    items = {}
    for key, info in MODELS.items():
        p = models_dir / info["filename"]
        size = p.stat().st_size if p.is_file() else 0
        min_b = info.get("min_bytes", 1024 * 1024)
        items[key] = {
            "id": key,
            "name": info["name"],
            "filename": info["filename"],
            "exists": size >= min_b,
            "size_mb": round(size / (1024 * 1024), 1) if size else 0,
            "expected_mb": info["size_mb"],
            "optional": bool(info.get("optional")),
        }
    rt = runtime_available()
    clean_ready = rt and items["ctd"]["exists"] and items["lama"]["exists"]
    ocr_ready = rt and items["ctd"]["exists"] and items["manga_ocr_enc"]["exists"] and items["manga_ocr_dec"]["exists"] and items["manga_ocr_vocab"]["exists"]
    return {
        "runtime": rt,
        "models_dir": str(models_dir),
        "models": items,
        "ready": clean_ready,
        "ocr_ready": ocr_ready,
        "all_ready": clean_ready and ocr_ready,
    }


def download_model(key, models_dir, *, on_progress=None, should_stop=None):
    info = MODELS.get(key)
    if not info:
        raise VisionLocalError("未知的模型：%s" % key)
    dst = Path(models_dir) / info["filename"]
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    req = urllib.request.Request(info["url"], headers={"User-Agent": "comics2text/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            with tmp.open("wb") as fh:
                while True:
                    if should_stop and should_stop():
                        raise VisionLocalError("已取消下載")
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if on_progress:
                        on_progress(done, total)
        tmp.replace(dst)
        return dst
    except VisionLocalError:
        if tmp.is_file():
            tmp.unlink()
        raise
    except (urllib.error.URLError, OSError) as err:
        if tmp.is_file():
            tmp.unlink()
        raise VisionLocalError("下載 %s 失敗：%s" % (info["filename"], err))


def _get_session(path):
    np, cv2, ort = _require_deps()
    key = str(Path(path).resolve())
    if key not in _SESSIONS:
        if not Path(path).is_file():
            raise VisionLocalError("找不到模型檔：%s（請先於設定頁下載 CTD 與 LaMa 模型）" % path)
        providers = []
        avail = ort.get_available_providers()
        for p in ("CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"):
            if p in avail:
                providers.append(p)
        try:
            _SESSIONS[key] = ort.InferenceSession(key, providers=providers or ["CPUExecutionProvider"])
        except Exception as err:
            raise VisionLocalError("載入 ONNX 模型失敗（%s）：%s" % (Path(path).name, err))
    return _SESSIONS[key]


# ---- CTD 漫畫文字偵測 --------------------------------------------------------------------

def _letterbox(img_rgb, target=1024):
    np, cv2, _ = _require_deps()
    h, w = img_rgb.shape[:2]
    scale = min(target / float(w), target / float(h))
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = cv2.resize(img_rgb, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    canvas = np.zeros((target, target, 3), dtype=np.uint8)
    canvas[:nh, :nw] = resized
    return canvas, scale, nw, nh


def _nms_xyxy(boxes, scores, iou_thr=0.45):
    np, _, _ = _require_deps()
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        iou = inter / np.maximum(1e-6, areas[i] + areas[rest] - inter)
        order = rest[iou <= iou_thr]
    return keep


def _sort_reading_order(boxes_1000, reading="rtl"):
    """依漫畫閱讀順序排列（簡易行帶分組）。"""
    if not boxes_1000:
        return []
    rtl = str(reading or "rtl").lower() != "ltr"
    # 依 y 中心粗分成視覺列，列內依閱讀方向排
    return sorted(
        boxes_1000,
        key=lambda b: (int((b[0] + b[2]) / 2 / 140), -((b[1] + b[3]) / 2) if rtl else ((b[1] + b[3]) / 2)),
    )


_DETECT_CACHE = OrderedDict()
_DETECT_CACHE_MAX = 4


def clear_detect_cache():
    _DETECT_CACHE.clear()


def detect_comic_text(image_path, models_dir, *, reading="rtl", conf_thr=0.4, mask_thr=0.3, dilate_px=5):
    """以 CTD ONNX 偵測漫畫文字框與像素級文字遮罩。

    回傳 {"boxes": [[ymin, xmin, ymax, xmax], ...] (0–1000), "mask": PIL.Image("L", 原圖尺寸)}。
    同一張圖（路徑＋大小＋修改時間＋參數相同）短時間內重複偵測時直接重用結果，
    讓「辨識翻譯」與「無痕擦字」同一頁只跑一次 CTD。
    """
    ip = Path(image_path)
    try:
        st = ip.stat()
        key = (str(ip.resolve()), st.st_size, st.st_mtime_ns,
               str(model_path(models_dir, "ctd")), reading, conf_thr, mask_thr, dilate_px)
    except OSError:
        key = None
    if key is not None and key in _DETECT_CACHE:
        _DETECT_CACHE.move_to_end(key)
        hit = _DETECT_CACHE[key]
        return {"boxes": [list(b) for b in hit["boxes"]], "mask": hit["mask"].copy()}
    res = _detect_comic_text_uncached(
        image_path, models_dir, reading=reading, conf_thr=conf_thr, mask_thr=mask_thr, dilate_px=dilate_px,
    )
    if key is not None:
        _DETECT_CACHE[key] = {"boxes": [list(b) for b in res["boxes"]], "mask": res["mask"].copy()}
        while len(_DETECT_CACHE) > _DETECT_CACHE_MAX:
            _DETECT_CACHE.popitem(last=False)
    return res


def _detect_comic_text_uncached(image_path, models_dir, *, reading="rtl", conf_thr=0.4, mask_thr=0.3, dilate_px=5):
    np, cv2, _ = _require_deps()
    sess = _get_session(model_path(models_dir, "ctd"))
    with Image.open(image_path) as im:
        im.load()
        img_rgb = np.array(im.convert("RGB"))
    orig_h, orig_w = img_rgb.shape[:2]

    inp_img, scale, nw, nh = _letterbox(img_rgb, 1024)
    blob = (inp_img.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]
    in_name = sess.get_inputs()[0].name
    outputs = sess.run(None, {in_name: blob})

    # 依形狀自動辨識 blk (1, N, >=6) 與 seg (1, 1, 1024, 1024)
    blk_out, seg_out = None, None
    for out in outputs:
        if out.ndim == 3 and out.shape[-1] >= 6:
            blk_out = out[0]
        elif out.ndim == 4 and out.shape[1] == 1 and out.shape[2] >= 512:
            seg_out = out[0, 0]

    # 1. 解析像素級文字遮罩
    if seg_out is not None:
        seg_h, seg_w = seg_out.shape
        crop_nh = max(1, int(round(nh * seg_h / 1024.0)))
        crop_nw = max(1, int(round(nw * seg_w / 1024.0)))
        seg_crop = seg_out[:crop_nh, :crop_nw]
        mask_f = cv2.resize(seg_crop, (orig_w, orig_h), interpolation=cv2.INTER_LINEAR)
        mask_u8 = (mask_f >= mask_thr).astype(np.uint8) * 255
        if dilate_px > 0:
            k = max(3, int(round(dilate_px * max(orig_w, orig_h) / 1000.0)) | 1)
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            mask_u8 = cv2.dilate(mask_u8, kernel, iterations=1)
    else:
        mask_u8 = np.zeros((orig_h, orig_w), dtype=np.uint8)

    # 2. 解析對話框偵測 (cx, cy, w, h, obj_conf, cls_scores...)
    boxes_1000 = []
    if blk_out is not None and len(blk_out) > 0:
        obj_conf = blk_out[:, 4]
        cls_conf = blk_out[:, 5:].max(axis=1) if blk_out.shape[1] > 5 else np.ones_like(obj_conf)
        scores = obj_conf * cls_conf
        keep_mask = scores >= conf_thr
        if np.any(keep_mask):
            sub = blk_out[keep_mask]
            sc = scores[keep_mask]
            cx, cy, bw, bh = sub[:, 0], sub[:, 1], sub[:, 2], sub[:, 3]
            xyxy = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], axis=1)
            keep_idx = _nms_xyxy(xyxy, sc, iou_thr=0.45)
            for idx in keep_idx:
                x0, y0, x1, y1 = xyxy[idx] / scale
                nx0 = max(0, min(1000, int(round(x0 * 1000.0 / orig_w))))
                ny0 = max(0, min(1000, int(round(y0 * 1000.0 / orig_h))))
                nx1 = max(0, min(1000, int(round(x1 * 1000.0 / orig_w))))
                ny1 = max(0, min(1000, int(round(y1 * 1000.0 / orig_h))))
                if nx1 - nx0 >= 12 and ny1 - ny0 >= 12:
                    boxes_1000.append([ny0, nx0, ny1, nx1])

    # 若 blk 沒有輸出框，退回用 mask 連通區抓框
    if not boxes_1000 and np.any(mask_u8 > 0):
        k = max(9, int(round(max(orig_w, orig_h) * 0.015)) | 1)
        merged = cv2.dilate(mask_u8, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)), iterations=2)
        num, _, stats, _ = cv2.connectedComponentsWithStats(merged)
        for i in range(1, num):
            x, y, w, h, area = stats[i]
            if w < 12 or h < 12 or area < 150:
                continue
            boxes_1000.append([
                max(0, min(1000, int(round(y * 1000.0 / orig_h)))),
                max(0, min(1000, int(round(x * 1000.0 / orig_w)))),
                max(0, min(1000, int(round((y + h) * 1000.0 / orig_h)))),
                max(0, min(1000, int(round((x + w) * 1000.0 / orig_w)))),
            ])

    return {
        "boxes": _sort_reading_order(boxes_1000, reading=reading),
        "mask": Image.fromarray(mask_u8, mode="L"),
    }


# ---- LaMa 局部高解析無痕擦字 --------------------------------------------------------------

def _run_lama_patch(sess, patch_rgb, patch_mask_u8):
    """對單一正方形局部塊執行 512x512 LaMa 推論，回傳原尺寸 RGB uint8。"""
    np, cv2, _ = _require_deps()
    ph, pw = patch_rgb.shape[:2]
    img_512 = cv2.resize(patch_rgb, (512, 512), interpolation=cv2.INTER_AREA if max(ph, pw) > 512 else cv2.INTER_LINEAR)
    msk_512 = cv2.resize(patch_mask_u8, (512, 512), interpolation=cv2.INTER_NEAREST)

    img_in = (img_512.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]
    msk_in = (msk_512 > 127).astype(np.float32)[None, None, ...]

    inputs = {inp.name: None for inp in sess.get_inputs()}
    names = list(inputs.keys())
    if "image" in inputs and "mask" in inputs:
        feed = {"image": img_in, "mask": msk_in}
    else:
        feed = {names[0]: img_in, names[1]: msk_in}

    out = sess.run(None, feed)[0]
    if out.ndim == 4:
        out = out[0]
    if out.shape[0] == 3:
        out = out.transpose(1, 2, 0)
    if out.max() <= 1.5:
        out = out * 255.0
    out_u8 = np.clip(out, 0, 255).astype(np.uint8)
    return cv2.resize(out_u8, (pw, ph), interpolation=cv2.INTER_CUBIC)


def inpaint_comic_page(image_path, mask_img, models_dir, *, out_path=None):
    """使用 LaMa ONNX 依遮罩連通區域逐塊無痕修補文字，保持非文字區域 100% 原圖畫質。"""
    np, cv2, _ = _require_deps()
    sess = _get_session(model_path(models_dir, "lama"))
    with Image.open(image_path) as im:
        im.load()
        img_rgb = np.array(im.convert("RGB"))
    h, w = img_rgb.shape[:2]
    mask_u8 = np.array(mask_img.convert("L").resize((w, h), Image.Resampling.NEAREST))
    if not np.any(mask_u8 > 127):
        res = Image.fromarray(img_rgb, mode="RGB")
        if out_path:
            _save_png(res, out_path)
        return res

    # 將鄰近文字合併成區塊，逐塊外擴上下文做高解析 LaMa 修補
    merge_k = max(15, int(round(max(w, h) * 0.025)) | 1)
    grouped = cv2.dilate(mask_u8, cv2.getStructuringElement(cv2.MORPH_RECT, (merge_k, merge_k)), iterations=2)
    num, _, stats, _ = cv2.connectedComponentsWithStats(grouped)

    result = img_rgb.copy()
    for i in range(1, num):
        x, y, bw, bh, area = stats[i]
        if area < 32:
            continue
        side = int(math.ceil(max(bw, bh) * 1.6))
        side = max(side, 256)
        side = min(side, max(w, h))
        cx, cy = x + bw // 2, y + bh // 2
        x0 = max(0, min(w - side, cx - side // 2))
        y0 = max(0, min(h - side, cy - side // 2))
        x1 = min(w, x0 + side)
        y1 = min(h, y0 + side)

        patch_img = result[y0:y1, x0:x1]
        patch_msk = mask_u8[y0:y1, x0:x1]
        if not np.any(patch_msk > 127):
            continue
        inpainted = _run_lama_patch(sess, patch_img, patch_msk)

        # 微羽化遮罩邊緣，只覆蓋文字區，原圖網點與線條零損失
        soft = cv2.GaussianBlur((patch_msk > 127).astype(np.float32), (5, 5), 0)[..., None]
        soft = np.clip(soft * 1.4, 0.0, 1.0)
        blended = (inpainted.astype(np.float32) * soft + patch_img.astype(np.float32) * (1.0 - soft))
        result[y0:y1, x0:x1] = np.clip(blended, 0, 255).astype(np.uint8)

    res = Image.fromarray(result, mode="RGB")
    if out_path:
        _save_png(res, out_path)
    return res


def _save_png(img, out_path):
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    img.save(tmp, format="PNG")
    tmp.replace(out_path)


def align_boxes_to_ocr(ocr_data, ctd_boxes):
    """將 CTD 偵測到的精準框對齊回既有 OCR 台詞（若有），並標記為透明無底（搭配無字底圖）。"""
    if not ctd_boxes:
        return ocr_data
    panels = ocr_data.get("panels") or []
    items = []
    for p in panels:
        if isinstance(p, dict):
            for it in p.get("items") or []:
                if isinstance(it, dict) and it.get("kind") != "mask":
                    items.append(it)
    if not items:
        return {
            "page": ocr_data.get("page", 1),
            "scene": ocr_data.get("scene", ""),
            "panels": [{
                "slot": 1,
                "scene": "",
                "items": [
                    {"kind": "speech", "speaker": "", "original": "", "translation": "", "bbox": b, "layout": {"bg": "none"}}
                    for b in ctd_boxes
                ],
            }],
        }

    used = set()
    for it in items:
        ob = it.get("bbox")
        if not (isinstance(ob, (list, tuple)) and len(ob) == 4):
            continue
        oy, ox = (ob[0] + ob[2]) / 2.0, (ob[1] + ob[3]) / 2.0
        best_i, best_score = None, 1e9
        for i, cb in enumerate(ctd_boxes):
            if i in used:
                continue
            cy, cx = (cb[0] + cb[2]) / 2.0, (cb[1] + cb[3]) / 2.0
            dist = math.hypot(cy - oy, cx - ox)
            if dist < best_score and dist < 180:
                best_score = dist
                best_i = i
        if best_i is not None:
            used.add(best_i)
            it["bbox"] = list(ctd_boxes[best_i])
            lay = it.get("layout") if isinstance(it.get("layout"), dict) else {}
            if not lay.get("bg") or lay.get("bg") in ("auto", "ellipse", "rect"):
                lay["bg"] = "none"
            it["layout"] = lay
    return ocr_data


# ---- 本機日漫 OCR（manga-ocr ONNX，免 PyTorch） -------------------------------------------

def _load_manga_vocab(models_dir):
    path = str(model_path(models_dir, "manga_ocr_vocab").resolve())
    if path not in _VOCAB_CACHE:
        p = Path(path)
        if not p.is_file():
            raise VisionLocalError("找不到 manga-ocr 字典檔：%s（請先於設定頁下載本機模型）" % p)
        _VOCAB_CACHE[path] = p.read_text(encoding="utf-8").splitlines()
    return _VOCAB_CACHE[path]


def decode_manga_tokens(token_ids, vocab):
    """將 BERT Japanese WordPiece token IDs 解碼為乾淨日文字串。"""
    parts = []
    for tid in token_ids:
        if tid < 5 or tid >= len(vocab):
            continue
        tok = vocab[tid]
        if tok.startswith("[") and tok.endswith("]"):
            continue
        if tok.startswith("##"):
            tok = tok[2:]
        parts.append(tok)
    text = "".join(parts).replace(" ", "").strip()
    return text


OCR_BATCH = 16  # 一次送進編碼器／解碼器的對話框數量


def _preprocess_crop(crop_pil, np):
    img = crop_pil.convert("L").convert("RGB").resize((224, 224), Image.Resampling.BILINEAR)
    arr = (np.array(img, dtype=np.float32) / 255.0 - 0.5) / 0.5
    return arr.transpose(2, 0, 1)


def _kv_decoder_session(models_dir):
    """有 KV cache 解碼器檔就回傳它的 session，否則 None。"""
    kv_path = model_path(models_dir, "manga_ocr_dec_kv")
    if kv_path.is_file() and kv_path.stat().st_size >= MODELS["manga_ocr_dec_kv"]["min_bytes"]:
        return _get_session(kv_path)
    return None


def ocr_manga_crops(crops, models_dir, *, max_len=128, use_kv=None, batch=OCR_BATCH):
    """一次辨識多個對話框裁切圖：編碼器與解碼器都整批推論。

    use_kv=None 表示自動：有 KV cache 解碼器檔就用，出錯就退回原本的解碼器；
    True 強制使用（找不到或出錯就報錯）；False 一律用原本的解碼器。
    """
    np, _, _ = _require_deps()
    if not crops:
        return []
    enc = _get_session(model_path(models_dir, "manga_ocr_enc"))
    vocab = _load_manga_vocab(models_dir)
    kv_dec = _kv_decoder_session(models_dir) if use_kv in (None, True) else None
    if use_kv is True and kv_dec is None:
        raise VisionLocalError("找不到 KV cache 解碼器（%s）" % MODELS["manga_ocr_dec_kv"]["filename"])
    plain_dec = None
    enc_in = enc.get_inputs()[0].name
    size = max(1, int(batch))
    texts = []
    for start in range(0, len(crops), size):
        chunk = crops[start:start + size]
        pixel_values = np.stack([_preprocess_crop(c, np) for c in chunk]).astype(np.float32)
        enc_hidden = enc.run(None, {enc_in: pixel_values})[0]
        seqs = None
        if kv_dec is not None:
            try:
                seqs = _greedy_decode_kv(kv_dec, enc_hidden, max_len=max_len)
            except Exception as err:  # noqa: BLE001  加速版出問題就退回原本的解碼器
                if use_kv is True:
                    raise
                _KV_FAILED.append(str(err))
                kv_dec = None
        if seqs is None:
            if plain_dec is None:
                plain_dec = _get_session(model_path(models_dir, "manga_ocr_dec"))
            seqs = _greedy_decode_nocache(plain_dec, enc_hidden, max_len=max_len)
        texts.extend(decode_manga_tokens(ids, vocab) for ids in seqs)
    return texts


def ocr_manga_crop(crop_pil, models_dir, *, max_len=128):
    """對單一對話框裁切圖（PIL Image）執行本機 manga-ocr ONNX 辨識。"""
    return ocr_manga_crops([crop_pil], models_dir, max_len=max_len)[0]


BOS_ID, EOS_ID = 2, 3  # [CLS] = decoder_start_token_id, [SEP] = eos_token_id
_KV_FAILED = []


def _base_feed(dec_inputs, ids_arr, enc_hidden, np):
    feed = {}
    for name in dec_inputs:
        if "input_ids" in name:
            feed[name] = ids_arr
        elif "encoder_hidden_states" in name:
            feed[name] = enc_hidden
        elif "encoder_attention_mask" in name:
            feed[name] = np.ones(enc_hidden.shape[:2], dtype=np.int64)
    return feed


def _collect(seqs, done, next_ids, eos=EOS_ID):
    """把這一步的結果接到每條序列；已結束的序列不再接。回傳是否全部結束。"""
    for b, nid in enumerate(next_ids):
        if done[b]:
            continue
        if int(nid) == eos:
            done[b] = True
        else:
            seqs[b].append(int(nid))
    return all(done)


def _greedy_decode_nocache(dec, enc_hidden, *, max_len=128):
    """不帶 KV cache 的貪婪解碼（每步把整段序列重送一次），整批一起跑。

    回傳每條序列的 token（不含起始字）。已結束的序列繼續餵 EOS 佔位，讓整批長度一致。
    """
    np, _, _ = _require_deps()
    dec_inputs = [i.name for i in dec.get_inputs()]
    bsz = enc_hidden.shape[0]
    seqs = [[BOS_ID] for _ in range(bsz)]
    full = np.full((bsz, 1), BOS_ID, dtype=np.int64)
    done = [False] * bsz
    for _ in range(max_len):
        feed = _base_feed(dec_inputs, full, enc_hidden, np)
        for name in dec_inputs:
            if "attention_mask" in name and "encoder" not in name:
                feed[name] = np.ones_like(full, dtype=np.int64)
        logits = dec.run(None, feed)[0]
        next_ids = logits[:, -1, :].argmax(axis=-1)
        if _collect(seqs, done, next_ids):
            break
        step = np.array([[EOS_ID if done[b] else int(next_ids[b])] for b in range(bsz)], dtype=np.int64)
        full = np.concatenate([full, step], axis=1)
    return [s[1:] for s in seqs]


def _past_dims(inp, default_heads=12, default_dim=64):
    shape = list(getattr(inp, "shape", None) or [])
    heads = shape[1] if len(shape) == 4 and isinstance(shape[1], int) else default_heads
    dim = shape[3] if len(shape) == 4 and isinstance(shape[3], int) else default_dim
    return heads, dim


def _greedy_decode_kv(dec, enc_hidden, *, max_len=128):
    """KV cache 版（Optimum 匯出的 decoder_model_merged.onnx）：每步只送新的一個字，整批一起跑。

    第一步 use_cache_branch=False、past 給長度 0 的張量；之後 use_cache_branch=True，
    把上一步輸出的 present.* 接回對應的 past_key_values.*（交叉注意力那組只取第一步）。
    """
    np, _, _ = _require_deps()
    inputs = dec.get_inputs()
    names = [i.name for i in inputs]
    past_inputs = [i for i in inputs if i.name.startswith("past_key_values")]
    if not past_inputs:
        raise VisionLocalError("這個解碼器沒有 KV cache 輸入")
    out_names = [o.name for o in dec.get_outputs()]
    fdtype = np.float16 if any("float16" in str(i.type) for i in past_inputs) else np.float32
    bsz = enc_hidden.shape[0]
    past = {}
    for i in past_inputs:
        heads, dim = _past_dims(i)
        past[i.name] = np.zeros((bsz, heads, 0, dim), dtype=fdtype)

    seqs = [[BOS_ID] for _ in range(bsz)]
    done = [False] * bsz
    step = np.full((bsz, 1), BOS_ID, dtype=np.int64)
    total_len = 1
    use_cache = False
    for _ in range(max_len):
        feed = _base_feed(names, step, enc_hidden, np)
        for name in names:
            if "attention_mask" in name and "encoder" not in name:
                feed[name] = np.ones((bsz, total_len), dtype=np.int64)
            elif name == "use_cache_branch":
                feed[name] = np.array([use_cache], dtype=bool)
        feed.update(past)
        results = dec.run(None, feed)
        res = dict(zip(out_names, results))
        logits = res.get("logits", results[0])
        next_ids = logits[:, -1, :].argmax(axis=-1)
        for name in list(past):
            present = name.replace("past_key_values", "present", 1)
            if present not in res or (".encoder." in name and use_cache):
                continue
            past[name] = res[present]
        use_cache = True
        if _collect(seqs, done, next_ids):
            break
        step = np.array([[EOS_ID if done[b] else int(next_ids[b])] for b in range(bsz)], dtype=np.int64)
        total_len += 1
    return [s[1:] for s in seqs]


def ocr_manga_page_boxes(image_path, boxes_1000, models_dir, *, should_stop=None):
    """對頁面上 CTD 偵測到的所有對話框裁切後整批執行本機 manga-ocr。"""
    with Image.open(image_path) as im:
        im.load()
        rgb = im.convert("RGB")
    w, h = rgb.size
    kept, crops = [], []
    for box in boxes_1000:
        y0, x0, y1, x1 = box
        # 裁切時略微外擴，避免切到邊緣假名
        px0 = max(0, int(round((x0 - 8) * w / 1000.0)))
        py0 = max(0, int(round((y0 - 8) * h / 1000.0)))
        px1 = min(w, int(round((x1 + 8) * w / 1000.0)))
        py1 = min(h, int(round((y1 + 8) * h / 1000.0)))
        if px1 - px0 < 8 or py1 - py0 < 8:
            continue
        kept.append(box)
        crops.append(rgb.crop((px0, py0, px1, py1)))
    if should_stop and should_stop():
        raise VisionLocalError("已取消")
    texts = ocr_manga_crops(crops, models_dir)
    return [{"bbox": list(b), "text": t} for b, t in zip(kept, texts) if t]
