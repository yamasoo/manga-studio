"""動漫人物去背遮罩（網點分區用，選用）：SkyTNT anime-segmentation 的 ISNet ONNX 模型。

需要：pip install onnxruntime numpy（MS 的 requirements 已經有）
模型：https://huggingface.co/skytnt/anime-seg 的 isnetis.onnx（約 176 MB，模型頁標示 Apache-2.0），
      在設定頁「模型」分頁下載到模型資料夾的 anime_seg/isnetis.onnx。
      網點設定的 regions.model 有填就照用（相對路徑以工具資料夾為準）。

前處理照原專案的 demo：縮放到長邊 1024、置中補黑成 1024×1024、RGB 除以 255，不做 mean/std 正規化。
輸出 0..1 的人物機率，轉成 L 模式（255＝人物）並縮回原圖大小。
本檔不 import t2c（和 face_detect.py 一樣，選用依賴不進核心）。
"""
import os
import threading
from pathlib import Path

DEFAULT_RELPATH = "anime_seg/isnetis.onnx"
MODEL_URL = "https://huggingface.co/skytnt/anime-seg/resolve/main/isnetis.onnx"
INPUT_SIZE = 1024


class SegmentError(Exception):
    pass


def available():
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def missing_hint():
    return "網點分區需要先安裝：pip install onnxruntime numpy"


def model_path(cfg, root=None):
    """模型位置：config 的 regions.model（有填就照用），否則模型資料夾裡的 anime_seg/isnetis.onnx。"""
    from . import face_detect                              # 共用「模型資料夾」的規則
    block = (cfg or {}).get("regions") if isinstance((cfg or {}).get("regions"), dict) else {}
    raw = str(block.get("model") or "").strip()
    if raw:
        path = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not path.is_absolute() and root is not None:
            path = Path(root) / path
        return path
    return face_detect.models_dir(cfg, root) / DEFAULT_RELPATH


def _providers():
    import onnxruntime as ort
    have = ort.get_available_providers()
    # 有 GPU 就用（CUDA／DirectML），沒有就 CPU；1024² 的 ISNet 在 CPU 上約 1–3 秒一張
    return [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider") if p in have] + ["CPUExecutionProvider"]


class Segmenter:
    """seg = Segmenter(路徑); seg.mask(PIL RGB) → PIL L。執行緒安全（內部一把鎖）。"""

    def __init__(self, path):
        path = Path(path)
        if not path.is_file():
            raise SegmentError("找不到人物遮罩模型：%s（到設定頁「模型」下載「動漫人物去背」）" % path)
        if not available():
            raise SegmentError(missing_hint())
        import onnxruntime as ort
        try:
            self.session = ort.InferenceSession(str(path), providers=_providers())
        except Exception as e:                            # noqa: BLE001  onnxruntime 的錯誤類型不固定
            raise SegmentError("載入人物遮罩模型失敗：%s" % e)
        self.input_name = self.session.get_inputs()[0].name
        self.path = path
        self.name = path.name
        self._lock = threading.Lock()

    def mask(self, image, size=INPUT_SIZE):
        import numpy as np
        from PIL import Image
        rgb = image.convert("RGB")
        w0, h0 = rgb.size
        if h0 > w0:
            h, w = size, max(1, int(round(size * w0 / h0)))
        else:
            h, w = max(1, int(round(size * h0 / w0))), size
        ph, pw = size - h, size - w
        canvas = np.zeros((size, size, 3), dtype=np.float32)
        canvas[ph // 2:ph // 2 + h, pw // 2:pw // 2 + w] = \
            np.asarray(rgb.resize((w, h), Image.BILINEAR), dtype=np.float32) / 255.0
        x = np.transpose(canvas, (2, 0, 1))[np.newaxis, :]
        with self._lock:
            out = self.session.run(None, {self.input_name: x})[0]
        prob = np.asarray(out, dtype=np.float32).reshape(out.shape[-2], out.shape[-1])
        if prob.shape != (size, size):                    # 少數匯出版本輸出尺寸不同 → 先拉回輸入尺寸
            prob = np.asarray(Image.fromarray(prob).resize((size, size), Image.BILINEAR), dtype=np.float32)
        prob = prob[ph // 2:ph // 2 + h, pw // 2:pw // 2 + w]
        m = Image.fromarray(np.clip(prob * 255.0 + 0.5, 0, 255).astype(np.uint8), "L")
        return m.resize((w0, h0), Image.BILINEAR)


_CACHE = {"key": None, "seg": None}
_CACHE_LOCK = threading.Lock()


def get(path):
    """同一個模型檔只載入一次。"""
    key = str(Path(path).resolve())
    with _CACHE_LOCK:
        if _CACHE["key"] != key:
            _CACHE["seg"] = Segmenter(path)
            _CACHE["key"] = key
        return _CACHE["seg"]
