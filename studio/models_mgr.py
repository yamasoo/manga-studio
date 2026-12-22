"""統一模型中心：整合 c2t（CTD/LaMa/manga-ocr/Sakura）、comicframe（RT-DETRv4）、t2c（動漫臉框）模型。

特性：
- 單一 CATALOG 集中管理，支援按模組（translate / frames / create）分類。
- 串流下載至 .part 暫存檔，支援 HTTP Range 斷點續傳、檔案大小與可選 SHA-256 驗證。
- 支援 models.dir 與只讀掃描的 models.extra_dirs（可與 Novel Studio 共用模型資料夾）。
"""
from __future__ import annotations

import hashlib
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import config as studio_config

USER_AGENT = "comic-studio-models/1.0"
CHUNK = 256 * 1024
SCAN_EXTS = (".onnx", ".gguf", ".basalt", ".safetensors")

_HF_FACE = "https://huggingface.co/deepghs/anime_face_detection/resolve/main/%s/model.onnx"

CATALOG: list[dict] = [
    # --- 翻譯與嵌字（c2t）---
    {
        "id": "ctd",
        "module": "translate",
        "name": "CTD 漫畫文字偵測（comic-text-detector）",
        "relpath": "comictextdetector.pt.onnx",
        "url": "https://huggingface.co/dreMaz/mit_models/resolve/main/comictextdetector.pt.onnx",
        "size_mb": 95,
        "min_bytes": 1024 * 1024,
        "notes": "單次推論同時輸出對話框座標與像素級文字遮罩。",
    },
    {
        "id": "lama",
        "module": "translate",
        "name": "LaMa 無痕擦字修補（lama_fp32）",
        "relpath": "lama_fp32.onnx",
        "url": "https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx",
        "size_mb": 200,
        "min_bytes": 1024 * 1024,
        "notes": "局部高解析擦除原字並保留背景網點與線條。",
    },
    {
        "id": "manga_ocr_enc",
        "module": "translate",
        "name": "manga-ocr 視覺編碼器（ONNX）",
        "relpath": "manga_ocr_encoder.onnx",
        "url": "https://huggingface.co/onnx-community/manga-ocr-base-ONNX/resolve/main/onnx/encoder_model.onnx",
        "size_mb": 340,
        "min_bytes": 1024 * 1024,
        "notes": "日漫專用離線 OCR 編碼器（免 PyTorch）。",
    },
    {
        "id": "manga_ocr_dec",
        "module": "translate",
        "name": "manga-ocr 文字解碼器（ONNX）",
        "relpath": "manga_ocr_decoder.onnx",
        "url": "https://huggingface.co/onnx-community/manga-ocr-base-ONNX/resolve/main/onnx/decoder_model.onnx",
        "size_mb": 500,
        "min_bytes": 1024 * 1024,
        "notes": "日漫專用離線 OCR 解碼器。",
    },
    {
        "id": "manga_ocr_vocab",
        "module": "translate",
        "name": "manga-ocr 日文字典（vocab.txt）",
        "relpath": "manga_ocr_vocab.txt",
        "url": "https://huggingface.co/kha-white/manga-ocr-base/resolve/main/vocab.txt",
        "size_mb": 1,
        "min_bytes": 1024,
        "notes": "manga-ocr 詞彙表。",
    },
    {
        "id": "sakura_1_5b",
        "module": "translate",
        "name": "SakuraLLM-1.5B 日翻中模型（Q5_K_S GGUF）",
        "relpath": "sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
        "url": "https://huggingface.co/shing3232/Sakura-1.5B-Qwen2.5-v1.0-GGUF-IMX/resolve/main/sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
        "size_mb": 1100,
        "min_bytes": 100 * 1024 * 1024,
        "notes": "預設本機日漫翻譯模型，搭配 llama-server 離線執行。",
    },
    # --- 分鏡偵測（comicframe）---
    {
        "id": "rtdetrv4-x-manga109s",
        "module": "frames",
        "name": "RT-DETRv4-X Manga109-s（分鏡格＋對話框＋人物）",
        "relpath": "rtdetrv4-x-manga109s.onnx",
        "url": "https://huggingface.co/aoiandroid/rtdetrv4-x-manga109s/resolve/main/model.onnx",
        "size_mb": 239,
        "min_bytes": 250157337,
        "exact_bytes": 250157337,
        "sha256": "fba50583bfaaba3eed33f3eac6ca37be09b8c4882bac05da93f96697010a45b1",
        "license": "Apache-2.0",
        "notes": "無框出血排版專用高精度切格與對話框偵測模型。",
    },
    # --- 小說轉漫（t2c）---
    {
        "id": "anime_face_v1_4_s",
        "module": "create",
        "name": "動漫臉框偵測 v1.4 s（推薦，嵌字避開臉）",
        "relpath": "anime_face/model.onnx",
        "url": _HF_FACE % "face_detect_v1.4_s",
        "size_mb": 44.6,
        "min_bytes": 40 * 1024 * 1024,
        "license": "MIT",
        "notes": "純 CPU 執行（F1 0.95），自動嵌字時避開角色臉部。",
    },
    {
        "id": "anime_face_v1_4_n",
        "module": "create",
        "name": "動漫臉框偵測 v1.4 n（輕量）",
        "relpath": "anime_face/face_detect_v1.4_n/model.onnx",
        "url": _HF_FACE % "face_detect_v1.4_n",
        "size_mb": 12.1,
        "min_bytes": 10 * 1024 * 1024,
        "license": "MIT",
        "notes": "檔案小、速度快（F1 0.94）。",
    },
    {
        "id": "anime_seg",
        "module": "create",
        "name": "動漫人物去背（網點分區：人物／背景）",
        "relpath": "anime_seg/isnetis.onnx",
        "url": "https://huggingface.co/skytnt/anime-seg/resolve/main/isnetis.onnx",
        "size_mb": 176,
        "min_bytes": 150 * 1024 * 1024,
        "license": "Apache-2.0（模型頁標示）",
        "notes": "SkyTNT anime-segmentation（ISNet）。組版網點開啟「人物／背景分區」時用來分出人物，每張圖只算一次並快取；CPU 約 1–3 秒一張。",
    },
    {
        "id": "depth_anything_v2_small",
        "module": "create",
        "name": "深度估計 Depth Anything V2 Small（網點分區：背景遠近）",
        "relpath": "depth_anything_v2_small/model.onnx",
        "url": "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx",
        "size_mb": 99,
        "min_bytes": 60 * 1024 * 1024,
        "license": "Apache-2.0（只有 Small；Base／Large 是 CC-BY-NC-4.0）",
        "notes": "組版網點開啟「背景分遠近」時用來估計深度，遠景可以更淡、更細或留白。每張圖只算一次並快取。",
    },
]

