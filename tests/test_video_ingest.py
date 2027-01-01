"""tests/test_video_ingest.py — 動畫轉漫畫前處理模組單元測試。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import video_ingest as vi  # noqa: E402


def test_parse_srt_strips_html_and_handles_multiline():
    srt = """1
00:00:01,200 --> 00:00:03,500
<i>你好</i>
世界！

2
00:00:04,000 --> 00:00:06,100
<font color="#ffffff">第二句</font>
"""
    cues = vi.parse_srt(srt)
    assert len(cues) == 2
    assert cues[0].start_sec == 1.2
    assert cues[0].end_sec == 3.5
    assert cues[0].text == "你好\n世界！"
    assert cues[1].text == "第二句"


def test_parse_ass_respects_format_speaker_and_skip_styles():
    ass = """[Script Info]
Title: Demo

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.20,Default,小琳,0,0,0,,{\\pos(100,200)}喂，等我一下！\\N別跑太快。
Dialogue: 0,0:00:03.50,0:00:05.00,OP,Singer,0,0,0,,Opening lyrics
Dialogue: 0,0:00:06.00,0:00:08.00,Default,,0,0,0,,逗號,測試,保留
"""
    cues = vi.parse_ass(ass, skip_styles={"OP"})
    assert len(cues) == 2
    assert cues[0].speaker == "小琳"
    assert cues[0].text == "喂，等我一下！\n別跑太快。"
    assert cues[1].speaker == ""
    assert cues[1].text == "逗號,測試,保留"


def test_align_subtitles_assigns_by_max_overlap_without_duplication():
    scenes = [(0.0, 2.0), (2.0, 5.0), (5.0, 8.0)]
    cues = [
        vi.SubtitleCue(index=1, start_sec=1.8, end_sec=3.2, text="跨切點台詞"),
        vi.SubtitleCue(index=2, start_sec=5.5, end_sec=7.0, text="第三鏡台詞"),
    ]
    aligned = vi.align_subtitles_to_scenes(scenes, cues, min_overlap_sec=0.05)
    assert aligned[0] == []
    assert [c["text"] for c in aligned[1]] == ["跨切點台詞"]
    assert [c["text"] for c in aligned[2]] == ["第三鏡台詞"]


def test_merge_short_scenes():
    scenes = [(0.0, 0.2), (0.2, 2.5), (2.5, 2.7), (2.7, 5.0)]
    merged = vi.merge_short_scenes(scenes, min_scene_sec=0.6)
    assert merged == [(0.0, 2.7), (2.7, 5.0)]


def test_build_storyboard_and_export_project(tmp_path: Path):
    ingest_dir = tmp_path / "ingest"
    frames_dir = ingest_dir / "frames"
    frames_dir.mkdir(parents=True)
    for i in range(1, 6):
        (frames_dir / f"scene_{i:04d}.png").write_bytes(b"PNGDATA")

    manifest = {
        "version": 1,
        "title": "測試動畫",
        "video": "demo.mp4",
        "subtitle": "demo.ass",
        "scenes": [
            {
                "index": i,
                "start_sec": float(i - 1) * 2,
                "end_sec": float(i) * 2,
                "frame": f"frames/scene_{i:04d}.png",
                "frame_time_sec": float(i - 1) * 2 + 1.0,
                "subtitles": [{"text": f"台詞 {i}", "speaker": "lin"}] if i <= 2 else [],
            }
            for i in range(1, 6)
        ],
    }
    (ingest_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    proj_dir = tmp_path / "proj"
    info = vi.export_manga_studio_project(
        manifest=manifest,
        ingest_dir=ingest_dir,
        project_dir=proj_dir,
        chapter=1,
        title="第一話",
        panels_per_page=4,
    )
    assert info["pages"] == 2
    assert info["panels"] == 5
    assert info["copied_frames"] == 5

    sb = json.loads((proj_dir / "create" / "storyboard" / "ch001.json").read_text(encoding="utf-8"))
    assert sb["pages"][0]["template"] == "4a"
    assert sb["pages"][1]["template"] == "1"
    assert sb["pages"][0]["panels"][0]["bubbles"][0]["text"] == "台詞 1"
    assert (proj_dir / "create" / "renders" / "ch001" / "p001_k1_s0.png").is_file()
    assert (proj_dir / "renders" / "ch001" / "p001_k1_s0.png").is_file()
    assert (proj_dir / "picks" / "ch001.json").is_file()
    assert (proj_dir / "project.yaml").is_file()
    assert (proj_dir / "comic.json").is_file()


def test_parse_timecode_variants():
    assert vi.parse_timecode(None) is None
    assert vi.parse_timecode("") is None
    assert vi.parse_timecode("90") == 90.0
    assert vi.parse_timecode("01:30") == 90.0
    assert vi.parse_timecode("01:02:03.5") == 3723.5


def test_parse_vtt_handles_speaker_and_dedup():
    vtt = """WEBVTT

