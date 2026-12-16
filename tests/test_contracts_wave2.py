"""Wave 2 契約測試：章節 API（plan／scenes／deps）、outline HTTP、匯出與 export-file 驗證。

全部經 FastAPI TestClient 打真實路由；設定與作品庫指向 tmp_path，
不碰真實 config.json 與 projects/。
"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import app as cs_app
from modules.t2c import deps
from server import common
from studio import config as studio_config
from studio.t2c_adapter import UnifiedT2CProject

BOOK = {
    "logline": "少年在浮空島尋找失落的機械心臟",
    "main_plot": "主角離島冒險，最後回到故鄉",
    "theme": "成長與放手",
    "tone": "溫暖冒險",
    "world_rules": "浮空島靠蒸氣懸浮",
    "character_arcs": "主角從怕事變得有擔當",
}


def _png_bytes(size=(16, 16), color=(200, 200, 200)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    studio_config.save_config({"library": str(tmp_path / "projects")}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)
    c = TestClient(cs_app.app, base_url="http://127.0.0.1")
    c.headers.update({"X-FE-Token": cs_app.fe.token})
    r = c.post("/api/projects", json={"title": "契約測試", "kind": "novel"})
    assert r.status_code == 201, r.text
    c.pid = r.json()["project"]["id"]
    c.folder = Path(r.json()["project"]["path"])
    return c


def _project(c):
    return str(c.folder)


def _save_source(c, text="原著一"):
    r = c.post("/api/chapter/source", json={"project": _project(c), "chapter": 1, "text": text})
    assert r.status_code == 200, r.text
    return r


def _templates(c):
    r = c.get("/api/chapter/plan", params={"project": _project(c), "chapter": 1})
    assert r.status_code == 200, r.text
    return r.json()["templates"]


def _valid_plan(templates, title="契約章"):
    name, meta = next((k, v) for k, v in sorted(templates.items()) if int(v["panels"]) >= 1)
    count = int(meta["panels"])
    return {
        "title": title,
        "pages": [{
            "page": 1,
            "template": name,
            "purpose": "定場",
            "panels": [{"slot": i, "beat": "第 %d 格發生的事" % i} for i in range(1, count + 1)],
        }],
    }


def _storyboard_page(page=1, template="2v", panels=2):
    return {
        "page": page,
        "template": template,
        "panels": [{"slot": i, "id": "p%03d_k%d" % (page, i)} for i in range(1, panels + 1)],
    }


def _write_storyboard(folder, pages):
    path = folder / "create" / "storyboard" / "ch001.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"chapter": 1, "pages": pages}, ensure_ascii=False), encoding="utf-8")
    return path


def _write_page(folder, page=1):
    path = folder / "pages" / "ch001" / ("p%03d.png" % page)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png_bytes())
    return path


# ---- 章節 API（plan／scenes） -------------------------------------------------------

def test_chapter_plan_get_empty_lists_templates_and_accepts_project_id(client):
    r = client.get("/api/chapter/plan", params={"project": _project(client), "chapter": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["plan"] is None
    assert body["issues"] == []
    assert body["path"].endswith("ch001.json")
    assert body["templates"]
    for row in body["templates"].values():
        assert {"name", "panels"} <= set(row)

    by_pid = client.get("/api/chapter/plan", params={"project": client.pid, "chapter": 1})
    assert by_pid.status_code == 200, by_pid.text
    assert by_pid.json()["templates"] == body["templates"]


def test_chapter_plan_post_rejects_invalid_and_writes_nothing(client):
    _save_source(client)
    plan_file = client.folder / "create" / "plan" / "ch001.json"
    r = client.post("/api/chapter/plan", json={"project": _project(client), "chapter": 1, "plan": {"pages": []}})
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["code"] == "save_failed"
    assert "沒有存檔" in body["error"]
    assert not plan_file.exists()

    r = client.post("/api/chapter/plan", json={"project": _project(client), "chapter": 1, "plan": "{not json"})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "save_failed"
    assert "JSON" in r.json()["error"]
    assert not plan_file.exists()


def test_chapter_plan_post_valid_roundtrip(client):
    _save_source(client)
    templates = _templates(client)
    plan = _valid_plan(templates)
    r = client.post("/api/chapter/plan", json={"project": _project(client), "chapter": 1, "plan": plan})
    assert r.status_code == 200, r.text
    body = r.json()
    assert Path(body["path"]).is_file()
    assert isinstance(body["issues"], list)

    g = client.get("/api/chapter/plan", params={"project": _project(client), "chapter": 1})
    assert g.status_code == 200, g.text
    saved = g.json()["plan"]
    assert saved["chapter"] == 1
    assert saved["version"] == 1
    assert saved["title"] == "契約章"
    assert saved["pages"][0]["template"] == plan["pages"][0]["template"]
    assert len(saved["pages"][0]["panels"]) == len(plan["pages"][0]["panels"])
    assert g.json()["issues"] == [] or isinstance(g.json()["issues"], list)


def test_chapter_get_rejects_bad_chapter_number(client):
    r = client.get("/api/chapter/plan", params={"project": _project(client), "chapter": 0})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "bad_chapter"


def _valid_scenes(text="原著一"):
    return {"scenes": [{
        "setting_en": "A quiet rooftop at dusk",
        "cast": [],
        "lines": [{"type": "narration", "text": text, "source_para": 1}],
    }]}


def test_chapter_scenes_get_empty_then_post_roundtrip(client):
    r = client.get("/api/chapter/scenes", params={"project": _project(client), "chapter": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scenes"] is None and body["exists"] is False
    assert body["path"].endswith("ch001.json")

    _save_source(client, "原著一")
    scenes_file = client.folder / "create" / "scenes" / "ch001.json"

    bad = client.post("/api/chapter/scenes", json={"project": _project(client), "chapter": 1, "scenes": {"scenes": []}})
    assert bad.status_code == 400, bad.text
    assert bad.json()["code"] == "save_failed"
    assert "沒有存檔" in bad.json()["error"]
    assert not scenes_file.exists()

    bad = client.post("/api/chapter/scenes", json={"project": _project(client), "chapter": 1, "scenes": ["not", "a", "doc"]})
    assert bad.status_code == 400, bad.text
    assert bad.json()["code"] == "save_failed"

    doc = _valid_scenes()
    ok = client.post("/api/chapter/scenes", json={"project": _project(client), "chapter": 1, "scenes": doc})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert Path(body["path"]) == scenes_file.resolve()
    assert body["scenes"]["chapter"] == 1
    assert body["scenes"]["version"] >= 1
    assert body["scenes"]["scenes"] == doc["scenes"]
    assert body["issues"] == []

    g = client.get("/api/chapter/scenes", params={"project": _project(client), "chapter": 1})
    assert g.status_code == 200, g.text
    assert g.json()["exists"] is True
    assert g.json()["scenes"] == body["scenes"]
    report = client.folder / "build" / "adapt" / "ch001_scenes_fidelity.md"
    assert report.is_file()
    assert "忠實" in g.json()["fidelity"]
    assert "100%" in g.json()["fidelity"]


# ---- deps／stale（HTTP GET /api/deps） ---------------------------------------------

def test_deps_http_reports_ok_then_stale_after_source_edit(client):
    _save_source(client, "原著一")
    plan = _valid_plan(_templates(client))
    r = client.post("/api/chapter/plan", json={"project": _project(client), "chapter": 1, "plan": plan})
    assert r.status_code == 200, r.text
    deps.record(UnifiedT2CProject(client.folder), 1, "plan")
    assert (client.folder / "build" / "deps" / "ch001.json").is_file()
    plan_file = client.folder / "create" / "plan" / "ch001.json"
    before = plan_file.read_text(encoding="utf-8")

    r = client.get("/api/deps", params={"project": _project(client), "chapter": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chapter"] == 1
    assert body["stages"]["plan"]["state"] == "ok"
    assert body["stages"]["scenes"]["state"] == "missing"
    assert body["stages"]["source_changed"] is False

    # 透過 HTTP 改原著：plan 應標成 stale，但不得自動重生產物。
    r = client.post("/api/chapter/source", json={"project": _project(client), "chapter": 1, "text": "原著二"})
    assert r.status_code == 200, r.text
    r = client.get("/api/deps", params={"project": _project(client), "chapter": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stages"]["plan"]["state"] == "stale"
    assert "原著" in body["stages"]["plan"]["reasons"]
    assert body["stages"]["source_changed"] is True
    assert plan_file.read_text(encoding="utf-8") == before


def test_deps_http_missing_project_and_non_integer_chapter(client):
    r = client.get("/api/deps")
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "bad_project"

    r = client.get("/api/deps", params={"project": _project(client), "chapter": "abc"})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "invalid"


# ---- outline（HTTP） ---------------------------------------------------------------

def test_outline_http_overview_save_and_validation(client):
    r = client.get("/api/outline/overview", params={"project": _project(client)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body["book"], dict)
    assert body["book_fields"]
    assert isinstance(body["outlines"], dict)
    assert isinstance(body["volumes"], list)
    assert isinstance(body["world"], dict)

    bad = client.post("/api/outline/book", json={"project": _project(client), "book": {"logline": "只有一句"}})
    assert bad.status_code == 400, bad.text
    assert bad.json()["code"] == "outline_failed"
    assert "主題" in bad.json()["error"]

    r = client.post("/api/outline/book", json={"project": _project(client), "book": BOOK})
    assert r.status_code == 200, r.text
    assert r.json()["book"]["theme"] == BOOK["theme"]

    r = client.post("/api/outline/volume", json={"project": _project(client), "no": 1,
                                                "volume": {"title": "第一卷", "goal": "g", "chapters": [{"no": 1, "function": "起"}]}})
    assert r.status_code == 200, r.text
    assert r.json()["volumes"][0]["title"] == "第一卷"

    r = client.post("/api/outline/chapter", json={"project": _project(client), "chapter": 2,
                                                 "outline": {"title": "相遇", "volume": 1, "summary": "s", "beats": ["b1"], "hook": "h"}})
    assert r.status_code == 200, r.text
    assert r.json()["outline"]["chapter"] == 2

    r = client.post("/api/outline/world", json={"project": _project(client), "world": {"setting": "浮空島", "rules": ["r1"]}})
    assert r.status_code == 200, r.text
    assert r.json()["world"]["setting"] == "浮空島"

    ov = client.get("/api/outline/overview", params={"project": _project(client)})
    assert ov.status_code == 200, ov.text
    data = ov.json()
    assert data["book"]["logline"] == BOOK["logline"]
    assert "2" in data["outlines"]
    assert data["outlines"]["2"]["title"] == "相遇"
    assert data["world"]["rules"] == ["r1"]
    assert 1 in data["chapters"] and 2 in data["chapters"]  # 1 來自卷綱配置、2 來自章綱

    w = client.get("/api/outline/world", params={"project": _project(client)})
    assert w.status_code == 200 and w.json()["world"]["setting"] == "浮空島"


def test_outline_http_missing_project_is_clean_error(client):
    r = client.get("/api/outline/overview")
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "bad_project"


# ---- 匯出契約 ----------------------------------------------------------------------

def test_chapter_export_missing_pages_errors_cleanly(client):
    _write_storyboard(client.folder, [_storyboard_page(1), _storyboard_page(2)])
    r = client.get("/api/chapter/export", params={"project": _project(client), "chapter": 1, "format": "pdf"})
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["code"] == "export_failed"
    assert "QA 檢查未通過" in body["error"]
    assert "第 1 頁還沒有輸出頁面" in body["error"]
    assert "第 2 頁還沒有輸出頁面" in body["error"]
    assert "不能用 override 跳過" in body["error"]
    assert not (client.folder / "out" / "ch001.pdf").exists()


def test_chapter_export_without_storyboard_errors_cleanly(client):
    r = client.get("/api/chapter/export", params={"project": _project(client), "chapter": 1, "format": "pdf"})
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["code"] == "export_failed"
    assert "分鏡" in body["error"]


def test_chapter_export_unknown_page_and_bad_format(client):
    _write_storyboard(client.folder, [_storyboard_page(1)])
    r = client.get("/api/chapter/export", params={"project": _project(client), "chapter": 1, "format": "pdf", "page": 2})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "export_failed"
    assert "分鏡裡沒有第 2 頁" in r.json()["error"]

    r = client.get("/api/chapter/export", params={"project": _project(client), "chapter": 1, "format": "mobi"})
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["code"] == "export_failed"
    assert "格式" in body["error"]
    assert not (client.folder / "out" / "ch001.mobi").exists()


def test_chapter_export_pdf_and_cbz_contract(client):
    _write_storyboard(client.folder, [_storyboard_page(1)])
    _write_page(client.folder, 1)

    r = client.get("/api/chapter/export", params={"project": _project(client), "chapter": 1, "format": "pdf"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content.startswith(b"%PDF-1.4")
    assert "ch001.pdf" in r.headers.get("content-disposition", "")
    assert (client.folder / "out" / "ch001.pdf").is_file()

    r = client.get("/api/chapter/export", params={"project": _project(client), "chapter": 1, "format": "cbz"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/vnd.comicbook+zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        names = set(zf.namelist())
    assert names == {"p001.png", "ComicInfo.xml"}
    assert (client.folder / "out" / "ch001.cbz").is_file()


def test_create_api_export_validation_and_bytes(client):
    _write_storyboard(client.folder, [_storyboard_page(1)])
    bad = client.get(f"/api/create/{client.pid}/chapters/1/export/mobi")
    assert bad.status_code == 400, bad.text
    assert bad.json()["code"] == "bad_fmt"

    miss = client.get(f"/api/create/{client.pid}/chapters/1/export/pdf")
    assert miss.status_code == 400, miss.text
    assert miss.json()["code"] == "export_failed"
    assert "還沒有輸出頁面" in miss.json()["error"]

    _write_page(client.folder, 1)
    ok = client.get(f"/api/create/{client.pid}/chapters/1/export/cbz")
    assert ok.status_code == 200, ok.text
    with zipfile.ZipFile(io.BytesIO(ok.content)) as zf:
        assert "p001.png" in zf.namelist()


def test_export_file_validates_name_and_serves_existing_output(client):
    out_dir = client.folder / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ch001.pdf").write_bytes(b"%PDF-1.4\n")
    (out_dir / ".hidden.pdf").write_bytes(b"x")
    (out_dir / "sub").mkdir()
    (out_dir / "sub" / "ch001.pdf").write_bytes(b"x")
    (client.folder / "comic.json").write_text("{}", encoding="utf-8")

    ok = client.get("/api/chapter/export-file", params={"project": _project(client), "file": "ch001.pdf"})
    assert ok.status_code == 200, ok.text
    assert ok.headers["content-type"].startswith("application/pdf")
    assert ok.content == b"%PDF-1.4\n"

    for name in ("", "../comic.json", "..\\comic.json", "sub/ch001.pdf", "sub\\ch001.pdf", ".hidden.pdf", "/etc/passwd"):
        r = client.get("/api/chapter/export-file", params={"project": _project(client), "file": name})
        assert r.status_code == 400, (name, r.status_code, r.text)
        assert r.json()["code"] == "bad_file", (name, r.text)

    miss = client.get("/api/chapter/export-file", params={"project": _project(client), "file": "nope.pdf"})
    assert miss.status_code == 404, miss.text
    assert miss.json()["code"] == "not_found"


# ---- 前端 → 後端字面路由契約 ---------------------------------------------------------

def test_t2c_frontend_literal_api_calls_are_registered():
    schema_paths = cs_app.app.openapi().get("paths") or {}
    routes = {path: {method.upper() for method in ops} for path, ops in schema_paths.items()}
    pattern = re.compile(r"""T2C\.(get|post|run)\(\s*["\'](/api/[^"\']+)["\']""")
    to_http = {"get": "GET", "post": "POST", "run": "POST"}
    missing = []
    for js in sorted((ROOT / "web" / "static" / "t2c").glob("*.js")):
        for method, path in pattern.findall(js.read_text(encoding="utf-8")):
            http = to_http[method]
            if path not in routes or http not in routes[path]:
                missing.append((js.name, http, path))
    assert missing == [], f"前端呼叫的 API 沒有對應的後端路由：{missing}"
