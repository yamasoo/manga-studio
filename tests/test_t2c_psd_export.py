"""t2c 分層 PSD 匯出單元測試：驗證完整未裁切原圖、分鏡遮罩、獨立框線與嵌字圖層。"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from psd_tools import PSDImage

from modules.t2c import export, layout


def _make_dummy_project(root: Path):
    (root / "renders" / "ch001").mkdir(parents=True)
    (root / "picks").mkdir(parents=True)
    (root / "letters").mkdir(parents=True)
    (root / "out").mkdir(parents=True)

    # 寬幅原圖（1200x600），放進偏直向的分鏡格時會有明顯框外區域被完整保留在圖層中
    art = Image.new("RGB", (1200, 600), (40, 120, 200))
    art.save(root / "renders" / "ch001" / "p001_k1_s1.png")

    (root / "picks" / "ch001.json").write_text(
        json.dumps({"version": 1, "chapter": 1, "picks": {"p001_k1": {"image": "p001_k1_s1.png", "focus": [0.5, 0.5], "zoom": 1.2}}}),
        encoding="utf-8",
    )
    (root / "letters" / "ch001.json").write_text(
        json.dumps({
            "version": 1,
            "panels": {
                "p001_k1": {
                    "bubbles": [
                        {},
                        {"break_frame": True, "center": [1.05, 0.25]},
                    ],
                }
            },
        }),
        encoding="utf-8",
    )

    storyboard = {
        "chapter": 1,
        "pages": [
            {
                "page": 1,
                "template": "2v",
                "panels": [
                    {
                        "slot": 1,
                        "id": "p001_k1",
                        "bubbles": [
                            {"kind": "speech", "text": "格內台詞"},
                            {"kind": "shout", "text": "破格台詞！", "break_frame": True},
                        ],
                        "sfx": [
                            {"text": "轟！", "box": [0.5, 0.2, 0.9, 0.6], "break_frame": True},
                        ],
                    },
                    {"slot": 2, "id": "p001_k2", "bubbles": []},
                ],
            }
        ],
    }

    proj = SimpleNamespace(
        root=root,
        config={"sfx_mode": "overlay", "output": {"gray": True}},
        load_storyboard=lambda ch: storyboard,
        pages=lambda: layout.load_pages(),
    )
    return proj


def test_export_layered_psd_single_and_chapter_zip(tmp_path: Path):
    proj = _make_dummy_project(tmp_path)
    pages_data = proj.pages()

    # 1. 單頁分層 PSD（預設 raw=True：即使專案設 output.gray=True，仍保留純淨彩色未裁切原圖）
    psd_path, warnings = export.export_chapter(proj, 1, "psd", page=1)
    assert psd_path.is_file()
    assert psd_path.name == "ch001_p001.psd"

    psd = PSDImage.open(psd_path)
    top_names = [l.name for l in psd]
    assert "Background" in top_names
    assert "Panels" in top_names
    assert "Frames" in top_names
    assert "Lettering" in top_names

    panels_group = next(l for l in psd if l.name == "Panels")
    k1 = next(l for l in panels_group if l.name == "p001_k1")
    assert k1.has_mask()
    # 驗證保留純淨彩色原圖（未被轉成灰階）
    k1_px = k1.topil().convert("RGB").getpixel((k1.width // 2, k1.height // 2))
    assert k1_px[2] > k1_px[0] + 100
    # 驗證原圖完整未裁切：寬度遠大於單格裁切寬度（因 zoom=1.2 且原圖為 2:1 橫幅）
    panel_rect = layout.panel_rect_px(pages_data["page"], pages_data["templates"]["2v"]["panels"][0])
    panel_w = panel_rect[2] - panel_rect[0]
    assert k1.width > panel_w

    let_group = next(l for l in psd if l.name == "Lettering")
    let_names = {l.name for l in let_group}
    assert "Bubbles" in let_names
    assert "BreakFrame_Bubbles" in let_names
    assert "BreakFrame_SFX" in let_names

    # 2. 整章分層 PSD（ZIP）
    zip_path, _ = export.export_chapter(proj, 1, "psd")
    assert zip_path.is_file()
    assert zip_path.name == "ch001_psd.zip"
    with zipfile.ZipFile(zip_path, "r") as zf:
        assert "p001.psd" in zf.namelist()
