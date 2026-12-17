"""c2t 直排嵌字：短英文／數字用縦中横轉正（不再 90° 旋轉）的測試。"""
from __future__ import annotations

from pathlib import Path
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules.c2t import typeset


def _find(units, text):
    return next((u for u in units if u[1] == text), None)


def test_short_ascii_runs_are_tate_chu_yoko():
    units = typeset.tokenize("各機，JSA戰術。", vertical=True)
    assert _find(units, "JSA") == ["t", "JSA", 1.0]
    assert _find(units, "2024") is None
    assert typeset.tokenize("2024年", vertical=True)[0] == ["t", "2024", 1.0]
    assert typeset.tokenize("A", vertical=True)[0] == ["t", "A", 1.0]
    assert typeset.tokenize("各機", vertical=True) == [["c", "各", 1.0], ["c", "機", 1.0]]


def test_long_ascii_words_stay_rotated():
    units = typeset.tokenize("BANPRESTO", vertical=True)
    kind, text, span = units[0]
    assert kind == "r" and text == "BANPRESTO" and span == 5.0


def test_tcy_font_shrinks_to_fit_column_width():
    for text in ("JSA", "2024", "1.5", "ABCD"):
        font = typeset._tcy_font("dialogue", 40, text)
        assert font.getlength(text) <= 40 * 0.98 + 1.0


def test_jsa_draws_upright_horizontal():
    img = Image.new("RGB", (300, 300), (255, 255, 255))
    typeset.draw_text_block(img, [40, 40, 260, 260], "JSA", vertical=True, max_cell=88)
    ink = img.convert("L").point(lambda v: 255 if v < 128 else 0)
    box = ink.getbbox()
    assert box is not None
    width, height = box[2] - box[0], box[3] - box[1]
    assert width > height, "JSA 應該正立橫寫（寬 > 高），現在 bbox=%r" % (box,)
