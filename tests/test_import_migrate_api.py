"""Wave 2 契約測試：整本匯入（/api/import/*）與舊專案／Novel Studio 匯入的 HTTP 層契約。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import app as cs_app
from server import common
from studio import config as studio_config

BOOK2 = "第1章 啟程\n\n第一章的內容。\n\n第2章 歸途\n\n第二章的內容。\n"
BOOK2_NEW = "第1章 新啟程\n\n新的第一章。\n\n第2章 新歸途\n\n新的第二章。\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    studio_config.save_config({"library": str(tmp_path / "projects")}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)
    c = TestClient(cs_app.app, base_url="http://127.0.0.1")
    c.headers.update({"X-FE-Token": cs_app.fe.token})
    r = c.post("/api/projects", json={"title": "匯入契約測試", "kind": "novel"})
    assert r.status_code == 201, r.text
    c.pid = r.json()["project"]["id"]
    c.folder = Path(r.json()["project"]["path"])
    return c


# ---- /api/import/plan 與 /api/import/commit ----------------------------------------

def test_import_plan_writes_nothing_and_commit_skip_keeps_existing(client, tmp_path):
    book = tmp_path / "book.txt"
    book.write_text(BOOK2, encoding="utf-8")

    r = client.post("/api/import/plan", json={"paths": [str(book)]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["no"] for c in body["chapters"]] == [1, 2]
    assert not list((client.folder / "source").glob("ch*.txt")), "plan 不得寫任何檔案"

    r = client.post("/api/import/commit", json={"project": str(client.folder), "paths": [str(book)]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [w["no"] for w in body["written"]] == [1, 2]
    assert body["written"][0]["file"] == "source/ch001.txt"
    ch1 = client.folder / "source" / "ch001.txt"
    assert ch1.is_file()
    first = ch1.read_text(encoding="utf-8")
    assert "第一章的內容" in first

    book.write_text(BOOK2_NEW, encoding="utf-8")
    r = client.post("/api/import/commit", json={"project": str(client.folder), "paths": [str(book)], "conflict": "skip"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["written"] == []
    assert body["skipped"] == [1, 2]
    assert ch1.read_text(encoding="utf-8") == first, "conflict=skip 必須保留既有檔案"

    r = client.post("/api/import/plan", json={"paths": [str(book)]})
    assert r.status_code == 200, r.text
    assert ch1.read_text(encoding="utf-8") == first


def test_import_endpoints_validate_paths_and_conflict(client, tmp_path):
    r = client.post("/api/import/plan", json={})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "bad_path"

    book = tmp_path / "book.txt"
    book.write_text(BOOK2, encoding="utf-8")
    r = client.post("/api/import/commit", json={"project": str(client.folder), "paths": [], "conflict": "bogus"})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "bad_path"
    r = client.post("/api/import/commit", json={"project": str(client.folder), "paths": [str(book)], "conflict": "bogus"})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "import_failed"
    assert not list((client.folder / "source").glob("ch*.txt"))


# ---- /api/projects/import-legacy 與 /api/projects/import-ns -------------------------

def test_import_legacy_http_keeps_artifacts_and_project_yaml_settings(client, tmp_path):
    src = tmp_path / "legacy"
    src.mkdir()
    settings = {
        "title": "舊作", "style_preset": "mono", "reading": "rtl", "comfy_profile": "p1",
        "lettering": {"font": "x"}, "providers": {"default": "a"}, "layout": {"width": 1},
    }
    (src / "project.yaml").write_text(yaml.safe_dump(settings, allow_unicode=True), encoding="utf-8")
    for rel, data in {
        "picks/ch001.json": '{"p1": {"image": "a.png"}}',
        "letters/ch001.json": '{"p1": {"text": "hi"}}',
        "plan/ch001.json": '{"scenes": []}',
        "scenes/ch001.json": '{"scenes": []}',
        "source/ch001.txt": "第一章 啟程\n本文。\n",
        "script/ch001.md": "# script\n",
        "storyboard/ch001.json": "{}",
    }.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")

    r = client.post("/api/projects/import-legacy", json={"source_dir": str(src)})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["kind"] == "text2comics"
    dst = Path(body["project"]["path"])
    assert dst != src
    for rel in ("picks/ch001.json", "letters/ch001.json", "create/plan/ch001.json",
                "create/scenes/ch001.json", "create/script/ch001.md", "source/novel/ch001.txt"):
        assert (dst / rel).is_file(), rel
    merged = yaml.safe_load((dst / "project.yaml").read_text(encoding="utf-8"))
    assert merged["lettering"] == {"font": "x"}
    assert merged["providers"] == {"default": "a"}
    assert merged["comfy_profile"] == "p1"
    assert merged["style_preset"] == "mono"
    assert merged["title"] == "舊作"


def test_import_legacy_http_requires_source_dir(client):
    r = client.post("/api/projects/import-legacy", json={})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "bad_path"


def test_import_ns_http_warns_on_non_utf8_and_orders_chinese_numerals(client, tmp_path):
    ns = tmp_path / "ns_book"
    ms = ns / "manuscript"
    ms.mkdir(parents=True)
    (ns / "book.json").write_text('{"title": "舊書"}', encoding="utf-8")
    (ms / "第一章.md").write_bytes("第一章 啟程\n這是繁體中文的內容。\n".encode("cp950"))
    (ms / "第二章.md").write_text("第二章 結尾\n結束。\n", encoding="utf-8")
    (ms / "第十章.md").write_text("第十章 尾聲\n尾聲。\n", encoding="utf-8")

    r = client.post("/api/projects/import-ns", json={"source_dir": str(ns)})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["kind"] == "novel_studio"
    assert body["chapters"] == 3
    assert body["project"]["title"] == "舊書"
    assert any("不是 UTF-8" in w for w in body["warnings"])
    dst = Path(body["project"]["path"])
    assert "這是繁體中文的內容" in (dst / "source" / "novel" / "ch001.txt").read_text(encoding="utf-8")
    assert "尾聲" in (dst / "source" / "novel" / "ch003.txt").read_text(encoding="utf-8")
    assert (ms / "第十章.md").is_file(), "匯入不得改動來源 NS 目錄"
