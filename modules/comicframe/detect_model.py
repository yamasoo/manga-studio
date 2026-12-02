"""用預訓練 ONNX 模型切格與找對話框(長框線的 CV 只當後備)。

模型規格(model card 已寫死):
  輸入  images float32 NCHW [0,1],1280x1280 靜態;orig_target_sizes int64 [N,2] = [寬, 高]
  輸出  labels [N,300]、boxes [N,300,4](已是原圖座標 xyxy)、scores [N,300]
  類別  0 body / 1 text / 2 frame
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .bubbles import Bubble
from .errors import CoreError
from .geom import Rect, overlap_ratio

CLASSES = {0: "body", 1: "text", 2: "frame"}
INPUT_SIZE = 1280
DEFAULT_CONF = 0.5
# 兩塊 text 框擴張這麼多比例後仍重疊,就當成同一個對話框(一個氣泡裡常有兩三行字)。
TEXT_MERGE_MARGIN = 0.012


class ModelError(CoreError):
    """模型檔案不見、格式不對或推論失敗。"""


@dataclass(frozen=True)
class Detection:
    label: str
    box: Rect
    score: float


def preferred_providers() -> list[str]:
    """依序挑出本機可用的 GPU / CPU ONNX Execution Providers（CUDA → DirectML → CPU）。"""
    try:
        import onnxruntime as ort
        avail = list(ort.get_available_providers() or [])
    except Exception:
        return ["CPUExecutionProvider"]
    order = ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
    picked = [p for p in order if p in avail]
    return picked or ["CPUExecutionProvider"]


class Detector:
    """包住 onnxruntime session。同一個實例可以重複用,建構一次就好(載入要幾百毫秒)。"""

    def __init__(self, onnx_path, *, providers=None):
        source = Path(onnx_path)
        if not source.is_file():
            raise ModelError("找不到模型檔:%s" % source)
        try:
            import onnxruntime as ort
        except ImportError:
            raise ModelError("需要 onnxruntime 才能用模型偵測(請安裝 onnxruntime)")
        req_providers = list(providers or preferred_providers())
        try:
            self._session = ort.InferenceSession(str(source), providers=req_providers)
        except Exception:
            try:
                self._session = ort.InferenceSession(str(source), providers=["CPUExecutionProvider"])
            except Exception as error:
                raise ModelError("載入模型失敗:%s" % error)
        self.path = source
        self.input_size = INPUT_SIZE
        self.providers = list(self._session.get_providers())

    def detect(self, image, *, conf: float = DEFAULT_CONF) -> list[Detection]:
        """一頁 BGR ndarray → 偵測結果。boxes 已經是原圖像素座標。"""
        if image is None or getattr(image, "ndim", 0) != 3:
            raise ModelError("頁面圖要是一張彩色的 ndarray")
        height, width = int(image.shape[0]), int(image.shape[1])
        if width < 32 or height < 32:
            raise ModelError("頁面太小(%dx%d),模型沒辦法推論" % (width, height))

        # BGR → RGB、1280x1280、[0,1](模型卡用的是 PIL 的 BILINEAR 直接縮放,不做 letterbox)
        rgb = image[:, :, ::-1].astype(np.float32) / 255.0
        resized = _resize_bilinear(rgb, self.input_size, self.input_size)
        batch = np.ascontiguousarray(resized.transpose(2, 0, 1)[None])
        sizes = np.array([[width, height]], dtype=np.int64)
        try:
            labels, boxes, scores = self._session.run(
                None, {"images": batch, "orig_target_sizes": sizes}
            )
        except Exception as error:
            raise ModelError("模型推論失敗:%s" % error)

        out = []
        for label, box, score in zip(labels[0], boxes[0], scores[0]):
            if float(score) < float(conf):
                continue
            x1, y1, x2, y2 = [float(v) for v in box]
            rect = Rect(int(round(x1)), int(round(y1)), int(round(x2 - x1)), int(round(y2 - y1))).clip((width, height))
            if rect.area <= 0:
                continue
            name = CLASSES.get(int(label), "unknown")
            out.append(Detection(name, rect, float(score)))
        return out


def _resize_bilinear(rgb: np.ndarray, width: int, height: int) -> np.ndarray:
    """rgb float32 [0,1] → (height, width)。用 PIL 保持和模型卡一致的重取樣。"""
    from PIL import Image

    scaled = np.clip(rgb * 255.0, 0, 255).astype(np.uint8)
    image = Image.fromarray(scaled, mode="RGB").resize((width, height), Image.BILINEAR)
    return np.asarray(image, dtype=np.float32) / 255.0


_CACHE: dict = {}


def load_detector(cfg: dict, *, root=None) -> "Detector | None":
    """root 是「工具根目錄」:模型清單與 models/ 都相對它。伺服器要傳 common.ROOT,
    測試與 CLI 才不會誤用別人的模型目錄。"""
    """依設定挑偵測引擎。回 None 代表走幾何 CV(沒裝模型,或使用者指定 cv)。

    engine:
      auto  有裝模型就用模型,沒裝就 CV(預設)
      model 一定要用模型;沒下載就丟 ModelError,不要靜默退回 CV
      cv    一律用 CV
    """
    from . import models as registry

    detect_cfg = (cfg.get("detect") or {})
    engine = str(detect_cfg.get("engine") or "auto").lower()
    if engine == "cv":
        return None
    model_cfg = detect_cfg.get("model") or {}
    model_id = str(model_cfg.get("id") or registry.DEFAULT)
    override = ((cfg.get("models") or {}).get("dir") or "") or None
    found = registry.installed(model_id, root, override)
    if found is None:
        if engine == "model":
            raise ModelError("引擎設成「模型」,但 %s 還沒下載;設定頁可以下載建議模型。" % model_id)
        return None
    key = (str(found), found.stat().st_mtime)
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = Detector(found)
    return _CACHE[key]


def panels_and_bubbles(detector: Detector, image, *, conf: float = DEFAULT_CONF,
                       merge_text: bool = True):
    """一頁 → (panel 矩形清單, 對話框清單)。對話框座標是整頁像素,可以跨格。"""
    detections = detector.detect(image, conf=conf)
    frames = [d.box for d in detections if d.label == "frame"]
    texts = [d.box for d in detections if d.label == "text"]
    if not frames:
        return [], []
    frames.sort(key=lambda rect: rect.area, reverse=True)
    # 大框吃掉小框:同一個分鏡偶爾會被模型框兩次。
    kept: list[Rect] = []
    for rect in frames:
        if all(overlap_ratio(rect, other) < 0.8 for other in kept):
            kept.append(rect)
    bubbles = _merge_text_boxes(texts, kept) if merge_text else texts
    return kept, [Bubble(box=rect) for rect in bubbles]


def _merge_text_boxes(texts, frames, *, margin: float = TEXT_MERGE_MARGIN):
    """同一顆氣泡裡的多行字會被拆成好幾個 text 框,先併成一個。"""
    if not texts:
        return []
    page_w = max((rect.x1 for rect in frames), default=1)
    page_h = max((rect.y1 for rect in frames), default=1)
    pad = max(2, int(round(min(page_w, page_h) * margin)))
    grown = [Rect(r.x - pad, r.y - pad, r.w + 2 * pad, r.h + 2 * pad) for r in texts]
    n = len(grown)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if overlap_ratio(grown[i], grown[j]) > 0.0:
                a, b = find(i), find(j)
                if a != b:
                    parent[b] = a

    groups: dict[int, list[Rect]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(texts[i])

    merged = []
    for rects in groups.values():
        x0 = min(r.x for r in rects)
        y0 = min(r.y for r in rects)
        x1 = max(r.x1 for r in rects)
        y1 = max(r.y1 for r in rects)
        merged.append(Rect(x0, y0, x1 - x0, y1 - y0))
    merged.sort(key=lambda rect: (rect.cy, -rect.cx))
    return merged
