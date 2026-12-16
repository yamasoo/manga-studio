"""原圖上傳：ZIP 頁序、頁號不覆蓋、大小與頁數上限。"""
from __future__ import annotations

import io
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
from server import common
from studio import config as studio_config


def _png(size=(8, 8), color=(120, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _zip(names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in names:
            zf.writestr(name, _png())
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    studio_config.save_config({"library": str(tmp_path / "projects"), "import": {"max_pages": 6, "max_upload_mb": 1}}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)
    c = TestClient(cs_app.app, base_url="http://127.0.0.1")
    c.headers.update({"X-FE-Token": cs_app.fe.token})
    r = c.post("/api/projects", json={"title": "上傳測試"})
    assert r.status_code == 201, r.text
    c.pid = r.json()["project"]["id"]
    c.folder = Path(r.json()["project"]["path"])
    return c


def test_zip_uses_natural_order(client):
    r = client.post(f"/api/projects/{client.pid}/source/pages", files=[("files", ("book.zip", _zip(["page10.png", "page2.png", "page1.png"]), "application/zip"))])
    assert r.status_code == 200, r.text
    pages = sorted((client.folder / "source" / "pages").glob("p*.png"))
    assert [p.name for p in pages] == ["p001.png", "p002.png", "p003.png"]
    from studio import project as studio_project
    meta = studio_project.read_meta(client.folder)
    origins = [x["origin"] for x in meta["pages"] if x.get("origin")]
    assert origins == ["page1.png", "page2.png", "page10.png"]


def test_next_index_is_max_plus_one_and_keeps_holes(client):
    pages_dir = client.folder / "source" / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    (pages_dir / "p009.png").write_bytes(_png())
    (pages_dir / "p002.png").write_bytes(_png())
    r = client.post(f"/api/projects/{client.pid}/source/pages", files=[("files", ("a.png", _png(), "image/png"))])
    assert r.status_code == 200, r.text
    assert (pages_dir / "p010.png").is_file()
    assert (pages_dir / "p003.png").exists() is False
    assert len(list(pages_dir.glob("p*.png"))) == 3


def test_page_limit_blocks_before_writing(client):
    r = client.post(f"/api/projects/{client.pid}/source/pages", files=[("files", ("book.zip", _zip([f"p{i}.png" for i in range(7)]), "application/zip"))])
    assert r.status_code == 400
    pages_dir = client.folder / "source" / "pages"
    assert not pages_dir.exists() or not list(pages_dir.glob("p*.png"))


def test_upload_size_limit(client):
    big = b"\0" * (1024 * 1024 + 10)
    r = client.post(f"/api/projects/{client.pid}/source/pages", files=[("files", ("big.png", big, "image/png"))])
    assert r.status_code == 413


def test_alpha_is_preserved(client):
    buf = io.BytesIO()
    Image.new("RGBA", (8, 8), (10, 20, 30, 0)).save(buf, format="PNG")
    r = client.post(f"/api/projects/{client.pid}/source/pages", files=[("files", ("alpha.png", buf.getvalue(), "image/png"))])
    assert r.status_code == 200, r.text
    with Image.open(client.folder / "source" / "pages" / "p001.png") as img:
        assert img.mode == "RGBA"