NOTE comment block

00:01.200 --> 00:03.500
<v 小琳>快點跑！
快點跑！

00:00:04.000 --> 00:00:06.250
<i>第二句</i>
"""
    cues = vi.parse_vtt(vtt)
    assert len(cues) == 2
    assert cues[0].start_sec == 1.2
    assert cues[0].speaker == "小琳"
    assert cues[0].text == "快點跑！"
    assert cues[1].start_sec == 4.0
    assert cues[1].text == "第二句"


def test_dhash_prefilter_and_budget_selection(tmp_path: Path):
    from PIL import Image, ImageDraw

    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()

    # 1: 正常圖（左亮右暗）
    im1 = Image.new("RGB", (64, 36), (20, 20, 20))
    ImageDraw.Draw(im1).rectangle([0, 0, 32, 36], fill=(220, 220, 220))
    im1.save(frames_dir / "scene_0001.png")
    # 2: 與 1 幾乎相同的重複幀（無台詞）
    im1.save(frames_dir / "scene_0002.png")
    # 3: 不同畫面（上亮下暗）且有台詞
    im3 = Image.new("RGB", (64, 36), (30, 30, 30))
    ImageDraw.Draw(im3).rectangle([0, 0, 64, 18], fill=(230, 200, 180))
    im3.save(frames_dir / "scene_0003.png")

    records = [
        {"index": 1, "start_sec": 0.0, "end_sec": 2.0, "duration_sec": 2.0, "frame": "frames/scene_0001.png", "luma": 120.0, "sharpness": 100.0, "subtitles": []},
        {"index": 2, "start_sec": 2.0, "end_sec": 4.0, "duration_sec": 2.0, "frame": "frames/scene_0002.png", "luma": 120.0, "sharpness": 100.0, "subtitles": []},
        {"index": 3, "start_sec": 4.0, "end_sec": 6.0, "duration_sec": 2.0, "frame": "frames/scene_0003.png", "luma": 130.0, "sharpness": 120.0, "subtitles": [{"text": "太棒了！"}]},
        {"index": 4, "start_sec": 6.0, "end_sec": 8.0, "duration_sec": 2.0, "frame": "", "luma": 5.0, "sharpness": 10.0, "subtitles": []},
    ]
    vi.score_and_prefilter_scenes(records, ingest_dir=tmp_path, dup_threshold=6)
    assert records[0]["recommended"] is True
    assert records[1]["recommended"] is False
    assert records[1]["skip_reason"] == "duplicate"
    assert records[2]["recommended"] is True
    assert records[3]["recommended"] is False
    assert records[3]["skip_reason"] == "dark"

    top2 = vi.select_top_scenes(records, target_panels=2)
    assert top2 == [1, 3]


def test_apply_scene_selection_merges_subs_and_wide_templates():
    scenes = [
        {"index": 1, "start_sec": 0.0, "end_sec": 2.0, "frame": "frames/s1.png", "subtitles": [{"text": "第一句"}], "focus": [0.3, 0.4], "zoom": 1.0, "faces": [[0.65, 0.05, 0.95, 0.35]]},
        {"index": 2, "start_sec": 2.0, "end_sec": 4.0, "frame": "frames/s2.png", "subtitles": [{"text": "被刪鏡的台詞"}]},
        {"index": 3, "start_sec": 4.0, "end_sec": 6.0, "frame": "frames/s3.png", "subtitles": [{"text": "第三句"}]},
        {"index": 4, "start_sec": 6.0, "end_sec": 8.0, "frame": "frames/s4.png", "subtitles": []},
    ]
    manifest = {"title": "動畫測試", "scenes": scenes}
    sb, picks = vi.build_storyboard_and_picks(
        manifest,
        chapter=1,
        panels_per_page=4,
        layout_mode="wide",
        selected_indices=[1, 3, 4],
        merge_unselected_subs="prev",
        crop_hardsub=True,
    )
    assert len(sb["pages"]) == 1
    assert sb["pages"][0]["template"] == "3h"
    p1_bubbles = sb["pages"][0]["panels"][0]["bubbles"]
    assert [b["text"] for b in p1_bubbles] == ["第一句", "被刪鏡的台詞"]
    # 臉在右上角 (0.65..0.95, 0.05..0.35)，第一顆氣泡應避開右上角 [0.82, 0.14]
    assert p1_bubbles[0]["anchor"] != [0.82, 0.14]
    # 開啟 crop_hardsub 後 zoom 至少 1.16 且 fy <= 0.42
    assert picks["picks"]["p001_k1"]["zoom"] >= 1.16
    assert picks["picks"]["p001_k1"]["focus"][1] <= 0.42


def test_write_srt_roundtrip(tmp_path: Path):
    cues = [
        vi.SubtitleCue(index=1, start_sec=1.25, end_sec=3.5, text="第一句"),
        vi.SubtitleCue(index=2, start_sec=65.0, end_sec=68.125, text="第二句\n換行"),
    ]
    out = vi.write_srt(cues, tmp_path / "out.srt")
    parsed = vi.parse_srt(out.read_text(encoding="utf-8"))
    assert len(parsed) == 2
    assert parsed[0].start_sec == 1.25
    assert parsed[1].end_sec == 68.125
    assert parsed[1].text == "第二句\n換行"


def test_ytdlp_section_and_probe_url_info(monkeypatch):
    assert vi._format_ytdlp_section(90, 300) == "*01:30-05:00"
    assert vi._format_ytdlp_section(None, 120) == "*00:00-02:00"
    assert vi._format_ytdlp_section(3661.5, None) == "*01:01:01.5-inf"

    fake_json = {
        "id": "abc123",
        "title": "測試動畫 PV",
        "uploader": "AnimeChannel",
        "duration": 185.0,
        "thumbnail": "https://example.com/t.jpg",
        "subtitles": {
            "fr": [{"name": "French"}],
            "zh-Hant": [{"name": "Chinese (Traditional)"}],
            "ja": [{"name": "Japanese"}],
        },
        "automatic_captions": {
            "en": [{"name": "English"}],
        },
        "chapters": [
            {"title": "OP", "start_time": 0, "end_time": 90},
            {"title": "A Part", "start_time": 90, "end_time": 185},
        ],
    }

    class FakeProc:
        returncode = 0
        stdout = json.dumps(fake_json)
        stderr = ""

    monkeypatch.setattr(vi, "_yt_dlp_cmd", lambda: ["yt-dlp"])
    monkeypatch.setattr(vi.subprocess, "run", lambda *a, **k: FakeProc())

    info = vi.probe_url_info("https://youtu.be/abc123")
    assert info["title"] == "測試動畫 PV"
    assert info["duration_sec"] == 185.0
    assert [s["lang"] for s in info["subtitles"]] == ["zh-Hant", "ja", "fr"]
    assert len(info["chapters"]) == 2
    assert info["chapters"][1]["start_sec"] == 90.0


def test_download_url_clip_uses_cache(tmp_path: Path, monkeypatch):
    calls = []

    class FakePopen:
        def __init__(self, cmd, **kwargs):
            calls.append(cmd)
            (tmp_path / "video.mp4").write_bytes(b"MP4")
            (tmp_path / "video.zh-Hant.vtt").write_text("WEBVTT\n\n00:01.000 --> 00:02.000\n你好\n", encoding="utf-8")
            self.stdout = iter(["[download]  50.0% of 10.00MiB at 5.00MiB/s ETA 00:01\n"])

        def wait(self):
            return 0

        def terminate(self):
            pass

    monkeypatch.setattr(vi, "_yt_dlp_cmd", lambda: ["yt-dlp"])
    monkeypatch.setattr(vi.subprocess, "Popen", FakePopen)

    v1, s1 = vi.download_url_clip("https://youtu.be/demo", tmp_path, start_sec=10.0, end_sec=40.0, sub_lang="zh-Hant")
    assert v1.is_file()
    assert s1 is not None and s1.is_file()
    assert len(calls) == 1
    assert "--download-sections" in calls[0]

    # 第二次相同參數應直接命中快取，不再呼叫 yt-dlp
    v2, s2 = vi.download_url_clip("https://youtu.be/demo", tmp_path, start_sec=10.0, end_sec=40.0, sub_lang="zh-Hant")
    assert v2 == v1 and s2 == s1
    assert len(calls) == 1


def test_transcribe_audio_faster_whisper_with_offset(tmp_path: Path, monkeypatch):
    import types

    video = tmp_path / "demo.mp4"
    video.write_bytes(b"FAKEVIDEO")
    out_srt = tmp_path / "asr.srt"

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"RIFFFAKEWAV")

        class P:
            returncode = 0
            stdout = ""
            stderr = ""

        return P()

    class FakeSeg:
        def __init__(self, start, end, text):
            self.start = start
            self.end = end
            self.text = text

    class FakeModel:
        def __init__(self, size, device="auto", compute_type="default"):
            self.size = size

        def transcribe(self, wav_path, language=None, vad_filter=True):
            return [FakeSeg(1.0, 2.5, "你好世界")], None

    fake_mod = types.SimpleNamespace(WhisperModel=FakeModel)
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_mod)
    monkeypatch.setattr(vi, "_ffmpeg_bin", lambda: "ffmpeg")
    monkeypatch.setattr(vi.subprocess, "run", fake_run)

    res = vi.transcribe_audio_faster_whisper(video, out_srt, model_size="tiny", start_sec=60.0, end_sec=90.0)
    assert res.is_file()
    cues = vi.parse_srt(res.read_text(encoding="utf-8"))
    assert len(cues) == 1
    assert cues[0].start_sec == 61.0
    assert cues[0].end_sec == 62.5
    assert cues[0].text == "你好世界"


def test_expand_two_shot_scenes_rtl_and_ltr():
    scenes = [
        {
            "index": 1,
            "start_sec": 0.0,
            "end_sec": 3.0,
            "frame": "frames/scene_0001.png",
            "wide_required": True,
            "faces": [[0.10, 0.20, 0.25, 0.45], [0.75, 0.22, 0.90, 0.48]],
            "focus": [0.5, 0.35],
            "zoom": 1.0,
            "subtitles": [{"text": "左邊問"}, {"text": "右邊答"}],
        }
    ]
    rtl = vi.expand_two_shot_scenes(scenes, reading="rtl")
    assert len(rtl) == 2
    # RTL：右邊臉優先
    assert rtl[0]["focus"][0] > 0.7
    assert rtl[1]["focus"][0] < 0.3
    assert rtl[0]["zoom"] >= 1.38
    assert rtl[0]["split_part"] == 1 and rtl[1]["split_part"] == 2
    assert rtl[0]["subtitles"][0]["text"] == "左邊問"
    assert rtl[1]["subtitles"][0]["text"] == "右邊答"

    ltr = vi.expand_two_shot_scenes(scenes, reading="ltr")
    assert ltr[0]["focus"][0] < 0.3
    assert ltr[1]["focus"][0] > 0.7


def test_refine_bubbles_rule_based_splits_and_tags_kinds():
    subs = [
        {"text": "（這傢伙到底在想什麼）", "speaker": "A"},
        {"text": "快住手！"},
        {"text": "這是一句非常非常長的動畫台詞，長度遠遠超過了單一漫畫氣泡的建議字數上限，應該要自然拆成兩句。"},
    ]
    refined = vi.refine_bubbles_rule_based(subs, max_chars=24)
    assert refined[0]["kind"] == "thought"
    assert refined[0]["text"] == "這傢伙到底在想什麼"
    assert refined[1]["kind"] == "shout"
    assert len(refined) == 4


def test_arrange_pages_with_llm_and_fallback(monkeypatch):
    from modules.t2c import llm as t2c_llm

    scenes = [
        {"index": 1, "start_sec": 0.0, "end_sec": 2.0, "frame": "frames/s1.png", "subtitles": [{"text": "台詞一"}]},
        {"index": 2, "start_sec": 2.0, "end_sec": 4.0, "frame": "frames/s2.png", "subtitles": [{"text": "台詞二"}]},
        {"index": 3, "start_sec": 4.0, "end_sec": 6.0, "frame": "frames/s3.png", "subtitles": [{"text": "台詞三"}]},
    ]
    manifest = {"title": "LLM 測試", "scenes": scenes}

    # 1. Mock LLM 回傳合法 2+1 排頁與氣泡拆句（故意漏掉 slot 2 驗證自動補齊不掉格）
    monkeypatch.setattr(t2c_llm, "find_provider", lambda cfg, stage=None: {"id": "mock"})
    monkeypatch.setattr(
        t2c_llm,
        "chat_json",
        lambda prov, msgs, should_stop=None: (
            {
                "pages": [
                    {
                        "template": "2h",
                        "items": [
                            {"slot": 0, "bubbles": [{"kind": "shout", "text": "拆句A"}, {"kind": "speech", "text": "拆句B"}]},
                            {"slot": 1, "bubbles": [{"kind": "thought", "text": "內心獨白"}]},
                        ],
                    }
                ]
            },
            None,
        ),
    )
    sb, _picks = vi.build_storyboard_and_picks(manifest, layout_mode="llm", llm_cfg={"providers": [{"id": "mock"}]})
    assert len(sb["pages"]) == 2
    assert sb["pages"][0]["template"] == "2h"
    assert [b["kind"] for b in sb["pages"][0]["panels"][0]["bubbles"]] == ["shout", "speech"]
    assert sb["pages"][0]["panels"][1]["bubbles"][0]["kind"] == "thought"
    # 遺漏的 slot 2 被自動補進第 2 頁
    assert sb["pages"][1]["panels"][0]["source_scene"]["index"] == 3

    # 2. 無 LLM 設定時自動降級至規則排頁而不拋錯
    sb_fb, _ = vi.build_storyboard_and_picks(manifest, layout_mode="llm", llm_cfg=None)
    assert len(sb_fb["pages"]) >= 1
    assert sb_fb.get("llm_fallback_reason")


def test_extract_hardsub_ocr_crops_and_dedups(tmp_path: Path, monkeypatch):
    from PIL import Image
    from modules.t2c import llm as t2c_llm
    from modules.t2c import vision as t2c_vision

    fdir = tmp_path / "frames"
    fdir.mkdir()
    for i in (1, 2, 3):
        Image.new("RGB", (320, 180), (20, 20, 20)).save(fdir / f"scene_{i:04d}.png")

    records = [
        {"index": 1, "start_sec": 0.0, "end_sec": 2.0, "frame": "frames/scene_0001.png"},
        {"index": 2, "start_sec": 2.0, "end_sec": 4.0, "frame": "frames/scene_0002.png"},
        {"index": 3, "start_sec": 4.0, "end_sec": 6.0, "frame": "frames/scene_0003.png"},
    ]
    responses = iter([{"text": "同一句字幕"}, {"text": "同一句字幕"}, {"text": "下一句字幕"}])
    monkeypatch.setattr(t2c_vision, "provider", lambda cfg: ({"id": "mock-vlm"}, ""))
    monkeypatch.setattr(t2c_llm, "chat_json", lambda prov, msgs: (next(responses), None))

    cues = vi.extract_hardsub_ocr(records, tmp_path, cfg={"stage_providers": {"qa": "mock-vlm"}})
    assert len(cues) == 2
    assert [c.text for c in cues] == ["同一句字幕", "下一句字幕"]





class _FakeFaces:
    def __init__(self, boxes, fail=False):
        self.boxes, self.fail = boxes, fail

    def detect(self, path):
        if self.fail:
            raise RuntimeError("boom")
        return [{"box": b, "score": 0.9} for b in self.boxes]


def _frame(tmp_path):
    from PIL import Image
    p = tmp_path / "f.png"
    Image.new("RGB", (320, 180), (120, 120, 120)).save(p)
    return p


def test_focus_uses_external_face_detector(tmp_path):
    info = vi.analyze_frame_focus(_frame(tmp_path), detector=_FakeFaces([[0.1, 0.2, 0.3, 0.4]]))
    assert info["focus_source"] == "face"
    assert info["faces"] == [[0.1, 0.2, 0.3, 0.4]]
    assert abs(info["focus"][0] - 0.2) < 1e-6


def test_focus_face_detector_off_skips_faces(tmp_path):
    info = vi.analyze_frame_focus(_frame(tmp_path), detector=False)
    assert info["faces"] == [] and info["focus_source"] != "face"


def test_focus_external_detector_error_falls_back_to_cascade(tmp_path):
    info = vi.analyze_frame_focus(_frame(tmp_path), detector=_FakeFaces([], fail=True))
    assert info["faces"] == []  # 純色圖：cascade 也找不到臉，但不會丟例外


def test_split_long_scenes_caps_length_and_stays_contiguous():
    out = vi.split_long_scenes([(0.0, 5.0), (5.0, 35.0)], max_scene_sec=10.0)
    assert out[0] == (0.0, 5.0)
    assert len(out) == 1 + 3
    assert out[1][0] == 5.0 and out[-1][1] == 35.0
    assert all(abs((e - s) - 10.0) < 1e-6 for s, e in out[1:])
    assert all(out[i][1] == out[i + 1][0] for i in range(len(out) - 1))


def test_split_long_scenes_disabled_when_zero():
    assert vi.split_long_scenes([(0.0, 99.0)], 0.0) == [(0.0, 99.0)]


def test_scene_density_warning():
    assert vi.scene_density_warning(2, 1800.0)
    assert not vi.scene_density_warning(60, 1800.0)
    assert not vi.scene_density_warning(1, 60.0)
