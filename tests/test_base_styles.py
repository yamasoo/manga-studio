"""基本畫風（project.yaml 的 base_styles）：清單、寫入、出圖提示詞放最前面（MOSS 與 Anima）。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from modules.t2c import base_styles, layout, promptfmt, workspace
from modules.t2c import compile as t2c_compile


def _settings(base=""):
    pages = layout.load_pages()
    return pages, {"page": pages["page"], "style": "black and white manga", "negative": "", "megapixels": 1.0,
                   "candidates": 1, "seed_base": 0, "base_tags": base}


def _job(base=""):
    pages, settings = _settings(base)
    proj = SimpleNamespace(characters={}, locations={}, config={})
    return t2c_compile.compile_panel(proj, {"page": 1, "template": "2v"},
                                     {"slot": 1, "shot": "medium", "angle": "eye", "scene": "A quiet street."},
                                     pages["templates"]["2v"]["panels"][0], settings)


def test_normalize_keeps_one_per_group_and_effects_stack():
    got = base_styles.normalize(["base_flat_color", "base_anime_coloring", "base_film_grain", "base_depth_of_field"])
    assert got == ["base_flat_color", "base_film_grain", "base_depth_of_field"]
    assert base_styles.normalize("") == []
    with pytest.raises(ValueError):
        base_styles.normalize(["nope"])


def test_tags_escape_parentheses_for_anima_and_plain_for_moss():
    tags = base_styles.tags(["base_watercolor"])
    assert tags == "watercolor \\(medium\\)"
    assert base_styles.plain(tags) == "watercolor (medium)"


def test_moss_caption_starts_with_base_tags():
    job = _job("flat color, film grain")
    doc = json.loads(job["prompt"])
    assert doc["summary"]["caption"].startswith("Flat color, film grain. Black and white manga.")
    assert job["caption"].startswith("Black and white manga.")          # Anima 用的整格描述不重複放


def test_anima_puts_base_tags_before_prefix_tags():
    job = t2c_compile.apply_format(_job("flat color"), {"kind": "anima", "prompt_format": "anima"})
    first = job["prompt"].split("\n")[0]
    assert first.startswith("flat color, masterpiece, best quality")
    assert promptfmt.anima("x", [], "masterpiece").startswith("masterpiece")


def test_fingerprint_unchanged_without_base_and_changes_with_it():
    assert _job("")["fingerprint"]["style"] == _job("")["fingerprint"]["style"]
    assert _job("")["fingerprint"]["style"] != _job("flat color")["fingerprint"]["style"]


def test_set_base_styles_writes_and_removes(tmp_path):
    yml = tmp_path / "project.yaml"
    yml.write_text("title: t\nstyle_preset: mono\n", encoding="utf-8")
    proj = SimpleNamespace(root=tmp_path)
    r = workspace.set_base_styles(proj, ["base_flat_color", "base_film_grain"])
    assert r["base_styles"] == ["base_flat_color", "base_film_grain"]
    assert "base_styles: [base_flat_color, base_film_grain]" in yml.read_text(encoding="utf-8")
    workspace.set_base_styles(proj, ["base_monochrome"])
    text = yml.read_text(encoding="utf-8")
    assert text.count("base_styles:") == 1 and "base_monochrome" in text
    workspace.set_base_styles(proj, [])
    assert "base_styles" not in yml.read_text(encoding="utf-8")
    with pytest.raises(workspace.WorkspaceError):
        workspace.set_base_styles(proj, ["nope"])


def test_base_styles_win_over_preset_and_prefix():
    # 選了色調＋上色方式：前綴標籤的 monochrome／greyscale／screentone 拿掉，manga 保留
    out = promptfmt.anima("x", [], promptfmt.ANIMA_TAGS, "flat color, blue theme", ["base_flat_color", "base_blue_theme"])
    first = out.split("\n")[0]
    assert first.startswith("flat color, blue theme, masterpiece")
    assert "monochrome" not in first and "greyscale" not in first and "screentone" not in first and "manga" in first
    # 畫風預設集的句子：顏色、網點的子句拿掉，其他留著
    mono = "Black and white Japanese manga artwork, clean confident ink lineart, screentone shading, high contrast, no color"
    assert base_styles.trim_style(mono, ["base_blue_theme", "base_flat_color"]) == \
        "Japanese manga artwork, clean confident ink lineart, high contrast"
    assert base_styles.drop_conflicts(["manga panel", "black and white", "screentone"], ["base_blue_theme"], keep_panel=True) == \
        ["manga panel", "screentone"]
    # 沒選就原樣
    assert base_styles.trim_style(mono, []) == mono


def test_compile_chapter_trims_preset_style(monkeypatch):
    pages = layout.load_pages()
    proj = SimpleNamespace(characters={}, locations={}, config={"style_preset": "mono", "base_styles": ["base_pink_theme"]},
                           pages=lambda: pages)
    sb = {"pages": [{"page": 1, "template": "2v", "panels": [
        {"slot": 1, "shot": "medium", "angle": "eye", "scene": "A quiet street."},
        {"slot": 2, "shot": "medium", "angle": "eye", "scene": "A cat."}]}]}
    jobs = t2c_compile.compile_chapter(proj, sb, pages)
    doc = json.loads(jobs[0]["prompt"])
    cap = doc["summary"]["caption"]
    assert cap.startswith("Pink theme. Japanese manga artwork")
    assert "no color" not in cap.lower() and "black and white" not in cap.lower()
    assert "black and white" not in doc["summary"]["meta"]
