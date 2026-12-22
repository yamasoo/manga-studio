"""一鍵系統診斷：把分散的檢查（ONNX 加速、ComfyUI、llama.cpp、模型檔、嵌字字型、workflow）整成一份報告。

每一項：{id, level: ok|warn|err, title, detail, fix}。fix 是具體的修復指令或操作。
網路探測（ComfyUI、llama）都有短逾時；任何檢查本身出錯只會變成那一項的 warn，不會讓整份報告失敗。
"""
from __future__ import annotations

import sys
from pathlib import Path

LEVELS = {"ok": 0, "warn": 1, "err": 2}


def _item(id_, level, title, detail="", fix=""):
    return {"id": id_, "level": level, "title": title, "detail": detail, "fix": fix}


def _safe(fn, id_, title):
    try:
        return fn()
    except Exception as error:                    # 診斷本身不能讓整份報告掛掉
        return [_item(id_, "warn", title, "檢查時出錯：%s: %s" % (type(error).__name__, error))]


def check_python():
    ok = sys.version_info >= (3, 10)
    return [_item("python", "ok" if ok else "err", "Python %d.%d.%d" % sys.version_info[:3],
                  "" if ok else "需要 Python 3.10 以上", "" if ok else "安裝較新的 Python 後重建虛擬環境")]


def check_onnx():
    try:
        import onnxruntime as ort
    except ImportError:
        return [_item("onnx", "err", "onnxruntime 沒有安裝", "切格、擦字、網點分區都要用", "pip install onnxruntime（Windows GPU：onnxruntime-directml；NVIDIA：onnxruntime-gpu）")]
    providers = ort.get_available_providers()
    gpu = [p for p in providers if p in ("CUDAExecutionProvider", "DmlExecutionProvider", "ROCMExecutionProvider", "CoreMLExecutionProvider")]
    if gpu:
        return [_item("onnx", "ok", "ONNX Runtime 有 GPU 加速（%s）" % "、".join(gpu))]
    return [_item("onnx", "warn", "ONNX Runtime 只有 CPU", "可用的 provider：%s；模型推論會比較慢" % "、".join(providers),
                  "有 GPU 的話改裝：pip uninstall onnxruntime && pip install onnxruntime-directml（或 onnxruntime-gpu）")]


def check_font():
    from modules.t2c import letter
    path = letter.find_font("dialogue")
    if path:
        return [_item("font", "ok", "找到嵌字用中文字型", path)]
    return [_item("font", "err", "找不到中文字型", "嵌字、組版輸出會失敗",
                  "安裝 Noto Sans CJK（Debian/Ubuntu：apt-get install fonts-noto-cjk），或在 config.json 的 lettering.dialogue_font 填字型檔路徑")]


def check_models(cfg, root):
    from studio import models_mgr
    rows = models_mgr.catalog_status(cfg, root)
    items = rows.get("models") if isinstance(rows, dict) else rows
    out = []
    missing = []
    for row in items or []:
        if not isinstance(row, dict):
            continue
        name = row.get("name") or row.get("id")
        if row.get("installed") or row.get("present") or row.get("exists"):
            continue
        missing.append((row.get("id"), name))
    if missing:
        out.append(_item("models", "warn", "有 %d 個 ONNX／工具模型還沒下載" % len(missing), "、".join(str(n) for _i, n in missing),
                         "設定頁的「模型」分頁按下載，或 POST /api/system/models/<id>/download：%s" % "、".join(str(i) for i, _n in missing)))
    else:
        out.append(_item("models", "ok", "內建清單的模型都已下載"))
    return out


def check_llama(cfg, root):
    from studio import llama_mgr, config as studio_config
    status = llama_mgr.status(cfg, studio_config.models_dir(cfg, root))
    if status.get("ready"):
        return [_item("llama", "ok", "llama.cpp 伺服器運作中", status.get("base_url", ""))]
    return [_item("llama", "warn", "llama.cpp 伺服器沒有在跑", "只有用本機 LLM 做翻譯／改編時才需要", "設定頁的 llama 區塊啟動，或改用雲端 provider")]


