"""分鏡破格（panel break_frame）上游管線單元測試：提示詞指引、構圖留白與生圖畫布外擴。"""
from __future__ import annotations

from types import SimpleNamespace

from modules.t2c import compile as t2c_compile
from modules.t2c import layout, prompts


def _dummy_project():
    return SimpleNamespace(
        characters={},
        locations={},
        config={"candidates": 1, "seed_base": 0},
    )


def test_storyboard_prompt_includes_break_frame_guidance():
    assert "break_frame" in prompts.STORYBOARD_RULES
    assert "破格" in prompts.STORYBOARD_RULES


def test_compile_panel_break_frame_expands_canvas_and_adds_prompt_hint():
    pages_data = layout.load_pages()
    settings = {
        "page": pages_data["page"],
        "style": "black and white manga",
        "negative": "",
        "megapixels": 1.0,
        "candidates": 1,
        "seed_base": 0,
    }
    proj = _dummy_project()
    page = {"page": 1, "template": "2v"}
    tpl_box = pages_data["templates"]["2v"]["panels"][0]

    base_job = t2c_compile.compile_panel(proj, page, {"slot": 1, "shot": "medium", "angle": "eye", "scene": "A hero swings a sword."}, tpl_box, settings)
    top_job = t2c_compile.compile_panel(proj, page, {"slot": 1, "shot": "medium", "angle": "eye", "break_frame": "top", "scene": "A hero swings a sword."}, tpl_box, settings)
    right_job = t2c_compile.compile_panel(proj, page, {"slot": 1, "shot": "medium", "angle": "eye", "break_frame": "right", "scene": "A hero swings a sword."}, tpl_box, settings)

    # 往上破格：畫布變得更直（長寬比更小）且 prompt 含留白構圖指示
    assert (top_job["width"] / top_job["height"]) < (base_job["width"] / base_job["height"])
    assert "extra headroom at the top" in top_job["prompt"]

    # 往右破格：畫布變得更寬（長寬比更大）且 prompt 含右側留白指示
    assert (right_job["width"] / right_job["height"]) > (base_job["width"] / base_job["height"])
    assert "extra space on the right" in right_job["prompt"]
