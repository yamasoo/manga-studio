"""動漫臉框偵測（V6a，選用）：deepghs/anime_face_detection 的 YOLOv8 ONNX 模型，CPU 就跑得動。

需要：pip install onnxruntime numpy
模型：https://huggingface.co/deepghs/anime_face_detection（MIT），例如 face_detect_v1.4_s/model.onnx。
      F7 起在設定頁「模型」分頁下載到模型資料夾（config.json 的 models.dir，預設 models/）。
      qa.face_model 留空＝模型資料夾裡 qa.face_variant 的位置（relpath()：v1.4_s 是 anime_face/model.onnx）；
      有填就照用（相對路徑以工具資料夾為準，和 V6a 一樣）。命令列 `python tools/qa_faces.py --download` 也可以。

本檔不 import t2c（t2vn 的 sync_t2c 把它單獨複製到 vendor/t2c/extra/）：模型資料夾與推薦清單的規則在這裡另寫一份，
由 tests/test_modelhub.py 檢查和 t2c/modelhub.py 一致。

輸出的框都是比例 [x0, y0, x1, y1]（相對於原圖），由 t2c/qa.py 存進 build/qa/chNNN.json。
"""
import os
from pathlib import Path

DEFAULT_MODEL = "models/anime_face/model.onnx"
DEFAULT_MODELS_DIR = "models"
DEFAULT_VARIANT = "face_detect_v1.4_s"
DEFAULT_THRESHOLD = 0.307          # 模型卡上 v1.4_s 的 F1 最佳門檻
DEFAULT_IOU = 0.7
MODEL_URL = "https://huggingface.co/deepghs/anime_face_detection/resolve/main/%s/model.onnx"
# 推薦清單裡的 variant 與它的 F1 最佳門檻（要和 t2c/modelhub.CATALOG 一致）
THRESHOLDS = {"face_detect_v1.4_s": 0.307, "face_detect_v1.4_n": 0.278}


class FaceDetectError(Exception):
    pass


def available():
    """onnxruntime 與 numpy 都裝了才回 True。"""
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def missing_hint():
    return "臉框偵測是選用功能，需要先安裝：pip install onnxruntime numpy"


def relpath(variant=DEFAULT_VARIANT):
    """variant 在模型資料夾裡的位置：v1.4_s 沿用 V6a 的 anime_face/model.onnx，其他放 anime_face/<variant>/model.onnx。"""
    return "anime_face/model.onnx" if variant == DEFAULT_VARIANT else "anime_face/%s/model.onnx" % variant


def models_dir(cfg, root=None):
    """模型資料夾：config 的 models.dir（相對路徑以 root＝工具資料夾為準），沒寫就是 root/models。"""
    block = (cfg or {}).get("models")
    raw = str((block if isinstance(block, dict) else {}).get("dir") or "").strip() or DEFAULT_MODELS_DIR
    path = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not path.is_absolute() and root is not None:
        path = Path(root) / path
    return path


def settings_of(cfg, root=None):
    """從 config 讀 qa 區塊：模型路徑、門檻。

    qa.face_model 有填：照用（相對路徑以 root＝工具資料夾為準，V6a 的寫法）→ source "custom"。
    沒填：模型資料夾裡 qa.face_variant 的位置（relpath）→ source "catalog"。
    門檻沒填時用 THRESHOLDS 裡那個 variant 的值。
    """
    qa = (cfg or {}).get("qa") or {}
    variant = str(qa.get("face_variant") or DEFAULT_VARIANT)
    model = str(qa.get("face_model") or "").strip()
    if model:
        path = Path(os.path.expandvars(os.path.expanduser(model)))
        if not path.is_absolute() and root is not None:
            path = Path(root) / path
        source = "custom"
    else:
        path = models_dir(cfg, root) / relpath(variant)
        source = "catalog"
    return {"model": path, "threshold": float(qa.get("face_threshold") or THRESHOLDS.get(variant, DEFAULT_THRESHOLD)),
            "iou": float(qa.get("face_iou") or DEFAULT_IOU), "variant": variant, "source": source}


def letterbox(image, size):
    """等比縮到 size×size 以內，貼在左上角，其餘補灰（114）。回傳 (陣列 HWC uint8, 縮放比例)。"""
    import numpy as np
    from PIL import Image

    rgb = image.convert("RGB")
    w, h = rgb.size
    scale = min(size / w, size / h)
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    canvas = Image.new("RGB", (size, size), (114, 114, 114))
    canvas.paste(rgb.resize((nw, nh), Image.BILINEAR), (0, 0))
    return np.asarray(canvas, dtype=np.uint8), scale


