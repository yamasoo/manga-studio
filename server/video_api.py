"""動畫轉漫畫前處理 API：能力檢查、影片探測、背景切鏡抽幀、Contact Sheet 工作階段與專案匯出。"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body, File, Form, UploadFile

from fekit import ApiError

from studio import project as studio_project
from tools import video_ingest

from . import common

router = APIRouter(prefix="/api/video", tags=["video"])

_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}$")
_FRAME_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}\.(?:png|jpg|jpeg|webp)$", re.I)


def ingest_root() -> Path:
    return common.ROOT / "build" / "ingest"


def _session_dir(sid: str) -> Path:
    clean = str(sid or "").strip()
    if not clean or not _SESSION_ID_RE.match(clean):
        raise ApiError(400, "不合法的工作階段 ID：%r" % (sid,), "bad_session")
    base = ingest_root().resolve()
    target = (base / clean).resolve()
    if target != base and base not in target.parents:
        raise ApiError(400, "不合法的工作階段路徑", "bad_session")
    return target


def _new_session_id(name_hint: str) -> str:
    slug = studio_project.slugify(name_hint, fallback_prefix="anime")[:28]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    cand = f"{stamp}-{slug}"
    root = ingest_root()
    if not (root / cand).exists():
        return cand
    for i in range(2, 100):
        c2 = f"{cand}-{i}"
        if not (root / c2).exists():
            return c2
    return f"{stamp}-{int(time.time() * 1000) % 100000}"


def _parse_skip_styles(raw) -> set[str]:
    if not raw:
        return set()
    if isinstance(raw, list):
        return {str(x).strip() for x in raw if str(x).strip()}
    return {tok.strip() for tok in re.split(r"[,，、;\s]+", str(raw)) if tok.strip()}


def _llm_config() -> dict:
    try:
        from server.t2c_server import common as t2c_common
        return t2c_common.config()
    except Exception:
        return common.cfg()


FACE_MODES = ("auto", "yolo", "cascade", "off")


def _face_mode(raw) -> str:
    mode = str(raw or "auto").strip().lower()
    return mode if mode in FACE_MODES else "auto"


def _yolo_detector(cfg):
    """載入 deepghs YOLO 動漫臉框偵測器。回 (detector, 原因)；不能用時 detector 為 None。"""
    try:
        from t2c_extra import face_detect
    except ImportError:
        return None, "找不到 t2c_extra.face_detect"
    if not face_detect.available():
        return None, face_detect.missing_hint()
    opts = face_detect.settings_of(cfg, common.ROOT)
    if not opts["model"].is_file():
        return None, "找不到 YOLO 臉框模型：%s（到「設定 → 模型」下載）" % opts["model"]
    try:
        return face_detect.FaceDetector(opts["model"], opts["threshold"], opts["iou"]), ""
    except face_detect.FaceDetectError as error:
        return None, str(error)


def resolve_face_detector(mode: str, cfg):
    """依使用者選項決定偵測器 → (detector, 標籤, 給使用者看的說明)。

    detector：None＝OpenCV cascade、False＝不偵測、物件＝YOLO。
    auto：YOLO 可用就用 YOLO，否則 cascade；yolo：指定 YOLO，不能用時退回 cascade 並說明原因。"""
    if mode == "off":
        return False, "off", "已關閉（只用邊緣顯著性／中心對焦）"
    cascade_kind = video_ingest.cascade_kind()
    cascade_note = {"anime": "OpenCV 動漫 cascade（lbpcascade_animeface）",
                    "opencv": "OpenCV 內建真人臉 cascade（動漫臉偵測率低，建議改用 YOLO）",
                    None: "沒有可用的 cascade（沒裝 opencv 或缺模型），只用邊緣顯著性對焦"}[cascade_kind]
    if mode == "cascade":
        return None, "cascade", cascade_note
    detector, why = _yolo_detector(cfg)
    if detector is not None:
        return detector, "yolo:%s" % detector.name, "YOLO 動漫臉框（%s）" % detector.name
    if mode == "yolo":
        return None, "cascade", "YOLO 不能用（%s），退回 %s" % (why, cascade_note)
    return None, "cascade", "%s（YOLO 不能用：%s）" % (cascade_note, why)


def _run_ingest_job(
    job,
    sid: str,
    video_path_str: str,
    sub_path_str: str,
    opts: dict,
) -> dict:
    out_dir = _session_dir(sid)
    video_path = Path(video_path_str)
    sub_path = Path(sub_path_str) if sub_path_str else None

    def _on_progress(phase: str, done: int, total: int, note: str) -> None:
        job.set(phase=phase, progress=(done, total), note=note)

    job.say("開始處理動畫：%s" % video_path.name)
    mode = _face_mode(opts.get("face_detector"))
    detector, face_label, face_note = resolve_face_detector(mode, _llm_config())
    job.say("臉部偵測：%s" % face_note)
    manifest = video_ingest.run_ingest(
        video_path=video_path,
        out_dir=out_dir,
        sub_path=sub_path,
        backend=str(opts.get("backend") or "auto"),
        threshold=float(opts.get("threshold", 27.0)),
        ffmpeg_threshold=float(opts.get("ffmpeg_threshold", 0.30)),
        min_scene_sec=float(opts.get("min_scene_sec", 0.6)),
        samples_per_scene=max(1, int(opts.get("samples_per_scene", 3))),
        max_width=max(0, int(opts.get("max_width", 1280))),
        skip_styles=_parse_skip_styles(opts.get("skip_styles")),
        title=str(opts.get("title") or ""),
        start_sec=opts.get("start_sec"),
        end_sec=opts.get("end_sec"),
        sub_stream_index=opts.get("sub_stream_index"),
        crop_hardsub=bool(opts.get("crop_hardsub", False)),
        crop_top_pct=video_ingest._clamp_crop_pct(opts.get("crop_top_pct", 0.0)),
        crop_bottom_pct=video_ingest._clamp_crop_pct(opts.get("crop_bottom_pct", 0.0)),
        crop_left_pct=video_ingest._clamp_crop_pct(opts.get("crop_left_pct", 0.0)),
        crop_right_pct=video_ingest._clamp_crop_pct(opts.get("crop_right_pct", 0.0)),
        dup_threshold=max(0, int(opts.get("dup_threshold", 8))),
        max_scene_sec=max(0.0, float(opts.get("max_scene_sec") or 0.0)),
        use_asr=bool(opts.get("use_asr", False)),
        asr_model=str(opts.get("asr_model") or "small"),
        asr_language=str(opts.get("asr_language") or "").strip() or None,
        use_hardsub_ocr=bool(opts.get("use_hardsub_ocr", False)),
        analyze_focus=(mode != "off"),
        face_detector=detector,
        face_detector_label=face_label,
        vision_cfg=_llm_config() if opts.get("use_hardsub_ocr") else None,
        sub_time_offset_sec=float(opts.get("sub_time_offset_sec", 0.0)),
        progress=_on_progress,
        checkpoint=job.checkpoint,
    )
    job.say(
        "切鏡完成：共 %d 個鏡頭（智慧推薦 %d 個），對齊台詞 %d/%d 句"
        % (
            manifest.get("scene_count", 0),
            manifest.get("recommended_count", 0),
            manifest.get("aligned_subtitle_count", 0),
            manifest.get("subtitle_count", 0),
        )
    )
    if manifest.get("scene_warning"):
        job.say("⚠ " + manifest["scene_warning"])
    return {
        "session_id": sid,
        "scene_warning": manifest.get("scene_warning", ""),
        "title": manifest.get("title", ""),
        "scene_count": manifest.get("scene_count", 0),
        "recommended_count": manifest.get("recommended_count", 0),
        "subtitle_count": manifest.get("subtitle_count", 0),
        "aligned_subtitle_count": manifest.get("aligned_subtitle_count", 0),
        "backend": manifest.get("backend", ""),
    }


def _url_cache_dir(url: str, start_sec, end_sec, sub_lang: str, sub_auto: bool, max_height: int) -> Path:
    key_raw = json.dumps(
        [url, start_sec, end_sec, sub_lang, bool(sub_auto), int(max_height)],
        ensure_ascii=False,
    )
    digest = hashlib.sha1(key_raw.encode("utf-8")).hexdigest()[:16]
    return ingest_root() / "_url_cache" / digest


def _run_url_ingest_job(job, sid: str, url: str, opts: dict) -> dict:
    def _on_progress(phase: str, done: int, total: int, note: str) -> None:
        job.set(phase=phase, progress=(done, total), note=note)

    start_sec = opts.get("start_sec")
    end_sec = opts.get("end_sec")
    local_sub = str(opts.get("sub_path") or "").strip()
    sub_lang = "" if local_sub else str(opts.get("sub_lang") or "").strip()
    sub_auto = False if local_sub else bool(opts.get("sub_auto", False))
    max_height = int(opts.get("max_height") or 1080)

    cache_dir = _url_cache_dir(url, start_sec, end_sec, sub_lang, sub_auto, max_height)
    job.say("準備下載線上影片：%s" % url)
    video_path, sub_path = video_ingest.download_url_clip(
        url=url,
        out_dir=cache_dir,
        start_sec=start_sec,
        end_sec=end_sec,
        sub_lang=sub_lang,
        sub_auto=sub_auto,
        max_height=max_height,
        progress=_on_progress,
        checkpoint=job.checkpoint,
    )
    effective_sub = Path(local_sub) if local_sub else sub_path
    if local_sub:
        job.say("使用本機外掛字幕（略過線上字幕下載）：%s" % effective_sub.name)
    # 若使用 --download-sections，下載回來的影片從 0s 開始，字幕仍為原片時間軸 → 扣掉 start_sec 對齊
    next_opts = dict(opts)
    next_opts["start_sec"] = None
    next_opts["end_sec"] = None
    if start_sec is not None and float(start_sec) > 0.0 and effective_sub is not None:
        next_opts["sub_time_offset_sec"] = -float(start_sec)
    else:
        next_opts["sub_time_offset_sec"] = 0.0

    return _run_ingest_job(
        job,
        sid,
        str(video_path),
        str(effective_sub) if effective_sub else "",
        next_opts,
    )


def _is_http_url(raw: str) -> bool:
    low = str(raw or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


@router.get("/capabilities")
def get_capabilities():
    caps = video_ingest.detect_capabilities()
    detector, why = _yolo_detector(_llm_config())
    caps["face_yolo"] = detector is not None
    caps["face_yolo_hint"] = why
    caps["face_cascade"] = video_ingest.cascade_kind() or ""
    return {"capabilities": caps}


@router.post("/probe")
def probe_video(body: Optional[dict] = Body(default=None)):
    data = body or {}
    raw = str(data.get("video_path") or "").strip()
    if not raw:
        raise ApiError(400, "請提供本機影片路徑", "bad_path")
    if _is_http_url(raw):
        with common.guard("url_probe_failed", 400):
            info = video_ingest.probe_url_info(raw)
        return {"video": info, "mode": "url"}
    with common.guard("probe_failed", 400):
        info = video_ingest.probe_video_info(Path(raw))
    return {"video": info, "mode": "local"}


@router.post("/url-probe")
def probe_url(body: Optional[dict] = Body(default=None)):
    data = body or {}
    url = str(data.get("url") or "").strip()
    if not url:
        raise ApiError(400, "請輸入影片網址", "bad_url")
    with common.guard("url_probe_failed", 400):
        info = video_ingest.probe_url_info(url)
    return {"video": info}


@router.post("/url-subtitles")
def download_url_subtitles_api(body: Optional[dict] = Body(default=None)):
    data = body or {}
    url = str(data.get("url") or "").strip()
    if not url:
        raise ApiError(400, "請輸入影片網址", "bad_url")
    sub_lang = str(data.get("sub_lang") or "").strip()
    if not sub_lang:
        raise ApiError(400, "請先解析網址並選擇要下載的字幕語系", "bad_sub_lang")
    sub_auto = bool(data.get("sub_auto", False))
    cookies_browser = str(data.get("cookies_from_browser") or "").strip().lower()
    if cookies_browser and cookies_browser not in ("chrome", "edge", "firefox", "brave", "opera", "chromium"):
        raise ApiError(400, "不支援的瀏覽器名稱：%s" % cookies_browser, "bad_browser")
    title = str(data.get("title") or "subtitle").strip()
    sid = _new_session_id(title)
    out_dir = ingest_root() / "subtitles" / sid
    with common.guard("url_sub_failed", 400):
        sub_path = video_ingest.download_url_subtitles(
            url,
            out_dir,
            sub_lang=sub_lang,
            sub_auto=sub_auto,
            cookies_from_browser=cookies_browser,
        )
    return {
        "ok": True,
        "sub_path": str(sub_path),
        "name": sub_path.name,
        "dir": str(out_dir),
    }


@router.post("/ingest")
def start_ingest(body: Optional[dict] = Body(default=None)):
    data = body or {}
    video_raw = str(data.get("video_path") or "").strip()
    if not video_raw:
        raise ApiError(400, "請先選擇本機動畫影片檔", "bad_path")
    if _is_http_url(video_raw):
        raise ApiError(400, "偵測到線上網址，請改用「線上網址（YouTube 等）」分頁匯入。", "is_url")
    video_path = Path(video_raw)
    if not video_path.is_file():
        raise ApiError(404, "找不到影片檔：%s" % video_path, "not_found")

    sub_raw = str(data.get("sub_path") or "").strip()
    if sub_raw and not Path(sub_raw).is_file():
        raise ApiError(404, "找不到字幕檔：%s" % sub_raw, "not_found")

    with common.guard("bad_params", 400):
        start_sec = video_ingest.parse_timecode(data.get("start"))
        end_sec = video_ingest.parse_timecode(data.get("end"))
        if start_sec is not None and end_sec is not None and end_sec <= start_sec:
            raise ApiError(400, "結束時間必須大於起始時間", "bad_range")

    sub_stream = data.get("sub_stream_index")
    if sub_stream in ("", None):
        sub_stream_idx = None
    else:
        sub_stream_idx = int(sub_stream)

    title = str(data.get("title") or "").strip() or video_path.stem
    sid = _new_session_id(title)
    opts = {
        "title": title,
        "backend": str(data.get("backend") or "auto"),
        "threshold": float(data.get("threshold") or 27.0),
        "ffmpeg_threshold": float(data.get("ffmpeg_threshold") or 0.30),
        "max_scene_sec": max(0.0, float(data.get("max_scene_sec") or 0.0)),
        "min_scene_sec": float(data.get("min_scene_sec") or 0.6),
        "samples_per_scene": int(data.get("samples_per_scene") or 3),
        "max_width": int(data.get("max_width") if data.get("max_width") is not None else 1280),
        "skip_styles": data.get("skip_styles") or [],
        "start_sec": start_sec,
        "end_sec": end_sec,
        "sub_stream_index": sub_stream_idx,
        "crop_hardsub": bool(data.get("crop_hardsub", False)),
        "crop_top_pct": video_ingest._clamp_crop_pct(data.get("crop_top_pct", 0.0)),
        "crop_bottom_pct": video_ingest._clamp_crop_pct(data.get("crop_bottom_pct", 0.0)),
        "crop_left_pct": video_ingest._clamp_crop_pct(data.get("crop_left_pct", 0.0)),
        "crop_right_pct": video_ingest._clamp_crop_pct(data.get("crop_right_pct", 0.0)),
        "dup_threshold": int(data.get("dup_threshold") if data.get("dup_threshold") is not None else 8),
        "use_asr": bool(data.get("use_asr", False)),
        "asr_model": str(data.get("asr_model") or "small"),
        "asr_language": str(data.get("asr_language") or "").strip(),
        "use_hardsub_ocr": bool(data.get("use_hardsub_ocr", False)),
        "face_detector": _face_mode(data.get("face_detector")),
    }

    job = common.runner.start(
        _run_ingest_job,
        sid,
        str(video_path),
        sub_raw,
        opts,
        kind="video_ingest",
        title="動畫切鏡：%s" % title,
    )
    return {"job": job.summary(), "session_id": sid}


@router.post("/ingest-upload")
async def start_ingest_upload(
    video: UploadFile = File(...),
    subtitle: Optional[UploadFile] = File(default=None),
    title: str = Form(default=""),
    start: str = Form(default=""),
    end: str = Form(default=""),
    backend: str = Form(default="auto"),
    threshold: float = Form(default=27.0),
    ffmpeg_threshold: float = Form(default=0.30),
    max_scene_sec: float = Form(default=0.0),
    min_scene_sec: float = Form(default=0.6),
    max_width: int = Form(default=1280),
    skip_styles: str = Form(default=""),
    crop_hardsub: bool = Form(default=False),
    crop_top_pct: float = Form(default=0.0),
    crop_bottom_pct: float = Form(default=0.0),
    crop_left_pct: float = Form(default=0.0),
    crop_right_pct: float = Form(default=0.0),
    use_asr: bool = Form(default=False),
    asr_model: str = Form(default="small"),
    asr_language: str = Form(default=""),
    use_hardsub_ocr: bool = Form(default=False),
    face_detector: str = Form(default="auto"),
):
    vname = Path(video.filename or "upload.mp4").name
    eff_title = title.strip() or Path(vname).stem
    sid = _new_session_id(eff_title)
    src_dir = _session_dir(sid) / "source"
    src_dir.mkdir(parents=True, exist_ok=True)

    dst_video = src_dir / vname
    with dst_video.open("wb") as fh:
        while True:
            chunk = await video.read(1024 * 1024)
            if not chunk:
                break
            fh.write(chunk)

    sub_raw = ""
    if subtitle is not None and subtitle.filename:
        sname = Path(subtitle.filename).name
        dst_sub = src_dir / sname
        dst_sub.write_bytes(await subtitle.read())
        sub_raw = str(dst_sub)

    with common.guard("bad_params", 400):
        start_sec = video_ingest.parse_timecode(start)
        end_sec = video_ingest.parse_timecode(end)
        if start_sec is not None and end_sec is not None and end_sec <= start_sec:
            raise ApiError(400, "結束時間必須大於起始時間", "bad_range")

    opts = {
        "title": eff_title,
        "backend": backend or "auto",
        "threshold": float(threshold),
        "ffmpeg_threshold": float(ffmpeg_threshold),
        "max_scene_sec": max(0.0, float(max_scene_sec)),
        "min_scene_sec": float(min_scene_sec),
        "samples_per_scene": 3,
        "max_width": int(max_width),
        "skip_styles": skip_styles,
        "start_sec": start_sec,
        "end_sec": end_sec,
        "sub_stream_index": None,
        "crop_hardsub": bool(crop_hardsub),
        "crop_top_pct": video_ingest._clamp_crop_pct(crop_top_pct),
        "crop_bottom_pct": video_ingest._clamp_crop_pct(crop_bottom_pct),
        "crop_left_pct": video_ingest._clamp_crop_pct(crop_left_pct),
        "crop_right_pct": video_ingest._clamp_crop_pct(crop_right_pct),
        "dup_threshold": 8,
        "use_asr": bool(use_asr),
        "asr_model": asr_model or "small",
        "asr_language": asr_language.strip(),
        "use_hardsub_ocr": bool(use_hardsub_ocr),
        "face_detector": _face_mode(face_detector),
    }
    job = common.runner.start(
        _run_ingest_job,
        sid,
        str(dst_video),
        sub_raw,
        opts,
        kind="video_ingest",
        title="動畫切鏡：%s" % eff_title,
    )
    return {"job": job.summary(), "session_id": sid}


@router.post("/ingest-url")
def start_ingest_url(body: Optional[dict] = Body(default=None)):
    data = body or {}
    url = str(data.get("url") or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ApiError(400, "請輸入有效的 http:// 或 https:// 影片網址", "bad_url")

    with common.guard("bad_params", 400):
        start_sec = video_ingest.parse_timecode(data.get("start"))
        end_sec = video_ingest.parse_timecode(data.get("end"))
        if start_sec is not None and end_sec is not None and end_sec <= start_sec:
            raise ApiError(400, "結束時間必須大於起始時間", "bad_range")

    sub_raw = str(data.get("sub_path") or "").strip()
    if sub_raw and not Path(sub_raw).is_file():
        raise ApiError(404, "找不到字幕檔：%s" % sub_raw, "not_found")

    title = str(data.get("title") or "").strip() or "線上動畫"
    sid = _new_session_id(title)
    opts = {
        "title": title,
        "backend": str(data.get("backend") or "auto"),
        "threshold": float(data.get("threshold") or 27.0),
        "ffmpeg_threshold": float(data.get("ffmpeg_threshold") or 0.30),
        "max_scene_sec": max(0.0, float(data.get("max_scene_sec") or 0.0)),
        "min_scene_sec": float(data.get("min_scene_sec") or 0.6),
        "samples_per_scene": int(data.get("samples_per_scene") or 3),
        "max_width": int(data.get("max_width") if data.get("max_width") is not None else 1280),
        "skip_styles": data.get("skip_styles") or [],
        "start_sec": start_sec,
        "end_sec": end_sec,
        "sub_path": sub_raw,
        "sub_lang": str(data.get("sub_lang") or "").strip(),
        "sub_auto": bool(data.get("sub_auto", False)),
        "max_height": int(data.get("max_height") or 1080),
        "crop_hardsub": bool(data.get("crop_hardsub", False)),
        "crop_top_pct": video_ingest._clamp_crop_pct(data.get("crop_top_pct", 0.0)),
        "crop_bottom_pct": video_ingest._clamp_crop_pct(data.get("crop_bottom_pct", 0.0)),
        "crop_left_pct": video_ingest._clamp_crop_pct(data.get("crop_left_pct", 0.0)),
        "crop_right_pct": video_ingest._clamp_crop_pct(data.get("crop_right_pct", 0.0)),
        "dup_threshold": int(data.get("dup_threshold") if data.get("dup_threshold") is not None else 8),
        "use_asr": bool(data.get("use_asr", False)),
        "asr_model": str(data.get("asr_model") or "small"),
        "asr_language": str(data.get("asr_language") or "").strip(),
        "use_hardsub_ocr": bool(data.get("use_hardsub_ocr", False)),
        "face_detector": _face_mode(data.get("face_detector")),
    }
    job = common.runner.start(
        _run_url_ingest_job,
        sid,
        url,
        opts,
        kind="video_ingest_url",
        title="線上動畫切鏡：%s" % title,
    )
    return {"job": job.summary(), "session_id": sid}


@router.get("/sessions")
def list_sessions():
    root = ingest_root()
    if not root.is_dir():
        return {"sessions": []}
    items = []
    for d in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        mf = d / "manifest.json"
        if not mf.is_file():
            continue
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        items.append({
            "session_id": d.name,
            "title": data.get("title") or d.name,
            "generated_at": data.get("generated_at") or "",
            "scene_count": int(data.get("scene_count") or len(data.get("scenes") or [])),
            "recommended_count": int(data.get("recommended_count") or 0),
            "subtitle_count": int(data.get("subtitle_count") or 0),
            "aligned_subtitle_count": int(data.get("aligned_subtitle_count") or 0),
            "backend": data.get("backend") or "",
            "video": data.get("video") or "",
            "range": data.get("range") or {},
        })
    return {"sessions": items[:50]}


@router.get("/sessions/{sid}")
def get_session(sid: str):
    d = _session_dir(sid)
    mf = d / "manifest.json"
    if not mf.is_file():
        raise ApiError(404, "找不到切鏡工作階段：%s" % sid, "not_found")
    with common.guard("read_failed", 400):
        manifest = json.loads(mf.read_text(encoding="utf-8"))
    return {"session_id": sid, "manifest": manifest}


@router.delete("/sessions/{sid}")
def delete_session(sid: str):
    d = _session_dir(sid)
    if not d.is_dir():
        raise ApiError(404, "找不到切鏡工作階段：%s" % sid, "not_found")
    with common.guard("delete_failed", 400):
        shutil.rmtree(d)
    return {"deleted": sid}


@router.get("/sessions/{sid}/frame/{name}")
def get_session_frame(sid: str, name: str, w: int = 360):
    clean = str(name or "").strip()
    if not _FRAME_NAME_RE.match(clean):
        raise ApiError(400, "不合法的關鍵幀檔名", "bad_frame")
    d = _session_dir(sid)
    path = d / "frames" / clean
    if not path.is_file():
        raise ApiError(404, "找不到關鍵幀：%s" % clean, "not_found")
    return common.thumbnail_response(path, w)


@router.post("/sessions/{sid}/select-budget")
def select_budget(sid: str, body: Optional[dict] = Body(default=None)):
    d = _session_dir(sid)
    mf = d / "manifest.json"
    if not mf.is_file():
        raise ApiError(404, "找不到切鏡工作階段：%s" % sid, "not_found")
    data = body or {}
    target = int(data.get("target_panels") or 16)
    with common.guard("budget_failed", 400):
        manifest = json.loads(mf.read_text(encoding="utf-8"))
        indices = video_ingest.select_top_scenes(manifest.get("scenes") or [], target)
    return {"selected_indices": indices}


@router.post("/sessions/{sid}/export", status_code=201)
def export_session(sid: str, body: Optional[dict] = Body(default=None)):
    d = _session_dir(sid)
    mf = d / "manifest.json"
    if not mf.is_file():
        raise ApiError(404, "找不到切鏡工作階段：%s" % sid, "not_found")
    data = body or {}

    with common.guard("export_failed", 400):
        manifest = json.loads(mf.read_text(encoding="utf-8"))
        target_pid = str(data.get("project_id") or "__new__").strip()
        chapter = max(1, int(data.get("chapter") or 1))
        title = str(data.get("title") or "").strip() or manifest.get("title") or f"動畫轉漫 {sid}"
        style = str(data.get("style") or "jp_bw")
        reading = str(data.get("reading") or "rtl")
        panels_per_page = max(1, min(6, int(data.get("panels_per_page") or 4)))
        layout_mode = str(data.get("layout_mode") or "wide")
        if layout_mode not in ("wide", "smart", "classic", "llm"):
            layout_mode = "wide"
        merge_subs = str(data.get("merge_unselected_subs") or "prev")
        if merge_subs not in ("prev", "next", "drop"):
            merge_subs = "prev"
        crop_hardsub = bool(data.get("crop_hardsub", False))
        split_two_shot = bool(data.get("split_two_shot", False))
        refine_bubbles = bool(data.get("refine_bubbles", False))

        raw_sel = data.get("selected_indices")
        selected_indices = [int(x) for x in raw_sel] if isinstance(raw_sel, list) else None

        if target_pid == "__new__":
            lib = common.library()
            lib.mkdir(parents=True, exist_ok=True)
            pid = studio_project.unique_id(lib, title)
            proj_dir = lib / pid
            append_chapter = False
        else:
            proj_dir = common.project_dir(target_pid)
            append_chapter = True

        info = video_ingest.export_manga_studio_project(
            manifest=manifest,
            ingest_dir=d,
            project_dir=proj_dir,
            chapter=chapter,
            title=title,
            panels_per_page=panels_per_page,
            overwrite=False,
            layout_mode=layout_mode,
            selected_indices=selected_indices,
            merge_unselected_subs=merge_subs,
            crop_hardsub=crop_hardsub,
            style=style,
            reading=reading,
            append_chapter=append_chapter,
            split_two_shot=split_two_shot,
            refine_bubbles=refine_bubbles,
            llm_cfg=_llm_config() if layout_mode == "llm" else None,
        )
        studio_project.ensure_layout(proj_dir)
        proj_summary = studio_project.project_summary(proj_dir)

    if bool(data.get("auto_script", True)):
        try:
            from server.t2c_server import project_api as t2c_project_api
            from modules.t2c import workspace as t2c_workspace

            sb_data = t2c_workspace.read_storyboard(studio_project.open_project(proj_dir), chapter)
            board = sb_data.get("storyboard") if isinstance(sb_data, dict) else None
            if board and (board.get("pages") or []):
                md_text = t2c_project_api.storyboard_to_script_md(chapter, board)
                t2c_workspace.save_script(studio_project.open_project(proj_dir), chapter, md_text)
        except Exception:
            pass

    render_job = None
    if bool(data.get("auto_render_pages", True)):
        try:
            from server.t2c_server import tasks as t2c_tasks

            render_job = common.runner.start(
                t2c_tasks.pages_task,
                str(proj_dir),
                chapter,
                None,
                kind="pages",
                title="第 %d 章輸出頁面" % chapter,
            ).summary()
        except Exception:
            render_job = None

    return {"export": info, "project": proj_summary, "render_job": render_job}
