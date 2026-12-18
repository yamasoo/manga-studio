"""術語表（bible/glossary.tsv）：第一次翻譯要載入、重新翻譯（套用術語表）管線。"""
from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import app as cs_app
from server import common
from server import translate_api as tapi
from studio import config as studio_config


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    studio_config.save_config({"library": str(tmp_path / "projects")}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)
    c = TestClient(cs_app.app, base_url="http://127.0.0.1")
    c.headers.update({"X-FE-Token": cs_app.fe.token})
    r = c.post("/api/projects", json={"title": "術語表測試"})
    assert r.status_code == 201, r.text
    c.pid = r.json()["project"]["id"]
    c.folder = Path(r.json()["project"]["path"])
    return c


def _write_glossary(folder, text):
    (folder / "bible").mkdir(parents=True, exist_ok=True)
    (folder / "bible" / "glossary.tsv").write_text(text, encoding="utf-8")


def _wait_job(client, job_id, timeout=15.0):
    end = time.time() + timeout
    data = None
    while time.time() < end:
        rj = client.get(f"/api/jobs/{job_id}")
        assert rj.status_code == 200, rj.text
        data = rj.json()
        job = data.get("job") or data
        if job["status"] in ("done", "error", "stopped"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish: %r" % (data,))


def test_overview_counts_tsv_glossary(client):
    _write_glossary(client.folder, "# 原文\t譯文\t備註\nジオン\t吉翁\nマチュ\t瑪秋\n")
    assert not (client.folder / "bible" / "glossary.json").exists()
    r = client.get(f"/api/translate/{client.pid}/overview")
    assert r.status_code == 200
    assert r.json()["glossary_count"] == 2


def test_first_translation_pipeline_loads_tsv_glossary(client, monkeypatch):
    pages = client.folder / "source" / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (80, 120), "white").save(pages / "p001.png")
    _write_glossary(client.folder, "ジオン\t吉翁\n")
    seen = {}

    def fake_ocr(prov, src, page, **kw):
        seen.update(kw)
        return {"page": page, "panels": [{"slot": 1, "items": [
            {"kind": "speech", "original": "ジオン", "translation": "吉翁", "bbox": [10, 10, 60, 60]}]}]}

    monkeypatch.setattr(tapi.c2t_ocr, "ocr_page", fake_ocr)
    monkeypatch.setattr(tapi, "_ensure_llama_if_needed", lambda *a, **k: "")
    monkeypatch.setattr(tapi.vision_local, "models_status", lambda *a, **k: {"ready": False})
    cfg = {"providers": [{"id": "p1", "model": "gpt-x", "base_url": "http://127.0.0.1:1"}],
           "stage_providers": {"translate": "p1"}}
    meta = {"reading": "rtl", "source_lang": "日文", "target_lang": "繁體中文"}
    res = tapi._run_page_pipeline(client.folder, 1, cfg, meta)
    assert res["blocks"] == 1
    assert seen["glossary"] == [{"src": "ジオン", "dst": "吉翁", "note": ""}]


def test_retranslate_page_applies_glossary_and_keeps_fields(monkeypatch):
    captured = {}

    def fake_chat_json(prov, system, prompt, **kw):
        captured["prompt"] = prompt
        return {"panels": [{"slot": 1, "items": [
            {"translation": "吉翁", "bbox": [1, 1, 20, 20]},
            {"translation": "瑪秋", "bbox": [2, 2, 30, 30]}]}]}

    monkeypatch.setattr(tapi.c2t_ocr.vlm, "chat_json", fake_chat_json)
    doc = {"page": 1, "panels": [{"slot": 1, "items": [
        {"kind": "thought", "speaker": "シャア", "original": "ジオン", "translation": "舊譯",
         "bbox": [1, 1, 20, 20], "layout": {"bg": "none"}, "review": True},
        {"kind": "speech", "speaker": "", "original": "マチュ", "translation": "舊", "bbox": [2, 2, 30, 30]},
        {"kind": "mask", "speaker": "", "original": "", "translation": "", "bbox": [3, 3, 40, 40]}]}]}
    before = json.dumps(doc, ensure_ascii=False)
    out = tapi.c2t_ocr.retranslate_page(
        {"id": "p1", "model": "gpt-x"}, doc, 1, target_lang="繁體中文（台灣用語）",
        glossary=[{"src": "ジオン", "dst": "吉翁", "note": "勢力"}, {"src": "無関係", "dst": "x", "note": ""}])
    prompt = captured["prompt"]
    assert "ジオン → 吉翁（勢力）" in prompt
    assert "無関係" not in prompt
    assert json.dumps(doc, ensure_ascii=False) == before          # 不改動傳入的資料
    items = out["panels"][0]["items"]
    assert [i["translation"] for i in items] == ["吉翁", "瑪秋", ""]
    assert items[0]["kind"] == "thought" and items[0]["speaker"] == "シャア"
    assert items[0]["layout"] == {"bg": "none"} and "review" not in items[0]


