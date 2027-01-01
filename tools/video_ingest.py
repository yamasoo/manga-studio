#!/usr/bin/env python3
"""動畫影片轉漫畫前處理管線：區間切鏡關鍵幀 + 字幕對齊 + pHash 去重 + 16:9 主體對焦 → manifest.json / Manga Studio 專案。

設計原則（與 t2c 核心解耦，不強制依賴 PySceneDetect / yt-dlp / faster-whisper）：
- 切鏡頭偵測（--backend auto|scenedetect|ffmpeg）：
  優先使用 PySceneDetect（ContentDetector）；未安裝時自動退回 ffmpeg 場景切換濾鏡。
  支援 --start / --end 指定時間區間，避免整集 24 分鐘爆量處理。
- 代表幀挑選：
  每個鏡頭避開頭尾邊緣取樣多張候選幀；若裝有 OpenCV（cv2），依清晰度（Laplacian 方差）
  與亮度（避開全黑／全白淡出入）挑選最佳幀；否則取鏡頭中點。
- 字幕解析（純 Python）：
  支援 .srt、.ass / .ssa、.vtt；並可透過 ffprobe / ffmpeg 偵測與抽取 .mkv / .mp4 內封字幕軌。
  預設使用「最大時間重疊」把每句台詞只分配給最匹配的單一鏡頭，避免跨切點重複出現。
- 品質去重與 16:9 主體對焦：
  計算 64-bit dHash 感知雜湊進行重複幀預篩，並以人臉偵測 → 邊緣顯著性重心 → 中心三級策略
  計算 compose.py 原生支援的 focus [fx, fy] 與 zoom（可選裁切底部硬字幕），同時讓氣泡 anchor 自動避臉。
- 可選 --export-project：
  將 frames/ 與 manifest.json 直接匯出成 Manga Studio 相容的專案骨架
  （comic.json、project.yaml、create/storyboard/chNNN.json、picks/chNNN.json、renders/chNNN/），
  方便在現有 UI 中套用 stylize.py 線稿／網點濾鏡、compose.py 組版與 letter.py 嵌字。

用法（在 E:\\manga-studio 執行）：
    .venv\\Scripts\\python.exe tools\\video_ingest.py episode.mp4 --sub episode.ass --out build/ingest/ep01
    .venv\\Scripts\\python.exe tools\\video_ingest.py episode.mp4 --start 01:30 --end 05:00 --sub episode.srt --out build/ingest/ep01 --export-project projects/ep01 --layout-mode wide --title "第一話"
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# 內建 templates 名稱皆已對照 modules/t2c/data/pages.json
DEFAULT_TEMPLATES = {
    1: "1",
    2: "2h",
    3: "3a",
    4: "4a",
    5: "5a",
    6: "6a",
}

WIDE_TEMPLATES = {
    1: "1",
    2: "2h",
    3: "3h",
    4: "4w",
    5: "5a",
    6: "6a",
}

DEFAULT_ANCHORS = [
    [0.82, 0.14],
    [0.18, 0.16],
    [0.82, 0.66],
    [0.18, 0.68],
]

SRT_TIME_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)
VTT_TIME_RE = re.compile(
    r"^\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})"
)
ASS_TAG_RE = re.compile(r"\{[^}]*\}")
HTML_TAG_RE = re.compile(r"<[^>]+>")
FFMPEG_PTS_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
FFMPEG_DURATION_RE = re.compile(r"Duration:\s*(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)")

ProgressCallback = Callable[[str, int, int, str], None]
CheckpointCallback = Callable[[], None]

_STYLE_TO_PRESET = {
    "jp_bw": "mono",
    "jp_color": "color",
    "us_color": "american",
    "mono": "mono",
    "color": "color",
    "american": "american",
}


@dataclass
class SubtitleCue:
    index: int
    start_sec: float
    end_sec: float
    text: str
    speaker: str = ""
    style: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "start_sec": round(self.start_sec, 3),
            "end_sec": round(self.end_sec, 3),
            "text": self.text,
            "speaker": self.speaker,
            "style": self.style,
        }


@dataclass
class SceneRecord:
    index: int
    start_sec: float
    end_sec: float
    frame: str = ""
    frame_time_sec: float = 0.0
    sharpness: float | None = None
    luma: float | None = None
    subtitles: list[dict[str, Any]] | None = None
    dhash: str = ""
    dup_distance: int | None = None
    recommended: bool = True
    skip_reason: str = ""
    weight: float = 1.0
    focus: list[float] | None = None
    zoom: float = 1.0
    faces: list[list[float]] | None = None
    wide_required: bool = False
    focus_source: str = "center"

    def to_dict(self) -> dict[str, Any]:
        subs = self.subtitles or []
        return {
            "index": self.index,
            "start_sec": round(self.start_sec, 3),
            "end_sec": round(self.end_sec, 3),
            "duration_sec": round(max(0.0, self.end_sec - self.start_sec), 3),
            "frame": self.frame,
            "frame_time_sec": round(self.frame_time_sec, 3),
            "sharpness": None if self.sharpness is None else round(self.sharpness, 2),
            "luma": None if self.luma is None else round(self.luma, 2),
            "subtitles": subs,
            "text": "\n".join(s["text"] for s in subs if s.get("text")),
            "dhash": self.dhash,
            "dup_distance": self.dup_distance,
            "recommended": bool(self.recommended),
            "skip_reason": self.skip_reason,
            "weight": round(float(self.weight), 3),
            "focus": [round(float(v), 4) for v in (self.focus or [0.5, 0.5])],
            "zoom": round(float(self.zoom), 3),
            "faces": self.faces or [],
            "wide_required": bool(self.wide_required),
            "focus_source": self.focus_source,
        }


# ---------------------------------------------------------------------------
# 時間碼與環境能力偵測
# ---------------------------------------------------------------------------

def parse_timecode(value: str | float | int | None) -> float | None:
    """解析秒數或 HH:MM:SS / MM:SS 時間碼為浮點秒數；空值回傳 None。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    raw = str(value).strip()
    if not raw:
        return None
    if ":" not in raw:
        return max(0.0, float(raw))
    parts = raw.split(":")
    if len(parts) == 2:
        m, s = parts
        return max(0.0, int(m) * 60 + float(s))
    if len(parts) == 3:
        h, m, s = parts
        return max(0.0, int(h) * 3600 + int(m) * 60 + float(s))
    raise ValueError(f"無效的時間碼格式：{value!r}（請使用秒數、MM:SS 或 HH:MM:SS）")


def detect_capabilities() -> dict[str, Any]:
    """回報本機可用的動畫轉漫相關工具與選配套件狀態。"""
    def _has_mod(name: str) -> bool:
        try:
            __import__(name)
            return True
        except ImportError:
            return False

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    ytdlp_bin = shutil.which("yt-dlp")
    return {
        "ffmpeg": bool(ffmpeg),
        "ffprobe": bool(ffprobe),
        "cv2": _has_mod("cv2"),
        "scenedetect": _has_mod("scenedetect"),
        "yt_dlp": _has_mod("yt_dlp") or bool(ytdlp_bin),
        "faster_whisper": _has_mod("faster_whisper"),
        "pil": _has_mod("PIL"),
    }


# ---------------------------------------------------------------------------
# 字幕讀取與解析（純 Python）
# ---------------------------------------------------------------------------

