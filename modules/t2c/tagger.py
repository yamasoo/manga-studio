"""本機 WD14 ONNX 圖片標籤反推（對齊 novel-studio/picwrite/tagger.py）。

預設走 CPUExecutionProvider（0 VRAM，不搶 ComfyUI / LLM 顯存，單張 < 1 秒），
自動從 manga-studio/models 與 config.json 的 models.extra_dirs（例如 E:\\novel-studio\\models）
尋找已下載的 wd14/wd-eva02-large-tagger-v3 或 wd-swinv2-tagger-v3。
"""
import csv
import threading
from pathlib import Path

from PIL import Image

_WD14_LOCK = threading.Lock()
_WD14_CACHE = {}  # str(onnx_path) -> (session, tags_list)

DEFAULT_CANDIDATES = (
    "wd14/wd-eva02-large-tagger-v3",
    "wd14/wd-swinv2-tagger-v3",
    "wd-eva02-large-tagger-v3",
    "wd-swinv2-tagger-v3",
)


class TaggerError(Exception):
    pass


def _search_roots(cfg):
    roots = []
    repo_models = Path(__file__).resolve().parents[2] / "models"
    roots.append(repo_models)
    mcfg = (cfg or {}).get("models") or {}
    mdir = str(mcfg.get("dir") or "").strip()
    if mdir:
        roots.append(Path(mdir))
    for extra in mcfg.get("extra_dirs") or []:
        s = str(extra or "").strip()
        if s:
            roots.append(Path(s))
    seen = set()
    unique = []
    for r in roots:
        key = str(r).lower()
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def resolve_wd14_files(cfg=None, model_dir_override=""):
    """尋找 (onnx_path, tags_csv_path, model_name)；找不到回傳 (None, None, "")。"""
    if model_dir_override:
        p = Path(model_dir_override)
        onnx_p, csv_p = p / "model.onnx", p / "selected_tags.csv"
        if onnx_p.is_file() and csv_p.is_file():
            return onnx_p, csv_p, p.name
    for root in _search_roots(cfg):
        for rel in DEFAULT_CANDIDATES:
            folder = root / rel
            onnx_p = folder / "model.onnx"
            csv_p = folder / "selected_tags.csv"
            if onnx_p.is_file() and csv_p.is_file():
                return onnx_p, csv_p, folder.name
    return None, None, ""


def _preprocess_wd14(image_or_path, target_size=448):
    import numpy as np

    if isinstance(image_or_path, Image.Image):
        im = image_or_path
        should_close = False
    else:
        im = Image.open(image_or_path)
        should_close = True
    try:
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        rgb = Image.alpha_composite(bg, rgba).convert("RGB")
        w, h = rgb.size
        if w >= h:
            nw = target_size
            nh = max(1, int(round(h * target_size / max(w, 1))))
        else:
            nh = target_size
            nw = max(1, int(round(w * target_size / max(h, 1))))
        resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (target_size, target_size), (255, 255, 255))
        canvas.paste(resized, ((target_size - nw) // 2, (target_size - nh) // 2))
    finally:
        if should_close:
            im.close()

    arr = np.asarray(canvas, dtype=np.float32)
    # SmilingWolf WD14 v3 ONNX 模型預期 BGR 順序、數值範圍 [0, 255]、NHWC 格式
    arr = arr[:, :, ::-1]
    return np.expand_dims(arr, axis=0)


def _load_session(onnx_path, tags_path):
    key = str(onnx_path)
    with _WD14_LOCK:
        cached = _WD14_CACHE.get(key)
        if cached is not None:
            return cached
        try:
            import onnxruntime as ort
        except ImportError as err:
            raise TaggerError("尚未安裝 onnxruntime：%s" % err)

        sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        tags = []
        with open(tags_path, "r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                tags.append((str(row.get("name") or "").strip(), int(row.get("category") or 0)))
        _WD14_CACHE[key] = (sess, tags)
        return sess, tags


NOISE_TAGS = frozenset({
    "watermark",
    "signature",
    "username",
    "twitter username",
    "web address",
    "artist name",
    "dated",
    "copyright name",
    "logo",
    "company name",
    "text",
    "english text",
    "japanese text",
    "chinese text",
    "subtitle",
    "subtitled",
    "caption",
    "speech bubble",
    "comic",
    "4koma",
    "border",
    "white border",
    "black border",
    "letterboxed",
    "pillarboxed",
    "censored",
    "mosaic censoring",
    "bar censor",
    "convenient censoring",
    "light censor",
    "pixelated",
    "blurry",
    "jpeg artifacts",
    "lowres",
    "sample watermark",
    "patreon username",
    "patreon logo",
    "fanbox username",
    "pixiv id",
})


def run_wd14(
    image_or_path,
    cfg=None,
    general_threshold=0.38,
    character_threshold=0.85,
    max_tags=55,
    strip_noise=False,
):
    """對單張圖片（Path/str 或 PIL.Image）執行 WD14 ONNX 標籤反推（CPU 0 VRAM）。"""
    onnx_path, tags_path, model_name = resolve_wd14_files(cfg)
    if not onnx_path or not tags_path:
        raise TaggerError(
            "找不到 WD14 ONNX 模型（wd14/wd-eva02-large-tagger-v3）。"
            "請確認模型已放在 models/ 或 config.json 的 models.extra_dirs。"
        )
    sess, tags = _load_session(onnx_path, tags_path)
    inp = sess.get_inputs()[0]
    shape = inp.shape
    target_size = 448
    if isinstance(shape, (list, tuple)) and len(shape) >= 3 and isinstance(shape[1], int) and shape[1] > 0:
        target_size = shape[1]

    arr = _preprocess_wd14(image_or_path, target_size=target_size)
    scores = sess.run(None, {inp.name: arr})[0][0]

    ratings = {}
    characters = []
    generals = []
    for idx, score in enumerate(scores):
        if idx >= len(tags):
            break
        name, cat = tags[idx]
        sc = float(score)
        if cat == 9 or (cat == 4 and name in ("general", "sensitive", "questionable", "explicit")):
            ratings[name] = sc
        elif cat == 4 and sc >= character_threshold:
            characters.append((name.replace("_", " "), sc))
        elif cat == 0 and sc >= general_threshold:
            generals.append((name.replace("_", " "), sc))

    characters.sort(key=lambda x: x[1], reverse=True)
    generals.sort(key=lambda x: x[1], reverse=True)

    rating = max(ratings, key=ratings.get) if ratings else "general"
    char_names = [c[0] for c in characters[:8]]
    gen_names = [g[0] for g in generals[:max_tags]]
    dropped = []
    if strip_noise:
        kept = []
        for t in gen_names:
            if t.strip().lower() in NOISE_TAGS:
                dropped.append(t)
            else:
                kept.append(t)
        gen_names = kept
    prompt = ", ".join(char_names + gen_names)
    return {
        "engine": "wd14",
        "model": model_name,
        "rating": rating,
        "rating_scores": {k: round(v, 3) for k, v in ratings.items()},
        "characters": char_names,
        "tags": gen_names,
        "dropped_noise": dropped,
        "prompt": prompt,
    }
