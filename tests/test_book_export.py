"""整本／單卷輸出（W2-5 part 2）：章節解析、PDF／CBZ 頁序、QA 阻擋與 API。"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from modules.t2c import book_export, layout, outline, workspace
from modules.t2c.project import ProjectError


def _write_png(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("L", size, "white").save(path)


def _add_chapter(root, chapter, pages, png_pages=None, bubbles=None, letters=None):
    """寫入一章的測試資料：分鏡（每頁 2 格）、選圖、出圖、頁面 PNG（大小依頁碼／章號不同，方便驗頁序）。"""
    png_pages = list(pages) if png_pages is None else list(png_pages)
    render = root / "renders" / ("ch%03d" % chapter) / "p001_k1_s1.png"
    _write_png(render, (60, 80))
    picks, board_pages = {}, []
    for page in pages:
        panels = []
        for slot in (1, 2):
            pid = "p%03d_k%d" % (page, slot)
            picks[pid] = {"image": render.name, "focus": [0.5, 0.5], "zoom": 1.0}
            panels.append({"slot": slot, "id": pid, "shot": "medium",
                           "bubbles": list(bubbles or []) if slot == 1 else []})
        board_pages.append({"page": page, "template": "2v", "panels": panels})
    storyboard = root / "storyboard"
    storyboard.mkdir(parents=True, exist_ok=True)
    (storyboard / ("ch%03d.json" % chapter)).write_text(
        json.dumps({"version": 1, "chapter": chapter, "title": "第 %d 章" % chapter, "pages": board_pages},
                   ensure_ascii=False), encoding="utf-8")
    (root / "picks").mkdir(parents=True, exist_ok=True)
    (root / "picks" / ("ch%03d.json" % chapter)).write_text(
        json.dumps({"version": 1, "chapter": chapter, "picks": picks}, ensure_ascii=False), encoding="utf-8")
    if letters is not None:
        (root / "letters").mkdir(parents=True, exist_ok=True)
        text = letters if isinstance(letters, str) else json.dumps({"version": 1, "panels": letters}, ensure_ascii=False)
        (root / "letters" / ("ch%03d.json" % chapter)).write_text(text, encoding="utf-8")
    for page in png_pages:
        _write_png(root / "pages" / ("ch%03d" % chapter) / ("p%03d.png" % page), (10 + page, 20 + chapter))


def _load_board(root, chapter):
    path = root / "storyboard" / ("ch%03d.json" % int(chapter))
    if not path.is_file():
        raise ProjectError("找不到分鏡：%s" % path)
    return json.loads(path.read_text(encoding="utf-8"))


def _project(root):
    return SimpleNamespace(
        root=root,
        config={"title": "測試作品", "sfx_mode": "overlay", "language": "zh-TW"},
        load_storyboard=lambda ch: _load_board(root, ch),
        pages=lambda: layout.load_pages(),
        storyboard_path=lambda ch: root / "storyboard" / ("ch%03d.json" % int(ch)),
        chapter_dirs=lambda: [root / "storyboard"],
    )


# ---- 章節解析與範圍 -----------------------------------------------------------------

def test_resolve_volume_chapters_prefers_allocation_then_outline_volume(tmp_path):
    root = tmp_path
    outline.save_volume(root, 1, {"title": "第一卷", "goal": "建立世界",
                                  "chapters": [{"no": 3}, {"no": 1}]})
    outline.save_chapter_outline(root, 2, {"summary": "s", "volume": 1})   # 卷綱有分配時不看章綱
    outline.save_chapter_outline(root, 4, {"summary": "s", "volume": 2})   # 沒有卷綱 → 用章綱的 volume
    project = _project(root)
    assert book_export.resolve_volume_chapters(project, 1) == [1, 3]
    assert book_export.resolve_volume_chapters(project, 2) == [4]
    assert book_export.resolve_volume_chapters(project, 3) == []
    with pytest.raises(book_export.ExportError):
        book_export.resolve_volume_chapters(project, 0)


def test_scope_lists_explicit_and_outline_only_volumes(tmp_path):
    root = tmp_path
    _add_chapter(root, 1, [1])
    _add_chapter(root, 2, [1])
    outline.save_volume(root, 1, {"title": "第一卷", "goal": "g", "chapters": [{"no": 2}]})
    outline.save_chapter_outline(root, 1, {"summary": "s", "volume": 1})
    outline.save_chapter_outline(root, 3, {"summary": "s", "volume": 5})
    data = book_export.scope(_project(root))
    assert data["volumes"] == [
        {"no": 1, "title": "第一卷", "chapters": [2]},
        {"no": 5, "title": "", "chapters": [3]},
    ]
    assert data["chapters"] == [1, 2]


# ---- PDF／CBZ 內容與順序 ------------------------------------------------------------

def test_book_cbz_flat_names_in_natural_chapter_and_page_order(tmp_path):
    root = tmp_path
    _add_chapter(root, 10, [10, 2])
    _add_chapter(root, 2, [2, 1])
    path, warnings = book_export.export_book(_project(root), "cbz")
    assert path == root / "out" / "book_測試作品.cbz"
    assert isinstance(warnings, list)
    with zipfile.ZipFile(path) as archive:
        assert archive.namelist() == [
            "ch002_p001.png", "ch002_p002.png", "ch010_p002.png", "ch010_p010.png", "ComicInfo.xml",
        ]
        assert archive.read("ch002_p001.png") == (root / "pages" / "ch002" / "p001.png").read_bytes()
        info = archive.read("ComicInfo.xml").decode("utf-8")
    assert "<PageCount>4</PageCount>" in info
    assert "<Series>測試作品</Series>" in info


def test_book_pdf_follows_chapter_and_page_order(tmp_path):
    root = tmp_path
    _add_chapter(root, 10, [10, 2])
    _add_chapter(root, 2, [2, 1])
    path, _warnings = book_export.export_book(_project(root), "pdf")
    assert path == root / "out" / "book_測試作品.pdf"
    data = path.read_bytes()
    assert data.startswith(b"%PDF-1.4")
    sizes = [(int(w), int(h)) for w, h in re.findall(rb"/Subtype /Image /Width (\d+) /Height (\d+)", data)]
    assert sizes == [(11, 22), (12, 22), (12, 30), (20, 30)]
    assert b"/Direction /R2L" in data


def test_volume_export_uses_volume_chapters_and_filename(tmp_path):
    root = tmp_path
    _add_chapter(root, 1, [1])
    _add_chapter(root, 2, [1])
    _add_chapter(root, 3, [1])
    outline.save_volume(root, 1, {"title": "第一卷", "goal": "g", "chapters": [{"no": 3}, {"no": 1}]})
    path, _warnings = book_export.export_book(_project(root), "cbz", scope="volume", volume_no=1)
    assert path == root / "out" / "volume_01.cbz"
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        info = archive.read("ComicInfo.xml").decode("utf-8")
    assert [n for n in names if n.endswith(".png")] == ["ch001_p001.png", "ch003_p001.png"]
    assert "<Number>1</Number>" in info and "第一卷" in info


def test_volume_export_falls_back_to_chapter_outline_volume(tmp_path):
    root = tmp_path
    _add_chapter(root, 2, [1])
    _add_chapter(root, 4, [1])
    outline.save_chapter_outline(root, 4, {"summary": "s", "volume": 2})
    path, _warnings = book_export.export_book(_project(root), "cbz", scope="volume", volume_no=2)
    assert path.name == "volume_02.cbz"
    with zipfile.ZipFile(path) as archive:
        assert [n for n in archive.namelist() if n.endswith(".png")] == ["ch004_p001.png"]


def test_explicit_chapters_and_validation(tmp_path):
    root = tmp_path
    _add_chapter(root, 1, [1])
    _add_chapter(root, 2, [1])
    _add_chapter(root, 3, [1])
    project = _project(root)
    path, _warnings = book_export.export_book(project, "cbz", chapters=[3, 1])
    with zipfile.ZipFile(path) as archive:
        assert [n for n in archive.namelist() if n.endswith(".png")] == ["ch001_p001.png", "ch003_p001.png"]
    with pytest.raises(book_export.ExportError) as bad_fmt:
        book_export.export_book(project, "mobi")
    assert "格式" in str(bad_fmt.value)
    with pytest.raises(book_export.ExportError) as bad_scope:
        book_export.export_book(project, "pdf", scope="shelf")
    assert "book" in str(bad_scope.value) and "volume" in str(bad_scope.value)
    with pytest.raises(book_export.ExportError) as empty:
        book_export.export_book(project, "pdf", chapters=[])
    assert "沒有任何章節" in str(empty.value)


# ---- 交付前 QA 閘門 ----------------------------------------------------------------

def test_missing_page_png_blocks_book_even_with_override(tmp_path):
    root = tmp_path
    _add_chapter(root, 1, [1])
    _add_chapter(root, 2, [1, 2], png_pages=[1])
    project = _project(root)
    for fmt in ("pdf", "cbz"):
        with pytest.raises(book_export.ExportError) as blocked:
            book_export.export_book(project, fmt, override=True)
        text = str(blocked.value)
        assert "第 2 章" in text and "第 2 頁還沒有輸出頁面" in text
        assert "不能用 override 跳過" in text
    assert not (root / "out").exists()


def test_letter_blocker_requires_override_for_whole_book(tmp_path):
    root = tmp_path
    _add_chapter(root, 1, [1])
    _add_chapter(root, 2, [1], letters="{not valid json")
    project = _project(root)
    with pytest.raises(book_export.ExportError) as blocked:
        book_export.export_book(project, "pdf")
    text = str(blocked.value)
    assert "第 2 章" in text and "override" in text
    assert not (root / "out").exists()
    path, _warnings = book_export.export_book(project, "pdf", override=True)
    assert path.is_file()
    assert len(re.findall(rb"/Subtype /Image ", path.read_bytes())) == 2


# ---- API（FastAPI TestClient） ------------------------------------------------------

@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import app as cs_app
    c = TestClient(cs_app.app, base_url="http://127.0.0.1")
    c.headers.update({"X-FE-Token": cs_app.fe.token})
    return c


def _api_project(tmp_path):
    root = tmp_path / "proj"
    workspace.create_project(root, "測試作品", preset="mono")
    return root


def test_export_api_scope_book_and_volume(tmp_path, client):
    root = _api_project(tmp_path)
    _add_chapter(root, 1, [1])
    _add_chapter(root, 2, [1, 2])
    outline.save_volume(root, 1, {"title": "第一卷", "goal": "g", "chapters": [{"no": 2}]})

    r = client.get("/api/export/scope", params={"project": str(root)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chapters"] == [1, 2]
    assert body["volumes"] == [{"no": 1, "title": "第一卷", "chapters": [2]}]

    r = client.get("/api/export/book", params={"project": str(root), "format": "cbz"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/vnd.comicbook+zip"
    assert r.headers.get("cache-control") == "no-store"
    assert "book_" in r.headers.get("content-disposition", "")
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        assert archive.namelist() == ["ch001_p001.png", "ch002_p001.png", "ch002_p002.png", "ComicInfo.xml"]
    assert (root / "out" / "book_測試作品.cbz").is_file()

    r = client.get("/api/export/volume", params={"project": str(root), "volume": 1, "format": "pdf"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content.startswith(b"%PDF-1.4")
    assert "volume_01.pdf" in r.headers.get("content-disposition", "")
    assert (root / "out" / "volume_01.pdf").is_file()


def test_export_api_blocks_missing_page_and_bad_format(tmp_path, client):
    root = _api_project(tmp_path)
    _add_chapter(root, 1, [1, 2], png_pages=[1])

    r = client.get("/api/export/book", params={"project": str(root), "format": "pdf", "override": "true"})
    assert r.status_code == 400, r.text
    body = r.json()
    assert body["code"] == "export_failed"
    assert "第 1 章" in body["error"] and "第 2 頁還沒有輸出頁面" in body["error"]
    assert "不能用 override 跳過" in body["error"]
    assert not (root / "out" / "book_測試作品.pdf").exists()

    r = client.get("/api/export/volume", params={"project": str(root), "volume": 9, "format": "pdf"})
    assert r.status_code == 400, r.text
    assert "第 9 卷沒有分配到章節" in r.json()["error"]

    r = client.get("/api/export/book", params={"project": str(root), "format": "mobi"})
    assert r.status_code == 400, r.text
    assert "格式" in r.json()["error"]
