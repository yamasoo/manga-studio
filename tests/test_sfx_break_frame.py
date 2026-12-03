"""狀聲詞跨格（SFX break_frame）單元測試。"""
from __future__ import annotations

import pytest
from PIL import Image

from modules.t2c import letter


def test_sfx_override_break_frame_validation():
    # 未開 break_frame 時，超出 0..1 應報錯
    with pytest.raises(letter.LetterError):
        letter._sfx_override({"box": [-0.2, 0.1, 1.3, 0.5]}, "test")

    # 開啟 break_frame=True 時，允許超出單格 0..1
    out = letter._sfx_override({"box": [-0.25, 0.1, 1.35, 0.5], "break_frame": True, "angle": -12}, "test")
    assert out["break_frame"] is True
    assert out["box"] == [-0.25, 0.1, 1.35, 0.5]
    assert out["angle"] == -12.0

    # break_frame 型別錯誤應報錯
    with pytest.raises(letter.LetterError):
        letter._sfx_override({"break_frame": "yes"}, "test")


def _dark_pixels_in(img: Image.Image, box: tuple[int, int, int, int]) -> int:
    crop = img.crop(box).convert("L")
    return sum(1 for px in crop.getdata() if px < 200)


def test_draw_page_sfx_break_frame_overlays_gutter_and_oblique_poly():
    settings = letter.Settings.from_config()
    # 400x400 白底畫布，格子只在 [80, 80, 220, 220]（並帶斜格 poly）
    rect = [80, 80, 220, 220]
    poly = [(80, 80), (220, 80), (210, 220), (80, 220)]
    # 狀聲詞框橫跨格內到右側格間空白（x: 150..340）
    sfx_box = [150.0, 100.0, 340.0, 190.0]

    # 1. break_frame=False：右側格間空白（225..360）必須完全乾淨（0 黑點）
    canvas_clipped = Image.new("L", (400, 400), 255)
    plan_clipped = {
        "panels": [{
            "id": "p001_k1",
            "rect": rect,
            "poly": poly,
            "faces": [],
            "bubbles": [],
            "sfx": [{"index": 0, "text": "轟隆", "box": sfx_box, "angle": 0.0, "vertical": False, "break_frame": False}],
        }]
    }
    letter.draw_page(canvas_clipped, plan_clipped, settings)
    assert _dark_pixels_in(canvas_clipped, (225, 80, 360, 220)) == 0

    # 2. break_frame=True：右側格間空白必須實際畫出狀聲詞筆畫（> 0 黑點）
    canvas_break = Image.new("L", (400, 400), 255)
    plan_break = {
        "panels": [{
            "id": "p001_k1",
            "rect": rect,
            "poly": poly,
            "faces": [],
            "bubbles": [],
            "sfx": [{"index": 0, "text": "轟隆", "box": sfx_box, "angle": 0.0, "vertical": False, "break_frame": True}],
        }]
    }
    letter.draw_page(canvas_break, plan_break, settings)
    assert _dark_pixels_in(canvas_break, (225, 80, 360, 220)) > 50
