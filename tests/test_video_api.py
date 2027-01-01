"""tests/test_video_api.py — 動畫轉漫畫後端 API 測試。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as main_app  # noqa: E402
from server import common as srv_common  # noqa: E402
from server import video_api  # noqa: E402


def _make_session(root: Path, sid: str = "demo-sess") -> Path:
    sdir = root / sid
    fdir = sdir / "frames"
    fdir.mkdir(parents=True, exist_ok=True)
    for i in range(1, 5):
        Image.new("RGB", (160, 90), (40 * i, 60, 90)).save(fdir / f"scene_{i:04d}.png")
    manifest = {
        "version": 1,
        "title": "測試動畫",
        "video": "demo.mp4",
        "subtitle": "demo.srt",
        "backend": "ffmpeg",
        "generated_at": "2026-12-21T23:00:00",
        "scene_count": 4,
        "recommended_count": 3,
        "subtitle_count": 2,
        "aligned_subtitle_count": 2,
        "scenes": [
            {
                "index": i,
                "start_sec": float(i - 1) * 2.0,
                "end_sec": float(i) * 2.0,
                "duration_sec": 2.0,
                "frame": f"frames/scene_{i:04d}.png",
                "frame_time_sec": float(i - 1) * 2.0 + 1.0,
                "recommended": i != 2,
                "skip_reason": "duplicate" if i == 2 else "",
                "weight": 2.5 if i in (1, 3) else 0.5,
                "focus": [0.5, 0.45],
                "zoom": 1.0,
                "faces": [],
                "wide_required": False,
                "focus_source": "saliency",
                "subtitles": [{"text": f"台詞 {i}"}] if i in (1, 2) else [],
                "text": f"台詞 {i}" if i in (1, 2) else "",
            }
            for i in range(1, 5)
        ],
    }
    (sdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return sdir


def _client_headers() -> dict[str, str]:
    token = getattr(main_app.app.state, "fe_token", "")
    return {"X-FE-Token": token} if token else {}


def test_video_capabilities_and_sessions_and_export(tmp_path: Path, monkeypatch):
    ingest_dir = tmp_path / "ingest"
    lib_dir = tmp_path / "projects"
    lib_dir.mkdir()
    _make_session(ingest_dir, "sess-01")

    monkeypatch.setattr(video_api, "ingest_root", lambda: ingest_dir)
    monkeypatch.setattr(srv_common, "library", lambda: lib_dir)

    client = TestClient(main_app.app, base_url="http://127.0.0.1")
    hdrs = _client_headers()

    r_cap = client.get("/api/video/capabilities", headers=hdrs)
    assert r_cap.status_code == 200
    assert "ffmpeg" in r_cap.json()["capabilities"]

    r_list = client.get("/api/video/sessions", headers=hdrs)
    assert r_list.status_code == 200
    sessions = r_list.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "sess-01"

    r_one = client.get("/api/video/sessions/sess-01", headers=hdrs)
    assert r_one.status_code == 200
    assert len(r_one.json()["manifest"]["scenes"]) == 4

    r_thumb = client.get("/api/video/sessions/sess-01/frame/scene_0001.png?w=160", headers=hdrs)
    assert r_thumb.status_code == 200
    assert r_thumb.headers["content-type"].startswith("image/jpeg")

    r_budget = client.post(
        "/api/video/sessions/sess-01/select-budget",
        json={"target_panels": 2},
        headers=hdrs,
    )
    assert r_budget.status_code == 200
    assert r_budget.json()["selected_indices"] == [1, 3]

    r_exp = client.post(
        "/api/video/sessions/sess-01/export",
        json={
            "project_id": "__new__",
            "title": "匯出動畫測試",
            "chapter": 1,
            "layout_mode": "wide",
            "panels_per_page": 4,
            "selected_indices": [1, 3, 4],
            "merge_unselected_subs": "prev",
            "crop_hardsub": True,
        },
        headers=hdrs,
    )
    assert r_exp.status_code == 201
    body = r_exp.json()
    assert body["export"]["pages"] == 1
    assert body["export"]["panels"] == 3
    proj_dir = Path(body["export"]["project_dir"])
    assert (proj_dir / "comic.json").is_file()
    assert (proj_dir / "project.yaml").is_file()
    assert (proj_dir / "picks" / "ch001.json").is_file()
    assert (proj_dir / "renders" / "ch001" / "p001_k1_s0.png").is_file()
    sb = json.loads((proj_dir / "create" / "storyboard" / "ch001.json").read_text(encoding="utf-8"))
    assert sb["pages"][0]["template"] == "3h"
    assert [b["text"] for b in sb["pages"][0]["panels"][0]["bubbles"]] == ["台詞 1", "台詞 2"]

    r_del = client.delete("/api/video/sessions/sess-01", headers=hdrs)
    assert r_del.status_code == 200
    assert not (ingest_dir / "sess-01").exists()


def test_video_url_probe_and_validation(monkeypatch):
    client = TestClient(main_app.app, base_url="http://127.0.0.1")
    hdrs = _client_headers()

    r_bad = client.post("/api/video/url-probe", json={"url": ""}, headers=hdrs)
    assert r_bad.status_code == 400

    monkeypatch.setattr(
        video_api.video_ingest,
        "probe_url_info",
        lambda url: {
            "url": url,
            "id": "demo",
            "title": "線上動畫測試",
            "uploader": "TestCh",
            "duration_sec": 120.0,
            "thumbnail": "",
            "subtitles": [{"lang": "zh-Hant", "label": "zh-Hant", "auto": False}],
            "automatic_captions": [],
            "chapters": [{"title": "Part 1", "start_sec": 0.0, "end_sec": 60.0}],
        },
    )
    r_ok = client.post("/api/video/url-probe", json={"url": "https://youtu.be/demo"}, headers=hdrs)
    assert r_ok.status_code == 200
    assert r_ok.json()["video"]["title"] == "線上動畫測試"

    r_bad_ingest = client.post("/api/video/ingest-url", json={"url": "ftp://invalid"}, headers=hdrs)
    assert r_bad_ingest.status_code == 400


def test_video_export_m3_two_shot_and_refine_bubbles(tmp_path: Path, monkeypatch):
    ingest_dir = tmp_path / "ingest"
    lib_dir = tmp_path / "projects"
    lib_dir.mkdir()
    sdir = _make_session(ingest_dir, "sess-m3")
    mf_path = sdir / "manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    mf["scenes"][0]["wide_required"] = True
    mf["scenes"][0]["faces"] = [[0.10, 0.20, 0.25, 0.45], [0.75, 0.20, 0.90, 0.45]]
    mf["scenes"][0]["subtitles"] = [{"text": "（內心話）"}, {"text": "太誇張了！"}]
    mf_path.write_text(json.dumps(mf, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(video_api, "ingest_root", lambda: ingest_dir)
    monkeypatch.setattr(srv_common, "library", lambda: lib_dir)

    client = TestClient(main_app.app, base_url="http://127.0.0.1")
    hdrs = _client_headers()
    r = client.post(
        "/api/video/sessions/sess-m3/export",
        json={
            "project_id": "__new__",
            "title": "M3 測試",
            "chapter": 1,
            "layout_mode": "wide",
            "selected_indices": [1, 3],
            "merge_unselected_subs": "drop",
            "split_two_shot": True,
            "refine_bubbles": True,
        },
        headers=hdrs,
    )
    assert r.status_code == 201
    ex = r.json()["export"]
    # 第 1 鏡拆成 2 格 + 第 3 鏡 = 3 格
    assert ex["panels"] == 3
    proj_dir = Path(ex["project_dir"])
    sb = json.loads((proj_dir / "create" / "storyboard" / "ch001.json").read_text(encoding="utf-8"))
    assert sb["pages"][0]["panels"][0]["bubbles"][0]["kind"] == "thought"
    assert sb["pages"][0]["panels"][1]["bubbles"][0]["kind"] == "shout"




def test_face_mode_and_resolve_detector(monkeypatch):
    assert video_api._face_mode("YOLO") == "yolo"
    assert video_api._face_mode("bogus") == "auto"
    assert video_api._face_mode(None) == "auto"
    det, label, _ = video_api.resolve_face_detector("off", {})
    assert det is False and label == "off"
    monkeypatch.setattr(video_api, "_yolo_detector", lambda cfg: (None, "沒模型"))
    det, label, note = video_api.resolve_face_detector("yolo", {})
    assert det is None and label == "cascade" and "沒模型" in note
    fake = type("D", (), {"name": "anime_face"})()
    monkeypatch.setattr(video_api, "_yolo_detector", lambda cfg: (fake, ""))
    det, label, _ = video_api.resolve_face_detector("auto", {})
    assert det is fake and label == "yolo:anime_face"
    det, label, _ = video_api.resolve_face_detector("cascade", {})
    assert det is None and label == "cascade"