def read_text_auto(path: Path) -> str:
    """嘗試以 UTF-8-SIG、UTF-8、CP950（繁中常見）與 Shift-JIS 讀取文字檔。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp950", "gb18030", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _hms_ms_to_sec(h: str | None, m: str, s: str, ms: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def _ass_time_to_sec(token: str) -> float:
    parts = token.strip().split(":")
    if len(parts) != 3:
        raise ValueError(f"無效的 ASS 時間戳：{token!r}")
    h = int(parts[0])
    m = int(parts[1])
    s = float(parts[2])
    return h * 3600 + m * 60 + s


_SOUND_TAG_RE = re.compile(
    r"[\u005b\uff3b]\s*(?:"
    r"音楽|拍手|笑い|笑|叫び声|ため息|咳払い|泣き声|うめき声|息をのむ音|歌|効果音|BGM|歓声|悲鳴|いびき|咳|すすり泣き"
    r"|音樂|掌聲|笑聲|嘆氣|尖叫|哭聲|咳嗽|音效|歌曲|歡呼"
    r"|music|applause|laughter|laughing|sighs?|gasps?|groans?|crying|singing|cheering|cough(?:s|ing)?|sound\s*effects?"
    r")\s*[\u005d\uff3d]",
    re.IGNORECASE,
)
_ONLY_MUSIC_NOTE_RE = re.compile(r"^[\s♪♫♬♩]+$")


def clean_srt_text(text: str) -> str:
    text = HTML_TAG_RE.sub("", text)
    text = _SOUND_TAG_RE.sub("", text)
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        ln = raw.strip()
        if not ln or _ONLY_MUSIC_NOTE_RE.match(ln):
            continue
        lines.append(ln)
    return "\n".join(lines).strip()


def dedup_overlapping_cues(cues: list[SubtitleCue]) -> list[SubtitleCue]:
    """清理 YouTube 自動字幕常見的滾動重疊時間軸與相鄰重複行。"""
    if not cues:
        return []
    cleaned: list[SubtitleCue] = []
    prev_lines: list[str] = []
    for cue in cues:
        cur_lines = [ln.strip() for ln in cue.text.split("\n") if ln.strip()]
        # 移除滾動字幕開頭與前一句末尾完全相同的重複行
        if prev_lines and cur_lines:
            if len(cur_lines) > 1 and cur_lines[0] == prev_lines[-1]:
                cur_lines = cur_lines[1:]
            elif cur_lines == prev_lines:
                # 與前一句完全相同：直接延長前一句結束時間並略過本句
                if cue.end_sec > cleaned[-1].end_sec:
                    cleaned[-1].end_sec = cue.end_sec
                continue
        text = "\n".join(cur_lines).strip()
        if not text:
            continue
        if cleaned and cleaned[-1].end_sec > cue.start_sec:
            cleaned[-1].end_sec = round(max(cleaned[-1].start_sec, cue.start_sec), 3)
        cleaned.append(
            SubtitleCue(
                index=len(cleaned) + 1,
                start_sec=cue.start_sec,
                end_sec=cue.end_sec,
                text=text,
                speaker=cue.speaker,
                style=cue.style,
            )
        )
        prev_lines = cur_lines
    return cleaned


def clean_ass_text(text: str) -> str:
    text = ASS_TAG_RE.sub("", text)
    text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    lines = [ln.strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln).strip()


def parse_srt(content: str) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
    next_idx = 1
    for block in blocks:
        lines = [ln for ln in block.splitlines() if ln.strip() != ""]
        if not lines:
            continue
        time_line_idx = -1
        match = None
        for i, ln in enumerate(lines[:3]):
            m = SRT_TIME_RE.match(ln)
            if m:
                time_line_idx = i
                match = m
                break
        if match is None:
            continue
        start = _hms_ms_to_sec(*match.groups()[:4])
        end = _hms_ms_to_sec(*match.groups()[4:])
        if end < start:
            end = start
        body = clean_srt_text("\n".join(lines[time_line_idx + 1:]))
        if not body:
            continue
        cues.append(SubtitleCue(index=next_idx, start_sec=start, end_sec=end, text=body))
        next_idx += 1
    return dedup_overlapping_cues(cues)


def parse_vtt(content: str) -> list[SubtitleCue]:
    """解析 WebVTT（.vtt，常見於 YouTube 與線上影音字幕）。"""
    cues: list[SubtitleCue] = []
    # 移除開頭 WEBVTT 標頭與 NOTE / STYLE 區塊
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
    next_idx = 1
    for block in blocks:
        lines = [ln for ln in block.splitlines() if ln.strip() != ""]
        if not lines:
            continue
        first = lines[0].strip().upper()
        if first.startswith("WEBVTT") or first.startswith("NOTE") or first.startswith("STYLE") or first.startswith("REGION"):
            continue
        time_line_idx = -1
        match = None
        for i, ln in enumerate(lines[:3]):
            m = VTT_TIME_RE.match(ln)
            if m:
                time_line_idx = i
                match = m
                break
        if match is None:
            continue
        g = match.groups()
        start = _hms_ms_to_sec(g[0], g[1], g[2], g[3])
        end = _hms_ms_to_sec(g[4], g[5], g[6], g[7])
        if end < start:
            end = start
        raw_body = "\n".join(lines[time_line_idx + 1:])
        speaker = ""
        v_match = re.match(r"^\s*<v\s+([^>]+)>", raw_body)
        if v_match:
            speaker = v_match.group(1).strip()
        body = clean_srt_text(raw_body)
        if not body:
            continue
        # YouTube 自動字幕常把前一句重複在滾動區，簡單去除相鄰完全相同行
        dedup_lines: list[str] = []
        for ln in body.split("\n"):
            if not dedup_lines or dedup_lines[-1] != ln:
                dedup_lines.append(ln)
        body = "\n".join(dedup_lines).strip()
        if not body:
            continue
        cues.append(SubtitleCue(index=next_idx, start_sec=start, end_sec=end, text=body, speaker=speaker))
        next_idx += 1
    return dedup_overlapping_cues(cues)


def parse_ass(content: str, skip_styles: set[str] | None = None) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    skip_norm = {s.strip().lower() for s in (skip_styles or set()) if s.strip()}
    in_events = False
    fields: list[str] = []
    next_idx = 1

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_events = line.lower() == "[events]"
            continue
        if not in_events:
            continue
        if line.lower().startswith("format:"):
            fields = [f.strip().lower() for f in line.split(":", 1)[1].split(",")]
            continue
        if not line.lower().startswith("dialogue:"):
            continue
        if not fields:
            fields = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"]
        payload = line.split(":", 1)[1].lstrip()
        # ASS 的 text 欄位可以包含逗號，所以最多切成 len(fields) - 1 次
        parts = payload.split(",", len(fields) - 1)
        if len(parts) < len(fields):
            continue
        row = dict(zip(fields, parts))
        style = row.get("style", "").strip()
        if style.lower() in skip_norm:
            continue
        text = clean_ass_text(row.get("text", ""))
        if not text:
            continue
        try:
            start = _ass_time_to_sec(row.get("start", "0:00:00.00"))
            end = _ass_time_to_sec(row.get("end", "0:00:00.00"))
        except ValueError:
            continue
        if end < start:
            end = start
        speaker = row.get("name", "").strip()
        cues.append(
            SubtitleCue(
                index=next_idx,
                start_sec=start,
                end_sec=end,
                text=text,
                speaker=speaker,
                style=style,
            )
        )
        next_idx += 1
    return cues


def load_subtitles(path: Path, skip_styles: set[str] | None = None) -> list[SubtitleCue]:
    suffix = path.suffix.lower()
    content = read_text_auto(path)
    if suffix == ".srt":
        return parse_srt(content)
    if suffix == ".vtt":
        return parse_vtt(content)
    if suffix in (".ass", ".ssa"):
        return parse_ass(content, skip_styles=skip_styles)
    raise ValueError(f"不支援的字幕格式：{path.suffix}（支援 .srt / .ass / .ssa / .vtt）")


# ---------------------------------------------------------------------------
# 時間軸對齊
# ---------------------------------------------------------------------------

def align_subtitles_to_scenes(
    scenes: list[tuple[float, float]],
    cues: list[SubtitleCue],
    min_overlap_sec: float = 0.05,
) -> list[list[dict[str, Any]]]:
    """依最大時間重疊將每句台詞只配給單一鏡頭，避免跨切點重複。"""
    assigned: list[list[dict[str, Any]]] = [[] for _ in scenes]
    if not scenes:
        return assigned
    for cue in cues:
        best_idx = -1
        best_overlap = 0.0
        for i, (s_start, s_end) in enumerate(scenes):
            overlap = min(s_end, cue.end_sec) - max(s_start, cue.start_sec)
            if overlap > best_overlap:
                best_overlap = overlap
                best_idx = i
        if best_idx >= 0 and best_overlap >= min_overlap_sec:
            assigned[best_idx].append(cue.to_dict())
    return assigned


def merge_short_scenes(
    scenes: list[tuple[float, float]],
    min_scene_sec: float = 0.6,
) -> list[tuple[float, float]]:
    """過濾／合併過短的閃幀鏡頭，保持時間軸連續且不出現碎切。"""
    if not scenes:
        return []
    merged: list[list[float]] = []
    for start, end in scenes:
        if end <= start:
            continue
        if not merged:
            merged.append([start, end])
            continue
        if (end - start) < min_scene_sec:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    if len(merged) >= 2 and (merged[0][1] - merged[0][0]) < min_scene_sec:
        merged[1][0] = merged[0][0]
        merged.pop(0)
    return [(s, e) for s, e in merged]


def split_long_scenes(
    scenes: list[tuple[float, float]],
    max_scene_sec: float = 0.0,
) -> list[tuple[float, float]]:
    """保底：超過 max_scene_sec 的長鏡頭等分成幾段（每段不超過 max_scene_sec）。
    真人／3D 影片常有偵測不到切點的長運鏡，否則整段只會留一張圖。max_scene_sec <= 0 代表不切。"""
    if max_scene_sec is None or max_scene_sec <= 0:
        return list(scenes)
    out: list[tuple[float, float]] = []
    for start, end in scenes:
        dur = end - start
        if dur <= max_scene_sec * 1.0001:
            out.append((start, end))
            continue
        parts = int(math.ceil(dur / max_scene_sec - 1e-9))
        step = dur / parts
        for i in range(parts):
            out.append((start + step * i, end if i == parts - 1 else start + step * (i + 1)))
    return out


def scene_density_warning(scene_count: int, duration_sec: float) -> str:
    """鏡頭數相對片長異常少時回傳提示文字，否則回傳空字串。"""
    if duration_sec >= 120.0 and scene_count > 0 and scene_count / (duration_sec / 60.0) < 1.0:
        return (
            "片長 %.0f 分鐘只切出 %d 個鏡頭，偵測門檻可能太高（真人／3D 影片常見）。"
            "建議把「影片類型」改成真人或 3D、調低場景閾值，或設定「最長鏡頭秒數」強制切分。"
            % (duration_sec / 60.0, scene_count)
        )
    return ""


# ---------------------------------------------------------------------------
# 影片資訊、內封字幕軌、切鏡頭偵測與代表幀擷取
# ---------------------------------------------------------------------------

def _ffmpeg_bin() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("找不到 ffmpeg，請先安裝並加入 PATH。")
    return exe


def probe_duration_sec(video_path: Path) -> float:
    """用 ffprobe（優先）或 ffmpeg 取得影片總秒數。"""
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        proc = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                return max(0.0, float(proc.stdout.strip()))
            except ValueError:
                pass
    proc = subprocess.run(
        [_ffmpeg_bin(), "-i", str(video_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    m = FFMPEG_DURATION_RE.search(proc.stderr or "")
    if not m:
        raise RuntimeError(f"無法讀取影片長度：{video_path}")
    h, mnt, sec = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(sec)


def probe_video_info(video_path: Path) -> dict[str, Any]:
    """用 ffprobe 探測影片片長、解析度與內封字幕軌清單。"""
    if not video_path.is_file():
        raise FileNotFoundError(f"找不到影片檔：{video_path}")
    info: dict[str, Any] = {
        "path": str(video_path),
        "name": video_path.name,
        "duration_sec": 0.0,
        "width": 0,
        "height": 0,
        "subtitle_tracks": [],
    }
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        proc = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration:stream=index,codec_type,codec_name,width,height:stream_tags=language,title",
                "-of", "json",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                data = json.loads(proc.stdout)
                fmt = data.get("format") or {}
                if fmt.get("duration"):
                    info["duration_sec"] = round(max(0.0, float(fmt["duration"])), 2)
                sub_order = 0
                for st in data.get("streams") or []:
                    ctype = st.get("codec_type")
                    if ctype == "video" and not info["width"]:
                        info["width"] = int(st.get("width") or 0)
                        info["height"] = int(st.get("height") or 0)
                    elif ctype == "subtitle":
                        codec = str(st.get("codec_name") or "")
                        tags = st.get("tags") or {}
                        # 僅列出可轉純文字的字幕軌（排除圖片字幕如 hdmv_pgs_subtitle / dvd_subtitle）
                        text_capable = codec.lower() not in ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle")
                        info["subtitle_tracks"].append({
                            "order": sub_order,
                            "stream_index": int(st.get("index", sub_order)),
                            "codec": codec,
                            "language": str(tags.get("language") or ""),
                            "title": str(tags.get("title") or ""),
                            "text_capable": text_capable,
                        })
                        sub_order += 1
            except (ValueError, KeyError):
                pass
    if info["duration_sec"] <= 0:
        info["duration_sec"] = round(probe_duration_sec(video_path), 2)
    return info


def extract_subtitle_track(video_path: Path, stream_index: int, out_path: Path) -> Path:
    """從影片（如 .mkv / .mp4）抽出指定 stream_index 的內封文字字幕。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        _ffmpeg_bin(), "-y",
        "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-map", f"0:{int(stream_index)}",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"無法抽出內封字幕軌 #{stream_index}：{proc.stderr[-300:]}")
    return out_path


def _clamp_time_range(
    duration: float,
    start_sec: float | None,
    end_sec: float | None,
) -> tuple[float, float]:
    s = 0.0 if start_sec is None else max(0.0, min(float(start_sec), duration))
    e = duration if end_sec is None else max(0.0, min(float(end_sec), duration))
    if e <= s:
        raise ValueError(f"無效的影片區間：起點 {s:.2f}s 必須小於終點 {e:.2f}s（片長 {duration:.2f}s）")
    return s, e


