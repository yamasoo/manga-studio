"""交付前 QA 閘門（W2-3）與 all_ages 分級硬化（W2-4）測試。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from PIL import Image

from modules.t2c import compile as t2c_compile
from modules.t2c import export, layout, look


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


def _rating_project(rating):
    return SimpleNamespace(
        characters={"heroine": _sample_card()},
        locations={},
        config={"candidates": 1, "seed_base": 0, "rating": rating},
    )


def _compile_panel(project, outfit="default", outfit_state="normal"):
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
    panel = {
        "slot": 1,
        "shot": "medium",
        "angle": "eye",
        "scene": "In a quiet room.",
        "characters": [{"id": "heroine", "outfit": outfit, "outfit_state": outfit_state,
                        "box": [0.25, 0.1, 0.75, 1.0]}],
    }
    return t2c_compile.compile_panel(project, {"page": 1, "template": "2v"}, panel, tpl_box, settings)


def test_all_ages_rejects_nudity_at_compile_time():
    project = _rating_project("all_ages")
    with pytest.raises(t2c_compile.CompileError) as blocked:
        _compile_panel(project, "none", "nude")
    message = str(blocked.value)
    assert "小晴" in message and "heroine" in message and "nude" in message
    assert "all_ages" in message

    # outfit=none 本身也等於不穿衣服：全年齡分級一樣要擋
    with pytest.raises(t2c_compile.CompileError) as blocked2:
        _compile_panel(project, "none", "normal")
    assert "none" in str(blocked2.value)


def test_normal_outfit_still_renders_for_all_ages():
    job = _compile_panel(_rating_project("all_ages"), "default", "normal")
    assert "white sailor blouse" in job["prompt"].lower()


def test_ecchi_and_nsfw_are_unaffected():
    ecchi = _compile_panel(_rating_project("ecchi"), "none", "nude")
    assert "strategically obscured" in ecchi["prompt"].lower()
    nsfw = _compile_panel(_rating_project("nsfw"), "none", "nude")
    assert "completely unclothed" in nsfw["prompt"].lower()
    assert "white sailor blouse" in _compile_panel(_rating_project("ecchi"), "default", "normal")["prompt"].lower()


def test_resolve_outfit_state_rating_modes():
    states = look.load_outfit_states()
    assert look.resolve_outfit_state(states, "nude", "all_ages")[0] == "none"
    assert look.resolve_outfit_state(states, "nude", "ecchi")[0] == "skip"
    assert look.resolve_outfit_state(states, "nude", "nsfw")[0] == "skip"
    assert look.resolve_outfit_state(states, "normal", "all_ages")[0] == "keep"
    # 自訂狀態沒有 all_ages 區塊又 skip：全年齡保守當成禁用；其他分級不變
    custom = {"shower": {"outfit_mode": "skip", "nsfw": {"positive": "in the shower"}}}
    assert look.resolve_outfit_state(custom, "shower", "all_ages")[0] == "none"
    assert look.resolve_outfit_state(custom, "shower", "nsfw")[0] == "skip"


def _gate_project(tmp_path, bubbles=None, letters=None, png_pages=(1,)):
    root = tmp_path
    (root / "renders" / "ch001").mkdir(parents=True)
    (root / "picks").mkdir(parents=True)
    (root / "letters").mkdir(parents=True)
    (root / "pages" / "ch001").mkdir(parents=True)
    Image.new("RGB", (600, 800), "white").save(root / "renders" / "ch001" / "p001_k1_s1.png")
    picks = {
        "p001_k1": {"image": "p001_k1_s1.png", "focus": [0.5, 0.5], "zoom": 1.0},
        "p001_k2": {"image": "p001_k1_s1.png", "focus": [0.5, 0.5], "zoom": 1.0},
    }
    (root / "picks" / "ch001.json").write_text(
        json.dumps({"version": 1, "chapter": 1, "picks": picks}), encoding="utf-8")
    if letters is not None:
        (root / "letters" / "ch001.json").write_text(
            json.dumps({"version": 1, "panels": letters}), encoding="utf-8")
    for number in png_pages:
        Image.new("L", (400, 560), "white").save(root / "pages" / "ch001" / ("p%03d.png" % number))
    storyboard = {
        "version": 1, "chapter": 1,
        "pages": [{"page": 1, "template": "2v", "panels": [
            {"slot": 1, "id": "p001_k1", "shot": "medium", "bubbles": bubbles or []},
            {"slot": 2, "id": "p001_k2", "shot": "medium", "bubbles": []},
        ]}],
    }
    return SimpleNamespace(
        root=root,
        config={"sfx_mode": "overlay"},
        load_storyboard=lambda ch: storyboard,
        pages=lambda: layout.load_pages(),
        storyboard_path=lambda ch: root / "storyboard" / "ch001.json",
    )


def test_qa_gate_blocks_letter_reading_order_and_override_exports(tmp_path):
    project = _gate_project(
        tmp_path,
        bubbles=[{"kind": "speech", "text": "一"}, {"kind": "speech", "text": "二"}],
        letters={"p001_k1": {"bubbles": [{"center": [0.15, 0.3]}, {"center": [0.85, 0.3]}]}},
    )
    gate = export.qa_gate(project, 1)
    assert gate["ready"] is False
    assert any(row["stage"] == "letter" and row["page"] == 1 and row["code"] == "letter_order"
               for row in gate["blockers"])

    with pytest.raises(export.ExportError) as blocked:
        export.export_chapter(project, 1, "cbz")
    assert "override" in str(blocked.value)
    assert "第 1 頁" in str(blocked.value)

    path, _warnings = export.export_chapter(project, 1, "cbz", override=True)
    assert path.is_file()


def test_qa_gate_missing_page_png_blocks_even_with_override(tmp_path):
    project = _gate_project(tmp_path, png_pages=())
    gate = export.qa_gate(project, 1)
    assert gate["ready"] is False
    assert any(row["stage"] == "pages" and row["page"] == 1 and row["code"] == "missing_page"
               for row in gate["blockers"])
    with pytest.raises(export.ExportError) as blocked:
        export.export_chapter(project, 1, "pdf", override=True)
    assert "還沒有輸出頁面" in str(blocked.value)


def test_qa_gate_ready_without_optional_detectors(tmp_path):
    project = _gate_project(tmp_path)
    assert not (tmp_path / "build" / "qa").exists()
    gate = export.qa_gate(project, 1)
    assert gate["ready"] is True
    assert gate["blockers"] == []
    path, _warnings = export.export_chapter(project, 1, "pdf")
    assert path.is_file()


def test_create_api_qa_gate_and_override_download(tmp_path):
    from fastapi.testclient import TestClient
    import app as cs_app
    from modules.t2c import workspace

    root = tmp_path / "proj"
    workspace.create_project(root, "demo", preset="mono")
    (root / "renders" / "ch001").mkdir(parents=True, exist_ok=True)
    (root / "picks").mkdir(parents=True, exist_ok=True)
    (root / "letters").mkdir(parents=True, exist_ok=True)
    (root / "storyboard").mkdir(parents=True, exist_ok=True)
    (root / "pages" / "ch001").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (600, 800), "white").save(root / "renders" / "ch001" / "p001_k1_s1.png")
    (root / "picks" / "ch001.json").write_text(json.dumps({"version": 1, "chapter": 1, "picks": {
        "p001_k1": {"image": "p001_k1_s1.png", "focus": [0.5, 0.5], "zoom": 1.0},
        "p001_k2": {"image": "p001_k1_s1.png", "focus": [0.5, 0.5], "zoom": 1.0}}}), encoding="utf-8")
    (root / "letters" / "ch001.json").write_text(json.dumps({"version": 1, "panels": {
        "p001_k1": {"bubbles": [{"center": [0.15, 0.3]}, {"center": [0.85, 0.3]}]}}}), encoding="utf-8")
    Image.new("L", (400, 560), "white").save(root / "pages" / "ch001" / "p001.png")
    storyboard = {"version": 1, "chapter": 1, "pages": [{"page": 1, "template": "2v", "panels": [
        {"slot": 1, "id": "p001_k1", "shot": "medium",
         "bubbles": [{"kind": "speech", "text": "one"}, {"kind": "speech", "text": "two"}]},
        {"slot": 2, "id": "p001_k2", "shot": "medium", "bubbles": []}]}]}
    (root / "storyboard" / "ch001.json").write_text(json.dumps(storyboard), encoding="utf-8")

    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": cs_app.fe.token}
    gate = client.get("/api/create/qa-gate", params={"project": str(root), "chapter": 1}, headers=headers)
    assert gate.status_code == 200, gate.text
    assert gate.json()["ready"] is False
    assert any(row["code"] == "letter_order" for row in gate.json()["blockers"])

    blocked = client.get("/api/create/export/cbz", params={"project": str(root), "chapter": 1}, headers=headers)
    assert blocked.status_code == 400 and "override" in blocked.json()["error"]
    allowed = client.get("/api/create/export/cbz", params={"project": str(root), "chapter": 1, "override": 1},
                         headers=headers)
    assert allowed.status_code == 200 and len(allowed.content) > 0
