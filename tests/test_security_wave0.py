"""W0-5 安全修正測試：金鑰外洩、ComfyUI SSRF、GET 權杖邊界、路徑夾限、DOCX 解壓上限。"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "vendor" / "fekit" / "py") not in sys.path:
    sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))

import app as cs_app
from server import common, system_api
from studio import config as studio_config
from modules.t2c import compile as t2c_compile
from modules.t2c import importer as t2c_importer
from modules.t2c import layout, look

TOKEN_HEADERS = {"X-FE-Token": cs_app.fe.token}


def _use_config(tmp_path, monkeypatch, patch):
    cfg_path = tmp_path / "config.json"
    studio_config.save_config(patch, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)
    return cfg_path


class _FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


# ---------------------------------------------------------------------------
# (a) 供應商測試：換 base_url 時不得使用已儲存的金鑰
# ---------------------------------------------------------------------------
def test_provider_test_never_uses_stored_key_for_overridden_base_url(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, {
        "library": str(tmp_path / "lib"),
        "providers": [{
            "id": "p1", "type": "openai", "name": "P1",
            "base_url": "https://stored.example/v1", "model": "m", "key_env": "W0_SECRET_KEY",
        }],
    })
    monkeypatch.setenv("W0_SECRET_KEY", "stored-secret-value")
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _FakeResponse({"data": [{"id": "m1"}]})

    monkeypatch.setattr(system_api.httpx, "get", fake_get)
    client = TestClient(cs_app.app, base_url="http://127.0.0.1")

    # 換 base_url 又沒重新輸入金鑰 → 不發出任何連線、不使用已儲存金鑰
    r = client.post("/api/system/providers/test", json={
        "id": "p1", "base_url": "https://attacker.example/v1", "model": "m",
    }, headers=TOKEN_HEADERS)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and "金鑰" in body["error"]
    assert calls == []

    # 重新輸入金鑰才允許測新網址，而且送出的只有這次輸入的金鑰
    r2 = client.post("/api/system/providers/test", json={
        "id": "p1", "base_url": "https://attacker.example/v1", "model": "m", "api_key": "typed-new-key",
    }, headers=TOKEN_HEADERS)
    assert r2.status_code == 200 and r2.json()["ok"] is True
    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == "https://attacker.example/v1/models"
    assert kwargs["headers"]["Authorization"] == "Bearer typed-new-key"
    assert "stored-secret-value" not in url and "stored-secret-value" not in str(kwargs)

    # 原本儲存的供應商（相同 base_url，尾斜線不計）仍用已儲存金鑰正常測試
    calls.clear()
    r3 = client.post("/api/system/providers/test", json={
        "id": "p1", "base_url": "https://stored.example/v1/", "model": "m",
    }, headers=TOKEN_HEADERS)
    assert r3.status_code == 200 and r3.json()["ok"] is True
    assert calls[0][0] == "https://stored.example/v1/models"
    assert calls[0][1]["headers"]["Authorization"] == "Bearer stored-secret-value"


def test_provider_test_gemini_keeps_key_out_of_query_string(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, {
        "library": str(tmp_path / "lib"),
        "providers": [{
            "id": "g1", "type": "gemini", "name": "G1",
            "base_url": "https://gemini.example/v1beta", "model": "g", "key_env": "W0_GEMINI_KEY",
        }],
    })
    monkeypatch.setenv("W0_GEMINI_KEY", "stored-gemini-secret")
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _FakeResponse({"models": [{"name": "models/gemini-x"}]})

    monkeypatch.setattr(system_api.httpx, "get", fake_get)
    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    r = client.post("/api/system/providers/test", json={"id": "g1", "model": "g"}, headers=TOKEN_HEADERS)
    assert r.status_code == 200 and r.json()["ok"] is True
    url, kwargs = calls[0]
    assert url == "https://gemini.example/v1beta/models"
    assert "stored-gemini-secret" not in url and "key=" not in url
    assert kwargs["headers"]["x-goog-api-key"] == "stored-gemini-secret"


# ---------------------------------------------------------------------------
# (b) ComfyUI SSRF：只允許 http/https + loopback 或 config 已設定主機
# ---------------------------------------------------------------------------
def test_comfy_models_rejects_non_allowlisted_host(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, {
        "library": str(tmp_path / "lib"),
        "comfy": {"url": "http://127.0.0.1:8188", "profiles": {}},
    })
    from modules.t2c import comfy as t2c_comfy
    called = []
    monkeypatch.setattr(t2c_comfy, "available_models", lambda base, timeout=15: called.append(base) or {})
    client = TestClient(cs_app.app, base_url="http://127.0.0.1")

    r = client.get("/api/system/comfy/models", params={"url": "http://169.254.169.254/latest/meta-data"}, headers=TOKEN_HEADERS)
    assert r.status_code == 400 and r.json()["code"] == "bad_comfy_url"
    r2 = client.get("/api/system/comfy/models", params={"url": "file:///etc/passwd"}, headers=TOKEN_HEADERS)
    assert r2.status_code == 400 and r2.json()["code"] == "bad_comfy_url"
    r3 = client.get("/api/system/comfy/models", params={"url": "http://evil.example:8188"}, headers=TOKEN_HEADERS)
    assert r3.status_code == 400
    assert called == []

    # 明確寫在 config.json comfy.url 的區網主機允許
    _use_config(tmp_path, monkeypatch, {
        "library": str(tmp_path / "lib"),
        "comfy": {"url": "http://192.168.1.50:8188", "profiles": {}},
    })
    r4 = client.get("/api/system/comfy/models", params={"url": "http://192.168.1.50:8188"}, headers=TOKEN_HEADERS)
    assert r4.status_code == 200 and r4.json()["ok"] is True
    assert called == ["http://192.168.1.50:8188"]


# ---------------------------------------------------------------------------
# (c) 路徑夾限：layout.file 與 outfit_states_file 都不得逃出專案根目錄
# ---------------------------------------------------------------------------
def test_layout_file_path_escape_rejected_and_relative_still_works(tmp_path):
    proj = SimpleNamespace(root=tmp_path, config={"layout": {"file": "../outside_pages.json", "mode": "merge"}})
    with pytest.raises(layout.LayoutError):
        layout.layout_spec(proj)

    outside = tmp_path.parent / "outside_pages.json"
    proj_abs = SimpleNamespace(root=tmp_path, config={"layout": {"file": str(outside), "mode": "merge"}})
    with pytest.raises(layout.LayoutError):
        layout.layout_spec(proj_abs)

    doc = {"page": {"width_mm": 182, "height_mm": 257, "width_px": 1200},
           "templates": {"t1": {"name": "T", "panels": [[0, 0, 1, 1]]}}}
    (tmp_path / "layouts").mkdir()
    (tmp_path / "layouts" / "custom.json").write_text(json.dumps(doc), encoding="utf-8")
    proj_ok = SimpleNamespace(root=tmp_path, config={"layout": {"file": "layouts/custom.json", "mode": "merge"}})
    path, mode, name = layout.layout_spec(proj_ok)
    assert path == (tmp_path / "layouts" / "custom.json").resolve() and mode == "merge" and name == "layouts/custom.json"
    merged = layout.load_project_pages(proj_ok)
    assert "t1" in merged["templates"]


def test_compile_outfit_states_file_absolute_and_relative_both_work(tmp_path):
    pages_data = layout.load_pages()
    settings = {
        "page": pages_data["page"],
        "style": "black and white manga",
        "negative": "",
        "megapixels": 1.0,
        "candidates": 1,
        "seed_base": 0,
    }
    tpl_box = pages_data["templates"]["2v"]["panels"][0]
    panel = {"slot": 1, "shot": "medium", "angle": "eye", "scene": "x", "characters": []}

    # outfit_states_file 是使用者自選的本機 JSON，允許放在專案外（例如 Downloads）
    outside = tmp_path.parent / "outside_states.json"
    outside.write_text(json.dumps({"custom": {"default": {"positive": "torn clothes"}}}), encoding="utf-8")
    ok_abs = SimpleNamespace(root=tmp_path, characters={}, locations={},
                             config={"candidates": 1, "seed_base": 0, "outfit_states_file": str(outside)})
    job = t2c_compile.compile_panel(ok_abs, {"page": 1, "template": "2v"}, panel, tpl_box, settings)
    assert job["id"]

    (tmp_path / "custom_states.json").write_text(
        json.dumps({"custom": {"default": {"positive": "torn clothes"}}}), encoding="utf-8")
    ok = SimpleNamespace(root=tmp_path, characters={}, locations={},
                         config={"candidates": 1, "seed_base": 0, "outfit_states_file": "custom_states.json"})
    job2 = t2c_compile.compile_panel(ok, {"page": 1, "template": "2v"}, panel, tpl_box, settings)
    assert job2["id"]
    states = look.load_outfit_states(str(layout.project_path(ok, "custom_states.json")), tmp_path)
    assert "custom" in states


# ---------------------------------------------------------------------------
# (d) DOCX 解壓／讀檔上限
# ---------------------------------------------------------------------------
def _docx_bytes(xml: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_oversized_docx_entry_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(studio_config, "load_config", lambda *a, **k: {"import": {"max_upload_mb": 1}})
    xml = b"<w:document>" + b" " * (2 * 1024 * 1024) + b"</w:document>"
    path = tmp_path / "big.docx"
    path.write_bytes(_docx_bytes(xml))
    with pytest.raises(t2c_importer.ImporterError) as exc:
        t2c_importer.read_docx(path)
    assert "太大" in str(exc.value)

    txt = tmp_path / "big.txt"
    txt.write_bytes(b"a" * (2 * 1024 * 1024))
    with pytest.raises(t2c_importer.ImporterError) as exc2:
        t2c_importer.read_source(txt)
    assert "太大" in str(exc2.value)


def test_small_docx_still_reads(tmp_path):
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>第一章 啟程</w:t></w:r></w:p></w:body></w:document>"
    ).encode("utf-8")
    path = tmp_path / "ok.docx"
    path.write_bytes(_docx_bytes(xml))
    assert "第一章 啟程" in t2c_importer.read_docx(path)


# ---------------------------------------------------------------------------
# (e) 敏感 GET 需要 X-FE-Token（不影響其他既有測試）
# ---------------------------------------------------------------------------
def test_sensitive_get_requires_token(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, {
        "library": str(tmp_path / "lib"),
        "comfy": {"url": "http://127.0.0.1:8188", "profiles": {}},
    })
    from modules.t2c import comfy as t2c_comfy
    lists = {"unet": [], "clip": [], "vae": [], "lora": [], "sampler": [], "scheduler": []}
    monkeypatch.setattr(t2c_comfy, "available_models", lambda base, timeout=15: lists)
    client = TestClient(cs_app.app, base_url="http://127.0.0.1")

    r = client.get("/api/system/comfy/models", params={"url": "http://127.0.0.1:8188"})
    assert r.status_code == 403 and r.json()["code"] == "bad_token"
    r2 = client.get("/api/system/comfy/models", params={"url": "http://127.0.0.1:8188"},
                    headers={"X-FE-Token": "wrong-token"})
    assert r2.status_code == 403 and r2.json()["code"] == "bad_token"
    r3 = client.get("/api/system/comfy/models", params={"url": "http://127.0.0.1:8188"}, headers=TOKEN_HEADERS)
    assert r3.status_code == 200 and r3.json()["ok"] is True
