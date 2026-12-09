"""單張圖的相對深度（網點分區第 2 階段：背景分遠近，選用）：Depth Anything V2 Small 的 ONNX 版。

需要：pip install onnxruntime numpy
模型：https://huggingface.co/onnx-community/depth-anything-v2-small 的 onnx/model.onnx。
      只能用 Small：Small 是 Apache-2.0；Base／Large／Giant 是 CC-BY-NC-4.0（不可商用）。
      在設定頁「模型」分頁下載到模型資料夾的 depth_anything_v2_small/model.onnx。

前處理：長邊縮到 518、兩邊都取 14 的倍數，ImageNet mean／std 正規化（DINOv2 的慣例）。
輸出是相對的「反深度」（越大越近），每張圖各自做 2%–98% 百分位正規化成 0..255（255＝最近），
再縮回原圖大小。漫畫圖的深度只是大概，用來分「遠景／近景」的濃淡已經足夠。
本檔不 import t2c（選用依賴不進核心）。
"""
import threading
from pathlib import Path

DEFAULT_RELPATH = "depth_anything_v2_small/model.onnx"
MODEL_URL = "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx"
LONG_SIDE = 518
PATCH = 14
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


class DepthError(Exception):
    pass


def available():
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def _providers():
    import onnxruntime as ort
    have = ort.get_available_providers()
    return [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider") if p in have] + ["CPUExecutionProvider"]


def _input_size(w0, h0, long_side=LONG_SIDE):
    s = long_side / float(max(w0, h0))
    w = max(PATCH, int(round(w0 * s / PATCH)) * PATCH)
    h = max(PATCH, int(round(h0 * s / PATCH)) * PATCH)
    return w, h


class DepthEstimator:
    """est = DepthEstimator(路徑); est.depth(PIL RGB) → PIL L（255＝最近）。執行緒安全。"""

    def __init__(self, path):
        path = Path(path)
        if not path.is_file():
            raise DepthError("找不到深度模型：%s（到「設定 → 模型」下載「深度估計 Depth Anything V2 Small」）" % path)
        if not available():
            raise DepthError("深度估計需要先安裝：pip install onnxruntime numpy")
        import onnxruntime as ort
        try:
            self.session = ort.InferenceSession(str(path), providers=_providers())
        except Exception as e:                            # noqa: BLE001
            raise DepthError("載入深度模型失敗：%s" % e)
        self.input_name = self.session.get_inputs()[0].name
        self.path = path
        self._lock = threading.Lock()

    def depth(self, image):
        import numpy as np
        from PIL import Image
        rgb = image.convert("RGB")
        w0, h0 = rgb.size
        w, h = _input_size(w0, h0)
        x = np.asarray(rgb.resize((w, h), Image.BICUBIC), dtype=np.float32) / 255.0
        x = (x - np.array(MEAN, dtype=np.float32)) / np.array(STD, dtype=np.float32)
        x = np.transpose(x, (2, 0, 1))[np.newaxis, :].astype(np.float32)
        with self._lock:
            out = self.session.run(None, {self.input_name: x})[0]
        d = np.asarray(out, dtype=np.float32).reshape(out.shape[-2], out.shape[-1])
        lo, hi = np.percentile(d, 2), np.percentile(d, 98)
        d = np.clip((d - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
        m = Image.fromarray((d * 255.0 + 0.5).astype(np.uint8), "L")
        return m.resize((w0, h0), Image.BILINEAR)


_CACHE = {"key": None, "est": None}
_CACHE_LOCK = threading.Lock()


def get(path):
    key = str(Path(path).resolve())
    with _CACHE_LOCK:
        if _CACHE["key"] != key:
            _CACHE["est"] = DepthEstimator(path)
            _CACHE["key"] = key
        return _CACHE["est"]