def detect_scenes_scenedetect(
    video_path: Path,
    threshold: float = 27.0,
    min_scene_sec: float = 0.6,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> list[tuple[float, float]]:
    from scenedetect import ContentDetector, detect  # type: ignore

    dur = probe_duration_sec(video_path)
    if dur <= 0:
        return []
    range_start, range_end = _clamp_time_range(dur, start_sec, end_sec)
    kwargs: dict[str, Any] = {}
    if start_sec is not None:
        kwargs["start_time"] = range_start
    if end_sec is not None:
        kwargs["end_time"] = range_end

    scene_list = detect(str(video_path), ContentDetector(threshold=threshold), **kwargs)
    scenes: list[tuple[float, float]] = []
    for start_tc, end_tc in scene_list:
        s = max(range_start, float(start_tc.get_seconds()))
        e = min(range_end, float(end_tc.get_seconds()))
        if e > s:
            scenes.append((s, e))
    if not scenes:
        scenes = [(range_start, range_end)]
    return merge_short_scenes(scenes, min_scene_sec=min_scene_sec)


def detect_scenes_ffmpeg(
    video_path: Path,
    scene_threshold: float = 0.30,
    min_scene_sec: float = 0.6,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> list[tuple[float, float]]:
    duration = probe_duration_sec(video_path)
    if duration <= 0:
        return []
    range_start, range_end = _clamp_time_range(duration, start_sec, end_sec)
    clip_dur = range_end - range_start

    cmd = [_ffmpeg_bin(), "-hide_banner"]
    if range_start > 0.0:
        cmd.extend(["-ss", f"{range_start:.3f}"])
    cmd.extend(["-i", str(video_path)])
    if end_sec is not None:
        cmd.extend(["-t", f"{clip_dur:.3f}"])
    cmd.extend([
        "-filter:v", f"select='gt(scene,{scene_threshold:.3f})',showinfo",
        "-an",
        "-f", "null",
        "-",
    ])
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 場景偵測失敗：{proc.stderr[-500:]}")
    cuts = sorted({
        range_start + float(m.group(1))
        for m in FFMPEG_PTS_RE.finditer(proc.stderr or "")
        if 0.0 < float(m.group(1)) < clip_dur
    })
    points = [range_start, *cuts, range_end]
    raw_scenes = [(points[i], points[i + 1]) for i in range(len(points) - 1) if points[i + 1] > points[i]]
    return merge_short_scenes(raw_scenes, min_scene_sec=min_scene_sec)


def detect_scenes(
    video_path: Path,
    backend: str = "auto",
    threshold: float = 27.0,
    ffmpeg_threshold: float = 0.30,
    min_scene_sec: float = 0.6,
    start_sec: float | None = None,
    end_sec: float | None = None,
    max_scene_sec: float = 0.0,
) -> tuple[list[tuple[float, float]], str]:
    scenes, used = _detect_scenes_raw(
        video_path, backend, threshold, ffmpeg_threshold, min_scene_sec, start_sec, end_sec,
    )
    return split_long_scenes(scenes, max_scene_sec), used


def _detect_scenes_raw(
    video_path: Path,
    backend: str = "auto",
    threshold: float = 27.0,
    ffmpeg_threshold: float = 0.30,
    min_scene_sec: float = 0.6,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> tuple[list[tuple[float, float]], str]:
    if backend in ("auto", "scenedetect"):
        try:
            import scenedetect  # noqa: F401
            return (
                detect_scenes_scenedetect(
                    video_path,
                    threshold=threshold,
                    min_scene_sec=min_scene_sec,
                    start_sec=start_sec,
                    end_sec=end_sec,
                ),
                "scenedetect",
            )
        except ImportError:
            if backend == "scenedetect":
                raise RuntimeError("已指定 --backend scenedetect，但環境未安裝 scenedetect（可改用 --backend ffmpeg 或 pip install scenedetect[opencv]）。")
    return (
        detect_scenes_ffmpeg(
            video_path,
            scene_threshold=ffmpeg_threshold,
            min_scene_sec=min_scene_sec,
            start_sec=start_sec,
            end_sec=end_sec,
        ),
        "ffmpeg",
    )


def _candidate_timestamps(start: float, end: float, count: int) -> list[float]:
    dur = end - start
    if dur <= 0.05 or count <= 1:
        return [start + dur * 0.5]
    # 避開頭尾各 15%，減少轉場殘影與眨眼幀
    lo = start + dur * 0.15
    hi = end - dur * 0.15
    if hi <= lo:
        return [start + dur * 0.5]
    step = (hi - lo) / (count - 1)
    return [lo + step * i for i in range(count)]


def _score_frame_cv2(frame_bgr: Any) -> tuple[float, float, float]:
    """回傳 (綜合分數, sharpness, luma)。"""
    import cv2  # type: ignore

    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    luma = float(gray.mean())
    # 懲罰過暗（黑屏淡入淡出）與過曝（白閃）
    penalty = 1.0
    if luma < 20.0:
        penalty = max(0.05, luma / 20.0)
    elif luma > 240.0:
        penalty = max(0.05, (255.0 - luma) / 15.0)
    return sharpness * penalty, sharpness, luma


def extract_best_frames(
    video_path: Path,
    scenes: list[tuple[float, float]],
    frames_dir: Path,
    samples_per_scene: int = 3,
    max_width: int = 0,
    progress: ProgressCallback | None = None,
    checkpoint: CheckpointCallback | None = None,
) -> list[tuple[str, float, float | None, float | None]]:
    """輸出每個鏡頭的代表幀 PNG，回傳 [(相對檔名, 幀時間, sharpness, luma), ...]。"""
    frames_dir.mkdir(parents=True, exist_ok=True)
    results: list[tuple[str, float, float | None, float | None]] = []
    total = len(scenes)

    use_cv2 = False
    cv2_mod = None
    try:
        import cv2  # type: ignore
        cv2_mod = cv2
        use_cv2 = True
    except ImportError:
        use_cv2 = False

    if use_cv2 and cv2_mod is not None:
        cap = cv2_mod.VideoCapture(str(video_path))
        if cap.isOpened():
            try:
                for idx, (s_start, s_end) in enumerate(scenes, 1):
                    if checkpoint:
                        checkpoint()
                    best_score = -1.0
                    best_frame = None
                    best_ts = s_start + (s_end - s_start) * 0.5
                    best_sharp: float | None = None
                    best_luma: float | None = None
                    for ts in _candidate_timestamps(s_start, s_end, samples_per_scene):
                        cap.set(cv2_mod.CAP_PROP_POS_MSEC, ts * 1000.0)
                        ok, frame = cap.read()
                        if not ok or frame is None:
                            continue
                        score, sharp, luma = _score_frame_cv2(frame)
                        if score > best_score:
                            best_score = score
                            best_frame = frame
                            best_ts = ts
                            best_sharp = sharp
                            best_luma = luma
                    if best_frame is None:
                        raise RuntimeError(f"無法用 OpenCV 讀取鏡頭 #{idx} ({s_start:.2f}s–{s_end:.2f}s)")
                    if max_width > 0 and best_frame.shape[1] > max_width:
                        h = int(round(best_frame.shape[0] * (max_width / best_frame.shape[1])))
                        best_frame = cv2_mod.resize(best_frame, (max_width, h), interpolation=cv2_mod.INTER_AREA)
                    fname = f"scene_{idx:04d}.png"
                    out_path = frames_dir / fname
                    # 支援含中文／空白的 Windows 路徑
                    ok_enc, buf = cv2_mod.imencode(".png", best_frame)
                    if not ok_enc:
                        raise RuntimeError(f"PNG 編碼失敗：{out_path}")
                    out_path.write_bytes(buf.tobytes())
                    results.append((f"frames/{fname}", best_ts, best_sharp, best_luma))
                    if progress:
                        progress("extract_frames", idx, total, f"擷取代表幀 {idx}/{total}")
                return results
            finally:
                cap.release()

    # Fallback：純 ffmpeg 截取每個鏡頭中點
    ffmpeg = _ffmpeg_bin()
    for idx, (s_start, s_end) in enumerate(scenes, 1):
        if checkpoint:
            checkpoint()
        ts = s_start + (s_end - s_start) * 0.5
        fname = f"scene_{idx:04d}.png"
        out_path = frames_dir / fname
        cmd = [
            ffmpeg, "-y",
            "-hide_banner", "-loglevel", "error",
            "-ss", f"{ts:.3f}",
            "-i", str(video_path),
            "-frames:v", "1",
        ]
        if max_width > 0:
            cmd.extend(["-vf", f"scale='min({max_width},iw)':-1"])
        cmd.append(str(out_path))
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError(f"ffmpeg 擷取鏡頭 #{idx} 失敗：{proc.stderr[-300:]}")
        results.append((f"frames/{fname}", ts, None, None))
        if progress:
            progress("extract_frames", idx, total, f"擷取代表幀 {idx}/{total}")
    return results


# ---------------------------------------------------------------------------
# 感知雜湊（dHash）去重、智慧預篩與 16:9 主體對焦／氣泡避臉
# ---------------------------------------------------------------------------

def compute_dhash(img_path: Path) -> str:
    """以純 Pillow 計算 64-bit dHash（16 位十六進位字串），供相鄰鏡頭去重用。"""
    try:
        from PIL import Image
    except ImportError:
        return ""
    if not img_path.is_file():
        return ""
    try:
        with Image.open(img_path) as im:
            gray = im.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
            px = gray.tobytes()
    except OSError:
        return ""
    bits = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if px[base + col] > px[base + col + 1] else 0)
    return f"{bits:016x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    if not h1 or not h2 or len(h1) != len(h2):
        return 64
    return bin(int(h1, 16) ^ int(h2, 16)).count("1")


_FACE_CASCADE_CACHE: Any = False
_FACE_CASCADE_KIND = ""


def _load_face_cascade() -> Any:
    """載入輕量動漫／人臉偵測器（優先 models/lbpcascade_animeface.xml，其次 OpenCV 內建人臉模型）。"""
    global _FACE_CASCADE_CACHE, _FACE_CASCADE_KIND
    if _FACE_CASCADE_CACHE is not False:
        return _FACE_CASCADE_CACHE
    try:
        import cv2  # type: ignore
    except ImportError:
        _FACE_CASCADE_CACHE = None
        return None
    root = Path(__file__).resolve().parent.parent
    candidates = [
        root / "models" / "lbpcascade_animeface.xml",
        root / "models" / "cascades" / "lbpcascade_animeface.xml",
    ]
    data_dir = getattr(cv2, "data", None)
    if data_dir and getattr(data_dir, "haarcascades", None):
        hc = Path(data_dir.haarcascades)
        candidates.append(hc / "haarcascade_frontalface_alt2.xml")
        candidates.append(hc / "haarcascade_frontalface_default.xml")
    for p in candidates:
        if p.is_file():
            cas = cv2.CascadeClassifier(str(p))
            if not cas.empty():
                _FACE_CASCADE_CACHE = cas
                _FACE_CASCADE_KIND = "anime" if "animeface" in p.name else "opencv"
                return cas
    _FACE_CASCADE_CACHE = None
    return None


def _faces_from_detector(detector: Any, img_path: Path) -> list[list[float]]:
    """外掛偵測器（例如 YOLO 動漫臉框）→ 比例框 [x0, y0, x1, y1] 清單。detector.detect(路徑) → [{"box", "score"}]。"""
    out: list[list[float]] = []
    for f in detector.detect(img_path) or []:
        box = f.get("box") if isinstance(f, dict) else f
        if box and len(box) == 4:
            out.append([round(float(v), 4) for v in box])
    return out


def cascade_kind() -> str | None:
    """目前 cascade 是哪一種："anime"（動漫專用）、"opencv"（內建真人臉）、None（不可用）。"""
    cas = _load_face_cascade()
    if cas is None:
        return None
    return "anime" if _FACE_CASCADE_KIND == "anime" else "opencv"


def analyze_frame_focus(img_path: Path, crop_hardsub: bool = False, detector: Any = None) -> dict[str, Any]:
    """三級主體偵測，計算 16:9 畫面的裁切對焦點 focus [fx, fy]、zoom 與人臉區塊 faces。

    detector：None＝OpenCV cascade（舊行為）；False 或 "off"＝不做臉部偵測；
    其他物件＝有 detect(路徑) 的外掛偵測器（YOLO），該張偵測失敗時退回 cascade。"""
    default_fx, default_fy = 0.5, (0.40 if crop_hardsub else 0.5)
    default_zoom = 1.16 if crop_hardsub else 1.0
    result: dict[str, Any] = {
        "focus": [default_fx, default_fy],
        "zoom": default_zoom,
        "faces": [],
        "wide_required": False,
        "focus_source": "center",
    }
    if not img_path.is_file():
        return result

    # 第 1 級：OpenCV 輕量人臉偵測
    faces_norm: list[list[float]] = []
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore

        raw = np.fromfile(str(img_path), dtype=np.uint8)
        bgr = cv2.imdecode(raw, cv2.IMREAD_COLOR)
        if bgr is not None and bgr.size > 0:
            h, w = bgr.shape[:2]
            use_cascade = detector is None
            if detector is not None and detector is not False and detector != "off":
                try:
                    faces_norm = _faces_from_detector(detector, img_path)
                except Exception:
                    use_cascade = True
            cas = _load_face_cascade() if use_cascade else None
            if cas is not None:
                scale = min(1.0, 640.0 / max(1, w))
                small = cv2.resize(bgr, (int(w * scale), int(h * scale))) if scale < 1.0 else bgr
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                gray = cv2.equalizeHist(gray)
                sh, sw = gray.shape[:2]
                min_sz = max(24, int(min(sh, sw) * 0.06))
                raw_faces = cas.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(min_sz, min_sz))
                for (fx, fy, fw, fh) in raw_faces:
                    faces_norm.append([
                        round(fx / sw, 4),
                        round(fy / sh, 4),
                        round((fx + fw) / sw, 4),
                        round((fy + fh) / sh, 4),
                    ])
            if faces_norm:
                # 依面積由大到小排序，最多保留 4 張臉
                faces_norm.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
                faces_norm = faces_norm[:4]
                result["faces"] = faces_norm
                result["focus_source"] = "face"
                if len(faces_norm) == 1:
                    b = faces_norm[0]
                    cx = (b[0] + b[2]) * 0.5
                    cy = min(0.85, (b[1] + b[3]) * 0.5 + 0.04)
                    result["focus"] = [round(cx, 4), round(cy, 4)]
                else:
                    xs = [(b[0] + b[2]) * 0.5 for b in faces_norm[:2]]
                    ys = [(b[1] + b[3]) * 0.5 for b in faces_norm[:2]]
                    if abs(xs[0] - xs[1]) >= 0.40:
                        result["wide_required"] = True
                    result["focus"] = [round(sum(xs) / len(xs), 4), round(sum(ys) / len(ys), 4)]
            else:
                # 第 2 級：邊緣顯著性重心（避開底部硬字幕區）
                small = cv2.resize(bgr, (160, max(48, int(160 * h / max(1, w)))))
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
                gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
                mag = cv2.magnitude(gx, gy)
                sh, sw = mag.shape[:2]
                y_end = int(sh * (0.82 if crop_hardsub else 0.94))
                y_start = int(sh * 0.06)
                x_start = int(sw * 0.05)
                x_end = int(sw * 0.95)
                roi = mag[y_start:y_end, x_start:x_end]
                total_w = float(roi.sum())
                if total_w > 1e-3:
                    ys_grid, xs_grid = np.mgrid[y_start:y_end, x_start:x_end]
                    cx = float((roi * xs_grid).sum() / total_w) / sw
                    cy = float((roi * ys_grid).sum() / total_w) / sh
                    # 溫和拉向畫面中心，避免被角落雜訊拉太偏
                    cx = 0.7 * cx + 0.3 * 0.5
                    cy = 0.7 * cy + 0.3 * (0.42 if crop_hardsub else 0.5)
                    result["focus"] = [round(max(0.15, min(0.85, cx)), 4), round(max(0.15, min(0.85, cy)), 4)]
                    result["focus_source"] = "saliency"
    except Exception:
        pass

    if crop_hardsub:
        result["zoom"] = max(1.16, float(result["zoom"]))
        result["focus"][1] = round(min(float(result["focus"][1]), 0.42), 4)
    return result


def pick_bubble_anchor(
    slot_idx: int,
    faces: list[list[float]] | None = None,
    focus: list[float] | None = None,
) -> list[float]:
    """挑選與人臉重疊風險最小的對白氣泡 anchor；無偵測結果時退回預設四角。"""
    if not faces:
        return DEFAULT_ANCHORS[slot_idx % len(DEFAULT_ANCHORS)]
    candidates = [
        [0.82, 0.14],
        [0.18, 0.16],
        [0.82, 0.72],
        [0.18, 0.72],
    ]
    # 依距所有臉部中心的最小距離排序，最遠者最不易遮臉
    scored: list[tuple[float, int, list[float]]] = []
    for i, cand in enumerate(candidates):
        ax, ay = cand
        min_dist = 999.0
        for b in faces:
            fx = (b[0] + b[2]) * 0.5
            fy = (b[1] + b[3]) * 0.5
            d = math.hypot(ax - fx, ay - fy)
            if d < min_dist:
                min_dist = d
        # 微小偏好上方氣泡（閱讀自然）
        top_bonus = 0.05 if ay < 0.3 else 0.0
        scored.append((min_dist + top_bonus, -i, cand))
    scored.sort(reverse=True)
    return scored[slot_idx % len(scored)][2]


def score_and_prefilter_scenes(
    records: list[dict[str, Any]],
    ingest_dir: Path | None = None,
    dup_threshold: int = 8,
    min_luma: float = 18.0,
    max_luma: float = 242.0,
    min_duration_sec: float = 0.65,
) -> None:
    """原地更新每個鏡頭的 dHash、去重距離、推薦狀態（recommended/skip_reason）與視覺權重。"""
    prev_kept_hash = ""
    for rec in records:
        if not rec.get("dhash") and ingest_dir is not None and rec.get("frame"):
            rec["dhash"] = compute_dhash(ingest_dir / rec["frame"])

        cur_hash = rec.get("dhash") or ""
        dist = hamming_distance_hex(prev_kept_hash, cur_hash) if (prev_kept_hash and cur_hash) else None
        rec["dup_distance"] = dist

        luma = rec.get("luma")
        dur = float(rec.get("duration_sec") or max(0.0, float(rec.get("end_sec", 0)) - float(rec.get("start_sec", 0))))
        subs = rec.get("subtitles") or []
        text_len = sum(len(str(s.get("text") or "")) for s in subs)
        sharp = float(rec.get("sharpness") or 0.0)

        skip_reason = ""
        if luma is not None and luma < min_luma:
            skip_reason = "dark"
        elif luma is not None and luma > max_luma:
            skip_reason = "bright"
        elif dist is not None and dist <= dup_threshold and text_len == 0:
            skip_reason = "duplicate"
        elif dur < min_duration_sec and text_len == 0:
            skip_reason = "short"

        rec["recommended"] = not bool(skip_reason)
        rec["skip_reason"] = skip_reason
        if rec["recommended"] and cur_hash:
            prev_kept_hash = cur_hash

        # 視覺與敘事權重：有台詞與情緒符號權重高，清晰度與畫面變化度加分
        text_all = " ".join(str(s.get("text") or "") for s in subs)
        emotion_bonus = 0.8 if any(ch in text_all for ch in ("！", "!", "？", "?")) else 0.0
        sub_score = min(3.0, text_len / 12.0) + (1.2 if subs else 0.0) + emotion_bonus
        change_score = min(1.5, (dist or 20) / 16.0)
        sharp_score = min(1.0, math.log1p(max(0.0, sharp)) / 7.0) if sharp > 0 else 0.4
        penalty = 0.25 if skip_reason else 1.0
        rec["weight"] = round((1.0 + sub_score + change_score + sharp_score) * penalty, 3)


def select_top_scenes(scenes: list[dict[str, Any]], target_panels: int) -> list[int]:
    """依權重自動挑選前 target_panels 個鏡頭，並保持原始時間順序回傳 index 清單。"""
    if not scenes:
        return []
    n = max(1, min(len(scenes), int(target_panels)))
    ranked = sorted(scenes, key=lambda s: (float(s.get("weight", 1.0)), len(s.get("subtitles") or [])), reverse=True)
    chosen = {int(s["index"]) for s in ranked[:n]}
    return [int(s["index"]) for s in scenes if int(s["index"]) in chosen]


def apply_scene_selection(
    scenes: list[dict[str, Any]],
    selected_indices: list[int] | None = None,
    merge_unselected_subs: str = "prev",
) -> list[dict[str, Any]]:
    """依使用者勾選過濾鏡頭；支援「刪鏡不掉詞」（merge_unselected_subs: prev | next | drop）。"""
    if not scenes:
        return []
    if selected_indices is None:
        return [dict(s, subtitles=[dict(x) for x in (s.get("subtitles") or [])]) for s in scenes]
    sel_set = {int(i) for i in selected_indices}
    if not sel_set:
        return []

    kept: list[dict[str, Any]] = []
    pending_for_next: list[dict[str, Any]] = []

    for sc in scenes:
        idx = int(sc.get("index", 0))
        subs = [dict(x) for x in (sc.get("subtitles") or [])]
        if idx in sel_set:
            copied = dict(sc)
            copied["subtitles"] = pending_for_next + subs
            pending_for_next = []
            kept.append(copied)
        else:
            if not subs or merge_unselected_subs == "drop":
                continue
            if merge_unselected_subs == "prev":
                if kept:
                    kept[-1]["subtitles"].extend(subs)
                else:
                    pending_for_next.extend(subs)
            elif merge_unselected_subs == "next":
                pending_for_next.extend(subs)

    if pending_for_next and kept:
        kept[-1]["subtitles"].extend(pending_for_next)
    return kept


# ---------------------------------------------------------------------------
# M3：雙人一鏡拆兩格、氣泡類型與拆句、LLM 智慧排頁、硬字幕底部 OCR
# ---------------------------------------------------------------------------

_VALID_BUBBLE_KINDS = ("speech", "thought", "narration", "shout")
_SPLIT_PUNCTS = ("。", "！", "？", "…", "，", "、", "!", "?", ",", "\n")


def _infer_bubble_kind(text: str) -> tuple[str, str]:
    t = str(text or "").strip()
    if not t:
        return "speech", ""
    if (t.startswith("（") and t.endswith("）")) or (t.startswith("(") and t.endswith(")")):
        inner = t[1:-1].strip()
        if inner:
            return "thought", inner
    if t.startswith("【") and t.endswith("】"):
        inner = t[1:-1].strip()
        if inner:
            return "narration", inner
    if t.startswith("旁白：") or t.startswith("旁白:"):
        inner = t.split("：", 1)[-1].split(":", 1)[-1].strip()
        return "narration", inner or t
    if any(mark in t for mark in ("！", "!", "？！", "!?")):
        return "shout", t
    return "speech", t


def _split_long_line(text: str, max_chars: int = 28) -> list[str]:
    t = str(text or "").strip()
    if len(t) <= max_chars:
        return [t] if t else []
    mid = len(t) // 2
    best_pos = -1
    best_dist = len(t)
    for i, ch in enumerate(t):
        if i < 4 or i > len(t) - 4:
            continue
        if ch in _SPLIT_PUNCTS:
            d = abs(i - mid)
            if d < best_dist:
                best_dist = d
                best_pos = i
    if best_pos > 0:
        left = t[: best_pos + (0 if t[best_pos] == "\n" else 1)].strip()
        right = t[best_pos + 1 :].strip()
        if left and right:
            return [left, right]
    return [t]


def refine_bubbles_rule_based(
    subtitles: list[dict[str, Any]],
    max_chars: int = 28,
) -> list[dict[str, Any]]:
    """依標點與語氣自動拆分過長台詞並標記氣泡種類（speech / thought / narration / shout）。"""
    refined: list[dict[str, Any]] = []
    for sub in subtitles or []:
        raw_text = str(sub.get("text") or "").strip()
        if not raw_text:
            continue
        speaker = str(sub.get("speaker") or "").strip()
        kind, clean_text = _infer_bubble_kind(raw_text)
        explicit_kind = str(sub.get("kind") or "").strip().lower()
        if explicit_kind in _VALID_BUBBLE_KINDS:
            kind = explicit_kind
        for part in _split_long_line(clean_text, max_chars=max_chars):
            entry: dict[str, Any] = {"kind": kind, "text": part}
            if speaker:
                entry["speaker"] = speaker
            refined.append(entry)
    return refined


def expand_two_shot_scenes(
    scenes: list[dict[str, Any]],
    reading: str = "rtl",
) -> list[dict[str, Any]]:
    """將雙人遠景（wide_required 且偵測到 >=2 張人臉）自動一鏡拆兩格，共用原圖並各自特寫對焦。"""
    expanded: list[dict[str, Any]] = []
    rtl = str(reading or "rtl").lower() != "ltr"
    for sc in scenes:
        faces = sc.get("faces") or []
        if sc.get("wide_required") and len(faces) >= 2:
            pair = sorted(faces[:2], key=lambda b: (b[0] + b[2]) * 0.5, reverse=rtl)
            subs = [dict(x) for x in (sc.get("subtitles") or [])]
            if len(subs) >= 2:
                mid = (len(subs) + 1) // 2
                sub_halves = [subs[:mid], subs[mid:]]
            elif len(subs) == 1:
                sub_halves = [subs, []]
            else:
                sub_halves = [[], []]
            base_zoom = max(1.38, float(sc.get("zoom") or 1.0))
            for part_idx, (face, part_subs) in enumerate(zip(pair, sub_halves), 1):
                cx = max(0.1, min(0.9, (face[0] + face[2]) * 0.5))
                cy = max(0.1, min(0.85, (face[1] + face[3]) * 0.5 + 0.04))
                c = dict(sc)
                c["focus"] = [round(cx, 4), round(cy, 4)]
                c["zoom"] = round(base_zoom, 3)
                c["faces"] = [face]
                c["wide_required"] = False
                c["split_part"] = part_idx
                c["subtitles"] = part_subs
                expanded.append(c)
        else:
            expanded.append(sc)
    return expanded


def _load_pages_templates() -> dict[str, dict[str, Any]]:
    pages_json = Path(__file__).resolve().parent.parent / "modules" / "t2c" / "data" / "pages.json"
    if not pages_json.is_file():
        return {}
    try:
        data = json.loads(pages_json.read_text(encoding="utf-8"))
        return data.get("templates") or {}
    except Exception:
        return {}


def arrange_pages_with_llm(
    scenes: list[dict[str, Any]],
    cfg: dict[str, Any] | None,
    panels_per_page: int = 4,
    should_stop: Callable[[], bool] | None = None,
) -> tuple[list[dict[str, Any]] | None, str]:
    """呼叫 t2c/llm.py 進行智慧排頁、模板選擇與氣泡拆分／類型標記。失敗時回傳 (None, reason)。"""
    if not scenes or not cfg:
        return None, "未提供 LLM 設定"
    try:
        from modules.t2c import llm as t2c_llm
        prov = t2c_llm.find_provider(cfg, stage="storyboard")
    except Exception as exc:
        return None, str(exc)

    templates = _load_pages_templates()
    tpl_brief = []
    for tid, tdef in templates.items():
        pcnt = len(tdef.get("panels") or [])
        if 1 <= pcnt <= max(1, min(5, panels_per_page)):
            tpl_brief.append({
                "id": tid,
                "panels": pcnt,
                "mood": tdef.get("mood", "any"),
                "turn": tdef.get("turn", ""),
            })

    scene_brief = []
    for slot, sc in enumerate(scenes):
        scene_brief.append({
            "slot": slot,
            "duration_sec": sc.get("duration_sec", 0),
            "wide": bool(sc.get("wide_required")),
            "focus": sc.get("focus_source", "center"),
            "weight": sc.get("weight", 1.0),
            "lines": [
                {"text": str(s.get("text") or ""), "speaker": str(s.get("speaker") or "")}
                for s in (sc.get("subtitles") or [])
                if str(s.get("text") or "").strip()
            ],
        })

    sys_prompt = (
        "你是專業漫畫分鏡編輯。請將動畫截圖鏡頭編排成漫畫頁，嚴格只回傳 JSON，不要加任何說明文字。\n"
        "規則：\n"
        "1. 只能使用輸入的 slot 編號（每個 slot 恰好出現一次，保持原時間順序），不可編造原片沒有的畫面。\n"
        "2. 每頁 2 至 %d 格（最後一頁可少於 2 格），優先選擇與格數一致且符合情緒／16:9 寬格的 template id（例如 2h、3h、3a、3b、4w、4e）。\n"
        "3. 可將過長的一句動畫台詞拆成 2 個氣泡，並為每個氣泡標記 kind（speech / thought / narration / shout）。\n"
        '輸出格式：{"pages":[{"template":"3h","items":[{"slot":0,"bubbles":[{"kind":"speech","text":"...","speaker":""}]}]}]}'
        % max(2, min(5, panels_per_page))
    )
    user_payload = json.dumps(
        {"templates": tpl_brief, "scenes": scene_brief},
        ensure_ascii=False,
    )

    try:
        data, _reply = t2c_llm.chat_json(
            prov,
            [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_payload},
            ],
            should_stop=should_stop,
        )
    except Exception as exc:
        return None, str(exc)

    raw_pages = data.get("pages") if isinstance(data, dict) else None
    if not isinstance(raw_pages, list) or not raw_pages:
        return None, "LLM 未回傳有效的 pages 陣列"

    used: set[int] = set()
    validated_pages: list[dict[str, Any]] = []
    for pg in raw_pages:
        if not isinstance(pg, dict):
            continue
        items_out: list[dict[str, Any]] = []
        for it in pg.get("items") or []:
            if not isinstance(it, dict):
                continue
            try:
                slot = int(it.get("slot"))
            except (TypeError, ValueError):
                continue
            if slot < 0 or slot >= len(scenes) or slot in used:
                continue
            used.add(slot)
            sc_copy = dict(scenes[slot])
            raw_bubs = it.get("bubbles")
            if isinstance(raw_bubs, list):
                cleaned_bubs = []
                for b in raw_bubs:
                    if not isinstance(b, dict):
                        continue
                    txt = str(b.get("text") or "").strip()
                    if not txt:
                        continue
                    kind = str(b.get("kind") or "speech").strip().lower()
                    if kind not in _VALID_BUBBLE_KINDS:
                        kind = "speech"
                    entry: dict[str, Any] = {"kind": kind, "text": txt}
                    spk = str(b.get("speaker") or "").strip()
                    if spk:
                        entry["speaker"] = spk
                    cleaned_bubs.append(entry)
                if cleaned_bubs or not (sc_copy.get("subtitles") or []):
                    sc_copy["subtitles"] = cleaned_bubs
            items_out.append(sc_copy)
        if not items_out:
            continue
        tpl = str(pg.get("template") or "").strip()
        tdef = templates.get(tpl)
        if not tdef or len(tdef.get("panels") or []) != len(items_out):
            tpl = _pick_page_template(items_out, "smart")
        validated_pages.append({"template": tpl, "items": items_out})

    # 補齊任何被 LLM 遺漏的鏡頭，確保不掉格
    missing = [scenes[i] for i in range(len(scenes)) if i not in used]
    if missing:
        for chunk in _partition_scenes_smart(missing, max(1, min(6, panels_per_page))):
            validated_pages.append({
                "template": _pick_page_template(chunk, "smart"),
                "items": chunk,
            })

    if not validated_pages:
        return None, "LLM 排頁結果為空"
    return validated_pages, ""


