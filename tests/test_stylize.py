"""畫風濾鏡（固定濾鏡）：全部濾鏡、描邊、紙材、新參數（格子大小、黑的比例、油墨）。"""
from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from modules.t2c import finish, stylize


def _scene(size=(240, 180)):
    img = Image.new("RGB", size, (200, 210, 235))
    d = ImageDraw.Draw(img)
    d.ellipse((60, 30, 150, 120), fill=(240, 200, 170), outline=(20, 20, 20), width=3)
    d.rectangle((40, 120, 180, 175), fill=(40, 60, 150), outline=(10, 10, 10), width=3)
    d.line((0, 20, 239, 20), fill=(15, 15, 15), width=2)
    return img


def test_normalize_style():
    s = stylize.normalize_style({"filter": "CEL", "colors": 99, "line_width": 2.6, "paper": "washi"})
    assert s["filter"] == "cel" and s["colors"] == 24 and s["line_width"] == 3 and s["paper"] == "washi"
    with pytest.raises(ValueError):
        stylize.normalize_style({"filter": "oil"})
    with pytest.raises(ValueError):
        stylize.normalize_style({"paper": "silk"})
    assert finish.normalize_finish({})["style"]["filter"] == "none"


@pytest.mark.parametrize("name", [f for f in stylize.FILTERS if f != "none"])
def test_filters_keep_size_and_change_image(name):
    img = _scene()
    out = finish.apply_finish(img, {"mode": "off", "style": {"filter": name}})
    assert out.size == img.size and out.mode == "RGB"
    assert list(out.getdata()) != list(img.getdata())


def test_lineart_is_black_and_white():
    out = finish.apply_finish(_scene(), {"mode": "off", "style": {"filter": "lineart"}}).convert("L")
    hist = out.histogram()
    assert hist[0] + hist[255] == out.size[0] * out.size[1]
    assert out.getpixel((120, 20)) == 0 and out.getpixel((10, 80)) == 255   # 墨線、紙面
    shaded = finish.apply_finish(_scene(), {"mode": "off", "style": {"filter": "lineart", "keep_shading": 0.6}}).convert("L")
    assert 0 < shaded.getpixel((10, 80)) < 255                                # 保留一點明暗


def test_cel_reduces_colors():
    out = finish.apply_finish(_scene(), {"mode": "off", "style": {"filter": "cel", "colors": 4, "smooth": 1}})
    assert len(out.getcolors(1 << 16)) <= 12                                 # 4 色＋墨線的混合邊緣


def test_outline_and_paper_after_tone():
    img = _scene()
    base = finish.apply_finish(img, {"mode": "palette", "colors": ["#FFFFFF", "#CCCCCC"]})
    lined = finish.apply_finish(img, {"mode": "palette", "colors": ["#FFFFFF", "#CCCCCC"], "style": {"outline": True}})
    assert sum(lined.convert("L").getdata()) < sum(base.convert("L").getdata())
    papered = finish.apply_finish(Image.new("RGB", (64, 64), "white"), {"mode": "off", "style": {"paper": "aged", "paper_strength": 1}})
    r, g, b = papered.getpixel((32, 32))
    assert r > b and r < 255                                                  # 泛黃
    again = finish.apply_finish(Image.new("RGB", (64, 64), "white"), {"mode": "off", "style": {"paper": "aged", "paper_strength": 1}})
    assert list(again.getdata()) == list(papered.getdata())                   # 紙紋固定


def test_off_without_style_is_untouched():
    img = _scene()
    assert finish.apply_finish(img, {"mode": "off"}) is img


def test_new_params_normalize():
    s = stylize.normalize_style({"filter": "riso", "cell": 99, "threshold": -1, "ink": "RED_TEAL"})
    assert s["cell"] == 32 and s["threshold"] == 0.0 and s["ink"] == "red_teal"
    with pytest.raises(ValueError):
        stylize.normalize_style({"ink": "gold"})
    assert stylize.normalize_style({})["ink"] == "pink_blue"


@pytest.mark.parametrize("name", ["dither", "stipple", "crosshatch", "woodcut"])
def test_ink_filters_are_mostly_two_tone(name):
    out = finish.apply_finish(_scene(), {"mode": "off", "style": {"filter": name}}).convert("L")
    hist = out.histogram()
    dark, light = sum(hist[:64]), sum(hist[192:])
    assert dark + light >= 0.9 * out.size[0] * out.size[1]