def _nms(boxes, scores, iou):
    import numpy as np

    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        if order.size == 1:
            break
        rest = order[1:]
        xx0 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy0 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx1 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy1 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.clip(xx1 - xx0, 0, None) * np.clip(yy1 - yy0, 0, None)
        area = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
        ratio = inter / np.maximum(area[i] + area[rest] - inter, 1e-9)
        order = rest[ratio <= iou]
    return keep


def decode(output, scale, width, height, threshold=DEFAULT_THRESHOLD, iou=DEFAULT_IOU):
    """YOLOv8 輸出 → 比例框。output 是 (1, 5, N) 或 (1, N, 5)：cx, cy, w, h, 分數（單一類別 face）。"""
    import numpy as np

    arr = np.asarray(output, dtype=np.float32)
    if arr.ndim == 3:
        arr = arr[0]
    if arr.ndim != 2 or 5 not in arr.shape:
        raise FaceDetectError("模型輸出的形狀不對：%r（要 (1, 5, N)）" % (tuple(np.shape(output)),))
    if arr.shape[0] == 5 and arr.shape[1] != 5:
        arr = arr.T
    scores = arr[:, 4:].max(axis=1)
    mask = scores >= threshold
    arr, scores = arr[mask], scores[mask]
    if not len(arr):
        return []
    cx, cy, bw, bh = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
    boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], axis=1) / scale
    out = []
    for i in _nms(boxes, scores, iou):
        x0, y0, x1, y1 = boxes[i]
        box = [max(0.0, x0 / width), max(0.0, y0 / height), min(1.0, x1 / width), min(1.0, y1 / height)]
        if box[2] - box[0] > 0.002 and box[3] - box[1] > 0.002:
            out.append({"box": [float(v) for v in box], "score": float(scores[i])})
    return out


class FaceDetector:
    """一次載入模型、偵測很多張。session 可以換成假的（測試用）：要有 get_inputs() 與 run()。"""

    def __init__(self, model_path=None, threshold=DEFAULT_THRESHOLD, iou=DEFAULT_IOU, session=None, name=""):
        self.threshold, self.iou = float(threshold), float(iou)
        if session is None:
            if not available():
                raise FaceDetectError(missing_hint())
            path = Path(model_path or DEFAULT_MODEL)
            if not path.is_file():
                raise FaceDetectError("找不到臉框偵測模型：%s（到設定頁的「模型」分頁下載，或改 config.json 的 qa.face_model）" % path)
            import onnxruntime
            try:
                session = onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            except Exception as error:   # onnxruntime 的錯誤類別各版本不同
                raise FaceDetectError("載入臉框偵測模型失敗：%s（%s）" % (path, error))
            name = name or path.parent.name
        self.session = session
        self.name = name or "anime_face"
        inp = session.get_inputs()[0]
        self.input_name = inp.name
        shape = list(getattr(inp, "shape", []) or [])
        side = shape[-1] if len(shape) == 4 and isinstance(shape[-1], int) and shape[-1] > 0 else 640
        self.size = int(side)

    def detect(self, image):
        """PIL 圖或路徑 → [{"box": 比例框, "score": 分數}]。"""
        import numpy as np
        from PIL import Image

        if not isinstance(image, Image.Image):
            with Image.open(image) as opened:
                image = opened.copy()
        width, height = image.size
        arr, scale = letterbox(image, self.size)
        tensor = (arr.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
        output = self.session.run(None, {self.input_name: tensor})[0]
        return decode(output, scale, width, height, self.threshold, self.iou)


def download(variant=DEFAULT_VARIANT, dest=DEFAULT_MODEL, opener=None):
    """從 Hugging Face 下載模型到 dest（已存在就不下載）。opener 可換掉（測試用）。

    沒有續傳；T2C 的設定頁與 tools/qa_faces.py 改用 t2c/modelhub（會續傳）。留著給 t2vn 與舊的呼叫端。"""
    import urllib.request

    dest = Path(dest)
    if dest.is_file():
        return dest, False
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = MODEL_URL % variant
    tmp = dest.with_suffix(".part")
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(url) as response, open(tmp, "wb") as fh:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
    except OSError as error:
        tmp.unlink(missing_ok=True)
        raise FaceDetectError("下載失敗：%s（%s）" % (url, error))
    tmp.replace(dest)
    return dest, True

