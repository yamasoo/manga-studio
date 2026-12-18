"""ComfyUI 宣告式佔位符與 MOSS Layout JSON 預檢。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from modules.t2c import comfy, layout
from modules.t2c import compile as t2c_compile

WF = {
    "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{prompt}}"}},
    "2": {"class_type": "KSamplerAdvanced", "inputs": {"steps": "{{steps:28}}", "cfg": "{{cfg:4.5}}", "seed": "{{seed}}",
                                                      "add_noise": "{{noise:true}}", "tag": "pre-{{prompt}}-{{extra:x}}"}},
    "3": {"class_type": "EmptyLatentImage", "inputs": {"width": "{{width}}", "height": "{{height}}"}},
    "4": {"class_type": "SaveImage", "inputs": {"filename_prefix": "x", "images": ["2", 0]}},
}


def test_scan_infers_types_and_defaults():
    specs = {e["name"]: e for e in comfy.scan_placeholders(WF)}
    assert specs["steps"]["type"] == "number" and specs["steps"]["default"] == "28"
    assert specs["noise"]["type"] == "boolean"
    assert specs["prompt"]["required"] is False and specs["extra"]["type"] == "string"


def test_prepare_fills_with_priority_and_types():
    wf, out = comfy.prepare(WF, "hi", "neg", 7, 640, 832, params={"steps": 12})
    ins = wf["2"]["inputs"]
    assert out == "4" and ins["steps"] == 12 and ins["cfg"] == 4.5 and ins["seed"] == 7
    assert ins["add_noise"] is True and ins["tag"] == "pre-hi-x"
    assert wf["3"]["inputs"] == {"width": 640, "height": 832}
    assert WF["2"]["inputs"]["steps"] == "{{steps:28}}"          # 原 workflow 不被改動


def test_missing_required_param_is_human_readable():
    wf = {"1": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{prompt}}", "x": "{{image}}"}},
          "2": {"class_type": "SaveImage", "inputs": {}}}
    with pytest.raises(comfy.ComfyError, match="image"):
        comfy.prepare(wf, "p", "n", 1, 64, 64)


def test_workflow_without_placeholders_keeps_legacy_path():
    wf = comfy.load_workflow()
    assert not comfy.has_placeholders(wf)
    comfy.prepare(wf, "p", "n", 1, 64, 64, models={"unet": "a", "clip": "b", "vae": "c"})


def _doc(**over):
    doc = {"summary": {"caption": "x"}, "items": [{"label": "character", "caption": "c", "bbox": [-100, -100, 100, 100]}],
           "bbox_coord_space": layout.MOSS_COORD_SPACE, "bbox_format": layout.MOSS_BBOX_FORMAT}
    doc.update(over)
    return doc


def test_validate_moss_doc_accepts_good_doc():
    assert t2c_compile.validate_moss_doc(_doc(), 832, 1216) == []


def test_validate_moss_doc_reports_errors_and_warnings():
    bad = _doc(children=[], items=[
        {"label": "face", "caption": "c", "bbox": [10, 10, 5, 20]},
        {"label": "text", "bbox": [0, 0, 10.5, 10]},
        {"label": "object", "caption": "tiny", "bbox": [0, 0, 20, 20]},
    ])
    issues = t2c_compile.validate_moss_doc(json.dumps(bad), 830, 1216)
    paths = {(i["level"], i["path"]) for i in issues}
    assert ("error", "children") in paths and ("error", "width") in paths
    assert ("error", "items[0].label") in paths and ("error", "items[0].bbox") in paths
    assert ("error", "items[1].text") in paths and ("error", "items[1].bbox") in paths
    assert ("warn", "items[2].bbox") in paths
    assert t2c_compile.moss_errors(issues)
    assert t2c_compile.validate_moss_doc("{oops")[0]["level"] == "error"


def test_profile_params_flow_into_placeholders():
    cfg = {"comfy": {"profiles": {"p": {"kind": "moss", "params": {"steps": 5, "_note": "x", "bad": [1]}}}, "default_profile": "p"}}
    profile = comfy.resolve_profile(cfg)
    assert profile["params"] == {"steps": 5}
    wf, _ = comfy.prepare(WF, "hi", "n", 1, 64, 64, params=profile["params"])
    assert wf["2"]["inputs"]["steps"] == 5