def check_comfy(cfg):
    from modules.t2c import comfy, edit
    out = []
    block = cfg.get("comfy") if isinstance(cfg.get("comfy"), dict) else {}
    url = str(block.get("url") or "http://127.0.0.1:8188").rstrip("/")
    lists = None
    try:
        import httpx
        r = httpx.get(url + "/system_stats", timeout=3.0)
        reachable = 200 <= r.status_code < 300
    except Exception as error:
        reachable, why = False, str(error)
    if not reachable:
        out.append(_item("comfy", "err", "連不到 ComfyUI（%s）" % url, locals().get("why", ""), "啟動 ComfyUI，或在 config.json 的 comfy.url 改成正確網址"))
    else:
        out.append(_item("comfy", "ok", "ComfyUI 連線正常（%s）" % url))
        try:
            lists = comfy.available_models(url, timeout=10)
        except comfy.ComfyError as error:
            out.append(_item("comfy_models", "warn", "讀不到 ComfyUI 的模型清單", str(error)))
    try:
        table = comfy.profile_table(cfg)
        names = list(table) or [comfy.LEGACY_PROFILE]
    except comfy.ComfyError as error:
        return out + [_item("comfy_profile", "err", "出圖 profile 設定有誤", str(error), "修正 config.json 的 comfy.profiles")]
    for name in names:
        try:
            profile = comfy.resolve_profile(cfg, name)
            wf = comfy.load_workflow(profile["workflow"])
        except comfy.ComfyError as error:
            out.append(_item("profile:" + name, "err", "profile「%s」無法使用" % name, str(error)))
            continue
        mode = "宣告式佔位符" if comfy.has_placeholders(wf) else "KSampler 追溯"
        problems = []
        for key, label in (("unet", "UNET"), ("clip", "CLIP"), ("vae", "VAE")):
            wanted = (profile.get("models") or {}).get(key)
            have = (lists or {}).get(key)
            if lists is not None and wanted and have is not None and wanted not in have:
                problems.append("%s 檔「%s」不在 ComfyUI 的清單裡" % (label, wanted))
        if comfy.has_placeholders(wf):
            missing = [e["name"] for e in comfy.scan_placeholders(wf) if e["required"] and e["name"] not in (profile.get("params") or {})
                       and e["name"] not in ("image",)]
            if missing:
                problems.append("必填佔位符沒有值：%s（寫在 profile 的 params）" % "、".join(missing))
        out.append(_item("profile:" + name, "warn" if problems else "ok", "profile「%s」（%s，%s）" % (name, profile["kind"], mode),
                         "；".join(problems), "修正 config.json 的 comfy.profiles.%s" % name if problems else ""))
    try:
        path, _p, _u = edit.edit_settings(cfg)
        missing, warnings = edit.check_workflow(comfy.load_workflow(path))
        if missing:
            out.append(_item("edit_workflow", "err", "修圖 workflow 缺少 %s" % "、".join("{{%s}}" % m for m in missing), str(path)))
        else:
            out.append(_item("edit_workflow", "warn" if warnings else "ok", "修圖 workflow 就緒", "；".join(warnings) or str(path)))
    except edit.EditError:
        out.append(_item("edit_workflow", "warn", "還沒設定局部修圖 workflow", "不用局部修圖可忽略",
                         "config.json 的 comfy.edit_workflow 填編輯模型的 API JSON（用 {{prompt}}、{{image}}、{{seed}}）"))
    except comfy.ComfyError as error:
        out.append(_item("edit_workflow", "err", "修圖 workflow 讀不到", str(error)))
    return out


def check_ffmpeg():
    import shutil
    ff = shutil.which("ffmpeg")
    fp = shutil.which("ffprobe")
    if ff and fp:
        return [_item("ffmpeg", "ok", "ffmpeg / ffprobe 就緒", ff)]
    missing = [name for name, path in (("ffmpeg", ff), ("ffprobe", fp)) if not path]
    return [_item("ffmpeg", "warn", "缺少 %s" % " / ".join(missing),
                  "動畫轉漫畫切鏡、字幕抽取與影片探測需要",
                  "Windows 可執行 winget install Gyan.FFmpeg，或將 ffmpeg/bin 加入系統 PATH")]