def extract_hardsub_ocr(
    records: list[dict[str, Any]],
    ingest_dir: Path,
    cfg: dict[str, Any] | None,
    bottom_ratio: float = 0.20,
    progress: ProgressCallback | None = None,
    checkpoint: CheckpointCallback | None = None,
    skip_blank: bool = False,
    dedup_strips: bool = False,
) -> list[SubtitleCue]:
    """掃描每個鏡頭畫面底部區域，透過 t2c/vision.py（Qwen3-VL / Gemini）辨識硬字幕。
    可透過 skip_blank / dedup_strips 跳過純色畫面與重複底部條帶，並對雲端 API 使用小批量併發（3 執行緒）加速。"""
    import base64
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import io
    from PIL import Image, ImageStat

    if not cfg:
        raise RuntimeError("未提供設定，無法執行硬字幕 Vision OCR。")
    from modules.t2c import llm as t2c_llm
    from modules.t2c import vision as t2c_vision

    prov, reason = t2c_vision.provider(cfg)
    if prov is None:
        raise RuntimeError(reason or "尚未設定看圖模型（stage_providers.qa），無法執行硬字幕 OCR。")

    total = len(records)
    # 雲端 API 用 3 執行緒小併發；本機（localhost / 127.0.0.1）或無 base_url 維持單線避免塞爆本機模型或干擾 mock 測試
    base_url = str(prov.get("base_url") or "").lower()
    is_local = any(h in base_url for h in ("127.0.0.1", "localhost", "0.0.0.0", "::1"))
    workers = 1 if (is_local or not base_url) else 3

    def _strip_sig(gray_img: Image.Image) -> list[int]:
        tiny = gray_img.resize((32, 8), Image.Resampling.BILINEAR)
        return list(tiny.getdata())

    def _sig_close(a: list[int] | None, b: list[int]) -> bool:
        if not a or len(a) != len(b):
            return False
        diff = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
        return diff < 2.5

    # 依參數決定是否先快速預篩純色／極低對比畫面與連續幾乎相同的底部條帶
    jobs: list[tuple[int, str]] = []  # (record index, b64 jpeg)
    reuse_of: dict[int, int] = {}     # record index -> previous record index
    prev_sig: list[int] | None = None
    prev_job_idx: int | None = None

    for idx, rec in enumerate(records):
        if checkpoint:
            checkpoint()
        frame_rel = rec.get("frame") or ""
        if not frame_rel:
            continue
        frame_path = ingest_dir / frame_rel
        if not frame_path.is_file():
            continue
        with Image.open(frame_path) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            y0 = max(0, int(round(h * (1.0 - max(0.08, min(0.4, bottom_ratio))))))
            strip = rgb.crop((0, y0, w, h))
            sig: list[int] | None = None
            if skip_blank or dedup_strips:
                gray = strip.convert("L")
                # 純色或極暗淡出畫面不可能有清晰硬字幕，直接略過
                if skip_blank and ImageStat.Stat(gray).stddev[0] < 6.0:
                    prev_sig = None
                    prev_job_idx = None
                    continue
                if dedup_strips:
                    sig = _strip_sig(gray)
                    if prev_job_idx is not None and _sig_close(prev_sig, sig):
                        reuse_of[idx] = prev_job_idx
                        continue
            if strip.width > 960:
                nh = max(16, int(round(strip.height * (960.0 / strip.width))))
                strip = strip.resize((960, nh), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            strip.save(buf, format="JPEG", quality=88)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            jobs.append((idx, b64))
            prev_sig = sig
            prev_job_idx = idx if dedup_strips else None

    def _call_one(b64: str) -> str:
        messages = [
            {
                "role": "system",
                "content": "You read hardcoded anime subtitles from a cropped bottom image strip. Answer with JSON only: {\"text\": \"...\"}. If no subtitle text is visible, return {\"text\": \"\"}.",
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Transcribe only the subtitle text visible in this strip. Preserve original language. Output JSON {\"text\": \"...\"}."},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            },
        ]
        try:
            data, _reply = t2c_llm.chat_json(prov, messages)
            return str((data or {}).get("text") or "").strip() if isinstance(data, dict) else ""
        except Exception:
            return ""

    results: dict[int, str] = {}
    done_jobs = 0
    total_jobs = len(jobs)
    if workers > 1 and total_jobs > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_call_one, b64): idx for idx, b64 in jobs}
            for fut in as_completed(futs):
                if checkpoint:
                    checkpoint()
                idx = futs[fut]
                results[idx] = fut.result()
                done_jobs += 1
                if progress:
                    progress("hardsub_ocr", done_jobs, total_jobs, f"硬字幕 OCR 辨識 {done_jobs}/{total_jobs}")
    else:
        for idx, b64 in jobs:
            if checkpoint:
                checkpoint()
            results[idx] = _call_one(b64)
            done_jobs += 1
            if progress:
                progress("hardsub_ocr", done_jobs, total_jobs, f"硬字幕 OCR 辨識 {done_jobs}/{total_jobs}")

    cues: list[SubtitleCue] = []
    prev_text = ""
    next_idx = 1
    for idx, rec in enumerate(records):
        src_idx = reuse_of.get(idx, idx)
        txt = results.get(src_idx, "")
        if txt and txt != prev_text:
            cues.append(
                SubtitleCue(
                    index=next_idx,
                    start_sec=float(rec.get("start_sec", 0.0)),
                    end_sec=float(rec.get("end_sec", 0.0)),
                    text=txt,
                )
            )
            next_idx += 1
            prev_text = txt
        elif not txt:
            prev_text = ""

    return cues


