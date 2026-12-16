"""離線畫風包（100 組）：MOSS 自然語言與 Anima 短標籤分流、衝突詞過濾、Finish Lab 選項。"""
from __future__ import annotations

import json
from types import SimpleNamespace

from modules.t2c import base_styles, layout, promptfmt
from modules.t2c import compile as t2c_compile


def test_pack_catalog_has_100_styles():
    cat = base_styles.pack_catalog()
    total = sum(len(g["items"]) for g in cat["groups"])
    assert total == 100
    assert base_styles.is_pack("pack_ukiyo_e")
    assert base_styles.is_base("pack_ukiyo_e")


def test_compile_chapter_with_style_pack_uses_moss_natural_and_strips_conflicts():
    pages = layout.load_pages()
    proj = SimpleNamespace(
        characters={},
        locations={},
        config={"style_preset": "color", "base_styles": ["pack_ukiyo_e"]},
        pages=lambda: pages,
    )
    sb = {"pages": [{"page": 1, "template": "2v", "panels": [
        {"slot": 1, "shot": "medium", "angle": "eye", "scene": "A quiet street."},
        {"slot": 2, "shot": "medium", "angle": "eye", "scene": "A cat."},
    ]}]}
    jobs = t2c_compile.compile_chapter(proj, sb, pages)
    doc = json.loads(jobs[0]["prompt"])
    cap = doc["summary"]["caption"]
    assert cap.startswith("A ukiyo-e woodblock print")
    assert "washi paper grain" in cap
    assert "cel shading" not in cap.lower()

    # Anima format uses pack's anima_tags at front
    anima_job = t2c_compile.apply_format(jobs[0], {"kind": "anima", "prompt_format": "anima"})
    first_line = anima_job["prompt"].split("\n")[0]
    assert first_line.startswith("ukiyo-e, traditional media, flat color,")
    assert "cel shading" not in first_line.lower()


def test_catalog_includes_pack_groups_and_gpu_detects_external_llm(monkeypatch):
    from modules.t2c import gpu

    cat = base_styles.catalog()
    assert sum(len(g["items"]) for g in cat["pack_groups"]) == 100

    fake_csv = "4321, I:\\AI\\Basalt\\bin\\basalt.exe, 15000\n999, C:\\Windows\\dwm.exe, 100\n"
    monkeypatch.setattr(gpu.subprocess, "check_output", lambda *a, **kw: fake_csv)
    procs = gpu.gpu_llm_processes()
    assert len(procs) == 1
    assert procs[0]["pid"] == 4321
    assert procs[0]["exe"] == "basalt.exe"

    # Non-LLM PID is never killed
    monkeypatch.setattr(gpu, "_pid_image_name", lambda pid: "notepad.exe")
    assert gpu.kill_llm_pid(999) is False
