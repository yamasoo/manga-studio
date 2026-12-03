"""對話框跨格（bubble break_frame）單元測試：參數驗證、跨格繪製與跨格閱讀順序檢查。"""
from __future__ import annotations

import pytest
from PIL import Image

from modules.t2c import letter


def test_bubble_override_break_frame_validation():
    # 未開 break_frame 時，超出 0..1 應報錯
    with pytest.raises(letter.LetterError):
        letter._bubble_override({"center": [1.3, 0.2]}, "test")
    with pytest.raises(letter.LetterError):
        letter._bubble_override({"tail": [-0.3, 0.5]}, "test")

    # 開啟 break_frame=True 時，允許 center / tail 超出 0..1
    out = letter._bubble_override({"break_frame": True, "center": [1.25, -0.15], "tail": [-0.2, 0.5]}, "test")
    assert out["break_frame"] is True
    assert out["center"] == [1.25, -0.15]
    assert out["tail"] == [-0.2, 0.5]

    with pytest.raises(letter.LetterError):
        letter._bubble_override({"break_frame": "true"}, "test")


def _dark_pixels_in(img: Image.Image, box: tuple[int, int, int, int]) -> int:
    crop = img.crop(box).convert("L")
    return sum(1 for px in crop.getdata() if px < 200)


def test_draw_page_bubble_break_frame_overlays_gutter_and_oblique_poly():
    settings = letter.Settings.from_config()
    rect = [60, 60, 220, 240]
    poly = [(60, 60), (220, 60), (210, 240), (60, 240)]
    page_inner = [20, 20, 380, 380]
    lines = letter.layout_text("speech", "你好！", 22.0, True, 200, 200)[0]

    def make_bubble(break_frame: bool) -> dict:
        return {
            "index": 0,
            "kind": "speech",
            "text": "你好！",
            "speaker": None,
            "offscreen": False,
            "center": [240.0, 140.0],
            "rx": 45.0,
            "ry": 55.0,
            "tail": [160.0, 170.0],
            "anchor": [200.0, 140.0],
            "cell": 22.0,
            "lines": lines,
            "vertical": True,
            "auto_center": False,
            "auto_tail": False,
            "scale": 1.0,
            "rows": None,
            "role": "dialogue",
            "clip": page_inner if break_frame else rect,
            "break_frame": break_frame,
            "order_issue": None,
        }

    # 1. break_frame=False：右側格間空白（225..310）完全被裁切
    c_clip = Image.new("L", (400, 400), 255)
    letter.draw_page(c_clip, {"panels": [{"id": "p001_k1", "rect": rect, "poly": poly, "faces": [], "bubbles": [make_bubble(False)], "sfx": []}]}, settings)
    assert _dark_pixels_in(c_clip, (225, 70, 310, 220)) == 0

    # 2. break_frame=True：右側格間空白實際畫出對話框邊框與文字
    c_brk = Image.new("L", (400, 400), 255)
    letter.draw_page(c_brk, {"panels": [{"id": "p001_k1", "rect": rect, "poly": poly, "faces": [], "bubbles": [make_bubble(True)], "sfx": []}]}, settings)
    assert _dark_pixels_in(c_brk, (225, 70, 310, 220)) > 50


def test_check_cross_panel_order_flags_rtl_violation():
    warnings: list[str] = []
    # 右翻：p1 是第一格，對話框在偏下（y=300）；p2 是第二格，跨格對話框卻跑到整頁最上方（y=80）→ 違反右翻閱讀順序
    panels = [
        {
            "id": "p001_k1",
            "bubbles": [{"index": 0, "kind": "speech", "text": "第一句", "center": [600.0, 300.0], "rx": 50.0, "ry": 50.0, "break_frame": False, "order_issue": None}],
        },
        {
            "id": "p001_k2",
            "bubbles": [{"index": 0, "kind": "speech", "text": "第二句", "center": [620.0, 80.0], "rx": 50.0, "ry": 50.0, "break_frame": True, "order_issue": None}],
        },
    ]
    letter.check_cross_panel_order(panels, [0, 0, 800, 1000], warnings.append)
    assert panels[1]["bubbles"][0]["order_issue"] == "p001_k1#1"
    assert len(warnings) == 1