def test_pixel_makes_blocks():
    out = finish.apply_finish(_scene(), {"mode": "off", "style": {"filter": "pixel", "cell": 8}})
    assert out.getpixel((0, 0)) == out.getpixel((7, 7))


@pytest.mark.parametrize("paper", ["canvas", "kraft"])
def test_new_papers(paper):
    out = finish.apply_finish(Image.new("RGB", (300, 200), "white"), {"mode": "off", "style": {"paper": paper, "paper_strength": 1}})
    assert out.getpixel((150, 100)) != (255, 255, 255)


def test_filters_are_deterministic():
    a = finish.apply_finish(_scene(), {"mode": "off", "style": {"filter": "riso"}})
    b = finish.apply_finish(_scene(), {"mode": "off", "style": {"filter": "riso"}})
    assert a.tobytes() == b.tobytes()


# ---------------------------------------------------------------------------------------- 網點紙（四階）

def _gradient_scene(size=(320, 240)):
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    for x in range(size[0]):                        # 左右平滑漸層
        v = int(255 - 200 * x / size[0])
        d.line((x, 120, x, 239), fill=(v, v, v))
    d.rectangle((20, 20, 140, 100), fill=(150, 150, 150))   # 一塊平塗灰
    d.rectangle((180, 20, 300, 100), fill=(10, 10, 10))      # 實黑
    d.line((185, 60, 295, 60), fill=(40, 40, 40), width=2)    # 實黑裡的摺痕
    d.line((0, 110, 319, 110), fill=(0, 0, 0), width=2)       # 一條墨線
    return img


def test_sheet_is_two_tone_and_keeps_size():
    out = finish.apply_finish(_gradient_scene(), {"mode": "screentone", "tone_style": "sheet", "tone_cell": 3})
    assert out.size == (320, 240)
    hist = out.convert("L").histogram()
    assert hist[0] + hist[20] + hist[255] >= 0.98 * 320 * 240 or sum(hist[:40]) + sum(hist[215:]) >= 0.98 * 320 * 240


def test_sheet_flat_area_is_uniform_tone_sheet():
    out = finish.apply_finish(_gradient_scene(), {"mode": "screentone", "tone_style": "sheet", "tone_cell": 3,
                                                  "gradation": 0, "white_lines": 0}).convert("L")
    flat = out.crop((40, 40, 120, 80))
    dark = sum(1 for v in flat.getdata() if v < 128) / (80 * 40)
    assert 0.05 < dark < 0.7                         # 平塗灰 → 網點（不是全白也不是全黑）


def test_sheet_white_lines_cut_into_black():
    base = {"mode": "screentone", "tone_style": "sheet", "tone_cell": 3}
    on = finish.apply_finish(_gradient_scene(), dict(base, white_lines=0.8)).convert("L").crop((200, 50, 280, 70))
    off = finish.apply_finish(_gradient_scene(), dict(base, white_lines=0)).convert("L").crop((200, 50, 280, 70))
    lights = lambda im: sum(1 for v in im.getdata() if v > 128)
    assert lights(on) > lights(off)


def test_sheet_pen_lines_are_drawn():
    pen = Image.new("L", (320, 240), 0)
    ImageDraw.Draw(pen).line((10, 10, 10, 230), fill=255, width=2)
    out = finish.apply_finish(_gradient_scene(), {"mode": "screentone", "tone_style": "sheet"}, pen=pen).convert("L")
    assert out.getpixel((10, 50)) < 64


def test_sheet_params_normalize():
    s = finish.normalize_finish({"mode": "screentone", "tone_style": "SHEET", "sheet_light": 5, "gradation": -1})
    assert s["tone_style"] == "sheet" and s["sheet_light"] == 0.9 and s["gradation"] == 0.0
    r = finish.normalize_finish({"mode": "screentone", "regions": {"enabled": True, "person": {"tone": "custom", "tone_style": "sheet"}}})
    assert r["regions"]["person"]["tone_style"] == "sheet"


def test_old_styles_unchanged_by_sheet_params():
    img = _gradient_scene()
    a = finish.apply_finish(img, {"mode": "screentone", "tone_style": "dots"})
    b = finish.apply_finish(img, {"mode": "screentone", "tone_style": "dots", "sheet_light": 0.5, "white_lines": 1})
    assert a.tobytes() == b.tobytes()