CATALOG_BY_ID = {item["id"]: item for item in CATALOG}


class ModelError(Exception):
    pass


def runtime_available() -> bool:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def get_spec(model_id: str) -> dict:
    spec = CATALOG_BY_ID.get(model_id)
    if not spec:
        raise ModelError("未知的模型 ID：%s" % model_id)
    return dict(spec)


def find_installed(model_id: str, cfg: dict, root: Path = studio_config.ROOT) -> Path | None:
    spec = get_spec(model_id)
    rel = spec["relpath"]
    min_b = int(spec.get("min_bytes") or 1024)
    exact_b = spec.get("exact_bytes")
    dirs = [studio_config.models_dir(cfg, root)] + studio_config.extra_model_dirs(cfg, root)
    for d in dirs:
        cand = Path(d) / rel
        if not cand.is_file():
            continue
        size = cand.stat().st_size
        if exact_b is not None:
            if size == int(exact_b):
                return cand
        elif size >= min_b:
            return cand
    return None


def extra_resources(cfg: dict, root: Path = studio_config.ROOT) -> list[dict]:
    """回報非單檔 HTTP 下載的選配資源狀態（例如 Magi v2 獨立環境與權重）。"""
    mdir = studio_config.models_dir(cfg, root)
    magi_cfg = cfg.get("magi") if isinstance(cfg.get("magi"), dict) else {}
    magi_py = str(magi_cfg.get("python") or "").strip()
    venv_py = mdir / "magi" / "venv" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    active_py = Path(magi_py) if magi_py else venv_py
    py_ok = active_py.is_file()

    weights_dirs = [mdir / "magiv2", mdir / "magi" / "hf"]
    weight_found = None
    weight_bytes = 0
    for wd in weights_dirs:
        if wd.is_dir():
            files = [p for p in wd.rglob("*") if p.is_file() and p.suffix.lower() in (".bin", ".safetensors")]
            if files:
                weight_found = wd
                weight_bytes = sum(p.stat().st_size for p in files)
                break

    return [
        {
            "id": "magiv2",
            "module": "translate",
            "name": "Magi v2 角色偵測（獨立虛擬環境）",
            "installed": bool(weight_found is not None),
            "runtime_ok": py_ok,
            "path": str(weight_found or (mdir / "magiv2")),
            "python": str(active_py) if py_ok else "",
            "size_mb": round(weight_bytes / (1024 * 1024), 1) if weight_bytes else 0,
            "license": "僅限個人、研究、非商業用途",
            "notes": "需搭配獨立 venv 安裝（requirements-magi.txt），並於「設定 → 翻譯與 OCR」指定 magi.python。",
        }
    ]