# ---------------------------------------------------------------------------
# 匯出 Manga Studio 專案骨架
# ---------------------------------------------------------------------------

def _pick_page_template(chunk: list[dict[str, Any]], layout_mode: str, page_idx: int = 0) -> str:
    n = len(chunk)
    if layout_mode == "wide":
        return WIDE_TEMPLATES.get(n, "4w")
    if layout_mode == "smart":
        weights = [float(c.get("weight", 1.0)) for c in chunk]
        wide_count = sum(1 for c in chunk if c.get("wide_required"))
        if n == 1:
            return "1"
        if n == 2:
            if weights[0] >= weights[1] * 1.35:
                return "2hb"
            if wide_count == 0 and page_idx % 3 == 1:
                return "2v"
            return "2h"
        if n == 3:
            if wide_count >= 2:
                return "3h"
            if weights[0] >= max(weights[1:]) * 1.25:
                return "3a"
            if weights[2] >= max(weights[:2]) * 1.25:
                return "3b"
            if wide_count == 0:
                return ("3a", "3b", "3t")[page_idx % 3]
            return "3h"
        if n == 4:
            if wide_count >= 2:
                return "4w"
            return ("4e", "4a", "4c", "4ab")[page_idx % 4]
        if n == 5:
            return ("5a", "5b", "5c")[page_idx % 3]
        if n == 6:
            return ("6a", "6ab", "6b")[page_idx % 3]
        return "6a"
    return DEFAULT_TEMPLATES.get(n, "4a")


def _partition_scenes_smart(scenes: list[dict[str, Any]], max_per_page: int) -> list[list[dict[str, Any]]]:
    """依鏡頭權重動態切頁（優先 3–max_per_page 格，高權重鏡頭給予較寬鬆版面）。"""
    if not scenes:
        return []
    weights = [float(sc.get("weight", 1.5)) for sc in scenes]
    avg_w = sum(weights) / max(1, len(weights))
    # 依平均權重動態調整每頁預算，避免鏡頭權重偏高時永遠被切成 2 格
    limit = max(max_per_page * 2.4, avg_w * max(2.2, max_per_page - 0.15))
    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    budget = 0.0
    for sc, w in zip(scenes, weights):
        if cur and (
            len(cur) >= max_per_page
            or (len(cur) >= 3 and budget + w > limit)
            or (len(cur) >= 2 and w >= avg_w * 1.65 and budget + w > limit)
        ):
            chunks.append(cur)
            cur = []
            budget = 0.0
        cur.append(sc)
        budget += w
    if cur:
        if len(cur) == 1 and chunks and len(chunks[-1]) < max_per_page:
            chunks[-1].extend(cur)
        else:
            chunks.append(cur)
    return chunks