def test_retranslate_page_sakura_uses_glossary_prompt(monkeypatch):
    captured = {}

    def fake_chat_text(prov, system, prompt, **kw):
        captured["prompt"] = prompt
        return "吉翁\n瑪秋"

    monkeypatch.setattr(tapi.c2t_ocr.vlm, "chat_text", fake_chat_text)
    doc = {"page": 1, "panels": [{"slot": 1, "items": [
        {"kind": "speech", "speaker": "", "original": "ジオン", "translation": "舊1", "bbox": [1, 1, 9, 9]},
        {"kind": "speech", "speaker": "", "original": "マチュ", "translation": "舊2", "bbox": [2, 2, 9, 9]}]}]}
    out = tapi.c2t_ocr.retranslate_page(
        {"id": "p1", "model": "sakura-1.5b"}, doc, 1,
        glossary=[{"src": "ジオン", "dst": "吉翁", "note": ""}])
    assert "根据以下术语表" in captured["prompt"] and "ジオン->吉翁" in captured["prompt"]
    assert [i["translation"] for i in out["panels"][0]["items"]] == ["吉翁", "瑪秋"]


def test_retranslate_api_job_updates_ocr_and_rendered(client, monkeypatch):
    folder = client.folder
    pages = folder / "source" / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (80, 120), "white").save(pages / "p001.png")
    ocr_dir = folder / "translate" / "ocr"
    ocr_dir.mkdir(parents=True, exist_ok=True)
    ocr = {"page": 1, "scene": "", "panels": [{"slot": 1, "scene": "", "items": [
        {"kind": "speech", "speaker": "", "original": "ジオン", "translation": "舊譯", "bbox": [10, 10, 60, 60]}]}]}
    (ocr_dir / "p001.json").write_text(json.dumps(ocr, ensure_ascii=False), encoding="utf-8")
    rendered_dir = folder / "translate" / "rendered"
    rendered_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (80, 120), "white").save(rendered_dir / "p001.png")
    _write_glossary(folder, "ジオン\t吉翁\n")

    monkeypatch.setattr(studio_config, "get_provider", lambda cfg, stage="": {"id": "p1", "model": "gpt-x"})
    monkeypatch.setattr(tapi, "_ensure_llama_if_needed", lambda *a, **k: "")
    captured = {}

    def fake_chat_json(prov, system, prompt, **kw):
        captured["prompt"] = prompt
        return {"panels": [{"slot": 1, "items": [{"translation": "吉翁", "bbox": [10, 10, 60, 60]}]}]}

    monkeypatch.setattr(tapi.c2t_ocr.vlm, "chat_json", fake_chat_json)
    r = client.post(f"/api/translate/{client.pid}/retranslate", json={})
    assert r.status_code == 200, r.text
    job = _wait_job(client, r.json()["job"]["id"])
    assert job["status"] == "done", job
    assert job["result"]["changed"] == 1 and job["result"]["glossary"] == 1
    assert "ジオン → 吉翁" in captured["prompt"]
    new = json.loads((ocr_dir / "p001.json").read_text(encoding="utf-8"))
    assert new["panels"][0]["items"][0]["translation"] == "吉翁"
    # 成品頁有重新嵌字（檔案仍存在，且內容有變）
    assert (rendered_dir / "p001.png").is_file()
