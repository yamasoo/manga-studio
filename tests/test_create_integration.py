"""小說轉漫模組（t2c）與跨模組端對端串接測試：原圖 -> 分鏡偵測 -> 一鍵轉分鏡 -> t2c 編譯！"""
from __future__ import annotations

import io
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "vendor" / "fekit" / "py") not in sys.path:
    sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))

import app as cs_app
from server import common
from studio import config as studio_config


def _synthetic_manga_page() -> bytes:
    img = Image.new("RGB", (400, 600), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 380, 280], outline=(0, 0, 0), width=6)
    draw.rectangle([20, 310, 380, 580], outline=(0, 0, 0), width=6)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_cross_module_frames_to_t2c_compile(tmp_path, monkeypatch):
    """完整驗證跨模組紅利：同一專案內 comicframe 切格 -> create/storyboard -> t2c.compile 編譯成功。"""
    cfg_path = tmp_path / "config.json"
    lib_path = tmp_path / "projects"
    studio_config.save_config(
        {"library": str(lib_path), "detect": {"engine": "cv"}},
        cfg_path,
    )
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)

    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": cs_app.fe.token}

    # 1. 建立統一專案並上傳原圖
    rc = client.post("/api/projects", json={"title": "跨模組串接測試"}, headers=headers)
    assert rc.status_code == 201
    pid = rc.json()["project"]["id"]

    ru = client.post(
        f"/api/projects/{pid}/source/pages",
        files=[("files", ("p001.png", _synthetic_manga_page(), "image/png"))],
        headers=headers,
    )
    assert ru.status_code == 200

    # 2. 執行分鏡偵測
    rd = client.post(f"/api/frames/{pid}/detect", json={"chapter": 1}, headers=headers)
    assert rd.status_code == 200
    jid = rd.json()["job"]["id"]
    for _ in range(50):
        rj = client.get(f"/api/jobs/{jid}", headers=headers)
        data = rj.json()
        st = (data.get("job") or data)["status"]
        if st in ("done", "error", "cancelled"):
            assert st == "done", data
            break
        time.sleep(0.1)

    # 3. 一鍵轉存至 create/storyboard/ch001.json
    rexp = client.post(f"/api/frames/{pid}/to-storyboard", json={"chapter": 1}, headers=headers)
    assert rexp.status_code == 200

    # 4. 在小說轉漫總覽中直接看到第 1 章分鏡並呼叫 t2c 編譯
    rov = client.get(f"/api/create/{pid}/overview", headers=headers)
    assert rov.status_code == 200
    assert len(rov.json()["chapters"]) == 1
    assert rov.json()["chapters"][0]["has_storyboard"] is True

    rcomp = client.post(f"/api/create/{pid}/chapters/1/compile", headers=headers)
    assert rcomp.status_code == 200, rcomp.text
    assert rcomp.json()["panels"] >= 2
    assert (lib_path / pid / "create" / "build" / "ch001_compiled.json").is_file()

    # 5. 驗證視覺聖經、分鏡版型與章節七階段詳情端點
    rnb = client.post(
        f"/api/create/{pid}/bible/new",
        json={"kind": "character", "id": "hero", "name": "主角", "look_en": "A young manga hero"},
        headers=headers,
    )
    assert rnb.status_code == 201
    rb = client.get(f"/api/create/{pid}/bible", headers=headers)
    assert rb.status_code == 200 and len(rb.json()["characters"]) == 1

    rl = client.get(f"/api/create/{pid}/layouts", headers=headers)
    assert rl.status_code == 200 and len(rl.json()["templates"]) > 0

    rdet = client.get(f"/api/create/{pid}/chapters/1/detail", headers=headers)
    assert rdet.status_code == 200 and rdet.json()["storyboard"] is not None

    # 6. 驗證原版 text2comics 完整後端（t2c_server）無縫開啟 comic.json 專案
    proj_path = str(lib_path / pid)
    rt2c = client.get("/api/project", params={"project": proj_path}, headers=headers)
    assert rt2c.status_code == 200, rt2c.text
    assert client.get("/api/styles", headers=headers).status_code == 200
    assert client.get("/api/finish/palettes", headers=headers).status_code == 200
    assert client.get("/api/bible", params={"project": proj_path}, headers=headers).status_code == 200
    assert client.get("/api/layouts", params={"project": proj_path}, headers=headers).status_code == 200
    assert client.get("/api/info", headers=headers).status_code == 200
    assert client.get("/api/letter/plan", params={"project": proj_path, "chapter": 1, "page": 1}, headers=headers).status_code == 200
