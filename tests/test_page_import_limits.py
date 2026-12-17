"""原圖匯入（ZIP／路徑）共用核心：上限、續編不覆蓋、回滾、背景任務。"""
from __future__ import annotations

import io
import sys
import time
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
from server import common
from studio import config as studio_config
from studio import project as studio_project


def _png(size=(8, 8), color=(120, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    studio_config.save_config({"library": str(tmp_path / "projects"),
                               "import": {"max_pages": 5, "max_upload_mb": 1, "max_expanded_mb": 1}}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)
    c = TestClient(cs_app.app, base_url="http://127.0.0.1")
    c.headers.update({"X-FE-Token": cs_app.fe.token})
    r = c.post("/api/projects", json={"title": "匯入測試"})
    assert r.status_code == 201, r.text
    c.pid = r.json()["project"]["id"]
    c.folder = Path(r.json()["project"]["path"])
    return c


def _wait_job(client, job_id, timeout=15.0):
    end = time.time() + timeout
    data = None
    while time.time() < end:
        rj = client.get(f"/api/jobs/{job_id}")
        assert rj.status_code == 200, rj.text
        data = rj.json()
        status = (data.get("job") or data)["status"]
        if status in ("done", "error", "stopped"):
            return data.get("job") or data
        time.sleep(0.05)
    raise AssertionError("job did not finish: %r" % (data,))


def test_path_zip_appends_and_merges_meta(client, tmp_path):
    # 先放一張既有頁 p001（用上傳）
    r = client.post(f"/api/projects/{client.pid}/source/pages",
                    files=[("files", ("first.png", _png(color=(1, 2, 3)), "image/png"))])
    assert r.status_code == 200, r.text
    pages_dir = client.folder / "source" / "pages"
    before = (pages_dir / "p001.png").read_bytes()

    src = tmp_path / "book.zip"
    src.write_bytes(_zip({"page10.png": _png(color=(10, 0, 0)), "page2.png": _png(color=(20, 0, 0))}))
    r = client.post(f"/api/projects/{client.pid}/source/pages-path", json={"source_path": str(src)})
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 2
    files = sorted(p.name for p in pages_dir.glob("p*.png"))
    assert files == ["p001.png", "p002.png", "p003.png"]
    assert (pages_dir / "p001.png").read_bytes() == before          # 既有頁不被覆蓋
    meta = studio_project.read_meta(client.folder)
    assert [p["index"] for p in meta["pages"]] == [1, 2, 3]          # metadata 合併，不是取代
    assert [p["origin"] for p in meta["pages"][1:]] == ["page2.png", "page10.png"]


def test_path_import_respects_page_limit(client, tmp_path):
    client.post(f"/api/projects/{client.pid}/source/pages",
                files=[("files", ("first.png", _png(), "image/png"))])
    src = tmp_path / "too-many.zip"
    src.write_bytes(_zip({"a.png": _png(), "b.png": _png(), "c.png": _png(), "d.png": _png(), "e.png": _png()}))
    r = client.post(f"/api/projects/{client.pid}/source/pages-path", json={"source_path": str(src)})
    assert r.status_code == 400
    assert "頁數超過上限" in r.json().get("error", "")
    assert sorted(p.name for p in (client.folder / "source" / "pages").glob("p*.png")) == ["p001.png"]


def test_zip_expanded_total_limit_blocks_before_writing(client):
    # 兩張各約 0.6 MB 的圖（ZIP 很小，但解壓後總量 > max_expanded_mb=1）
    big = _png(size=(600, 600), color=(9, 9, 9))
    pad = big + b"\0" * max(0, 620 * 1024 - len(big))
    r = client.post(f"/api/projects/{client.pid}/source/pages",
                    files=[("files", ("big.zip", _zip({"a.png": pad, "b.png": pad}), "application/zip"))])
    assert r.status_code == 413, r.text
    assert "解壓後總量超過上限" in r.json().get("error", "")
    pages_dir = client.folder / "source" / "pages"
    assert not pages_dir.exists() or not list(pages_dir.glob("p*.png"))


def test_failed_import_rolls_back_written_pages(client):
    bad_zip = _zip({"p1.png": _png(), "p2.png": b"not an image"})
    r = client.post(f"/api/projects/{client.pid}/source/pages",
                    files=[("files", ("bad.zip", bad_zip, "application/zip"))])
    assert r.status_code == 400
    pages_dir = client.folder / "source" / "pages"
    assert not pages_dir.exists() or not list(pages_dir.glob("p*.png"))
    meta = studio_project.read_meta(client.folder)
    assert [p for p in meta.get("pages") or [] if p.get("origin")] == []


def test_upload_background_job(client):
    r = client.post(f"/api/projects/{client.pid}/source/pages?background=1",
                    files=[("files", ("bg.zip", _zip({"p1.png": _png(), "p2.png": _png()}), "application/zip"))])
    assert r.status_code == 200, r.text
    job = r.json()["job"]
    done = _wait_job(client, job["id"])
    assert done["status"] == "done", done
    assert done["result"]["added"] == 2
    pages_dir = client.folder / "source" / "pages"
    assert sorted(p.name for p in pages_dir.glob("p*.png")) == ["p001.png", "p002.png"]
    # 上傳暫存資料夾用完就清掉
    leftovers = list((client.folder / ".studio" / "uploads").glob("import_*"))
    assert leftovers == []


def test_path_background_job(client, tmp_path):
    src = tmp_path / "folder"
    src.mkdir()
    (src / "b.png").write_bytes(_png(color=(5, 5, 5)))
    (src / "a.png").write_bytes(_png(color=(6, 6, 6)))
    r = client.post(f"/api/projects/{client.pid}/source/pages-path",
                    json={"source_path": str(src), "background": True})
    assert r.status_code == 200, r.text
    done = _wait_job(client, r.json()["job"]["id"])
    assert done["status"] == "done", done
    assert done["result"]["added"] == 2
    meta = studio_project.read_meta(client.folder)
    assert [p["origin"] for p in meta["pages"]] == ["a.png", "b.png"]


def test_source_page_thumbnail(client):
    client.post(f"/api/projects/{client.pid}/source/pages",
                files=[("files", ("page.png", _png(size=(160, 240)), "image/png"))])
    r = client.get(f"/api/projects/{client.pid}/source/pages/p001.png", params={"w": 80})
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(r.content)) as img:
        assert img.size[0] == 80
    # w 沒給時仍是原圖 PNG
    r2 = client.get(f"/api/projects/{client.pid}/source/pages/p001.png")
    assert r2.status_code == 200 and r2.headers["content-type"] == "image/png"
