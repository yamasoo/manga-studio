"""翻譯與嵌字模組（c2t）整合測試：OCR 讀寫、繁中嵌字成品產出、劇本與 CBZ 匯出。"""
from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "vendor" / "fekit" / "py") not in sys.path:
    sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))

import app as cs_app
from server import common
from studio import config as studio_config


def _blank_page() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 600), (250, 250, 250)).save(buf, format="PNG")
    return buf.getvalue()


def test_translate_ocr_render_and_export(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    lib_path = tmp_path / "projects"
    studio_config.save_config({"library": str(lib_path)}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)

    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": cs_app.fe.token}

    rc = client.post("/api/projects", json={"title": "翻譯嵌字測試"}, headers=headers)
    assert rc.status_code == 201
    pid = rc.json()["project"]["id"]

    ru = client.post(
        f"/api/projects/{pid}/source/pages",
        files=[("files", ("01.png", _blank_page(), "image/png"))],
        headers=headers,
    )
    assert ru.status_code == 200

    # 寫入 OCR + 譯文 JSON
    ocr_payload = {
        "page": 1,
        "scene": "屋頂",
        "panels": [
            {
                "slot": 1,
                "scene": "主角拿著便當",
                "items": [
                    {
                        "kind": "speech",
                        "speaker": "小明",
                        "original": "お弁当できたよ",
                        "translation": "便當做好了！",
                        "bbox": [100, 100, 350, 350],
                    }
                ],
            }
        ],
    }
    rp = client.put(f"/api/translate/{pid}/pages/1/ocr", json=ocr_payload, headers=headers)
    assert rp.status_code == 200
    assert rp.json()["block_count"] == 1

    # 執行繁中嵌字
    rr = client.post(f"/api/translate/{pid}/pages/1/render", headers=headers)
    assert rr.status_code == 200
    rimg = client.get(rr.json()["url"], headers=headers)
    assert rimg.status_code == 200
    assert rimg.headers["content-type"] == "image/png"

    # 檢查總覽進度
    rov = client.get(f"/api/translate/{pid}/overview", headers=headers)
    assert rov.status_code == 200
    assert rov.json()["pages"][0]["has_rendered"] is True

    # 匯出劇本 Markdown 與 CBZ
    rscr = client.get(f"/api/translate/{pid}/export/script", headers=headers)
    assert rscr.status_code == 200
    assert "便當做好了！" in rscr.text

    rcbz = client.get(f"/api/translate/{pid}/export/cbz", headers=headers)
    assert rcbz.status_code == 200
    with zipfile.ZipFile(io.BytesIO(rcbz.content)) as zf:
        assert "p001.png" in zf.namelist()

    # 1. 字體清單 & SVG 嵌字預覽/存檔
    assert len(client.get("/api/translate/fonts", headers=headers).json()["fonts"]) >= 1
    rprev = client.post(f"/api/translate/{pid}/pages/1/typeset/preview", json=ocr_payload, headers=headers)
    assert rprev.status_code == 200 and rprev.headers["content-type"] == "image/png"
    rsave = client.post(f"/api/translate/{pid}/pages/1/typeset/save", json=ocr_payload, headers=headers)
    assert rsave.status_code == 200

    # 2. 術語表 / 說話者 / 尋找取代
    rg = client.put(f"/api/translate/{pid}/glossary", json={"text": "お弁当\t便當\t食物"}, headers=headers)
    assert rg.status_code == 200 and rg.json()["count"] == 1
    assert "便當" in client.get(f"/api/translate/{pid}/glossary.tsv", headers=headers).text
    assert client.get(f"/api/translate/{pid}/speakers", headers=headers).json()["speakers"][0]["name"] == "小明"
    rrep = client.post(f"/api/translate/{pid}/replace", json={"target": "translation", "find": "便當", "replace": "午餐盒"}, headers=headers)
    assert rrep.status_code == 200 and rrep.json()["hits"] == 1

    # 3. 繁簡互換
    rcc = client.post(f"/api/translate/{pid}/convert-chinese", json={"mode": "sc"}, headers=headers)
    assert rcc.status_code == 200 and rcc.json()["pages_converted"] == 1

    # 4. Magi 狀態與角色圖鑑端點
    assert client.get("/api/translate/magi/status", headers=headers).status_code == 200
    assert client.get(f"/api/translate/{pid}/cast", headers=headers).status_code == 200

    # 5. 單頁分層 PSD、整本 PDF 與分層 PSD.zip
    rpsd = client.get(f"/api/translate/{pid}/pages/1/psd", headers=headers)
    assert rpsd.status_code == 200 and rpsd.content[:4] == b"8BPS"
    rpdf = client.get(f"/api/translate/{pid}/export/pdf", headers=headers)
    assert rpdf.status_code == 200 and rpdf.content[:4] == b"%PDF"
    rpzip = client.get(f"/api/translate/{pid}/export/psd-zip", headers=headers)
    assert rpzip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(rpzip.content)) as zf:
        assert "p001.psd" in zf.namelist()

    # 6. 成品頁壓縮圖檔：JPG／PNG 壓縮包（分享用）
    rjpg = client.get(f"/api/translate/{pid}/export/images?format=jpg&quality=85", headers=headers)
    assert rjpg.status_code == 200, rjpg.text
    with zipfile.ZipFile(io.BytesIO(rjpg.content)) as zf:
        assert "p001.jpg" in zf.namelist()
        assert zf.read("p001.jpg")[:2] == b"\xff\xd8"
    rpng = client.get(f"/api/translate/{pid}/export/images?format=png", headers=headers)
    assert rpng.status_code == 200, rpng.text
    with zipfile.ZipFile(io.BytesIO(rpng.content)) as zf:
        assert "p001.png" in zf.namelist()
        assert zf.read("p001.png")[:8] == b"\x89PNG\r\n\x1a\n"
    rbad = client.get(f"/api/translate/{pid}/export/images?format=gif", headers=headers)
    assert rbad.status_code == 400

    # 7. 成品頁縮圖（卡片檢視用）與總覽 mtime
    rthumb = client.get(f"/api/translate/{pid}/pages/1/rendered?w=120", headers=headers)
    assert rthumb.status_code == 200 and rthumb.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(rthumb.content)) as timg:
        assert timg.size[0] == 120
    rov2 = client.get(f"/api/translate/{pid}/overview", headers=headers).json()
    assert rov2["pages"][0]["mtime"] > 0