def build_storyboard_and_picks(
    manifest: dict[str, Any],
    chapter: int = 1,
    title: str = "",
    panels_per_page: int = 4,
    layout_mode: str = "classic",
    selected_indices: list[int] | None = None,
    merge_unselected_subs: str = "prev",
    crop_hardsub: bool = False,
    split_two_shot: bool = False,
    refine_bubbles: bool = False,
    reading: str = "rtl",
    llm_cfg: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """將 manifest 轉成相容於 Manga Studio 的 storyboard/chNNN.json 與 picks/chNNN.json。"""
    per_page = max(1, min(6, panels_per_page))
    raw_scenes = manifest.get("scenes") or []
    scenes = apply_scene_selection(
        raw_scenes,
        selected_indices=selected_indices,
        merge_unselected_subs=merge_unselected_subs,
    )
    if split_two_shot:
        scenes = expand_two_shot_scenes(scenes, reading=reading)

    pages: list[dict[str, Any]] = []
    picks: dict[str, dict[str, Any]] = {}
    llm_note = ""

    planned_pages: list[dict[str, Any]] = []
    if not scenes:
        planned_pages = []
    elif layout_mode == "llm":
        llm_pages, reason = arrange_pages_with_llm(scenes, cfg=llm_cfg, panels_per_page=per_page)
        if llm_pages is not None:
            planned_pages = llm_pages
        else:
            llm_note = reason
            for p_i, chunk in enumerate(_partition_scenes_smart(scenes, per_page)):
                planned_pages.append({"template": _pick_page_template(chunk, "smart", page_idx=p_i), "items": chunk})
    elif layout_mode == "smart":
        for p_i, chunk in enumerate(_partition_scenes_smart(scenes, per_page)):
            planned_pages.append({"template": _pick_page_template(chunk, "smart", page_idx=p_i), "items": chunk})
    else:
        total_pages = math.ceil(len(scenes) / per_page)
        for i in range(total_pages):
            chunk = scenes[i * per_page : (i + 1) * per_page]
            planned_pages.append({"template": _pick_page_template(chunk, layout_mode, page_idx=i), "items": chunk})

    for p_idx, pg_plan in enumerate(planned_pages):
        tpl = pg_plan["template"]
        chunk = pg_plan["items"]
        panels: list[dict[str, Any]] = []
        for slot, sc in enumerate(chunk, 1):
            pid = f"p{p_idx + 1:03d}_k{slot}"
            faces = sc.get("faces") or []
            focus = list(sc.get("focus") or [0.5, 0.5])
            zoom = float(sc.get("zoom") or 1.0)
            if crop_hardsub:
                zoom = max(zoom, 1.16)
                focus = [focus[0], min(float(focus[1]), 0.42)]

            raw_subs = sc.get("subtitles") or []
            if refine_bubbles and layout_mode != "llm":
                raw_subs = refine_bubbles_rule_based(raw_subs)

            bubbles = []
            for b_i, sub in enumerate(raw_subs):
                anchor = pick_bubble_anchor(b_i, faces=faces, focus=focus)
                b_kind = str(sub.get("kind") or "speech").strip().lower()
                if b_kind not in _VALID_BUBBLE_KINDS:
                    b_kind = "speech"
                bubble: dict[str, Any] = {
                    "kind": b_kind,
                    "text": sub.get("text", ""),
                    "anchor": anchor,
                }
                if sub.get("speaker"):
                    bubble["speaker"] = sub["speaker"]
                bubbles.append(bubble)

            panels.append({
                "slot": slot,
                "id": pid,
                "shot": "closeup" if sc.get("split_part") else "medium",
                "angle": "eye",
                "scene": f"Anime frame {sc.get('index')} ({sc.get('start_sec')}s–{sc.get('end_sec')}s)",
                "characters": [],
                "bubbles": bubbles,
                "source_scene": {
                    "index": sc.get("index"),
                    "start_sec": sc.get("start_sec"),
                    "end_sec": sc.get("end_sec"),
                    "frame_time_sec": sc.get("frame_time_sec"),
                    **({"split_part": sc["split_part"]} if sc.get("split_part") else {}),
                },
            })
            frame_rel = sc.get("frame") or ""
            if frame_rel:
                picks[pid] = {
                    "image": f"{pid}_s0.png",
                    "focus": [round(float(focus[0]), 4), round(float(focus[1]), 4)],
                    "zoom": round(float(zoom), 3),
                }
        pages.append({
            "page": p_idx + 1,
            "template": tpl,
            "panels": panels,
        })

    storyboard: dict[str, Any] = {
        "version": 1,
        "chapter": chapter,
        "title": title or manifest.get("title") or f"第 {chapter} 話",
        "pages": pages,
    }
    if llm_note:
        storyboard["llm_fallback_reason"] = llm_note
    picks_doc = {
        "version": 1,
        "chapter": chapter,
        "picks": picks,
    }
    return storyboard, picks_doc


def export_manga_studio_project(
    manifest: dict[str, Any],
    ingest_dir: Path,
    project_dir: Path,
    chapter: int = 1,
    title: str = "",
    panels_per_page: int = 4,
    overwrite: bool = False,
    layout_mode: str = "classic",
    selected_indices: list[int] | None = None,
    merge_unselected_subs: str = "prev",
    crop_hardsub: bool = False,
    style: str = "jp_bw",
    reading: str = "rtl",
    append_chapter: bool = False,
    split_two_shot: bool = False,
    refine_bubbles: bool = False,
    llm_cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """建立或寫入 Manga Studio 專案骨架，保留素材包唯讀副本並相容 t2c compose/letter 路徑。"""
    if project_dir.exists() and not overwrite and not append_chapter and any(project_dir.iterdir()):
        raise RuntimeError(f"目的地專案資料夾不是空的：{project_dir}（若要覆寫請加 --overwrite）")
    ch_tag = f"ch{chapter:03d}"
    renders_create_dir = project_dir / "create" / "renders" / ch_tag
    renders_root_dir = project_dir / "renders" / ch_tag
    sb_dir = project_dir / "create" / "storyboard"
    picks_create_dir = project_dir / "create" / "picks"
    picks_root_dir = project_dir / "picks"
    src_dir = project_dir / "source"
    for d in (
        renders_create_dir,
        renders_root_dir,
        sb_dir,
        picks_create_dir,
        picks_root_dir,
        src_dir,
        project_dir / "create" / "composed",
        project_dir / "create" / "build",
        project_dir / "bible" / "characters",
        project_dir / "bible" / "locations",
    ):
        d.mkdir(parents=True, exist_ok=True)

    storyboard, picks_doc = build_storyboard_and_picks(
        manifest,
        chapter=chapter,
        title=title,
        panels_per_page=panels_per_page,
        layout_mode=layout_mode,
        selected_indices=selected_indices,
        merge_unselected_subs=merge_unselected_subs,
        crop_hardsub=crop_hardsub,
        split_two_shot=split_two_shot,
        refine_bubbles=refine_bubbles,
        reading=reading,
        llm_cfg=llm_cfg,
    )

    # 複製關鍵幀到 create/renders/chNNN/ 與 renders/chNNN/（相容 compose.py 與既有測試）
    scenes_by_idx = {int(s["index"]): s for s in manifest.get("scenes") or []}
    copied = 0
    for page in storyboard["pages"]:
        for panel in page["panels"]:
            sc_meta = panel.get("source_scene") or {}
            sc = scenes_by_idx.get(int(sc_meta.get("index", 0)))
            if not sc or not sc.get("frame"):
                continue
            src_img = ingest_dir / sc["frame"]
            if src_img.is_file():
                fname = f"{panel['id']}_s0.png"
                shutil.copy2(src_img, renders_create_dir / fname)
                shutil.copy2(src_img, renders_root_dir / fname)
                copied += 1

    sb_json = json.dumps(storyboard, ensure_ascii=False, indent=2) + "\n"
    picks_json = json.dumps(picks_doc, ensure_ascii=False, indent=2) + "\n"
    (sb_dir / f"{ch_tag}.json").write_text(sb_json, encoding="utf-8")
    (picks_create_dir / f"{ch_tag}.json").write_text(picks_json, encoding="utf-8")
    (picks_root_dir / f"{ch_tag}.json").write_text(picks_json, encoding="utf-8")

    manifest_src = ingest_dir / "manifest.json"
    if manifest_src.is_file():
        shutil.copy2(manifest_src, src_dir / f"{ch_tag}_manifest.json")

    comic_json = project_dir / "comic.json"
    if not comic_json.is_file() or (overwrite and not append_chapter):
        meta = {
            "version": 1,
            "id": project_dir.name,
            "title": storyboard["title"],
            "kind": "novel",
            "reading": "ltr" if str(reading).lower() == "ltr" else "rtl",
            "style": style or "jp_bw",
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": {
                "kind": "video_ingest",
                "video": manifest.get("video", ""),
                "subtitle": manifest.get("subtitle", ""),
            },
        }
        comic_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    proj_yaml = project_dir / "project.yaml"
    if not proj_yaml.is_file() or (overwrite and not append_chapter):
        preset = _STYLE_TO_PRESET.get(str(style or "jp_bw"), "mono")
        yaml_lines = [
            f"title: {json.dumps(storyboard['title'], ensure_ascii=False)}",
            f"style_preset: {preset}",
            f"reading: {'ltr' if str(reading).lower() == 'ltr' else 'rtl'}",
        ]
        proj_yaml.write_text("\n".join(yaml_lines) + "\n", encoding="utf-8")

    return {
        "project_dir": str(project_dir),
        "chapter": chapter,
        "pages": len(storyboard["pages"]),
        "panels": sum(len(p["panels"]) for p in storyboard["pages"]),
        "copied_frames": copied,
        "layout_mode": layout_mode,
        "llm_fallback_reason": storyboard.get("llm_fallback_reason", ""),
    }


# ---------------------------------------------------------------------------
# M2：線上影音（yt-dlp）與無字幕語音辨識（faster-whisper）
# ---------------------------------------------------------------------------

def format_srt_timestamp(sec: float) -> str:
    ms_total = max(0, int(round(float(sec) * 1000.0)))
    h, rem = divmod(ms_total, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(cues: list[SubtitleCue], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    blocks = []
    for idx, cue in enumerate(cues, 1):
        blocks.append(
            f"{idx}\n{format_srt_timestamp(cue.start_sec)} --> {format_srt_timestamp(cue.end_sec)}\n{cue.text}\n"
        )
    path.write_text("\n".join(blocks), encoding="utf-8")
    return path


def _yt_dlp_cmd() -> list[str]:
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except ImportError:
        raise RuntimeError("尚未安裝 yt-dlp，請先執行 pip install yt-dlp 後再使用線上網址匯入。")


def _format_ytdlp_section(start_sec: float | None, end_sec: float | None) -> str:
    def _fmt(sec: float) -> str:
        s = max(0.0, float(sec))
        h = int(s // 3600)
        m = int((s % 3600) // 60)
        rem = s % 60
        if h > 0:
            return f"{h:02d}:{m:02d}:{rem:06.3f}".rstrip("0").rstrip(".")
        return f"{m:02d}:{rem:06.3f}".rstrip("0").rstrip(".")

    s_tok = _fmt(start_sec) if start_sec is not None else "00:00"
    e_tok = _fmt(end_sec) if end_sec is not None else "inf"
    return f"*{s_tok}-{e_tok}"


_PREFERRED_SUB_LANGS = ("zh-Hant", "zh-TW", "zh-HK", "zh-Hans", "zh-CN", "zh", "ja", "en")


def _sort_sub_entries(raw_map: dict[str, Any], auto: bool) -> list[dict[str, Any]]:
    if not isinstance(raw_map, dict):
        return []
    pref_rank = {k.lower(): i for i, k in enumerate(_PREFERRED_SUB_LANGS)}
    entries = []
    for lang, fmts in raw_map.items():
        if not lang or lang.lower() == "live_chat":
            continue
        name = lang
        if isinstance(fmts, list) and fmts and isinstance(fmts[0], dict) and fmts[0].get("name"):
            name = f"{lang} ({fmts[0]['name']})"
        entries.append({
            "lang": lang,
            "label": name,
            "auto": auto,
            "_rank": pref_rank.get(lang.lower(), 999),
        })
    entries.sort(key=lambda x: (x["_rank"], x["lang"]))
    return [{"lang": e["lang"], "label": e["label"], "auto": e["auto"]} for e in entries[:40]]


def probe_url_info(url: str) -> dict[str, Any]:
    """用 yt-dlp 探測線上影片資訊（標題、片長、可用字幕語系與 Chapters），不下載影片。"""
    clean_url = str(url or "").strip()
    if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
        raise ValueError("請輸入有效的 http:// 或 https:// 影片網址")
    cmd = [
        *_yt_dlp_cmd(),
        "--dump-single-json",
        "--no-download",
        "--no-playlist",
        "--no-warnings",
        clean_url,
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"yt-dlp 解析網址失敗：{(proc.stderr or proc.stdout)[-400:]}")
    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"yt-dlp 回傳非 JSON 格式：{exc}")

    chapters = []
    for ch in info.get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        s = float(ch.get("start_time") or 0.0)
        e = float(ch.get("end_time") or s)
        if e > s:
            chapters.append({
                "title": str(ch.get("title") or ""),
                "start_sec": round(s, 2),
                "end_sec": round(e, 2),
            })

    return {
        "url": clean_url,
        "id": str(info.get("id") or ""),
        "title": str(info.get("title") or ""),
        "uploader": str(info.get("uploader") or info.get("channel") or ""),
        "duration_sec": round(max(0.0, float(info.get("duration") or 0.0)), 2),
        "thumbnail": str(info.get("thumbnail") or ""),
        "subtitles": _sort_sub_entries(info.get("subtitles") or {}, auto=False),
        "automatic_captions": _sort_sub_entries(info.get("automatic_captions") or {}, auto=True),
        "chapters": chapters,
    }


_YTDLP_PCT_RE = re.compile(r"\[download\]\s+([0-9]+(?:\.[0-9]+)?)%")


def _run_ytdlp_with_progress(
    cmd: list[str],
    *,
    progress: ProgressCallback | None = None,
    checkpoint: CheckpointCallback | None = None,
    label: str = "下載中",
) -> tuple[int, str]:
    """以 Popen 逐行讀取 yt-dlp 輸出，即時回報百分比進度到任務面板。"""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    tail: list[str] = []
    last_pct = -1
    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if checkpoint:
                checkpoint()
            line = raw_line.strip()
            if not line:
                continue
            tail.append(line)
            if len(tail) > 60:
                tail.pop(0)
            m = _YTDLP_PCT_RE.search(line)
            if m and progress:
                pct = max(0, min(99, int(float(m.group(1)))))
                if pct != last_pct:
                    last_pct = pct
                    progress("download_url", pct, 100, f"{label}：{line[:120]}")
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
        raise
    rc = proc.wait()
    return rc, "\n".join(tail)


def _trim_video_local(
    src: Path,
    dst: Path,
    start_sec: float | None,
    end_sec: float | None,
) -> Path:
    """用本機 ffmpeg 裁切影片區間（優先 stream copy，失敗才重編碼）。"""
    ff = _ffmpeg_bin()
    common_args: list[str] = [ff, "-y"]
    if start_sec is not None and start_sec > 0:
        common_args.extend(["-ss", f"{float(start_sec):.3f}"])
    common_args.extend(["-i", str(src)])
    if end_sec is not None:
        if start_sec is not None and start_sec > 0:
            dur = max(0.1, float(end_sec) - float(start_sec))
            common_args.extend(["-t", f"{dur:.3f}"])
        else:
            common_args.extend(["-to", f"{float(end_sec):.3f}"])

    copy_cmd = [*common_args, "-c", "copy", "-avoid_negative_ts", "make_zero", str(dst)]
    proc = subprocess.run(copy_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 0:
        return dst

    enc_cmd = [*common_args, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", str(dst)]
    proc2 = subprocess.run(enc_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if proc2.returncode != 0 or not dst.is_file() or dst.stat().st_size == 0:
        raise RuntimeError(f"本機 ffmpeg 裁切失敗：{(proc2.stderr or proc2.stdout)[-400:]}")
    return dst


def download_url_clip(
    url: str,
    out_dir: Path,
    start_sec: float | None = None,
    end_sec: float | None = None,
    sub_lang: str = "",
    sub_auto: bool = False,
    max_height: int = 1080,
    progress: ProgressCallback | None = None,
    checkpoint: CheckpointCallback | None = None,
) -> tuple[Path, Path | None]:
    """用 yt-dlp 下載線上影片（支援片段區間與字幕）並快取於 out_dir。回傳 (video_path, sub_path)。"""
    clean_url = str(url or "").strip()
    if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
        raise ValueError("請輸入有效的 http:// 或 https:// 影片網址")
    if checkpoint:
        checkpoint()

    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path = out_dir / "source_meta.json"
    req_sig = {
        "url": clean_url,
        "start_sec": start_sec,
        "end_sec": end_sec,
        "sub_lang": sub_lang,
        "sub_auto": bool(sub_auto),
        "max_height": int(max_height),
    }
    if meta_path.is_file():
        try:
            cached = json.loads(meta_path.read_text(encoding="utf-8"))
            if cached.get("request") == req_sig:
                v_cached = Path(cached.get("video_path") or "")
                s_cached = Path(cached["sub_path"]) if cached.get("sub_path") else None
                if v_cached.is_file() and (s_cached is None or s_cached.is_file()):
                    if progress:
                        progress("download_url", 100, 100, "命中下載快取，略過重複下載")
                    return v_cached, s_cached
        except Exception:
            pass

    if progress:
        progress("download_url", 0, 100, "正在下載線上影片與字幕…")

    h_lim = max(360, int(max_height or 1080))
    has_section = start_sec is not None or end_sec is not None
    full_cmd = [
        *_yt_dlp_cmd(),
        "-f", f"bv*[height<={h_lim}][ext=mp4]+ba[ext=m4a]/b[height<={h_lim}]/best",
        "--merge-output-format", "mp4",
        "--no-playlist",
        "--no-warnings",
        "--newline",
        "-o", str(out_dir / "video.%(ext)s"),
    ]
    section_cmd = list(full_cmd)
    if has_section:
        section_cmd.extend(["--download-sections", _format_ytdlp_section(start_sec, end_sec), "--force-keyframes-at-cuts"])

    def _with_subs(base: list[str]) -> list[str]:
        if not sub_lang:
            return [*base, clean_url]
        return [
            *base,
            "--write-auto-subs" if sub_auto else "--write-subs",
            "--sub-langs", sub_lang,
            "--sub-format", "vtt/srt/best",
            "--sleep-subtitles", "2",
            clean_url,
        ]

    used_full_fallback = False
    rc, output_tail = _run_ytdlp_with_progress(
        _with_subs(section_cmd),
        progress=progress,
        checkpoint=checkpoint,
        label="下載線上影片",
    )

    if rc != 0 and sub_lang:
        low_err = output_tail.lower()
        if "subtitle" in low_err or "429" in low_err or "too many requests" in low_err:
            if progress:
                progress("download_url", 0, 100, f"字幕（{sub_lang}）被限流或無法取得，改為僅下載影片…")
            rc, output_tail = _run_ytdlp_with_progress(
                [*section_cmd, clean_url],
                progress=progress,
                checkpoint=checkpoint,
                label="下載影片（略過字幕）",
            )

    if rc != 0 and has_section:
        low_err = output_tail.lower()
        if "403" in low_err or "forbidden" in low_err:
            if progress:
                progress("download_url", 0, 100, "遠端片段裁切遇 403，改為完整下載後本機裁切…")
            rc, output_tail = _run_ytdlp_with_progress(
                [*full_cmd, clean_url],
                progress=progress,
                checkpoint=checkpoint,
                label="完整下載影片",
            )
            used_full_fallback = rc == 0

    if rc != 0:
        raise RuntimeError(f"yt-dlp 下載失敗：{output_tail[-400:]}")

    video_exts = (".mp4", ".mkv", ".webm", ".mov")
    sub_exts = (".vtt", ".srt", ".ass", ".ssa")
    video_files = sorted(
        (p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() in video_exts),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if not video_files:
        raise RuntimeError("yt-dlp 完成但找不到下載的影片檔案")
    video_path = video_files[0]

    if used_full_fallback and has_section:
        if progress:
            progress("download_url", 99, 100, "正在使用本機 ffmpeg 裁切指定區間…")
        trimmed = out_dir / "video_trimmed.mp4"
        video_path = _trim_video_local(video_path, trimmed, start_sec, end_sec)

    sub_files = sorted(
        (p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() in sub_exts),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    sub_path = sub_files[0] if sub_files else None

    meta_path.write_text(
        json.dumps(
            {
                "request": req_sig,
                "video_path": str(video_path),
                "sub_path": str(sub_path) if sub_path else "",
                "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if progress:
        progress("download_url", 100, 100, f"下載完成：{video_path.name}")
    return video_path, sub_path


def download_url_subtitles(
    url: str,
    out_dir: Path,
    sub_lang: str,
    sub_auto: bool = False,
    cookies_from_browser: str = "",
) -> Path:
    """純粹下載線上影片字幕（--skip-download），優先轉存成 .srt。"""
    clean_url = str(url or "").strip()
    if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
        raise ValueError("請輸入有效的 http:// 或 https:// 影片網址")
    lang = str(sub_lang or "").strip()
    if not lang:
        raise ValueError("請指定字幕語系（sub_lang）")

    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        *_yt_dlp_cmd(),
        "--skip-download",
        "--no-playlist",
        "--no-warnings",
        "--write-auto-subs" if sub_auto else "--write-subs",
        "--sub-langs", lang,
        "--sub-format", "srt/vtt/best",
        "--convert-subs", "srt",
        "--sleep-subtitles", "2",
        "-o", str(out_dir / "subtitle.%(ext)s"),
    ]
    browser = str(cookies_from_browser or "").strip().lower()
    if browser:
        cmd.extend(["--cookies-from-browser", browser])
    cmd.append(clean_url)

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp 純抓字幕失敗：{(proc.stderr or proc.stdout)[-400:]}")

    sub_exts = (".srt", ".vtt", ".ass", ".ssa")
    sub_files = sorted(
        (p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() in sub_exts),
        key=lambda p: (0 if p.suffix.lower() == ".srt" else 1, -p.stat().st_mtime),
    )
    if not sub_files:
        raise RuntimeError("yt-dlp 執行完成，但未找到下載的字幕檔案（請確認該語系可用或稍後重試）")
    return sub_files[0]


def transcribe_audio_faster_whisper(
    video_path: Path,
    out_srt_path: Path,
    model_size: str = "small",
    language: str | None = None,
    device: str = "auto",
    start_sec: float | None = None,
    end_sec: float | None = None,
    progress: ProgressCallback | None = None,
    checkpoint: CheckpointCallback | None = None,
) -> Path:
    """使用可選套件 faster-whisper 對影片（或指定區間）語音辨識並輸出標準 .srt 字幕檔。"""
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError:
        raise RuntimeError("尚未安裝 faster-whisper，請先執行 pip install faster-whisper 後再啟用語音辨識。")

    if checkpoint:
        checkpoint()
    if progress:
        progress("asr", 0, 1, "正在抽取音訊軌進行語音辨識…")

    out_srt_path.parent.mkdir(parents=True, exist_ok=True)
    wav_path = out_srt_path.with_suffix(".asr.wav")
    offset_sec = max(0.0, float(start_sec or 0.0))

    cmd = [_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error"]
    if start_sec is not None and float(start_sec) > 0.0:
        cmd.extend(["-ss", f"{float(start_sec):.3f}"])
    cmd.extend(["-i", str(video_path)])
    if end_sec is not None:
        clip_dur = float(end_sec) - offset_sec
        if clip_dur > 0:
            cmd.extend(["-t", f"{clip_dur:.3f}"])
    cmd.extend(["-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(wav_path)])

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        if proc.returncode != 0 or not wav_path.is_file():
            raise RuntimeError(f"抽取音訊失敗（影片可能沒有音軌）：{proc.stderr[-300:]}")
        if checkpoint:
            checkpoint()
        if progress:
            progress("asr", 0, 1, f"載入 faster-whisper 模型（{model_size}）…")

        compute_type = "int8" if device == "cpu" else "default"
        model = WhisperModel(model_size or "small", device=device or "auto", compute_type=compute_type)
        lang_arg = (language or "").strip() or None
        segments, _info = model.transcribe(str(wav_path), language=lang_arg, vad_filter=True)

        cues: list[SubtitleCue] = []
        for idx, seg in enumerate(segments, 1):
            if checkpoint:
                checkpoint()
            txt = str(getattr(seg, "text", "") or "").strip()
            if not txt:
                continue
            s = offset_sec + max(0.0, float(getattr(seg, "start", 0.0)))
            e = offset_sec + max(float(getattr(seg, "start", 0.0)), float(getattr(seg, "end", 0.0)))
            cues.append(SubtitleCue(index=idx, start_sec=s, end_sec=e, text=txt))
            if progress and idx % 5 == 0:
                progress("asr", idx, idx + 1, f"語音辨識中（已辨識 {idx} 句）…")

        write_srt(cues, out_srt_path)
        if progress:
            progress("asr", 1, 1, f"語音辨識完成，共 {len(cues)} 句台詞")
        return out_srt_path
    finally:
        try:
            if wav_path.is_file():
                wav_path.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 主流程與 CLI
# ---------------------------------------------------------------------------

def _clamp_crop_pct(value: Any) -> float:
    try:
        v = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(35.0, v))


def _crop_frame_edges(
    img_path: Path,
    crop_top_pct: float = 0.0,
    crop_bottom_pct: float = 0.0,
    crop_left_pct: float = 0.0,
    crop_right_pct: float = 0.0,
) -> bool:
    """依四邊百分比安全裁切幀圖（避開台標與硬字幕），原檔覆寫。"""
    top = _clamp_crop_pct(crop_top_pct)
    bottom = _clamp_crop_pct(crop_bottom_pct)
    left = _clamp_crop_pct(crop_left_pct)
    right = _clamp_crop_pct(crop_right_pct)
    if top <= 0.0 and bottom <= 0.0 and left <= 0.0 and right <= 0.0:
        return False
    if not img_path.is_file():
        return False
    try:
        from PIL import Image

        with Image.open(img_path) as im:
            w, h = im.size
            x0 = int(round(w * left / 100.0))
            y0 = int(round(h * top / 100.0))
            x1 = int(round(w * (1.0 - right / 100.0)))
            y1 = int(round(h * (1.0 - bottom / 100.0)))
            if x1 - x0 < 16 or y1 - y0 < 16:
                return False
            cropped = im.crop((x0, y0, x1, y1))
            fmt = im.format or ("JPEG" if img_path.suffix.lower() in (".jpg", ".jpeg") else "PNG")
            save_kw = {"quality": 92} if fmt == "JPEG" else {}
            cropped.save(img_path, format=fmt, **save_kw)
        return True
    except Exception:
        return False


def run_ingest(
    video_path: Path,
    out_dir: Path,
    sub_path: Path | None = None,
    backend: str = "auto",
    threshold: float = 27.0,
    ffmpeg_threshold: float = 0.30,
    min_scene_sec: float = 0.6,
    samples_per_scene: int = 3,
    max_width: int = 0,
    skip_styles: set[str] | None = None,
    min_overlap_sec: float = 0.05,
    manifest_only: bool = False,
    title: str = "",
    start_sec: float | None = None,
    end_sec: float | None = None,
    sub_stream_index: int | None = None,
    max_scene_sec: float = 0.0,
    analyze_focus: bool = True,
    face_detector: Any = None,
    face_detector_label: str = "cascade",
    crop_hardsub: bool = False,
    crop_top_pct: float = 0.0,
    crop_bottom_pct: float = 0.0,
    crop_left_pct: float = 0.0,
    crop_right_pct: float = 0.0,
    dup_threshold: int = 8,
    use_asr: bool = False,
    asr_model: str = "small",
    asr_language: str | None = None,
    asr_device: str = "auto",
    use_hardsub_ocr: bool = False,
    vision_cfg: dict[str, Any] | None = None,
    sub_time_offset_sec: float = 0.0,
    progress: ProgressCallback | None = None,
    checkpoint: CheckpointCallback | None = None,
) -> dict[str, Any]:
    if not video_path.is_file():
        raise FileNotFoundError(f"找不到影片檔：{video_path}")
    if sub_path is not None and not sub_path.is_file():
        raise FileNotFoundError(f"找不到字幕檔：{sub_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    if checkpoint:
        checkpoint()

    # 若指定內封字幕軌且未提供外掛字幕，先抽出字幕檔到輸出資料夾
    effective_sub = sub_path
    sub_source = "external" if sub_path is not None else ""
    if effective_sub is None and sub_stream_index is not None:
        if progress:
            progress("extract_sub", 0, 1, f"抽取內封字幕軌 #{sub_stream_index}…")
        effective_sub = extract_subtitle_track(
            video_path, sub_stream_index, out_dir / f"embedded_sub_{sub_stream_index}.srt"
        )
        sub_source = f"embedded:{sub_stream_index}"
    elif effective_sub is None and use_asr:
        effective_sub = transcribe_audio_faster_whisper(
            video_path,
            out_dir / "asr_sub.srt",
            model_size=asr_model,
            language=asr_language,
            device=asr_device,
            start_sec=start_sec,
            end_sec=end_sec,
            progress=progress,
            checkpoint=checkpoint,
        )
        sub_source = f"asr:{asr_model}"

    if progress:
        progress("detect_scenes", 0, 1, "偵測鏡頭切換…")
    raw_scenes, used_backend = detect_scenes(
        video_path,
        backend=backend,
        threshold=threshold,
        ffmpeg_threshold=ffmpeg_threshold,
        min_scene_sec=min_scene_sec,
        start_sec=start_sec,
        end_sec=end_sec,
        max_scene_sec=max_scene_sec,
    )
    if checkpoint:
        checkpoint()
    if progress:
        progress("detect_scenes", 1, 1, f"偵測完成，共 {len(raw_scenes)} 個鏡頭（{used_backend}）")

    cues: list[SubtitleCue] = []
    if effective_sub is not None:
        cues = load_subtitles(effective_sub, skip_styles=skip_styles)
        if sub_time_offset_sec != 0.0:
            shifted: list[SubtitleCue] = []
            for c in cues:
                ns = c.start_sec + sub_time_offset_sec
                ne = c.end_sec + sub_time_offset_sec
                if ne <= 0.0:
                    continue
                shifted.append(
                    SubtitleCue(
                        index=c.index,
                        start_sec=max(0.0, ns),
                        end_sec=max(0.0, ne),
                        text=c.text,
                        speaker=c.speaker,
                        style=c.style,
                    )
                )
            cues = shifted

    aligned = align_subtitles_to_scenes(raw_scenes, cues, min_overlap_sec=min_overlap_sec)

    extracted: list[tuple[str, float, float | None, float | None]] = []
    if not manifest_only:
        extracted = extract_best_frames(
            video_path,
            raw_scenes,
            out_dir / "frames",
            samples_per_scene=samples_per_scene,
            max_width=max_width,
            progress=progress,
            checkpoint=checkpoint,
        )

    records: list[dict[str, Any]] = []
    total = len(raw_scenes)
    for idx, (s_start, s_end) in enumerate(raw_scenes, 1):
        if checkpoint:
            checkpoint()
        if not manifest_only:
            frame_rel, frame_ts, sharp, luma = extracted[idx - 1]
        else:
            frame_rel, frame_ts, sharp, luma = "", s_start + (s_end - s_start) * 0.5, None, None
        rec = SceneRecord(
            index=idx,
            start_sec=s_start,
            end_sec=s_end,
            frame=frame_rel,
            frame_time_sec=frame_ts,
            sharpness=sharp,
            luma=luma,
            subtitles=aligned[idx - 1],
            dhash="",
            focus=None,
            zoom=1.0,
            faces=None,
            wide_required=False,
            focus_source="center",
        )
        records.append(rec.to_dict())

    # 先用「未裁切原圖」執行底部硬字幕 Vision OCR，避免四邊安全裁切先把字幕切掉
    did_hardsub_ocr = False
    if effective_sub is None and use_hardsub_ocr and not manifest_only and records:
        ocr_cues = extract_hardsub_ocr(
            records,
            out_dir,
            cfg=vision_cfg,
            progress=progress,
            checkpoint=checkpoint,
            skip_blank=True,
            dedup_strips=True,
        )
        if ocr_cues:
            did_hardsub_ocr = True
            effective_sub = write_srt(ocr_cues, out_dir / "hardsub_ocr.srt")
            sub_source = "hardsub_ocr"
            cues = ocr_cues
            aligned_ocr = align_subtitles_to_scenes(raw_scenes, cues, min_overlap_sec=0.0)
            for rec, subs in zip(records, aligned_ocr):
                rec["subtitles"] = subs
                rec["text"] = "\n".join(s["text"] for s in subs if s.get("text"))

    # OCR 完成後再執行四邊安全裁切、去重 dhash 與主體對焦分析
    if not manifest_only:
        has_edge_crop = crop_top_pct > 0.0 or crop_bottom_pct > 0.0 or crop_left_pct > 0.0 or crop_right_pct > 0.0
        for idx, rec in enumerate(records, 1):
            if checkpoint:
                checkpoint()
            frame_abs = out_dir / rec["frame"]
            if has_edge_crop:
                _crop_frame_edges(frame_abs, crop_top_pct, crop_bottom_pct, crop_left_pct, crop_right_pct)
            rec["dhash"] = compute_dhash(frame_abs)
            focus_info = analyze_frame_focus(frame_abs, crop_hardsub=crop_hardsub, detector=face_detector) if analyze_focus else {}
            rec["focus"] = focus_info.get("focus")
            rec["zoom"] = float(focus_info.get("zoom", 1.0))
            rec["faces"] = focus_info.get("faces")
            rec["wide_required"] = bool(focus_info.get("wide_required", False))
            rec["focus_source"] = str(focus_info.get("focus_source", "center"))
            # 若靠硬字幕 OCR 抓到字幕且未手動裁切底部，額外上移對焦並放大避開字幕
            if did_hardsub_ocr and crop_bottom_pct <= 0.0:
                rec["zoom"] = round(max(float(rec["zoom"]), 1.16), 3)
                fx, fy = rec.get("focus") or [0.5, 0.5]
                rec["focus"] = [fx, round(min(float(fy), 0.42), 4)]
            if progress and analyze_focus and (idx % 10 == 0 or idx == total):
                progress("analyze_frames", idx, total, f"分析主體對焦與去重 {idx}/{total}")

    score_and_prefilter_scenes(records, ingest_dir=out_dir, dup_threshold=dup_threshold)

    manifest: dict[str, Any] = {
        "version": 1,
        "title": title or video_path.stem,
        "video": str(video_path),
        "subtitle": str(effective_sub) if effective_sub else "",
        "subtitle_source": sub_source,
        "backend": used_backend,
        "max_scene_sec": max_scene_sec,
        "scene_warning": scene_density_warning(
            len(records), (raw_scenes[-1][1] - raw_scenes[0][0]) if raw_scenes else 0.0),
        "face_detector": (face_detector_label if analyze_focus else "off"),
        "scenes_with_faces": sum(1 for r in records if r.get("faces")),
        "range": {"start_sec": start_sec, "end_sec": end_sec},
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "scene_count": len(records),
        "recommended_count": sum(1 for r in records if r.get("recommended")),
        "subtitle_count": len(cues),
        "aligned_subtitle_count": sum(len(r["subtitles"]) for r in records),
        "scenes": records,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="動畫影片 → 關鍵幀 + 字幕對齊 → manifest.json / Manga Studio 專案")
    p.add_argument("video", type=Path, help="輸入動畫影片（.mp4 / .mkv / .mov / .webm）")
    p.add_argument("--sub", type=Path, default=None, help="輸入字幕檔（.srt / .ass / .ssa / .vtt）")
    p.add_argument("--sub-stream", type=int, default=None, help="從影片抽取內封字幕軌的 stream index（搭配 ffprobe）")
    p.add_argument("--out", type=Path, required=True, help="輸出素材包資料夾（會寫入 frames/ 與 manifest.json）")
    p.add_argument("--title", default="", help="作品／章節標題（預設取影片檔名）")
    p.add_argument("--start", default=None, help="起始時間（秒數或 MM:SS / HH:MM:SS）")
    p.add_argument("--end", default=None, help="結束時間（秒數或 MM:SS / HH:MM:SS）")
    p.add_argument("--backend", choices=("auto", "scenedetect", "ffmpeg"), default="auto", help="鏡頭偵測後端")
    p.add_argument("--threshold", type=float, default=27.0, help="PySceneDetect ContentDetector 閾值")
    p.add_argument("--ffmpeg-threshold", type=float, default=0.30, help="ffmpeg scene filter 閾值（0–1）")
    p.add_argument("--min-scene-sec", type=float, default=0.6, help="最短鏡頭秒數（低於此值自動合併）")
    p.add_argument("--samples-per-scene", type=int, default=3, help="每個鏡頭取樣候選幀數（有 OpenCV 時挑最清晰）")
    p.add_argument("--max-width", type=int, default=0, help="關鍵幀最大寬度像素（0＝保留原尺寸）")
    p.add_argument("--skip-style", action="append", default=[], help="要略過的 ASS 樣式名稱（可重複指定，如 OP/ED）")
    p.add_argument("--min-overlap-sec", type=float, default=0.05, help="台詞對齊鏡頭的最小重疊秒數")
    p.add_argument("--crop-hardsub", action="store_true", help="避開底部硬字幕（自動微調 zoom 與 focus）")
    p.add_argument("--asr", action="store_true", help="無字幕時啟用 faster-whisper 語音辨識自動產生字幕")
    p.add_argument("--asr-model", default="small", help="faster-whisper 模型大小（tiny / base / small / medium / large-v3）")
    p.add_argument("--asr-lang", default=None, help="語音辨識語言代碼（如 ja / zh / en，留空自動偵測）")
    p.add_argument("--manifest-only", action="store_true", help="只做切幀時間軸與字幕對齊，不輸出 PNG")
    p.add_argument("--export-project", type=Path, default=None, help="同步匯出 Manga Studio 專案骨架到指定路徑")
    p.add_argument("--chapter", type=int, default=1, help="匯出章節編號")
    p.add_argument("--panels-per-page", type=int, default=4, help="每頁最多幾格（1–4）")
    p.add_argument("--layout-mode", choices=("classic", "wide", "smart"), default="wide", help="匯出版型模式")
    p.add_argument("--overwrite", action="store_true", help="允許覆寫非空 --export-project 目的地")
    p.add_argument("--json", action="store_true", help="以 JSON 輸出摘要")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        manifest = run_ingest(
            video_path=args.video,
            out_dir=args.out,
            sub_path=args.sub,
            backend=args.backend,
            threshold=args.threshold,
            ffmpeg_threshold=args.ffmpeg_threshold,
            min_scene_sec=args.min_scene_sec,
            samples_per_scene=max(1, args.samples_per_scene),
            max_width=max(0, args.max_width),
            skip_styles=set(args.skip_style),
            min_overlap_sec=max(0.0, args.min_overlap_sec),
            manifest_only=args.manifest_only,
            title=args.title,
            start_sec=parse_timecode(args.start),
            end_sec=parse_timecode(args.end),
            sub_stream_index=args.sub_stream,
            crop_hardsub=args.crop_hardsub,
            use_asr=args.asr,
            asr_model=args.asr_model,
            asr_language=args.asr_lang,
        )
        export_info = None
        if args.export_project is not None:
            if args.manifest_only:
                raise RuntimeError("--manifest-only 不能與 --export-project 並用（需先輸出 PNG 關鍵幀）。")
            export_info = export_manga_studio_project(
                manifest=manifest,
                ingest_dir=args.out,
                project_dir=args.export_project,
                chapter=args.chapter,
                title=args.title,
                panels_per_page=args.panels_per_page,
                overwrite=args.overwrite,
                layout_mode=args.layout_mode,
                crop_hardsub=args.crop_hardsub,
            )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    summary = {
        "ok": True,
        "backend": manifest["backend"],
        "out_dir": str(args.out),
        "manifest": str(args.out / "manifest.json"),
        "scene_count": manifest["scene_count"],
        "recommended_count": manifest.get("recommended_count", manifest["scene_count"]),
        "subtitle_count": manifest["subtitle_count"],
        "aligned_subtitle_count": manifest["aligned_subtitle_count"],
    }
    if export_info is not None:
        summary["export"] = export_info

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(
            f"完成：backend={summary['backend']}，鏡頭 {summary['scene_count']} 個（推薦 {summary['recommended_count']} 個），"
            f"對齊台詞 {summary['aligned_subtitle_count']}/{summary['subtitle_count']} 句 → {summary['manifest']}"
        )
        if export_info is not None:
            print(
                f"已匯出專案：{export_info['project_dir']} "
                f"（{export_info['pages']} 頁 / {export_info['panels']} 格 / 複製 {export_info['copied_frames']} 張）"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
