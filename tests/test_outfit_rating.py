"""作品分級（rating）與角色著裝狀態（outfit="none" / outfit_state）單元測試。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from modules.t2c import compile as t2c_compile
from modules.t2c import layout, look, prompts, workspace


def _sample_card():
    return {
        "id": "heroine",
        "name": "小晴",
        "sections": {
            "identity": ["young woman"],
            "head": ["long black hair", "brown eyes"],
            "body": ["slender build"],
        },
        "outfits": {
            "default": {
                "top": ["white sailor blouse", "red ribbon"],
                "bottom": ["navy pleated skirt"],
            }
        },
    }


def test_look_caption_parts_skips_outfit_on_none_and_nude():
    card = _sample_card()

    normal = " ".join(p["text"] for p in look.caption_parts(card, "full", "default", "normal"))
    assert "white sailor blouse" in normal and "navy pleated skirt" in normal

    no_outfit = " ".join(p["text"] for p in look.caption_parts(card, "full", "none", "normal"))
    assert "long black hair" in no_outfit
    assert "white sailor blouse" not in no_outfit and "navy pleated skirt" not in no_outfit

    partial = " ".join(p["text"] for p in look.caption_parts(card, "full", "default", "partial"))
    assert "white sailor blouse" not in partial
    assert "navy pleated skirt" in partial

    nude = " ".join(p["text"] for p in look.caption_parts(card, "full", "default", "nude"))
    assert "long black hair" in nude
    assert "white sailor blouse" not in nude and "navy pleated skirt" not in nude


def test_compile_panel_respects_rating_and_outfit_state():
    pages_data = layout.load_pages()
    settings = {
        "page": pages_data["page"],
        "style": "black and white manga",
        "negative": "",
        "megapixels": 1.0,
        "candidates": 1,
        "seed_base": 0,
    }
    tpl_box = pages_data["templates"]["2v"]["panels"][0]
    card = _sample_card()

    def run(rating: str, outfit: str, outfit_state: str):
        proj = SimpleNamespace(
            characters={"heroine": card},
            locations={},
            config={"candidates": 1, "seed_base": 0, "rating": rating},
        )
        panel = {
            "slot": 1,
            "shot": "medium",
            "angle": "eye",
            "scene": "In a steamy hot spring.",
            "characters": [{"id": "heroine", "outfit": outfit, "outfit_state": outfit_state, "pose": "relaxing", "box": [0.25, 0.1, 0.75, 1.0]}],
        }
        return t2c_compile.compile_panel(proj, {"page": 1, "template": "2v"}, panel, tpl_box, settings)

    # all_ages + nude：W2-4 硬化後在編譯時直接擋下（全裸狀態不得在全年齡分級出現）
    with pytest.raises(t2c_compile.CompileError) as blocked:
        run("all_ages", "none", "nude")
    assert "小晴" in str(blocked.value) and "nude" in str(blocked.value)

    # nsfw + nude：跳過預設水手服，明確帶入 unclothed / nude 提示詞（且同步進 subjects 供 Anima 使用）
    j_nsfw = run("nsfw", "none", "nude")
    assert "white sailor blouse" not in j_nsfw["prompt"].lower()
    assert "completely unclothed" in j_nsfw["prompt"].lower()
    assert any("completely unclothed" in t.lower() for t in j_nsfw["subjects"][0]["look"])

    # ecchi + disheveled：保留預設套裝並加上衣衫不整提示
    j_dis = run("ecchi", "default", "disheveled")
    assert "white sailor blouse" in j_dis["prompt"].lower()
    assert "disheveled clothes" in j_dis["prompt"].lower()


def test_workspace_rating_and_prompts():
    assert workspace.normalize_rating("") == "all_ages"
    assert workspace.normalize_rating("nsfw") == "nsfw"
    assert "outfit_state" in prompts.STORYBOARD_RULES
    note = prompts._rating_note(SimpleNamespace(config={"rating": "nsfw"}))
    assert "nsfw" in note


def test_workspace_overview_returns_saved_rating_and_pacing(tmp_path):
    (tmp_path / "project.yaml").write_text("title: demo\nstyle: manga\n", encoding="utf-8")
    (tmp_path / "bible" / "characters").mkdir(parents=True)
    (tmp_path / "bible" / "locations").mkdir(parents=True)
    proj = workspace.open_project(tmp_path)
    workspace.set_pacing(proj, {"bleed_min": 35, "bleed_max": 55, "break_frame_min": 2, "break_frame_max": 4})
    workspace.set_rating(proj, "nsfw")
    reopened = workspace.open_project(tmp_path)
    ov = workspace.overview(reopened)
    assert ov["config"]["rating"] == "nsfw"
    assert ov["config"]["pacing"] == {"bleed_min": 35, "bleed_max": 55, "break_frame_min": 2, "break_frame_max": 4}


def test_extra_outfit_states_json_adds_custom_state_and_negative_prompt(tmp_path):
    import json

    custom_json = tmp_path / "my_states.json"
    custom_json.write_text(json.dumps({
        "battle_damaged": {
            "label": {"zh-TW": "戰損破衣", "en": "Battle damaged", "ja": "戦闘ダメージ"},
            "outfit_mode": "keep",
            "default": {
                "positive": "torn clothes, tattered fabric, battle scratches",
                "negative": "pristine uniform, clean clothes",
            },
        }
    }, ensure_ascii=False), encoding="utf-8")

    pages_data = layout.load_pages()
    settings = {
        "page": pages_data["page"],
        "style": "black and white manga",
        "negative": "lowres",
        "megapixels": 1.0,
        "candidates": 1,
        "seed_base": 0,
    }
    card = _sample_card()
    proj = SimpleNamespace(
        root=tmp_path,
        characters={"heroine": card},
        locations={},
        config={"candidates": 1, "seed_base": 0, "rating": "nsfw", "outfit_states_file": str(custom_json)},
    )
    tpl_box = pages_data["templates"]["2v"]["panels"][0]

    # 1. 自訂新狀態 battle_damaged：保留原服裝＋附加正負面詞
    j_custom = t2c_compile.compile_panel(
        proj,
        {"page": 1, "template": "2v"},
        {
            "slot": 1,
            "shot": "medium",
            "angle": "eye",
            "scene": "After a fierce fight.",
            "characters": [{"id": "heroine", "outfit": "default", "outfit_state": "battle_damaged", "box": [0.25, 0.1, 0.75, 1.0]}],
        },
        tpl_box,
        settings,
    )
    assert "white sailor blouse" in j_custom["prompt"].lower()
    assert "torn clothes" in j_custom["prompt"].lower()
    assert "pristine uniform" in j_custom["negative"].lower()
    assert "lowres" in j_custom["negative"].lower()

    # 2. 內建 nsfw + nude：自動把衣服詞併入 negative
    j_nude = t2c_compile.compile_panel(
        proj,
        {"page": 1, "template": "2v"},
        {
            "slot": 1,
            "shot": "medium",
            "angle": "eye",
            "scene": "In a hot spring.",
            "characters": [{"id": "heroine", "outfit": "none", "outfit_state": "nude", "box": [0.25, 0.1, 0.75, 1.0]}],
        },
        tpl_box,
        settings,
    )
    assert "underwear" in j_nude["negative"].lower()
    assert "clothes" in j_nude["negative"].lower()
