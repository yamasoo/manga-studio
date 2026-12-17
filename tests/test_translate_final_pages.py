"""翻譯與嵌字的定稿成品頁直通（T2C 頁面分頁／QA 閘門／匯出）測試。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "vendor" / "fekit" / "py") not in sys.path:
    sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))

from modules.c2t import final_pages as fp
from modules.t2c import export as t2c_export
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject


def _make_project(tmp_path, n=2, pages_with_ocr=None, missing_rendered=()):
    res = studio_project.create_project(tmp_path / "lib", "定稿測試", kind="mixed", pid="final-demo")
    root = Path(res["path"])
    for i in range(1, n + 1):
        Image.new("RGB", (320, 480), (250, 250, 250)).save(root / "source" / "pages" / ("p%03d.png" % i))
        if i not in missing_rendered:
            Image.new("RGB", (320, 480), (240, 240, 240)).save(root / "translate" / "rendered" / ("p%03d.png" % i))
        items = []
        if pages_with_ocr is None or i in pages_with_ocr:
            items = [{"kind": "speech", "speaker": "", "original": "あ", "translation": "啊", "bbox": [40, 40, 120, 120]}]
        ocr = {"page": i, "scene": "", "panels": [{"slot": 1, "scene": "", "items": items}]}
        (root / "translate" / "ocr").mkdir(parents=True, exist_ok=True)
        (root / "translate" / "ocr" / ("p%03d.json" % i)).write_text(json.dumps(ocr, ensure_ascii=False), encoding="utf-8")
    return root


def test_final_pages_mode_pages_and_qa(tmp_path):
    root = _make_project(tmp_path, pages_with_ocr={1})
    proj = UnifiedT2CProject(root)
    assert fp.mode_for(proj, 1) is True
    assert fp.mode_for(proj, 2) is False
    rows = fp.pages(root)
    assert [r["page"] for r in rows] == [1, 2]
    assert rows[0]["png"] == "translate/rendered/p001.png"
    assert rows[0]["ocr"] == 1 and rows[1]["ocr"] == 0
    assert fp.page_size(root) == [320, 480]

    gate = fp.qa(root)
    assert gate["ready"] is True and gate["blockers"] == []
    codes = [w["code"] for w in gate["warnings"]]
    assert codes.count("no_text") == 1 and "frames_missing" in codes

    # 分鏡偵測涵蓋全部頁 → 不再提醒
    (root / "frames" / "detected").mkdir(parents=True, exist_ok=True)
    (root / "frames" / "detected" / "ch001.json").write_text(
        json.dumps({"pages": [{"page": 1}, {"page": 2}]}), encoding="utf-8")
    codes2 = [w["code"] for w in fp.qa(root)["warnings"]]
    assert "frames_missing" not in codes2 and "frames_partial" not in codes2

    # 少了成品頁 → 阻擋，而且匯出不能 override
    (root / "translate" / "rendered" / "p002.png").unlink()
    gate2 = fp.qa(root)
    assert gate2["ready"] is False
    assert any(b["code"] == "missing_page" and b["page"] == 2 for b in gate2["blockers"])
    with pytest.raises(t2c_export.ExportError) as blocked:
        fp.export_book(root, "cbz", override=True)
    assert "第 2 頁" in str(blocked.value)


def test_storyboard_wins_over_final_mode(tmp_path):
    root = _make_project(tmp_path)
    (root / "create" / "storyboard").mkdir(parents=True, exist_ok=True)
    (root / "create" / "storyboard" / "ch001.json").write_text(
        json.dumps({"version": 1, "chapter": 1, "pages": []}), encoding="utf-8")
    proj = UnifiedT2CProject(root)
    assert fp.mode_for(proj, 1) is False


def test_final_pages_api_pages_gate_export(tmp_path):
    from fastapi.testclient import TestClient
    import app as cs_app

    root = _make_project(tmp_path, pages_with_ocr={1})
    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": cs_app.fe.token}

    r = client.get("/api/chapter/pages", params={"project": str(root), "chapter": 1}, headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["mode"] == "final"
    assert [p["page"] for p in data["pages"]] == [1, 2]
    assert data["pages"][0]["png"] == "translate/rendered/p001.png"
    assert data["size"] == [320, 480]
    assert data["export"]["ready"] is True

    r = client.get("/api/create/qa-gate", params={"project": str(root), "chapter": 1}, headers=headers)
    assert r.status_code == 200, r.text
    gate = r.json()
    assert gate["ready"] is True
    assert any(w["code"] == "frames_missing" for w in gate["warnings"])
    assert any(w["code"] == "no_text" and w["page"] == 2 for w in gate["warnings"])

    r = client.get("/api/chapter/export", params={"project": str(root), "chapter": 1, "format": "cbz"}, headers=headers)
    assert r.status_code == 200 and r.content[:2] == b"PK"
    r = client.get("/api/chapter/export", params={"project": str(root), "chapter": 1, "format": "zip"}, headers=headers)
    assert r.status_code == 200 and r.content[:2] == b"PK"
    r = client.get("/api/create/export/pdf", params={"project": str(root), "chapter": 1}, headers=headers)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"

    # /api/image 允許讀 translate/rendered（定稿頁預覽用）
    r = client.get("/api/image", params={"project": str(root), "path": "translate/rendered/p001.png"}, headers=headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")

    # 缺成品頁：QA 不通過，匯出 400（override 也一樣）
    (root / "translate" / "rendered" / "p002.png").unlink()
    g2 = client.get("/api/create/qa-gate", params={"project": str(root), "chapter": 1}, headers=headers).json()
    assert g2["ready"] is False
    r = client.get("/api/create/export/cbz", params={"project": str(root), "chapter": 1, "override": 1}, headers=headers)
    assert r.status_code == 400
    assert "第 2 頁" in r.json().get("error", "")