def check_optional_packages():
    import importlib.util

    def _has(mod: str) -> bool:
        return importlib.util.find_spec(mod) is not None

    out = []
    has_pdf = _has("pypdfium2") or _has("fitz")
    pdf_detail = "pypdfium2" if _has("pypdfium2") else ("pymupdf" if _has("fitz") else "")
    out.append(_item(
        "opt_pdf",
        "ok" if has_pdf else "warn",
        "PDF 匯入支援就緒" if has_pdf else "未安裝 PDF 匯入套件",
        pdf_detail if has_pdf else "直接匯入 PDF 漫畫需要 pypdfium2 或 pymupdf",
        "" if has_pdf else "pip install pypdfium2（或於設定頁一鍵安裝）",
    ))

    video_pkgs = [("scenedetect", "PySceneDetect"), ("yt_dlp", "yt-dlp"), ("faster_whisper", "faster-whisper")]
    found = [label for mod, label in video_pkgs if _has(mod)]
    miss = [label for mod, label in video_pkgs if not _has(mod)]
    if not miss:
        out.append(_item("opt_video", "ok", "動畫轉漫畫選配套件齊全", "、".join(found)))
    else:
        out.append(_item(
            "opt_video",
            "warn",
            "動畫轉漫畫缺少 %d 個選配套件" % len(miss),
            "缺少：%s%s" % ("、".join(miss), ("；已安裝：" + "、".join(found)) if found else ""),
            "pip install -r requirements-video.txt（或於設定頁一鍵安裝）",
        ))
    return out


def check_magi(cfg, root):
    from studio import models_mgr
    rows = models_mgr.extra_resources(cfg, root)
    magi = next((r for r in rows if r.get("id") == "magiv2"), None)
    if not magi:
        return []
    if magi["installed"] and magi["runtime_ok"]:
        return [_item("magi", "ok", "Magi v2 權重與獨立環境就緒", "%s（%.0f MB）" % (magi["path"], magi["size_mb"]))]
    parts = []
    if magi["installed"]:
        parts.append("已找到權重（%.0f MB）" % magi["size_mb"])
    else:
        parts.append("未找到 Magi v2 權重")
    if magi["runtime_ok"]:
        parts.append("獨立 Python 就緒")
    else:
        parts.append("未設定獨立 magi.python")
    return [_item("magi", "warn", "Magi v2 尚未完全就緒（選配）", "；".join(parts),
                  "於獨立 venv 安裝 requirements-magi.txt，並在設定頁「翻譯與 OCR」指定 magi.python")]


def run(cfg, root) -> dict:
    root = Path(root)
    items = []
    items += _safe(check_python, "python", "Python")
    items += _safe(check_onnx, "onnx", "ONNX Runtime")
    items += _safe(check_font, "font", "嵌字字型")
    items += _safe(check_ffmpeg, "ffmpeg", "ffmpeg / ffprobe")
    items += _safe(check_optional_packages, "optional_pkgs", "選配 Python 套件")
    items += _safe(lambda: check_models(cfg, root), "models", "模型檔")
    items += _safe(lambda: check_magi(cfg, root), "magi", "Magi v2")
    items += _safe(lambda: check_llama(cfg, root), "llama", "llama.cpp")
    items += _safe(lambda: check_comfy(cfg), "comfy", "ComfyUI")
    worst = max((LEVELS[i["level"]] for i in items), default=0)
    return {"ok": worst < 2, "level": [k for k, v in LEVELS.items() if v == worst][0],
            "counts": {k: sum(1 for i in items if i["level"] == k) for k in LEVELS}, "items": items}


def render_text(report) -> str:
    mark = {"ok": "OK  ", "warn": "WARN", "err": "ERR "}
    lines = []
    for i in report["items"]:
        lines.append("[%s] %s" % (mark[i["level"]], i["title"]))
        if i["detail"]:
            lines.append("       %s" % i["detail"])
        if i["fix"] and i["level"] != "ok":
            lines.append("       修復：%s" % i["fix"])
    c = report["counts"]
    lines.append("")
    lines.append("共 %d 項：%d 正常、%d 警告、%d 錯誤" % (len(report["items"]), c["ok"], c["warn"], c["err"]))
    return "\n".join(lines)