def catalog_status(cfg: dict, root: Path = studio_config.ROOT) -> dict:
    mdir = studio_config.models_dir(cfg, root)
    items = []
    for spec in CATALOG:
        found = find_installed(spec["id"], cfg, root)
        target = mdir / spec["relpath"]
        part = target.with_name(target.name + ".part")
        size = found.stat().st_size if found else 0
        part_size = part.stat().st_size if part.is_file() else 0
        items.append({
            "id": spec["id"],
            "module": spec["module"],
            "name": spec["name"],
            "relpath": spec["relpath"],
            "expected_mb": spec["size_mb"],
            "notes": spec.get("notes", ""),
            "license": spec.get("license", ""),
            "installed": found is not None,
            "path": str(found or target),
            "size_mb": round(size / (1024 * 1024), 1) if size else 0,
            "part_mb": round(part_size / (1024 * 1024), 1) if part_size else 0,
        })
    return {
        "runtime": runtime_available(),
        "models_dir": str(mdir),
        "extra_dirs": [str(p) for p in studio_config.extra_model_dirs(cfg, root)],
        "models": items,
        "extra_resources": extra_resources(cfg, root),
    }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_model(
    model_id: str,
    cfg: dict,
    root: Path = studio_config.ROOT,
    *,
    progress: Callable[[int, int], None] | None = None,
    stop_check: Callable[[], bool] | None = None,
) -> Path:
    spec = get_spec(model_id)
    mdir = studio_config.models_dir(cfg, root)
    target = mdir / spec["relpath"]
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")

    existing = part.stat().st_size if part.is_file() else 0
    headers = {"User-Agent": USER_AGENT}
    if existing > 0:
        headers["Range"] = "bytes=%d-" % existing

    req = urllib.request.Request(spec["url"], headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:
        if err.code == 416 and existing > 0:
            part.unlink(missing_ok=True)
            existing = 0
            req = urllib.request.Request(spec["url"], headers={"User-Agent": USER_AGENT})
            resp = urllib.request.urlopen(req, timeout=60)
        else:
            raise ModelError("下載失敗（HTTP %s）：%s" % (err.code, spec["url"]))
    except Exception as err:
        raise ModelError("下載連線失敗：%s" % err)

    with resp:
        status_code = getattr(resp, "status", 200)
        cl = int(resp.headers.get("Content-Length") or 0)
        if status_code == 206 and existing > 0:
            total = existing + cl if cl else int(spec["size_mb"] * 1024 * 1024)
            mode = "ab"
            done = existing
        else:
            total = cl or int(spec["size_mb"] * 1024 * 1024)
            mode = "wb"
            done = 0

        with open(part, mode) as f:
            while True:
                if stop_check and stop_check():
                    raise ModelError("已暫停下載（保留斷點 .part）")
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)

    got = part.stat().st_size
    if spec.get("exact_bytes") is not None and got != int(spec["exact_bytes"]):
        part.unlink(missing_ok=True)
        raise ModelError("下載大小不符：預期 %d，收到 %d" % (spec["exact_bytes"], got))
    if got < int(spec.get("min_bytes") or 1024):
        part.unlink(missing_ok=True)
        raise ModelError("下載檔案過小（%d bytes），請重試" % got)
    if spec.get("sha256") and _sha256(part) != spec["sha256"]:
        part.unlink(missing_ok=True)
        raise ModelError("SHA-256 校驗失敗，請重試")

    part.replace(target)
    return target


def delete_model(model_id: str, cfg: dict, root: Path = studio_config.ROOT) -> bool:
    spec = get_spec(model_id)
    target = studio_config.models_dir(cfg, root) / spec["relpath"]
    part = target.with_name(target.name + ".part")
    removed = False
    for p in (target, part):
        if p.is_file():
            p.unlink()
            removed = True
    return removed
