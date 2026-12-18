"""局部修圖：標記語意包裝、合成、溯源鏈、連續修圖回溯。"""
from __future__ import annotations

import json
from io import BytesIO

import pytest
from PIL import Image

from modules.t2c import edit

WF = {"1": {"class_type": "TextEncodeQwenImageEdit", "inputs": {"prompt": "{{prompt}}", "image": "{{image}}"}},
      "2": {"class_type": "KSampler", "inputs": {"seed": "{{seed}}", "steps": "{{steps:20}}"}},
      "3": {"class_type": "SaveImage", "inputs": {"images": ["2", 0]}}}


def _png(color, size=(200, 120)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _setup(tmp_path, wf=WF):
    tmp_path.mkdir(parents=True, exist_ok=True)
    wf_path = tmp_path / "edit.api.json"
    wf_path.write_text(json.dumps(wf), encoding="utf-8")
    renders = tmp_path / "renders" / "ch001"
    renders.mkdir(parents=True)
    (renders / "p001_k1_s5.png").write_bytes(_png("white"))
    cfg = {"comfy": {"edit_workflow": str(wf_path), "edit_params": {"steps": 9}}}
    seen = {}

    def upload(base, path, body, ctype):
        seen["uploaded"] = body
        return {"name": "o.png", "subfolder": "t2c_restyle"}

    def runner(base, wf, out_id, stop):
        seen["wf"] = wf
        return _png("black")

    return cfg, renders, seen, {"upload": upload, "run": runner}


MARKS = [{"shape": "rect", "color": "red", "box": [10, 10, 60, 60]},
         {"shape": "stroke", "color": "blue", "points": [[5, 5], [50, 40], [90, 30]]}]


def test_prompt_wraps_marks():
    marks = edit.normalize_marks(MARKS, (200, 120))
    text = edit.build_prompt("拿掉第六根手指", marks)
    assert "紅色方框和藍色塗鴉" in text and "拿掉第六根手指" in text and "保持原樣" in text


def test_normalize_rejects_bad_marks():
    with pytest.raises(edit.EditError):
        edit.normalize_marks([], (10, 10))
    with pytest.raises(edit.EditError):
        edit.normalize_marks([{"shape": "star", "box": [0, 0, 5, 5]}], (10, 10))
    with pytest.raises(edit.EditError):
        edit.normalize_marks([{"shape": "rect", "color": "pink", "box": [0, 0, 5, 5]}], (10, 10))


def test_composite_draws_marks():
    marks = edit.normalize_marks([MARKS[0]], (200, 120))
    img = edit.composite(Image.new("RGB", (200, 120), "white"), marks)
    assert img.getpixel((10, 30)) == (255, 0, 0) and img.getpixel((100, 100)) == (255, 255, 255)


def test_run_saves_new_candidate_with_meta(tmp_path):
    cfg, renders, seen, transport = _setup(tmp_path)
    result = edit.run(cfg, tmp_path, renders, "p001_k1_s5.png", "修手", MARKS, transport=transport)
    assert result["name"] == "p001_k1_s5__edit01.png" and not result["note"] and not result["warnings"]
    assert (renders / result["name"]).is_file()
    assert seen["wf"]["2"]["inputs"]["steps"] == 9 and seen["wf"]["1"]["inputs"]["image"] == "t2c_restyle/o.png"
    meta = edit.read_meta(tmp_path, result["name"])
    assert meta["kind"] == "edit" and meta["base"] == "p001_k1_s5.png" and "修手" in meta["edit_prompt"]


def test_editing_an_edit_goes_back_to_original(tmp_path):
    cfg, renders, _seen, transport = _setup(tmp_path)
    first = edit.run(cfg, tmp_path, renders, "p001_k1_s5.png", "a", MARKS, transport=transport)
    second = edit.run(cfg, tmp_path, renders, first["name"], "b", MARKS, transport=transport)
    assert second["base"] == "p001_k1_s5.png" and second["name"].endswith("__edit02.png") and second["note"]


def test_missing_config_and_placeholders(tmp_path):
    cfg, renders, _s, transport = _setup(tmp_path)
    with pytest.raises(edit.EditError, match="edit_workflow"):
        edit.run({}, tmp_path, renders, "p001_k1_s5.png", "x", MARKS, transport=transport)
    cfg2, renders2, _s2, t2 = _setup(tmp_path / "b", {"1": {"class_type": "X", "inputs": {"prompt": "{{prompt}}"}},
                                                    "3": {"class_type": "SaveImage", "inputs": {}}})
    with pytest.raises(edit.EditError, match="image"):
        edit.run(cfg2, tmp_path / "b", renders2, "p001_k1_s5.png", "x", MARKS, transport=t2)
    with pytest.raises(edit.EditError):
        edit.run(cfg, tmp_path, renders, "../x.png", "x", MARKS, transport=transport)


def test_edit_candidates_are_not_mistaken_for_profile_suffix():
    from modules.t2c import workspace
    info = workspace.candidate_info("p001_k1_s5__edit02.png")
    assert info["edit"] is True and info["profile"] == "" and info["seed"] == 5
    other = workspace.candidate_info("p001_k1_s5_final__anima.png")
    assert other["edit"] is False and other["profile"] == "anima" and other["preset"] == "final"
