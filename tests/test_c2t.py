"""comics2text 單元測試：匯入（CBZ/ZIP/資料夾）、Gemini Vision OCR、劇本匯出與 FastAPI 端點。"""
import json
import sys
import re
import threading
import io
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app as app_mod
from c2t import export, ingest, ocr, settings, workspace


def _png_bytes(color=(240, 240, 240), size=(64, 96)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_cbz(path):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ComicInfo.xml", "<ComicInfo/>")
        zf.writestr("__MACOSX/._p1.png", b"junk")
        zf.writestr("p10.png", _png_bytes((200, 200, 200)))
        zf.writestr("p2.png", _png_bytes((220, 220, 220)))
        zf.writestr("p1.png", _png_bytes((240, 240, 240)))
    return path


def test_ingest_cbz_natural_sort_and_ignores_metadata(tmp_path):
    cbz = _make_cbz(tmp_path / "demo.cbz")
    pages = ingest.ingest_source(cbz, tmp_path / "out_pages")
    assert [p["source"] for p in pages] == ["p1.png", "p2.png", "p10.png"]
    assert [p["file"] for p in pages] == ["p001.png", "p002.png", "p003.png"]


def test_openai_vision_ocr_mock_server(tmp_path, monkeypatch):
    img_path = tmp_path / "p001.png"
    img_path.write_bytes(_png_bytes())
    captured = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            captured["path"] = self.path
            captured["auth"] = self.headers.get("Authorization")
            captured["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
            reply_json = {
                "scene": "黃昏的屋頂",
                "panels": [
                    {
                        "slot": 1,
                        "scene": "少女靠著欄杆望向遠方",
                        "items": [
                            {"kind": "speech", "speaker": "曉雨", "original": "遅いよ！", "translation": "太慢了啦！"},
                            {"kind": "sfx", "speaker": "", "original": "ザワ…", "translation": "沙沙……"},
                        ],
                    }
                ],
            }
            resp = {"choices": [{"message": {"content": json.dumps(reply_json, ensure_ascii=False)}}]}
            raw = json.dumps(resp, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("TEST_C2T_OPENAI_KEY", "sk-secret-key")
        prov = {
            "id": "local_vl",
            "type": "openai",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "model": "gpt-4o-mini",
            "key_env": "TEST_C2T_OPENAI_KEY",
            "json_mode": True,
        }
        res = ocr.ocr_page(prov, img_path, 1, source_lang="日文", target_lang="繁體中文（台灣用語）", reading="rtl")
        assert res["page"] == 1
        assert res["scene"] == "黃昏的屋頂"
        assert res["panels"][0]["items"][0]["translation"] == "太慢了啦！"
        assert captured["auth"] == "Bearer sk-secret-key"
        parts = captured["body"]["messages"][-1]["content"]
        assert any(p.get("type") == "image_url" for p in parts)
    finally:
        srv.shutdown()
        srv.server_close()


def test_export_formats_and_api_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    cbz = _make_cbz(tmp_path / "vol1.cbz")

    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}

    r_imp = client.post("/api/works/import", headers=headers, json={
        "source_path": str(cbz),
        "title": "測試漫畫第一話",
        "source_lang": "日文",
        "target_lang": "繁體中文（台灣用語）",
        "reading": "rtl",
    })
    assert r_imp.status_code == 200
    wid = r_imp.json()["work"]["id"]
    assert len(r_imp.json()["work"]["pages"]) == 3

    r_img = client.get(f"/api/works/{wid}/page/1/image", headers=headers)
    assert r_img.status_code == 200 and r_img.headers["content-type"] == "image/png"

    r_save = client.post(f"/api/works/{wid}/page/1/ocr", headers=headers, json={
        "scene": "教室走廊",
        "panels": [{
            "slot": 1,
            "scene": "主角推開門",
            "items": [
                {"kind": "speech", "speaker": "明", "original": "おはよう", "translation": "早安！"},
                {"kind": "narration", "speaker": "", "original": "朝だった", "translation": "那是個晴朗的早晨。"},
            ],
        }],
    })
    assert r_save.status_code == 200

    for fmt, needle in [
        ("script_md", "- 明：早安！"),
        ("bilingual_md", "早安！　｜　おはよう"),
        ("novel_txt", "明：「早安！」"),
        ("json", '"translation": "早安！"'),
    ]:
        r_exp = client.get(f"/api/works/{wid}/export", params={"format": fmt}, headers=headers)
        assert r_exp.status_code == 200 and needle in r_exp.text


def test_index_injects_fe_token_and_key_falls_back_to_dotenv(tmp_path, monkeypatch):
    # 使用暫存專案根目錄，避免動到真實 config.json / .env
    (tmp_path / "config.example.json").write_text(
        (Path(app_mod.ROOT) / "config.example.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr(app_mod, "ROOT", tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(app_mod.settings, "keyring_available", lambda: False)
    monkeypatch.setattr(app_mod.settings, "keyring_get", lambda _acc: "")

    client = TestClient(app_mod.app, base_url="http://127.0.0.1")

    # 1. 首頁 HTML 必須注入 fe-token 與 no-store
    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "no-store" in (r_idx.headers.get("cache-control") or "")
    m = re.search(r'<meta name="fe-token" content="([^"]+)"', r_idx.text)
    assert m, "index.html 缺少 fe-token meta"
    headers = {"X-FE-Token": m.group(1)}

    # 2. 用頁面注入的權杖儲存設定
    r_get = client.get("/api/settings")
    assert r_get.status_code == 200
    cfg = r_get.json()["settings"]
    cfg["ocr"]["max_edge"] = 1800
    r_save = client.post("/api/settings", headers=headers, json={"settings": cfg})
    assert r_save.status_code == 200
    assert r_save.json()["settings"]["ocr"]["max_edge"] == 1800

    # 3. 沒裝 keyring 時，儲存 API Key 會自動寫入 .env 並能被解析
    r_key = client.post("/api/llm/key", headers=headers, json={"provider": "openai_api", "secret": "sk-test-123"})
    assert r_key.status_code == 200
    body = r_key.json()
    assert body["storage"] == "dotenv"
    oa = next(k for k in body["keys"] if k["id"] == "openai_api")
    assert oa["env_set"] is True and oa["source"] == "dotenv"
    assert (tmp_path / ".env").is_file()
    assert app_mod.settings.resolve_api_key({"id": "openai_api", "key_env": "OPENAI_API_KEY"}, root=tmp_path) == "sk-test-123"


def test_typeset_render_preview_and_cbz_export(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    cbz = _make_cbz(tmp_path / "typeset_demo.cbz")

    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}

    r_imp = client.post("/api/works/import", headers=headers, json={
        "source_path": str(cbz),
        "title": "嵌字測試",
        "reading": "rtl",
    })
    assert r_imp.status_code == 200
    wid = r_imp.json()["work"]["id"]

    # 儲存帶 bbox 與 layout 的 OCR 資料
    payload = {
        "scene": "走廊",
        "panels": [{
            "slot": 1,
            "scene": "角色對話",
            "items": [
                {
                    "kind": "mask",
                    "speaker": "",
                    "original": "",
                    "translation": "",
                    "bbox": [50, 50, 200, 200],
                    "layout": {"bg": "white_rect", "angle": 15},
                },
                {
                    "kind": "speech",
                    "speaker": "曉雨",
                    "original": "遅いよ！",
                    "translation": "太慢了啦！",
                    "bbox": [100, 100, 500, 500],
                    "layout": {"vertical": True, "scale": 1.1, "bg": "bubble", "angle": -12.5},
                },
                {
                    "kind": "sfx",
                    "speaker": "",
                    "original": "ザワ",
                    "translation": "沙沙",
                    "bbox": [600, 600, 850, 900],
                    "layout": {"bg": "outline"},
                },
            ],
        }],
    }
    r_save = client.post(f"/api/works/{wid}/page/1/ocr", headers=headers, json=payload)
    assert r_save.status_code == 200
    saved_items = r_save.json()["panels"][0]["items"]
    assert saved_items[0]["kind"] == "mask" and saved_items[0]["layout"]["angle"] == 15.0
    assert saved_items[1]["bbox"] == [100, 100, 500, 500]
    assert saved_items[1]["layout"]["scale"] == 1.1 and saved_items[1]["layout"]["angle"] == -12.5

    # 純白遮罩不應出現在文字劇本匯出中
    r_md = client.get(f"/api/works/{wid}/export", params={"format": "script_md"})
    assert r_md.status_code == 200 and "太慢了啦！" in r_md.text and "mask" not in r_md.text

    # 1. GET /typeset 回傳有效 PNG
    r_ts = client.get(f"/api/works/{wid}/page/1/typeset")
    assert r_ts.status_code == 200 and r_ts.headers["content-type"] == "image/png"
    with Image.open(BytesIO(r_ts.content)) as im:
        assert im.size == (64, 96)

    # 2. POST /typeset/preview 即時渲染草稿
    r_prev = client.post(f"/api/works/{wid}/page/1/typeset/preview", headers=headers, json=payload)
    assert r_prev.status_code == 200 and r_prev.headers["content-type"] == "image/png"

    # 2b. POST /typeset/save 同時存檔 rendered/p001.png 並出現在 work.rendered_done_pages
    r_ts_save = client.post(f"/api/works/{wid}/page/1/typeset/save", headers=headers, json=payload)
    assert r_ts_save.status_code == 200
    assert workspace.page_rendered_path(tmp_path / "works", wid, 1).is_file()
    assert 1 in client.get(f"/api/works/{wid}").json()["work"]["rendered_done_pages"]

    # 2c. POST /convert_chinese 支援繁簡互換
    r_sc = client.post(f"/api/works/{wid}/convert_chinese", headers=headers, json={"mode": "sc", "page": 1})
    assert r_sc.status_code == 200 and r_sc.json()["converted_pages"] == 1
    assert client.get(f"/api/works/{wid}/page/1/ocr").json()["panels"][0]["items"][1]["translation"] == "太慢了啦！"
    r_tw = client.post(f"/api/works/{wid}/convert_chinese", headers=headers, json={"mode": "tw"})
    assert r_tw.status_code == 200 and r_tw.json()["converted_pages"] == 1

    # 3. GET /export/cbz 打包整本翻譯 CBZ（共 3 頁）
    r_cbz = client.get(f"/api/works/{wid}/export/cbz")
    assert r_cbz.status_code == 200
    with zipfile.ZipFile(BytesIO(r_cbz.content), "r") as zf:
        assert sorted(zf.namelist()) == ["p001.png", "p002.png", "p003.png"]

    # 4. 特殊字元（⋯、♡、☆）與超長重複符號／貼邊文字不觸發 DecompressionBombError
    toks = app_mod.typeset.tokenize("不⋯沒那樣的♡☆" + "…" * 200, vertical=True)
    assert any("…" in u[1] for u in toks)
    fnt = app_mod.typeset.pick_font_for_text("dialogue", 20, "♡")
    assert fnt is not None
    edge_payload = {
        "scene": "",
        "panels": [{"slot": 1, "scene": "", "items": [{
            "kind": "speech", "speaker": "", "original": "",
            "translation": "…" * 200 + "AAAAAAAAAABBBBBBBBBBCCCCCCCCCC",
            "bbox": [0, 0, 150, 150],
        }]}],
    }
    r_edge = client.post(f"/api/works/{wid}/page/1/typeset/preview", headers=headers, json=edge_payload)
    assert r_edge.status_code == 200


def test_vision_local_status_and_clean_base_pipeline(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    monkeypatch.setattr(app_mod, "MODELS", tmp_path / "models")
    cbz = _make_cbz(tmp_path / "clean_demo.cbz")

    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}

    # 1. 模型狀態 API
    r_m = client.get("/api/vision/models")
    assert r_m.status_code == 200
    st = r_m.json()
    assert st["runtime"] is True
    assert st["ready"] is False
    assert {"ctd", "lama", "manga_ocr_enc", "manga_ocr_dec", "manga_ocr_vocab"}.issubset(set(st["models"].keys()))

    # 2. 匯入作品並放入一張假無字底圖（clean/p001.png），確認優先使用無字底圖
    r_imp = client.post("/api/works/import", headers=headers, json={"source_path": str(cbz), "title": "無痕測試"})
    wid = r_imp.json()["work"]["id"]
    clean_p = workspace.page_clean_path(tmp_path / "works", wid, 1)
    clean_p.parent.mkdir(parents=True, exist_ok=True)
    clean_p.write_bytes(_png_bytes((250, 250, 250)))

    r_work = client.get(f"/api/works/{wid}")
    assert r_work.status_code == 200 and 1 in r_work.json()["work"]["clean_done_pages"]
    r_clean = client.get(f"/api/works/{wid}/page/1/clean")
    assert r_clean.status_code == 200 and r_clean.headers["content-type"] == "image/png"

    # 3. align_boxes_to_ocr 對齊既有台詞並切為透明無底
    ocr_doc = {
        "page": 1,
        "scene": "",
        "panels": [{"slot": 1, "scene": "", "items": [
            {"kind": "speech", "speaker": "A", "original": "hi", "translation": "嗨", "bbox": [110, 120, 310, 320]}
        ]}],
    }
    aligned = app_mod.vision_local.align_boxes_to_ocr(ocr_doc, [[100, 110, 300, 310]])
    it = aligned["panels"][0]["items"][0]
    assert it["bbox"] == [100, 110, 300, 310]
    assert it["layout"]["bg"] == "none"

    # 4. manga-ocr WordPiece 解碼測試
    vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", "お", "##はよう", "！"]
    assert app_mod.vision_local.decode_manga_tokens([2, 5, 6, 7, 3], vocab) == "おはよう！"


def test_local_ocr_llamacpp_pipeline(tmp_path, monkeypatch):
    img_path = tmp_path / "p001.png"
    img_path.write_bytes(_png_bytes())

    monkeypatch.setattr(
        app_mod.vision_local, "detect_comic_text",
        lambda *_a, **_kw: {"boxes": [[100, 150, 320, 420]], "mask": Image.new("L", (64, 96), 0)},
    )
    monkeypatch.setattr(
        app_mod.vision_local, "ocr_manga_page_boxes",
        lambda *_a, **_kw: [{"bbox": [100, 150, 320, 420], "text": "ありがとう！"}],
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            req_json = json.loads(self.rfile.read(length).decode("utf-8"))
            assert "ありがとう！" in req_json["messages"][-1]["content"]
            reply = {
                "scene": "道謝",
                "panels": [{
                    "slot": 1,
                    "scene": "角色微笑",
                    "items": [{
                        "kind": "speech",
                        "speaker": "小春",
                        "original": "ありがとう！",
                        "translation": "謝謝你！",
                        "bbox": [100, 150, 320, 420],
                    }],
                }],
            }
            raw = json.dumps({"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        prov = {
            "id": "local_ocr_llamacpp",
            "type": "local_ocr",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "model": "default",
            "key_env": "",
            "json_mode": True,
        }
        res = ocr.ocr_page(prov, img_path, 1, models_dir=tmp_path / "models")
        assert res["panels"][0]["items"][0]["translation"] == "謝謝你！"
        assert res["panels"][0]["items"][0]["bbox"] == [100, 150, 320, 420]
    finally:
        srv.shutdown()
        srv.server_close()


def test_llama_mgr_defaults_to_sakura_and_line_by_line_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "MODELS", tmp_path / "models")
    info = app_mod.llama_mgr.resolve_config({"llama": {"server_bin": ""}}, tmp_path / "models")
    assert info["using_default_model"] is True
    assert info["model_path"].endswith("sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf")

    # 測試 Sakura 逐框翻譯模式（不需模型吐 JSON）
    img_path = tmp_path / "p001.png"
    img_path.write_bytes(_png_bytes())
    monkeypatch.setattr(
        app_mod.vision_local, "detect_comic_text",
        lambda *_a, **_kw: {"boxes": [[100, 200, 300, 400]], "mask": Image.new("L", (64, 96), 0)},
    )
    monkeypatch.setattr(
        app_mod.vision_local, "ocr_manga_page_boxes",
        lambda *_a, **_kw: [{"bbox": [100, 200, 300, 400], "text": "おはよう"}],
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            assert "response_format" not in req
            raw = json.dumps({"choices": [{"message": {"content": "每一件都既优秀又可靠呢♪"}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        prov = {
            "id": "local_ocr_llamacpp",
            "type": "local_ocr",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "model": "default",
            "key_env": "",
        }
        res = ocr.ocr_page(
            prov, img_path, 1,
            target_lang="繁體中文（台灣用語）",
            models_dir=tmp_path / "models",
            llama_model_path=str(tmp_path / "models" / "sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf"),
        )
        assert res["panels"][0]["items"][0]["original"] == "おはよう"
        assert res["panels"][0]["items"][0]["translation"] == "每一件都既優秀又可靠呢♪"
        assert res["panels"][0]["items"][0]["bbox"] == [100, 200, 300, 400]

        client = TestClient(app_mod.app, base_url="http://127.0.0.1")
        r_fonts = client.get("/api/fonts")
        assert r_fonts.status_code == 200
        assert any(f["id"] == "auto" for f in r_fonts.json()["fonts"])
    finally:
        srv.shutdown()
        srv.server_close()


class _FakeJob:
    stopping = False

    def set(self, **_kw):
        pass

    def say(self, *_a, **_kw):
        pass

    def checkpoint(self):
        pass


def test_page_context_prefers_scene_then_last_lines():
    assert ocr.page_context({"scene": "兩人在教室道別", "panels": []}) == "兩人在教室道別"
    doc = {"scene": "", "panels": [{"items": [
        {"original": "a", "translation": "甲"},
        {"original": "b", "translation": "乙"},
        {"original": "c", "translation": "丙"},
        {"original": "d", "translation": "丁"},
    ]}]}
    assert ocr.page_context(doc) == "b → 乙；c → 丙；d → 丁"
    assert ocr.page_context({"scene": "無文字頁", "panels": []}) == ""


def test_book_auto_passes_previous_page_context(tmp_path, monkeypatch):
    wdir = tmp_path / "works"
    mdir = tmp_path / "models"
    cbz = _make_cbz(tmp_path / "ctx.cbz")
    meta = workspace.create_work(wdir, cbz, title="脈絡測試")
    wid = meta["id"]

    seen = []

    def fake_ocr_page(_prov, _img, pno, **kw):
        seen.append((pno, kw.get("context")))
        return {"scene": "", "panels": [{"slot": 1, "items": [{
            "kind": "speech", "original": "原文%d" % pno, "translation": "譯文%d" % pno,
            "bbox": [100, 100, 300, 300],
        }]}]}

    monkeypatch.setattr(app_mod.ocr, "ocr_page", fake_ocr_page)
    monkeypatch.setattr(app_mod.vision_local, "models_status", lambda *_a, **_kw: {"ready": False})
    monkeypatch.setattr(app_mod.typeset, "render_page", lambda *_a, **_kw: None)
    monkeypatch.setattr(app_mod, "_cfg", lambda: {
        "providers": [{"id": "ext", "type": "openai", "base_url": "https://example.invalid/v1", "model": "m"}],
        "default_provider": "ext",
    })

    app_mod._book_auto_task(_FakeJob(), str(wdir), str(mdir), wid)
    assert seen[0] == (1, "")
    assert seen[1] == (2, "原文1 → 譯文1")
    assert seen[2] == (3, "原文2 → 譯文2")


def test_detect_comic_text_reuses_result_for_same_image(tmp_path, monkeypatch):
    from c2t import vision_local
    img = tmp_path / "p001.png"
    img.write_bytes(_png_bytes())
    calls = []

    def fake_uncached(*_a, **_kw):
        calls.append(1)
        return {"boxes": [[10, 20, 300, 400]], "mask": Image.new("L", (64, 96), 0)}

    vision_local.clear_detect_cache()
    monkeypatch.setattr(vision_local, "_detect_comic_text_uncached", fake_uncached)
    a = vision_local.detect_comic_text(img, tmp_path / "models")
    a["boxes"][0][0] = 999  # 呼叫端修改不可污染快取
    b = vision_local.detect_comic_text(img, tmp_path / "models")
    assert len(calls) == 1
    assert b["boxes"] == [[10, 20, 300, 400]]
    vision_local.detect_comic_text(img, tmp_path / "models", reading="ltr")
    assert len(calls) == 2
    vision_local.clear_detect_cache()


def test_is_degenerate_detects_runaway_repetition():
    assert ocr.is_degenerate("おはよう", "早安") is False
    assert ocr.is_degenerate("ドドドドドド", "轟轟轟轟轟轟") is False
    assert ocr.is_degenerate("おはよう", "早安早安早安早安早安早安早安早安早安早安早安早安早安") is True
    assert ocr.is_degenerate("おはよう", "") is True


def _sakura_mock(reply_fn):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            text = req["messages"][-1]["content"].rsplit("：\n", 1)[1]
            requests.append(text)
            raw = json.dumps({"choices": [{"message": {"content": reply_fn(text)}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prov = {"id": "local", "type": "local_ocr", "base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1",
            "model": "sakura-1.5b", "key_env": ""}
    return srv, prov, requests


_SAKURA_BLOCKS = [
    {"bbox": [10, 10, 100, 100], "text": "おはよう"},
    {"bbox": [200, 10, 300, 100], "text": "元気？"},
    {"bbox": [400, 10, 500, 100], "text": "うん"},
]


def test_sakura_translates_whole_page_in_one_request():
    table = {"おはよう": "早安", "元気？": "還好嗎？", "うん": "嗯"}
    srv, prov, requests = _sakura_mock(lambda t: "\n".join(table[x] for x in t.split("\n")))
    try:
        res = ocr._translate_blocks_line_by_line(prov, _SAKURA_BLOCKS, 1)
    finally:
        srv.shutdown()
        srv.server_close()
    assert len(requests) == 1
    items = res["panels"][0]["items"]
    assert [i["translation"] for i in items] == ["早安", "還好嗎？", "嗯"]
    assert [i["bbox"] for i in items] == [b["bbox"] for b in _SAKURA_BLOCKS]


def test_sakura_falls_back_per_box_and_flags_degenerate_output():
    def reply(text):
        if "\n" in text:
            return "早安還好嗎？嗯"  # 行數對不上 → 退回逐框
        if text == "うん":
            return "嗯" * 40  # 退化輸出 → 保留原文並標記
        return {"おはよう": "早安", "元気？": "還好嗎？"}[text]

    srv, prov, requests = _sakura_mock(reply)
    try:
        res = ocr._translate_blocks_line_by_line(prov, _SAKURA_BLOCKS, 1)
    finally:
        srv.shutdown()
        srv.server_close()
    items = res["panels"][0]["items"]
    assert [i["translation"] for i in items] == ["早安", "還好嗎？", "うん"]
    assert items[2]["review"] is True and "review" not in items[0]
    assert len(requests) == 1 + 2 + 2  # 1 次整頁 + 2 框各 1 次 + 退化框重試 2 次


def test_glossary_parse_formats_and_match():
    from c2t import glossary
    text = "# 原文\t譯文\t備註\n花子\t花子\t女主角\n山田花子->山田花子 #全名\n無效行\nアキラ\t阿明\n"
    entries = glossary.parse(text)
    assert [e["src"] for e in entries] == ["花子", "山田花子", "アキラ"]
    assert entries[1]["note"] == "全名"
    hits = glossary.match(entries, ["山田花子さん、おはよう"])
    assert [e["src"] for e in hits] == ["山田花子", "花子"]  # 長詞優先、沒出現的アキラ不送
    assert glossary.parse(glossary.to_tsv(entries)) == entries


def test_sakura_prompt_includes_only_matched_glossary():
    seen = []
    srv, prov, _ = _sakura_mock(lambda t: "\n".join("譯" for _ in t.split("\n")))
    orig_chat = ocr.vlm.chat_text

    def spy(p, sys_prompt, user_prompt, **kw):
        seen.append(user_prompt)
        return orig_chat(p, sys_prompt, user_prompt, **kw)

    ocr.vlm.chat_text = spy
    try:
        terms = [{"src": "元気", "dst": "精神", "note": ""}, {"src": "アキラ", "dst": "阿明", "note": "男主角"}]
        ocr._translate_blocks_line_by_line(prov, _SAKURA_BLOCKS, 1, glossary=terms)
    finally:
        ocr.vlm.chat_text = orig_chat
        srv.shutdown()
        srv.server_close()
    assert len(seen) == 1
    assert seen[0].startswith("根据以下术语表（可以为空）：\n元気->精神\n")
    assert "アキラ" not in seen[0]


def test_glossary_and_find_replace_api(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}
    wid = client.post("/api/works/import", headers=headers, json={
        "source_path": str(_make_cbz(tmp_path / "g.cbz")), "title": "術語測試",
    }).json()["work"]["id"]

    r = client.post(f"/api/works/{wid}/glossary", headers=headers, json={"tsv": "アキラ\t阿明\t男主角\n"})
    assert r.status_code == 200 and r.json()["count"] == 1
    assert client.get(f"/api/works/{wid}/glossary").json()["entries"][0]["dst"] == "阿明"
    assert "アキラ\t阿明\t男主角" in client.get(f"/api/works/{wid}/glossary.tsv").text
    assert client.post(f"/api/works/{wid}/glossary", json={"tsv": "a\tb"}).status_code == 403  # 沒帶 Token
    assert client.get("/api/works/nope/glossary").status_code == 404

    for pno, tr in ((1, "阿亮你好"), (2, "阿亮！阿亮！")):
        client.post(f"/api/works/{wid}/page/{pno}/ocr", headers=headers, json={"panels": [{"items": [
            {"kind": "speech", "original": "アキラ", "translation": tr}]}]})
    r = client.post(f"/api/works/{wid}/replace", headers=headers,
                    json={"find": "阿亮", "replace": "阿明", "dry_run": True})
    assert r.json()["total"] == 3 and [p["page"] for p in r.json()["pages"]] == [1, 2]
    assert client.get(f"/api/works/{wid}/page/2/ocr").json()["panels"][0]["items"][0]["translation"] == "阿亮！阿亮！"
    client.post(f"/api/works/{wid}/replace", headers=headers, json={"find": "阿亮", "replace": "阿明"})
    assert client.get(f"/api/works/{wid}/page/2/ocr").json()["panels"][0]["items"][0]["translation"] == "阿明！阿明！"
    assert client.post(f"/api/works/{wid}/replace", headers=headers, json={"find": ""}).status_code == 400


def test_speakers_api_collects_used_names_and_glossary_characters(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}
    wid = client.post("/api/works/import", headers=headers, json={
        "source_path": str(_make_cbz(tmp_path / "s.cbz")), "title": "說話者測試",
    }).json()["work"]["id"]
    client.post(f"/api/works/{wid}/page/1/ocr", headers=headers, json={"panels": [{"items": [
        {"kind": "speech", "speaker": "小春", "translation": "早"},
        {"kind": "speech", "speaker": "阿明", "translation": "嗨"},
        {"kind": "speech", "speaker": "小春", "translation": "走吧"},
    ]}]})
    client.post(f"/api/works/{wid}/glossary", headers=headers,
                json={"tsv": "アキラ\t阿明\t男主角\nユキ\t小雪\t配角\n学校\t學校\t地名\n"})
    res = client.get(f"/api/works/{wid}/speakers").json()
    assert res["speakers"] == ["小春", "阿明", "小雪"]
    assert res["counts"] == {"小春": 2, "阿明": 1}


def _lines_text(lines):
    return ["".join(u[1] for u in line) for line in lines]


def test_break_lines_accepts_per_line_limits():
    ts = app_mod.typeset
    units = ts.tokenize("一二三四五六七八九", vertical=True)
    assert _lines_text(ts.break_lines(units, [2, 4, 3])) == ["一二", "三四五六", "七八九"]
    assert _lines_text(ts.break_lines(units, 4)) == ["一二三四", "五六七八", "九"]


def test_layout_text_stays_inside_region_and_avoids_single_char_line():
    ts = app_mod.typeset
    for region in (ts.TextRegion.rect(120, 300), ts.TextRegion.ellipse(160, 320)):
        for text in ("所以不是營利性質，所以會費也是實收實付☆", "果然还是……", "是的♪雖然僭越，但由我來擔任主辦"):
            lay = ts.layout_text(text, region, vertical=True, max_cell=80)
            assert lay.fits and not lay.widow, (text, _lines_text(lay.lines))
            drop = str.maketrans("", "", "，。、")
            assert "".join(_lines_text(lay.lines)).translate(drop) == ts.vertical_punct(text).translate(drop)
            assert not any(t[-1:] in "，。、" for t in _lines_text(lay.lines))   # 行尾不印逗號句號
            w, _h = ts.block_size(lay.lines, lay.cell, vertical=True)
            assert w <= region.w + 0.5
            assert len(set(lay.starts)) == 1                                       # 各欄起點對齊
            for line, (_x, s, e), top in zip(lay.lines, lay.slots, lay.starts):
                assert top >= s - 0.5 and top + ts._span(line) * lay.cell <= e + 0.5
    # 同樣的方框，新的搜尋找出的字級不小於舊版線性縮小的結果（舊版 120×300、15 字約 28px）
    cell, _lines = ts.fit_text_in_box("是的♪雖然僭越，但由我來擔任主辦", 124, 310, vertical=True, fill_ratio=0.97)
    assert cell >= 30
    # 一個字一行在整段只有兩個字以內時不算
    assert not ts.has_widow([[["c", "嗯", 1.0]], [["c", "。", 1.0]]])
    assert ts.has_widow(ts.break_lines(ts.tokenize("果然还是……", True), 3))


def test_semantic_breaks_prefer_commas_and_keep_last_line_longer_than_one():
    ts = app_mod.typeset
    units = ts.tokenize("看吧，我們這些主婦不是很容易運動不足嗎？", True)
    lines, _cost = ts.break_semantic(units, [9, 9, 9])
    texts = _lines_text(lines)
    assert texts[0] == "看吧"                         # 在逗號處換行，逗號不印
    assert all(len(t) >= 2 for t in texts)
    lines, _cost = ts.break_semantic(ts.tokenize("果然還是……好", True), [6, 6])
    assert len(_lines_text(lines)[-1]) >= 2           # 末行不只一個字
    # 語助詞不放在行首
    lines, _cost = ts.break_semantic(ts.tokenize("我覺得應該能樂在其中繼續下去喔", True), [8, 8])
    assert not _lines_text(lines)[1].startswith("喔")


def _bubble_page(tmp_path, ellipses, boxes, texts):
    from PIL import ImageDraw
    img = Image.new("RGB", (600, 600), (110, 110, 110))
    d = ImageDraw.Draw(img)
    for e in ellipses:
        d.ellipse(e, fill=(255, 255, 255), outline=(0, 0, 0), width=4)
    for e in ellipses:  # 雙泡泡：先畫外框再把內部補白，中間就只剩一條細腰
        d.ellipse((e[0] + 4, e[1] + 4, e[2] - 4, e[3] - 4), fill=(255, 255, 255))
    path = tmp_path / "clean.png"
    img.save(path)
    items = [{"kind": "speech", "original": "あ" * 8, "translation": t, "layout": {"bg": "none"},
              "bbox": [b[1] / 0.6, b[0] / 0.6, b[3] / 0.6, b[2] / 0.6]} for b, t in zip(boxes, texts)]
    return path, {"panels": [{"items": items}]}


def test_render_uses_whole_bubble_on_clean_base_and_keeps_text_inside(tmp_path):
    import numpy as np
    ts = app_mod.typeset
    ell = (150, 60, 450, 540)
    path, doc = _bubble_page(tmp_path, [ell], [(260, 210, 340, 390)], ["這是一句比較長的翻譯台詞，要盡量放大"])
    gray = np.asarray(Image.open(path).convert("L"))
    bub = ts.find_bubble(gray, (260, 210, 340, 390))
    assert bub is not None
    region = ts.bubble_region(bub)
    assert region.w > 200 and region.h > 400   # 比原本 80×180 的文字框大得多
    small = ts.layout_text(doc["panels"][0]["items"][0]["translation"], ts.shape_region((260, 210, 340, 390), "none", 0.97))
    big = ts.layout_text(doc["panels"][0]["items"][0]["translation"], region, max_cell=200)
    assert big.cell > small.cell * 1.8
    out = np.asarray(ts.render_page(path, doc, clean_base=True).convert("L")).astype(int)
    changed = np.abs(out - gray) > 40
    yy, xx = np.nonzero(changed)
    assert len(xx) > 500
    cx, cy, rx, ry = 300, 300, 150 - 4, 240 - 4
    assert (((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1.0).all()   # 字全部在泡泡內
    # 背景不是白底（沒有被框住）時不往外找，退回原本的文字框
    assert ts.find_bubble(gray, (10, 10, 60, 120)) is None


def test_double_bubble_is_split_between_its_text_boxes(tmp_path):
    import numpy as np
    ts = app_mod.typeset
    ells = [(260, 30, 540, 330), (120, 230, 400, 560)]
    boxes = [(380, 80, 470, 250), (160, 350, 250, 520)]
    path, doc = _bubble_page(tmp_path, ells, boxes, ["右上那一塊的台詞內容", "左下那一塊的台詞，比較長一點的內容"])
    gray = np.asarray(Image.open(path).convert("L"))
    bub = ts.find_bubble(gray, boxes[0])
    assert bub is not None and ts.bubble_contains(bub, boxes[1])
    parts = ts.split_bubble(bub, boxes)
    a, b = (ts.bubble_region(p) for p in parts)
    assert not (parts[0][0] & parts[1][0]).any()
    assert a.ox > 250 and a.oy < 100 and b.ox < 200 and b.oy + b.h > 450
    # 兩段字畫出來不重疊：各自的欄位都在自己那一塊裡
    for reg, text in ((a, doc["panels"][0]["items"][0]["translation"]), (b, doc["panels"][0]["items"][1]["translation"])):
        lay = ts.layout_text(text, reg, max_cell=200)
        assert lay.fits and lay.cell > 25
    ts.render_page(path, doc, clean_base=True)


def test_book_auto_page_range_resumes_without_touching_manual_edits(tmp_path, monkeypatch):
    wdir = tmp_path / "works"
    mdir = tmp_path / "models"
    meta = workspace.create_work(wdir, _make_cbz(tmp_path / "range.cbz"), title="範圍測試")
    wid = meta["id"]
    # 第 2 頁已手動修改過譯文，第 3 頁已經有成品圖
    edited = {"scene": "", "panels": [{"slot": 1, "items": [{
        "kind": "speech", "original": "原文2", "translation": "我手動改的", "bbox": [10, 10, 200, 200]}]}]}
    workspace.save_page_ocr(wdir, wid, 2, edited)
    ren3 = workspace.page_rendered_path(wdir, wid, 3)
    ren3.parent.mkdir(parents=True, exist_ok=True)
    ren3.write_bytes(b"old")
    workspace.save_page_ocr(wdir, wid, 3, {"scene": "", "panels": [{"slot": 1, "items": [{
        "kind": "speech", "original": "原文3", "translation": "譯文3", "bbox": [10, 10, 200, 200]}]}]})

    ocr_calls, rendered = [], []

    def fake_ocr_page(_prov, _img, pno, **kw):
        ocr_calls.append(pno)
        return {"scene": "", "panels": [{"slot": 1, "items": [{
            "kind": "speech", "original": "原文%d" % pno, "translation": "譯文%d" % pno, "bbox": [100, 100, 300, 300]}]}]}

    monkeypatch.setattr(app_mod.ocr, "ocr_page", fake_ocr_page)
    monkeypatch.setattr(app_mod.vision_local, "models_status", lambda *_a, **_kw: {"ready": False})
    monkeypatch.setattr(app_mod.typeset, "render_page",
                        lambda _img, doc, **kw: rendered.append((kw["out_path"].name, doc["panels"][0]["items"][0]["translation"])))
    monkeypatch.setattr(app_mod, "_cfg", lambda: {
        "providers": [{"id": "ext", "type": "openai", "base_url": "https://example.invalid/v1", "model": "m"}],
        "default_provider": "ext",
    })

    res = app_mod._book_auto_task(_FakeJob(), str(wdir), str(mdir), wid, start=2, end=3)
    assert ocr_calls == []                                   # 第 1 頁不在範圍；第 2 頁沿用；第 3 頁略過
    assert rendered == [("p002.png", "我手動改的")]
    assert workspace.read_page_ocr(wdir, wid, 2)["panels"][0]["items"][0]["translation"] == "我手動改的"
    assert res["summary"].startswith("第 2～3 頁")
    rendered.clear()
    app_mod._book_auto_task(_FakeJob(), str(wdir), str(mdir), wid, start=3, end=3, retypeset=True)
    assert ocr_calls == [] and rendered == [("p003.png", "譯文3")]
    app_mod._book_auto_task(_FakeJob(), str(wdir), str(mdir), wid, start=1, end=1)
    assert ocr_calls == [1]
    with pytest.raises(app_mod.JobError):
        app_mod._book_auto_task(_FakeJob(), str(wdir), str(mdir), wid, start=50, end=60)


def test_speakers_list_pages_and_whole_name_rename(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}
    wid = client.post("/api/works/import", headers=headers, json={
        "source_path": str(_make_cbz(tmp_path / "sp.cbz")), "title": "說話者總表",
    }).json()["work"]["id"]
    client.post(f"/api/works/{wid}/page/1/ocr", headers=headers, json={"panels": [{"items": [
        {"kind": "speech", "speaker": "小春", "translation": "早"},
        {"kind": "speech", "speaker": "小春子", "translation": "嗨"},
        {"kind": "speech", "speaker": "", "translation": "誰？"},
        {"kind": "sfx", "translation": "咚"},
    ]}]})
    client.post(f"/api/works/{wid}/page/3/ocr", headers=headers, json={"panels": [{"items": [
        {"kind": "thought", "speaker": "小春", "translation": "……"}]}]})
    res = client.get(f"/api/works/{wid}/speakers").json()
    assert res["pages"] == {"小春": [1, 3], "小春子": [1]}
    assert res["lines"] == 4 and res["unnamed"] == 1
    r = client.post(f"/api/works/{wid}/replace", headers=headers,
                    json={"find": "小春", "replace": "阿春", "field": "speaker", "whole": True}).json()
    assert r["total"] == 2
    res = client.get(f"/api/works/{wid}/speakers").json()
    assert res["counts"] == {"阿春": 2, "小春子": 1}


def _fake_faces(rng, centers, per, noise=0.25):
    import numpy as np
    rows = []
    for c in centers:
        for _ in range(per):
            v = c + rng.normal(0, noise, c.shape)
            rows.append(v / np.linalg.norm(v))
    return np.asarray(rows, dtype=np.float32)


def test_cast_clusters_faces_and_names_follow_labels():
    import numpy as np
    from c2t import cast
    rng = np.random.default_rng(0)
    centers = [rng.normal(0, 1, 64) for _ in range(3)]
    centers = [c / np.linalg.norm(c) for c in centers]
    mat = _fake_faces(rng, centers, 6, noise=0.05)
    keys = ["%d:%d" % (i // 3 + 1, i % 3) for i in range(len(mat))]
    labels = cast.cluster(mat, 0.72)
    assert len(set(labels)) == 3
    assert len(set(labels[:6])) == 1 and len(set(labels[6:12])) == 1
    groups = cast.build_groups(keys, mat, labels, {keys[0]: "小春", keys[6]: cast.SKIP})
    names = {g["name"] for g in groups}
    assert "小春" in names and cast.SKIP in names and "" in names
    got = cast.assign_names(keys, mat, groups)
    assert got[keys[3]][0] == "小春" and got[keys[3]][2] is False
    assert got[keys[8]][0] is None          # 標成「不是角色」的那組
    assert got[keys[14]][0] is None         # 沒命名、也不像已命名的組


def test_cast_api_detect_label_and_apply_speakers(tmp_path, monkeypatch):
    import numpy as np
    from c2t import cast, magi_env
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    monkeypatch.setattr(app_mod, "MODELS", tmp_path / "models")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}
    wid = client.post("/api/works/import", headers=headers, json={
        "source_path": str(_make_cbz(tmp_path / "cast.cbz")), "title": "圖鑑",
    }).json()["work"]["id"]
    root = workspace.work_dir(tmp_path / "works", wid)
    # 第 1、2 頁各有兩句台詞；頁面 1000×2000
    for pno in (1, 2):
        client.post(f"/api/works/{wid}/page/{pno}/ocr", headers=headers, json={"panels": [{"items": [
            {"kind": "speech", "translation": "A%d" % pno, "bbox": [100, 100, 200, 300]},
            {"kind": "speech", "translation": "B%d" % pno, "bbox": [500, 500, 600, 700], "speaker": "手填"},
        ]}]})

    # 假的 Magi 工作程式：照 job.json 寫出偵測結果與特徵
    rng = np.random.default_rng(1)
    a, b = (v / np.linalg.norm(v) for v in rng.normal(0, 1, (2, 32)))
    fake = tmp_path / "fake_worker.py"
    fake.write_text(
        "import json,sys,numpy as np\n"
        "job=json.load(open(sys.argv[-1],encoding='utf-8'));out=job['out_dir']\n"
        "a=np.array(%r,dtype=np.float32);b=np.array(%r,dtype=np.float32)\n"
        "data={'pages':{}}\n"
        "for i,p in enumerate(job['pages'],1):\n"
        "  data['pages'][str(p['page'])]={'size':[1000,2000],'texts':[[110,220,290,390],[510,1010,690,1190]],"
        "'characters':[[0,0,50,50],[60,60,120,120]],'assoc':[[0,0],[1,1]]}\n"
        "  np.save(out+'/emb_p%%03d.npy'%%p['page'],np.stack([a,b]))\n"
        "  print(json.dumps({'page':p['page'],'done':i,'total':len(job['pages']),'characters':2,'texts':2}),flush=True)\n"
        "json.dump(data,open(out+'/detections.json','w'))\n" % (a.tolist(), b.tolist()),
        encoding="utf-8")
    monkeypatch.setattr(magi_env, "status", lambda _m, _c=None: {"ready": True})
    monkeypatch.setattr(magi_env, "worker_command", lambda _m, job, _r, _c=None: [sys.executable, str(fake), str(job)])
    monkeypatch.setattr(magi_env, "child_env", lambda _m: None)
    res = app_mod._magi_detect_task(_FakeJob(), str(tmp_path / "works"), str(tmp_path / "models"), wid, 1, 2)
    assert "2 頁" in res["summary"] and "4 個角色" in res["summary"]

    st = client.get(f"/api/works/{wid}/cast").json()
    assert st["faces"] == 4 and len(st["groups"]) == 2 and st["pages_detected"] == [1, 2]
    g0 = st["groups"][0]
    assert sorted(f["key"].split(":")[1] for f in g0["faces"]) in (["0", "0"], ["1", "1"])
    first_is_a = g0["keys"][0].endswith(":0")
    client.post(f"/api/works/{wid}/cast/label", headers=headers, json={"keys": g0["keys"], "name": "小春"})
    preview = client.post(f"/api/works/{wid}/cast/apply", headers=headers, json={"dry_run": True}).json()
    assert preview["dry_run"] and client.get(f"/api/works/{wid}/page/1/ocr").json()["panels"][0]["items"][0]["speaker"] == ""
    res = client.post(f"/api/works/{wid}/cast/apply", headers=headers, json={}).json()
    items = client.get(f"/api/works/{wid}/page/1/ocr").json()["panels"][0]["items"]
    if first_is_a:
        assert res["changed"] == 2 and items[0]["speaker"] == "小春" and items[1]["speaker"] == "手填"
    else:
        assert res["changed"] == 0 and items[1]["speaker"] == "手填"   # 手填的不覆蓋
        res = client.post(f"/api/works/{wid}/cast/apply", headers=headers, json={"overwrite": True}).json()
        assert res["changed"] == 2
    assert client.get(f"/api/works/{wid}/cast/face/1/0").status_code == 404   # 假工作程式沒存裁切圖
    ctx_img = client.get(f"/api/works/{wid}/cast/context/1/0")
    assert ctx_img.status_code == 200 and ctx_img.headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/works/{wid}/cast/context/1/9").status_code == 404

    # 已命名的圖鑑：一鍵完成前的準備會沿用已偵測的頁，之後新頁自動填說話者（不覆蓋手填）
    wdir = str(tmp_path / "works")
    assert app_mod._cast_prepare(_FakeJob(), wdir, str(tmp_path / "models"), wid, [1, 2]) is True
    doc = client.get(f"/api/works/{wid}/page/2/ocr").json()
    for it in doc["panels"][0]["items"]:
        it["speaker"] = ""
    client.post(f"/api/works/{wid}/page/2/ocr", headers=headers, json={"panels": doc["panels"]})
    changed, _flagged, pages = app_mod._cast_autofill(wdir, wid, [2])
    assert changed >= 1 and [p["page"] for p in pages] == [2]

    # 評估工具：拿已填的說話者當答案，跑得完、輸出表格
    import subprocess
    out = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "tools" / "cast_eval.py"), str(root)],
                         capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    assert "| full | average+同頁 | normal |" in out.stdout


def test_magi_env_install_steps_and_status(tmp_path, monkeypatch):
    from c2t import magi_env
    monkeypatch.setenv("HF_HOME", str(tmp_path / "userhf"))
    st = magi_env.status(tmp_path)
    assert st["ready"] is False and st["env"] is False
    steps = magi_env.install_steps(tmp_path, base_python="python3")
    assert steps[0][1][:3] == ["python3", "-m", "venv"]
    assert any("download.pytorch.org/whl/cpu" in " ".join(cmd) for _l, cmd in steps)
    assert any("transformers==4.44.2" in cmd for _l, cmd in steps)
    assert magi_env.MODEL_REPO in steps[-1][1]


def test_magi_env_reuses_user_python_and_hf_cache(tmp_path, monkeypatch):
    from c2t import magi_env
    user_hf = tmp_path / "userhf"
    monkeypatch.setenv("HF_HOME", str(user_hf))
    for repo in (magi_env.MODEL_REPO,) + magi_env.EXTRA_REPOS:
        (user_hf / "hub" / ("models--" + repo.replace("/", "--"))).mkdir(parents=True)
    py = tmp_path / "python.exe"
    py.write_bytes(b"")
    cfg = {"magi": {"python": str(py)}}
    st = magi_env.status(tmp_path / "models", cfg)
    assert st["ready"] and st["python"] == "custom" and st["model_source"] == "hf_cache"
    assert magi_env.child_env(tmp_path / "models")["HF_HOME"] == str(user_hf)   # 沿用原本快取
    assert magi_env.worker_command(tmp_path / "models", "job.json", tmp_path, cfg)[0] == str(py)
    assert magi_env.status(tmp_path / "models", {"magi": {"python": str(tmp_path / "nope.exe")}})["ready"] is False


def test_settings_accepts_magi_section(tmp_path):
    target = tmp_path / "config.json"
    target.write_text('{"magi": {"python": "", "threads": 4}}', encoding="utf-8")
    saved = settings.save({"magi": {"python": "py.exe"}}, path=target)
    assert saved["magi"] == {"python": "py.exe", "threads": 4}


def test_cast_average_linkage_resists_chaining_and_respects_cannot_link():
    import time
    import numpy as np
    from c2t import cast
    # 一串漸變的臉：相鄰很像、頭尾很不像 → 不該全部併成一組
    t = np.linspace(0, np.pi / 2, 30)
    chain = np.stack([np.cos(t), np.sin(t)] + [np.zeros_like(t)] * 6, axis=1).astype(np.float32)
    labels = cast.cluster(chain, 0.9)
    assert len(set(labels)) > 2
    # 兩張幾乎一樣的臉，但同頁不同人 → 不能同組
    a = np.array([[1, 0, 0], [0.999, 0.04, 0], [0, 1, 0]], dtype=np.float32)
    a /= np.linalg.norm(a, axis=1, keepdims=True)
    assert len(set(cast.cluster(a, 0.8))) == 2
    assert len(set(cast.cluster(a, 0.8, np.array([[0, 1]])))) == 3
    data = {"pages": {"1": {"page_clusters": [0, 1]}, "2": {"page_clusters": [0, 0]}}}
    assert cast.cannot_link(["1:0", "1:1", "2:0", "2:1"], data).tolist() == [[0, 1]]
    # 整本書規模（約 1500 張臉）要在幾秒內分完
    rng = np.random.default_rng(0)
    big = _fake_faces(rng, [c / np.linalg.norm(c) for c in rng.normal(0, 1, (30, 64))], 50, noise=0.04)
    t0 = time.perf_counter()
    got = cast.cluster(big, cast.threshold_for(big, "normal"))
    assert time.perf_counter() - t0 < 10
    assert 25 <= len(set(got)) <= 40


def test_export_whole_book_cbz_zip_pdf_with_missing_page_modes(tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}
    wid = client.post("/api/works/import", headers=headers, json={
        "source_path": str(_make_cbz(tmp_path / "book.cbz")), "title": "整本：測試/1",
    }).json()["work"]["id"]
    wdir = str(tmp_path / "works")
    # 只有第 2 頁有成品圖（用紅色好辨認）
    ren = workspace.page_rendered_path(wdir, wid, 2)
    ren.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (200, 200), (255, 0, 0)).save(ren)

    res = app_mod._export_book_task(_FakeJob(), wdir, wid, "cbz", "original")
    assert "成品圖 1 頁" in res["text"] and "原圖 2 頁" in res["text"]
    r = client.get(res["download"])
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert zf.namelist() == ["p001.png", "p002.png", "p003.png"]
        assert Image.open(io.BytesIO(zf.read("p002.png"))).getpixel((5, 5)) == (255, 0, 0)

    res = app_mod._export_book_task(_FakeJob(), wdir, wid, "zip", "skip")
    with zipfile.ZipFile(io.BytesIO(client.get(res["download"]).content)) as zf:
        assert zf.namelist() == ["p002.png"]
    assert "略過 2 頁" in res["text"]

    res = app_mod._export_book_task(_FakeJob(), wdir, wid, "pdf", "original")
    pdf = client.get(res["download"]).content
    import re
    assert pdf.startswith(b"%PDF") and re.findall(rb"/Count (\d+)", pdf)[-1] == b"3"   # 逐頁附加，最後的頁面樹有 3 頁

    # API：格式檢查、未匯出過的格式回 404
    assert client.post("/api/task/export_book", headers=headers, json={"work_id": wid, "format": "rar"}).status_code == 400
    assert client.get(f"/api/works/{wid}/export/book/file?format=pdf").status_code == 200
    import shutil
    shutil.rmtree(workspace.work_dir(wdir, wid) / "exports")
    assert client.get(f"/api/works/{wid}/export/book/file?format=cbz").status_code == 404
    # 全部略過又沒成品圖 → 明確錯誤
    ren.unlink()
    with pytest.raises(app_mod.JobError):
        app_mod._export_book_task(_FakeJob(), wdir, wid, "cbz", "skip")


def test_bootstrap_check_only_runs_without_installing():
    import subprocess
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, str(root / "tools" / "bootstrap.py"), "--skip-install", "--check"],
                         capture_output=True, text=True, encoding="utf-8", cwd=str(root))
    assert out.returncode == 0, out.stdout + out.stderr
    assert "檢查完成" in out.stdout
    bat = (root / "start.bat").read_bytes()
    assert b"\r\n" in bat and b"tools\\bootstrap.py" in bat


def test_vertical_ascii_dots_become_ellipsis_and_symbols_stick_to_previous_line():
    ts = app_mod.typeset
    texts = [u[1] for u in ts.tokenize("不，沒那樣的...畢竟", True)]
    assert "…" in texts and "." not in "".join(texts)
    lines, _c = ts.break_semantic(ts.tokenize("哈啊啊……♡鹹鹹的", True), [6, 6])
    assert not _lines_text(lines)[1].startswith("♡")


def _psd_layers(data):
    """極簡 PSD 解析（測試用）：回傳 (寬, 高, [(名稱, 是否顯示, (上, 左, 下, 右))])。"""
    import struct
    assert data[:4] == b"8BPS"
    ver, ch, h, w, depth, mode = struct.unpack(">H6xHIIHH", data[4:26])
    assert (ver, ch, depth, mode) == (1, 3, 8, 3)
    pos = 26
    for _ in range(2):                                   # 色彩模式資料、影像資源
        pos += 4 + struct.unpack(">I", data[pos:pos + 4])[0]
    pos += 8                                             # 圖層與遮罩區長度、圖層資訊長度
    count = struct.unpack(">h", data[pos:pos + 2])[0]
    pos += 2
    out = []
    for _ in range(abs(count)):
        t, l, b, r, nch = struct.unpack(">iiiiH", data[pos:pos + 18])
        pos += 18 + nch * 6
        assert data[pos:pos + 8] == b"8BIMnorm"
        flags = data[pos + 10]
        pos += 12
        extra_len = struct.unpack(">I", data[pos:pos + 4])[0]
        extra = data[pos + 4:pos + 4 + extra_len]
        pos += 4 + extra_len
        i = extra.index(b"8BIMluni")
        n = struct.unpack(">I", extra[i + 12:i + 16])[0]
        name = extra[i + 16:i + 16 + 2 * n].decode("utf-16-be")
        out.append((name, not flags & 2, (t, l, b, r)))
    return w, h, out


def test_psd_writer_packbits_roundtrip_and_layer_records():
    from PIL import Image

    from c2t import psd

    def unpack(buf):
        out, i = bytearray(), 0
        while i < len(buf):
            n = buf[i]
            i += 1
            if n < 128:
                out += buf[i:i + n + 1]
                i += n + 1
            elif n > 128:
                out += bytes([buf[i]]) * (257 - n)
                i += 1
        return bytes(out)

    for row in (b"", b"a", b"aaaa", b"ab" * 200, b"\x00" * 1000 + b"xyz" + b"\xff" * 3, bytes(range(256)) * 2):
        assert unpack(psd._packbits_row(row)) == row
    comp = Image.new("RGB", (40, 30), (10, 20, 30))
    layer = Image.new("RGBA", (5, 6), (255, 0, 0, 128))
    buf = io.BytesIO()
    psd.write_psd(buf, comp, [
        {"name": "原圖", "image": comp.convert("RGBA"), "visible": False},
        {"name": "01 對話：你好", "image": layer, "left": 7, "top": 3},
    ])
    w, h, layers = _psd_layers(buf.getvalue())
    assert (w, h) == (40, 30)
    assert layers == [("原圖", False, (0, 0, 30, 40)), ("01 對話：你好", True, (3, 7, 9, 12))]


def test_layered_psd_export_single_page_and_range_zip(tmp_path, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(app_mod, "WORKS", tmp_path / "works")
    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": app_mod.fe.token}
    wid = client.post("/api/works/import", headers=headers, json={
        "source_path": str(_make_cbz(tmp_path / "book.cbz")), "title": "分層",
    }).json()["work"]["id"]
    wdir = str(tmp_path / "works")
    assert client.post(f"/api/works/{wid}/page/2/ocr", headers=headers, json={"panels": [{"slot": 1, "items": [
        {"kind": "speech", "original": "おはよう", "translation": "早安……今天也要加油", "bbox": [100, 300, 700, 700]},
        {"kind": "sfx", "original": "ドン", "translation": "咚", "bbox": [750, 100, 950, 400]},
    ]}]}).status_code == 200
    clean = workspace.work_dir(wdir, wid) / "clean" / "p002.png"
    clean.parent.mkdir(parents=True, exist_ok=True)
    size = Image.open(workspace.page_image_path(wdir, wid, 2)).size
    Image.new("RGB", size, (250, 250, 250)).save(clean)

    r = client.get(f"/api/works/{wid}/page/2/psd")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    w, h, layers = _psd_layers(r.content)
    assert (w, h) == size
    names = [n for n, _v, _b in layers]
    assert names[:2] == ["原圖", "無字底圖"] and not layers[0][1]          # 有無字底圖時原圖預設隱藏
    assert len(names) == 4 and names[2].startswith("01 ") and "早安" in names[2] and names[3].startswith("02 ")
    assert client.get(f"/api/works/{wid}/page/99/psd").status_code == 404

    res = app_mod._export_book_task(_FakeJob(), wdir, wid, "psd", "original", 2, 3)
    assert "第 2～3 頁共 2 個" in res["text"]
    r = client.get(res["download"])
    assert r.status_code == 200 and "%E5%88%86%E5%B1%A4PSD.zip" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert zf.namelist() == ["p002.psd", "p003.psd"]
        assert [n for n, _v, _b in _psd_layers(zf.read("p003.psd"))[2]] == ["原圖"]   # 沒譯文、沒底圖：只有原圖層
    assert client.post("/api/task/export_book", headers=headers,
                       json={"work_id": wid, "format": "psd", "start": "x"}).status_code == 400


def test_index_versions_static_assets_so_updates_skip_browser_cache():
    client = TestClient(app_mod.app, base_url="http://127.0.0.1")
    r = client.get("/")
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
    import re
    js = re.findall(r'src="(/static/app\.js\?v=\d+)"', r.text)
    assert js and client.get(js[0]).status_code == 200
    assert re.search(r'href="/fekit/css/base\.css\?v=\d+"', r.text)


def test_text_stays_in_its_box_when_white_area_leaks_into_a_bigger_white_shape():
    """白底沒被框線圍住、連到旁邊更大的白色區塊（例如白色液體連到臉）時，字不能跑到那塊大白底的正中間。"""
    import numpy as np
    from PIL import ImageDraw

    from c2t import typeset
    img = Image.new("RGB", (600, 500), (90, 90, 90))
    d = ImageDraw.Draw(img)
    d.ellipse((220, 140, 560, 460), fill=(255, 255, 255), outline=(0, 0, 0), width=4)
    d.rectangle((80, 90, 290, 200), fill=(255, 255, 255))
    box = (95, 100, 225, 190)
    gray = np.asarray(img.convert("L"))
    bub = typeset.find_bubble(gray, box)
    assert bub is not None                                   # 會連到大白底：舊做法排字中心跑到圓的中間
    reg = typeset.bubble_region(bub)
    assert not typeset._near_box(reg, box)
    anchored = typeset.anchored_region(bub, box)
    assert anchored is None or typeset._near_box(anchored, box)
    # 真的對話框（被框線圍住）照樣用整個泡泡
    ok = Image.new("RGB", (400, 400), (90, 90, 90))
    ImageDraw.Draw(ok).ellipse((60, 60, 340, 340), fill=(255, 255, 255), outline=(0, 0, 0), width=4)
    b2 = typeset.find_bubble(np.asarray(ok.convert("L")), (160, 130, 240, 270))
    r1, r2 = typeset.bubble_region(b2), typeset.anchored_region(b2, (160, 130, 240, 270))
    assert (r1.ox, r1.oy, r1.w, r1.h) == (r2.ox, r2.oy, r2.w, r2.h)


def _joined_page(joined=True):
    import numpy as np
    from PIL import ImageDraw
    img = Image.new("L", (600, 700), 120)
    d = ImageDraw.Draw(img)
    circles = [(240, 60, 540, 360), (80, 260, 380, 620)] if joined else [(120, 120, 480, 600)]
    for c in circles:
        d.ellipse(c, fill=255, outline=0, width=5)
    for x0, y0, x1, y1 in circles:          # 擦掉重疊處的框線，變成一個連體泡泡
        d.ellipse((x0 + 6, y0 + 6, x1 - 6, y1 - 6), fill=255)
    mask = Image.new("L", img.size, 0)
    md = ImageDraw.Draw(mask)
    cols = [(370, 120, 430, 300), (180, 360, 260, 560)] if joined else [(240, 200, 290, 520), (310, 200, 360, 520)]
    for c in cols:
        md.rectangle(c, fill=255)
        d.rectangle(c, fill=30)              # 原稿上的字是深色的
    return np.asarray(img), np.asarray(mask), cols


def test_joined_bubble_box_is_split_but_single_bubble_is_kept():
    from c2t import joined

    gray, mask, cols = _joined_page(joined=True)
    merged = (180, 120, 430, 560)
    parts = joined.split_box(gray, mask, merged)
    assert len(parts) == 2
    for (x0, y0, x1, y1), (cx0, cy0, cx1, cy1) in zip(sorted(parts), sorted(cols)):
        assert abs(x0 - cx0) <= 2 and abs(y0 - cy0) <= 2 and abs(x1 - cx1) <= 2 and abs(y1 - cy1) <= 2
    # 一般的單一橢圓泡泡，就算裡面有兩欄字也不拆
    gray, mask, cols = _joined_page(joined=False)
    assert joined.split_box(gray, mask, (240, 200, 360, 520)) == [(240, 200, 360, 520)]
    # 0–1000 座標版本會回報拆了哪個框
    gray, mask, _cols = _joined_page(joined=True)
    h, w = gray.shape
    box = [round(120 * 1000 / h), round(180 * 1000 / w), round(560 * 1000 / h), round(430 * 1000 / w)]
    boxes, info = joined.split_boxes_1000(gray, mask, [box])
    assert len(boxes) == 2 and info == [(box, boxes)]


def test_align_keeps_old_box_that_covers_a_split_joined_bubble():
    orig = [100, 100, 600, 600]
    kids = [[100, 350, 300, 600], [400, 100, 600, 350]]
    doc = {"panels": [{"items": [{"kind": "speech", "original": "あ", "translation": "啊", "bbox": list(orig)}]}]}
    out = app_mod.vision_local.align_boxes_to_ocr(doc, kids, [(orig, kids)])
    assert out["panels"][0]["items"][0]["bbox"] == orig
    # 已經手動拆好的兩句，各自對到一半
    doc = {"panels": [{"items": [
        {"kind": "speech", "original": "あ", "translation": "啊", "bbox": [110, 360, 290, 590]},
        {"kind": "speech", "original": "い", "translation": "咿", "bbox": [410, 110, 590, 340]},
    ]}]}
    out = app_mod.vision_local.align_boxes_to_ocr(doc, kids, [(orig, kids)])
    assert [it["bbox"] for it in out["panels"][0]["items"]] == kids
