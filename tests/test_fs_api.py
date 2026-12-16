"""檔案瀏覽 API（GET /api/fs/list）測試：目錄列表、副檔名篩選、路徑安全與唯讀。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import app as cs_app
from server import fs_api

TOKEN_HEADERS = {"X-FE-Token": cs_app.fe.token}


@pytest.fixture()
def client():
    return TestClient(cs_app.app, base_url="http://127.0.0.1")


@pytest.fixture()
def tree(tmp_path, monkeypatch):
    (tmp_path / "b_dir").mkdir()
    (tmp_path / "a_dir").mkdir()
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "novel.txt").write_text("x", encoding="utf-8")
    (tmp_path / "notes.MD").write_text("hello", encoding="utf-8")
    (tmp_path / "image.png").write_bytes(b"png")
    monkeypatch.setattr(fs_api, "_home_dir", lambda: str(tmp_path))
    monkeypatch.setattr(fs_api, "_roots", lambda: [str(tmp_path)])
    return tmp_path


def test_default_path_is_home_and_dir_mode_lists_only_dirs(client, tree):
    r = client.get("/api/fs/list")
    assert r.status_code == 200
    body = r.json()
    assert body["path"] == str(tree)
    assert body["home"] == str(tree)
    assert body["sep"] in ("/", "\\")
    assert [e["name"] for e in body["entries"]] == ["a_dir", "b_dir"]
    assert all(e["is_dir"] for e in body["entries"])
    assert body["parent"] == str(tree.parent)
    assert body["roots"] == [str(tree)]


def test_file_mode_filters_by_extension_case_insensitively(client, tree):
    r = client.get("/api/fs/list", params={"path": str(tree), "mode": "file", "exts": ".txt,md"})
    assert r.status_code == 200
    entries = r.json()["entries"]
    assert [e["name"] for e in entries] == ["a_dir", "b_dir", "notes.MD", "novel.txt"]
    files = {e["name"]: e for e in entries if not e["is_dir"]}
    assert files["novel.txt"]["path"] == str(tree / "novel.txt")
    assert files["novel.txt"]["size"] == 1
    assert files["notes.MD"]["size"] == 5
    assert "image.png" not in files


def test_file_mode_without_exts_lists_all_files_and_skips_hidden(client, tree):
    r = client.get("/api/fs/list", params={"path": str(tree), "mode": "file"})
    assert r.status_code == 200
    names = [e["name"] for e in r.json()["entries"]]
    assert names == ["a_dir", "b_dir", "image.png", "notes.MD", "novel.txt"]


def test_relative_paths_and_traversal_rejected(client, tree):
    r = client.get("/api/fs/list", params={"path": "relative/dir"})
    assert r.status_code == 400 and r.json()["code"] == "bad_path"
    traversal = str(tree / ".." / "elsewhere")
    r2 = client.get("/api/fs/list", params={"path": traversal})
    assert r2.status_code == 400 and r2.json()["code"] == "bad_path"
    r3 = client.get("/api/fs/list", params={"path": str(tree) + "\0"})
    assert r3.status_code == 400 and r3.json()["code"] == "bad_path"


def test_invalid_mode_rejected(client, tree):
    r = client.get("/api/fs/list", params={"path": str(tree), "mode": "write"})
    assert r.status_code == 400 and r.json()["code"] == "bad_param"


def test_missing_path_falls_back_to_nearest_existing_dir(client, tree):
    r = client.get("/api/fs/list", params={"path": str(tree / "nope" / "deeper")})
    assert r.status_code == 200
    assert r.json()["path"] == str(tree)


def test_file_path_opens_containing_dir(client, tree):
    r = client.get("/api/fs/list", params={"path": str(tree / "novel.txt"), "mode": "file"})
    assert r.status_code == 200
    body = r.json()
    assert body["path"] == str(tree)
    assert "novel.txt" in [e["name"] for e in body["entries"]]


def test_endpoint_is_read_only(client, tree):
    before = sorted(p.name for p in tree.iterdir())
    r = client.post("/api/fs/list", params={"path": str(tree)}, headers=TOKEN_HEADERS)
    assert r.status_code == 405
    r2 = client.delete("/api/fs/list", params={"path": str(tree)}, headers=TOKEN_HEADERS)
    assert r2.status_code == 405
    assert sorted(p.name for p in tree.iterdir()) == before


def test_roots_are_absolute_and_root_has_no_parent():
    roots = fs_api._roots()
    assert roots
    assert all(Path(root).is_absolute() for root in roots)
    if sys.platform == "win32":
        assert fs_api._parent_of("C:\\") is None
    else:
        assert fs_api._parent_of("/") is None
