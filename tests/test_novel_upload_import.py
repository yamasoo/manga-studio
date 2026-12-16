"""原著小說上傳（/source/novel-import）：章名、衝突策略、備份、舊章節移除。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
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
BOOK3 = BOOK2 + "\n第3章 尾聲\n\n第三章的內容。\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    studio_config.save_config({"library": str(tmp_path / "projects"), "import": {"max_pages": 6, "max_upload_mb": 1}}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)
    c = TestClient(cs_app.app, base_url="http://127.0.0.1")
    c.headers.update({"X-FE-Token": cs_app.fe.token})
    r = c.post("/api/projects", json={"title": "小說上傳測試", "kind": "novel"})
    assert r.status_code == 201, r.text
    c.pid = r.json()["project"]["id"]
    c.folder = Path(r.json()["project"]["path"])
    return c


def _upload(client, text, name="book.txt", query=""):
    return client.post(
        f"/api/projects/{client.pid}/source/novel-import{query}",
        files=[("files", (name, text.encode("utf-8"), "text/plain"))],
    )


def test_upload_keeps_chapter_titles_in_source_novel(client):
    r = _upload(client, BOOK2)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["written"] == 2
    ch1 = (client.folder / "source" / "novel" / "ch001.txt").read_text(encoding="utf-8")
    assert ch1.startswith("# 第1章 啟程")
    assert "第一章的內容" in ch1
    assert (client.folder / "source" / "novel" / "ch002.txt").is_file()
    assert not (client.folder / "source" / "ch001.txt").exists()
    assert body["warnings"] == [] or isinstance(body["warnings"], list)


def test_upload_default_skips_existing_chapters(client):
    assert _upload(client, BOOK2).status_code == 200
    before = (client.folder / "source" / "novel" / "ch001.txt").read_text(encoding="utf-8")
    r = _upload(client, BOOK2_NEW)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["written"] == 0
    assert body["skipped"] == [1, 2]
    after = (client.folder / "source" / "novel" / "ch001.txt").read_text(encoding="utf-8")
    assert after == before


def test_upload_overwrite_backs_up_and_replaces(client):
    assert _upload(client, BOOK2).status_code == 200
    r = _upload(client, BOOK2_NEW, query="?conflict=overwrite")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["written"] == 2
    assert body["replaced"] == [1, 2]
    assert body["backups"]
    text = (client.folder / "source" / "novel" / "ch001.txt").read_text(encoding="utf-8")
    assert "新啟程" in text and "新的第一章" in text
    backup_dir = client.folder / "build" / "import" / "backup"
    assert list(backup_dir.glob("ch001.txt.*.bak"))


def test_upload_append_maps_after_existing_max(client):
    assert _upload(client, BOOK2).status_code == 200
    r = _upload(client, BOOK2_NEW, query="?conflict=append")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["written"] == 2
    assert body["mapping"] == [{"from": 1, "to": 3}, {"from": 2, "to": 4}]
    assert (client.folder / "source" / "novel" / "ch003.txt").is_file()
    assert (client.folder / "source" / "novel" / "ch004.txt").is_file()
    assert "啟程" in (client.folder / "source" / "novel" / "ch001.txt").read_text(encoding="utf-8")


def test_upload_remove_stale_only_when_explicit(client):
    assert _upload(client, BOOK3).status_code == 200
    assert (client.folder / "source" / "novel" / "ch003.txt").is_file()
    r = _upload(client, BOOK2, query="?conflict=overwrite&remove_stale=true")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["removed"] == [3]
    assert not (client.folder / "source" / "novel" / "ch003.txt").exists()
    backup_dir = client.folder / "build" / "import" / "backup"
    assert list(backup_dir.glob("ch003.txt.*.bak"))


def test_upload_keeps_stale_without_explicit_policy(client):
    assert _upload(client, BOOK3).status_code == 200
    r = _upload(client, BOOK2, query="?conflict=overwrite")
    assert r.status_code == 200, r.text
    assert (client.folder / "source" / "novel" / "ch003.txt").is_file()


def test_upload_preview_writes_nothing_and_reports_renumbering(client):
    text = "第3章 丙\n內文丙。\n第1章 甲\n內文甲。\n"
    r = _upload(client, text, query="?preview_only=true")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preview"] is True
    assert [c["no"] for c in body["chapters"]] == [1, 2]
    assert body["renumbered"] is True
    assert any("重新編號" in w for w in body["warnings"])
    assert not list((client.folder / "source" / "novel").glob("ch*.txt"))


def test_upload_accepts_start_numbering_and_rejects_bad_conflict(client):
    r = _upload(client, BOOK2, query="?numbering=sequential&start=5")
    assert r.status_code == 200, r.text
    assert r.json()["mapping"] == [{"from": 1, "to": 5}, {"from": 2, "to": 6}]
    assert (client.folder / "source" / "novel" / "ch005.txt").is_file()
    bad = _upload(client, BOOK2, query="?conflict=bogus")
    assert bad.status_code == 400
