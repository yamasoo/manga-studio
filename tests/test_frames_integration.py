"""分鏡偵測模組（comicframe）整合測試：從 source/pages/ 偵測切格並一鍵轉存至 create/storyboard/。"""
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
    """產生一張 2 格清楚黑框的合成漫畫頁（CV 引擎可穩定切出 2 格）。"""
    img = Image.new("RGB", (400, 600), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 380, 280], outline=(0, 0, 0), width=6)
    draw.rectangle([20, 310, 380, 580], outline=(0, 0, 0), width=6)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_frames_detect_and_export_to_storyboard(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    lib_path = tmp_path / "projects"
    studio_config.save_config(
        {"library": str(lib_path), "detect": {"engine": "cv"}},
        cfg_path,
    )
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)

    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": cs_app.fe.token}

    rc = client.post("/api/projects", json={"title": "分鏡整合測試"}, headers=headers)
    assert rc.status_code == 201
    pid = rc.json()["project"]["id"]

    ru = client.post(
        f"/api/projects/{pid}/source/pages",
        files=[("files", ("p001.png", _synthetic_manga_page(), "image/png"))],
        headers=headers,
    )
    assert ru.status_code == 200

    rd = client.post(f"/api/frames/{pid}/detect", json={"chapter": 1}, headers=headers)
    assert rd.status_code == 200
    jid = rd.json()["job"]["id"]

    # 等待背景任務完成
    for _ in range(50):
        rj = client.get(f"/api/jobs/{jid}", headers=headers)
        data = rj.json()
        st = (data.get("job") or data)["status"]
        if st in ("done", "error", "cancelled"):
            assert st == "done", data
            break
        time.sleep(0.1)
    else:
        raise AssertionError("frames detect job timed out")

    # 檢查偵測結果與疊框圖
    rf = client.get(f"/api/frames/{pid}/chapters/1", headers=headers)
    assert rf.status_code == 200
    assert rf.json()["detected"] is True
    assert len(rf.json()["pages"]) == 1
    assert len(rf.json()["pages"][0]["panels"]) >= 2

    ro = client.get(rf.json()["pages"][0]["overlay_url"], headers=headers)
    assert ro.status_code == 200
    assert ro.headers["content-type"] == "image/png"

    # 一鍵轉存至 create/storyboard/ch001.json
    rexp = client.post(f"/api/frames/{pid}/to-storyboard", json={"chapter": 1}, headers=headers)
    assert rexp.status_code == 200
    assert rexp.json()["file"] == "ch001.json"
    assert (lib_path / pid / "create" / "storyboard" / "ch001.json").is_file()

    # 匯出人類可讀版型模板（格數-序號-來自作品）並驗證出血與疊格覆寫
    rtpl = client.post(
        f"/api/frames/{pid}/export-template",
        json={
            "chapter": 1,
            "page": 1,
            "overrides": {"0": {"bleed": ["top", "right"], "z": 0}, "1": {"bleed": [], "z": 1}},
        },
        headers=headers,
    )
    assert rtpl.status_code == 200, rtpl.text
    tpl_res = rtpl.json()
    assert "來自《分鏡整合測試》p001" in tpl_res["name"]
    assert tpl_res["template"]["bleed"][0] == ["top", "right"]
    assert tpl_res["template"]["layers"][1] == 1

    # 驗證 t2c 組版能直接渲染單邊出血＋疊格（z=1 白邊光暈）模板
    from modules.t2c import compose as t2c_compose
    from modules.t2c import layout as t2c_layout

    pages_data = t2c_layout.validate_pages({
        "page": {"width_mm": 182, "height_mm": 257, "width_px": 500, "margin": [0.08, 0.08, 0.08, 0.08], "gutter_px": 12, "frame_px": 4},
        "templates": {
            "bleed_demo": {
                "name": "2格-01-出血疊格測試",
                "panels": [[0.0, 0.0, 1.0, 1.0], [0.55, 0.55, 0.95, 0.95]],
                "bleed": [["top", "right", "left", "bottom"], []],
                "layers": [0, 1],
            }
        },
    })
    demo_dir = tmp_path / "t2c_bleed_proj"
    (demo_dir / "renders" / "ch001").mkdir(parents=True)
    Image.new("RGB", (400, 600), (40, 120, 200)).save(demo_dir / "renders" / "ch001" / "p001_k1_s1.png")
    Image.new("RGB", (300, 300), (220, 80, 80)).save(demo_dir / "renders" / "ch001" / "p001_k2_s1.png")

    class _FakeProj:
        root = demo_dir
        config = {}

    page_spec = {"page": 1, "template": "bleed_demo", "panels": [{"slot": 1, "id": "p001_k1"}, {"slot": 2, "id": "p001_k2"}]}
    canvas, warns = t2c_compose.compose_page(_FakeProj(), 1, page_spec, pages_data, {})
    # 滿版出血底格應該延伸到紙張左上角 (0, 0)，呈現藍色而非白邊
    assert canvas.getpixel((0, 0)) == (40, 120, 200)
    # 疊格小格中心應呈現紅色（蓋在藍色底格之上）
    assert canvas.getpixel((380, 520)) == (220, 80, 80)
