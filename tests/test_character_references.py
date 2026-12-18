"""W2-2：角色定裝圖（參考圖）的選擇、workflow 注入與 QA 提醒。

ComfyUI 的 HTTP 呼叫全部用假的 opener／upload 取代，不連網路。
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from modules.t2c import bible, comfy, export, layout, render
from modules.t2c import compile as t2c_compile


def _card(cid="heroine", name="小晴"):
    return {"id": cid, "name": name, "status": "confirmed",
            "sections": {"identity": ["young woman"], "head": ["long black hair"]},
            "outfits": {"default": {"top": ["white sailor blouse"], "bottom": ["navy pleated skirt"]}}}


def _project(tmp_path, characters=None):
    root = tmp_path
    (root / "bible" / "characters").mkdir(parents=True, exist_ok=True)
    (root / "renders" / "bible").mkdir(parents=True, exist_ok=True)
    if characters is None:
        characters = {"heroine": _card()}
    project = SimpleNamespace(root=root, characters=characters, locations={},
                              config={"candidates": 1, "seed_base": 0})
    def out_dir(*parts):
        path = root.joinpath(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return path
    project.out_dir = out_dir
    return project


def _sheet(project, name="ref_c_heroine_default_full_s1.png"):
    path = project.root / "renders" / "bible" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


def _write_pick(project, cid, outfit, view, name, sig="sig"):
    path = project.root / "bible" / "picks.json"
    doc = bible.load_picks(project)
    doc["characters"].setdefault(cid, {}).setdefault(outfit, {})[view] = {"image": name, "sig": sig}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. 定裝圖的選擇（bible）
# ---------------------------------------------------------------------------

def test_reference_image_only_returns_picked_existing_sheet(tmp_path):
    project = _project(tmp_path)
    sheet = _sheet(project)                              # 候選圖存在，但人還沒挑
    assert bible.reference_image(project, "heroine", "default") is None
    assert bible.panel_references(project, [{"id": "heroine", "outfit": "default"}])[0]["image"] is None

    _write_pick(project, "heroine", "default", "full", sheet.name)
    assert bible.reference_image(project, "heroine", "default") == sheet
    assert bible.panel_references(project, [{"id": "heroine", "outfit": "default"}]) == [
        {"id": "heroine", "outfit": "default", "image": sheet}]
    # 沒挑圖的服裝、未知角色、臨時／探索用角色 → None
    assert bible.reference_image(project, "heroine", "school") is None
    assert bible.reference_image(project, "nobody", "default") is None
    refs = bible.panel_references(project, [{"id": "路人", "extra": True}, {"id": "未知角色"}])
    assert [r["image"] for r in refs] == [None, None]
    # 挑圖紀錄還在，但檔案不見了 → None
    sheet.unlink()
    assert bible.reference_image(project, "heroine", "default") is None


def test_reference_image_prefers_full_then_bust(tmp_path):
    project = _project(tmp_path)
    bust = _sheet(project, "ref_c_heroine_default_bust_s2.png")
    _write_pick(project, "heroine", "default", "bust", bust.name)
    assert bible.reference_image(project, "heroine", "default") == bust
    full = _sheet(project, "ref_c_heroine_default_full_s1.png")
    _write_pick(project, "heroine", "default", "full", full.name)
    assert bible.reference_image(project, "heroine", "default") == full


def test_compile_panel_records_resolved_card_characters_for_references(tmp_path):
    project = _project(tmp_path)
    pages_data = layout.load_pages()
    settings = {"page": pages_data["page"], "style": "black and white manga", "negative": "",
                "megapixels": 1.0, "candidates": 1, "seed_base": 0}
    panel = {"slot": 1, "shot": "medium", "angle": "eye", "scene": "In a quiet room.",
             "characters": [{"id": "heroine", "outfit": "default", "box": [0.25, 0.1, 0.75, 1.0]},
                            {"id": "路人", "extra": True, "box": [0.0, 0.2, 0.3, 0.9]}]}
    job = t2c_compile.compile_panel(project, {"page": 1, "template": "2v"}, panel,
                                     pages_data["templates"]["2v"]["panels"][0], settings)
    assert job["characters"] == [{"id": "heroine", "outfit": "default"}]   # 只有定案角色


# ---------------------------------------------------------------------------
# 2. profile 的 references 開關（comfy）
# ---------------------------------------------------------------------------


def test_profile_references_opt_in_defaults_off():
    cfg = {"comfy": {"url": "http://127.0.0.1:9", "default_profile": "plain", "profiles": {
        "plain": {"kind": "moss", "models": {"unet": "u", "clip": "c", "vae": "v"}},
        "refs": {"kind": "moss", "references": True, "models": {"unet": "u", "clip": "c", "vae": "v"}},
        "bad": {"kind": "moss", "references": "yes", "models": {"unet": "u", "clip": "c", "vae": "v"}},
    }}}
    assert comfy.resolve_profile(cfg)["references"] is False
    assert comfy.resolve_profile(cfg, name="refs")["references"] is True
    with pytest.raises(comfy.ComfyError):
        comfy.resolve_profile(cfg, name="bad")
    legacy = {"comfy": {"url": "http://127.0.0.1:9"}}
    assert comfy.resolve_profile(legacy)["references"] is False


# ---------------------------------------------------------------------------
# 3. workflow 鉤子：只有標記＋接線＋有圖才注入，其餘不動
# ---------------------------------------------------------------------------

def _ref_workflow(marker="character reference", wire=True):
    wf = comfy.load_workflow()                           # 內建 MOSS：沒有任何 LoadImage
    if marker is not None:
        wf["ref_load"] = {"class_type": "LoadImage", "_meta": {"title": marker}, "inputs": {"image": "placeholder.png"}}
        if wire:
            wf["ref_use"] = {"class_type": "ImageScale", "inputs": {"image": ["ref_load", 0]}}
    return wf


def test_reference_hooks_need_marker_and_wiring(tmp_path):
    wf = _ref_workflow()
    assert comfy.reference_hooks(wf) == ["ref_load"]
    assert comfy.reference_hooks(_ref_workflow(wire=False)) == []
    assert comfy.reference_hooks(_ref_workflow(marker="重繪的原圖")) == []
    # 內建 workflow 沒有鉤子 → 不注入、有警告
    assignments, warnings = comfy.reference_plan(comfy.load_workflow(), [tmp_path / "a.png"])
    assert assignments == [] and warnings and "參考圖節點" in warnings[0]
    # 標了但沒接線 → 略過並警告
    assignments, warnings = comfy.reference_plan(_ref_workflow(wire=False), [tmp_path / "a.png"])
    assert assignments == [] and "沒有接到" in warnings[0]
    # 有鉤子但沒有定裝圖 → 警告、不注入
    assignments, warnings = comfy.reference_plan(wf, [])
    assert assignments == [] and "沒有已挑選的定裝圖" in warnings[0]


def test_reference_plan_and_inject_only_touch_hook_and_dedupe_upload(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    wf = _ref_workflow()
    wf["ref_load2"] = {"class_type": "LoadImage", "_meta": {"title": "參考圖 2"}, "inputs": {"image": ""}}
    wf["ref_use2"] = {"class_type": "ImageScale", "inputs": {"image": ["ref_load2", 0]}}
    assignments, warnings = comfy.reference_plan(wf, [a, b])
    assert assignments == [("ref_load", a), ("ref_load2", b)] and warnings == []
    calls = []
    def fake_upload(path):
        calls.append(str(path))
        return "t2c_reference/ref.png"
    used = comfy.inject_references(wf, assignments + [("ref_load", a)], upload=fake_upload)
    assert used == ["ref_load", "ref_load2", "ref_load"]
    assert calls == [str(a), str(b)]                      # 同一張只上傳一次
    assert wf["ref_load"]["inputs"]["image"] == "t2c_reference/ref.png"
    assert wf["ref_load2"]["inputs"]["image"] == "t2c_reference/ref.png"

    single = _ref_workflow()
    assignments, warnings = comfy.reference_plan(single, [a, b])
    assert assignments == [("ref_load", a)] and "只注入前 1 張" in warnings[0]


def test_prepare_without_references_leaves_workflow_unchanged():
    wf = comfy.load_workflow()
    before = copy.deepcopy(wf)
    prepared, out_id = comfy.prepare(wf, "p", "n", 1, 64, 64,
                                     models={"unet": "u.safetensors", "clip": "c.safetensors", "vae": "v.safetensors"})
    assert not any(node.get("class_type") == "LoadImage" for node in prepared.values())
    assert wf == before and out_id == "10"


class _Response:
    def __init__(self, payload):
        self.payload = payload
    def read(self):
        return self.payload
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False


def test_upload_image_posts_multipart_and_returns_load_name(tmp_path, monkeypatch):
    image = tmp_path / "ref_c_heroine_default_full_s1.png"
    image.write_bytes(b"png-bytes")
    seen = {}
    class FakeOpener:
        def open(self, request, timeout=None):
            seen["url"] = request.full_url
            seen["ctype"] = request.get_header("Content-type")
            seen["body"] = request.data
            return _Response(json.dumps({"name": "ref.png", "subfolder": "t2c_reference", "type": "input"}).encode())
    monkeypatch.setattr(comfy, "_opener", lambda url: FakeOpener())
    name = comfy.upload_image("http://127.0.0.1:8188", image)
    assert name == "t2c_reference/ref.png"
    assert seen["url"] == "http://127.0.0.1:8188/upload/image"
    assert seen["ctype"].startswith("multipart/form-data; boundary=")
    body = seen["body"]
    assert b'name="subfolder"\r\n\r\nt2c_reference' in body
    assert b'name="image"; filename="' in body and b"png-bytes" in body
    assert b'name="overwrite"\r\n\r\ntrue' in body


# ---------------------------------------------------------------------------
# 4. render_jobs：profile 開啟 references 才注入；沒鉤子略過並記警告
# ---------------------------------------------------------------------------

_DOC = ('{"summary": {"caption": "x"}, "items": [], "bbox_coord_space": "abs_centralized", "bbox_format": "yxyx"}')


def _job():
    return {"id": "p001_k1", "page": 1, "slot": 1, "prompt": _DOC, "auto_prompt": _DOC, "moss_prompt": _DOC,
            "caption": "", "subjects": [], "base_tags": "", "base_names": [], "prompt_edit": {},
            "negative": "", "width": 64, "height": 64, "seeds": [7],
            "characters": [{"id": "heroine", "outfit": "default"}], "fingerprint": {}}


def _render_case(tmp_path, hook=True):
    project = _project(tmp_path)
    wf = _ref_workflow(marker="character reference" if hook else None)
    wf_path = tmp_path / "refs.api.json"
    wf_path.write_text(json.dumps(wf), encoding="utf-8")
    models = {"unet": "u.safetensors", "clip": "c.safetensors", "vae": "v.safetensors"}
    cfg = {"comfy": {"url": "http://127.0.0.1:9", "default_profile": "refs", "profiles": {
        "refs": {"kind": "moss", "workflow": str(wf_path), "references": True, "models": models},
        "plain": {"kind": "moss", "workflow": str(wf_path), "models": models},
    }}}
    calls = {"run": [], "upload": []}
    def fake_run(base, wf, out_id, should_stop=lambda: False):
        calls["run"].append(wf)
        return b"\x89PNG\r\n\x1a\n"
    def fake_upload(base, path, **kwargs):
        calls["upload"].append(str(path))
        return "t2c_reference/ref.png"
    return project, cfg, calls, fake_run, fake_upload


def test_render_jobs_injects_reference_only_with_profile_opt_in(tmp_path, monkeypatch):
    project, cfg, calls, fake_run, fake_upload = _render_case(tmp_path)
    sheet = _sheet(project)
    _write_pick(project, "heroine", "default", "full", sheet.name)
    monkeypatch.setattr(comfy, "run", fake_run)
    monkeypatch.setattr(comfy, "upload_image", fake_upload)

    # 沒開 references：workflow 的 LoadImage 維持原樣、不上傳
    job = _job()
    written = render.render_jobs(project, 1, [job], cfg, profile_name="plain")
    assert written == ["p001_k1_s7__plain.png"]
    assert calls["upload"] == []
    assert calls["run"][-1]["ref_load"]["inputs"]["image"] == "placeholder.png"
    assert "reference_warnings" not in job

    # 開了 references：上傳定裝圖並填進 LoadImage
    job = _job()
    written = render.render_jobs(project, 1, [job], cfg, profile_name="refs")
    assert written == ["p001_k1_s7.png"]
    assert calls["upload"] == [str(sheet)]
    assert calls["run"][-1]["ref_load"]["inputs"]["image"] == "t2c_reference/ref.png"
    assert job["reference_warnings"] == []
    saved = json.loads((project.root / "build" / "ch001" / "p001_k1.prompt.json").read_text(encoding="utf-8"))
    assert saved["reference_warnings"] == []


def test_render_jobs_records_warning_when_workflow_has_no_reference_hook(tmp_path, monkeypatch):
    project, cfg, calls, fake_run, fake_upload = _render_case(tmp_path, hook=False)
    sheet = _sheet(project)
    _write_pick(project, "heroine", "default", "full", sheet.name)
    monkeypatch.setattr(comfy, "run", fake_run)
    monkeypatch.setattr(comfy, "upload_image", fake_upload)
    job = _job()
    written = render.render_jobs(project, 1, [job], cfg, profile_name="refs")
    assert written == ["p001_k1_s7.png"]                       # 照樣出圖，不擋
    assert calls["upload"] == []
    assert not any(node.get("class_type") == "LoadImage" for node in calls["run"][-1].values())
    assert job["reference_warnings"] and "參考圖節點" in job["reference_warnings"][0]
    saved = json.loads((project.root / "build" / "ch001" / "p001_k1.prompt.json").read_text(encoding="utf-8"))
    assert saved["reference_warnings"] == job["reference_warnings"]


# ---------------------------------------------------------------------------
# 5. qa_gate：缺定裝圖只提醒、不擋
# ---------------------------------------------------------------------------

def _gate_project(tmp_path, characters, panels):
    root = tmp_path
    for folder in (root / "pages" / "ch001", root / "picks", root / "renders" / "ch001", root / "letters"):
        folder.mkdir(parents=True, exist_ok=True)
    Image.new("L", (200, 280), "white").save(root / "pages" / "ch001" / "p001.png")
    storyboard = {"version": 1, "chapter": 1, "pages": [{"page": 1, "template": "2v", "panels": panels}]}
    return SimpleNamespace(
        root=root, config={"sfx_mode": "overlay"}, characters=characters, locations={},
        load_storyboard=lambda ch: storyboard, pages=lambda: layout.load_pages(),
        storyboard_path=lambda ch: root / "storyboard" / "ch001.json")


def test_qa_gate_warns_missing_reference_without_blocking(tmp_path):
    characters = {"heroine": _card(), "sidekick": _card("sidekick", "小幫手")}
    panels = [
        {"slot": 1, "id": "p001_k1", "shot": "medium", "bubbles": [],
         "characters": [{"id": "heroine", "outfit": "default"}]},
        {"slot": 2, "id": "p001_k2", "shot": "medium", "bubbles": [],
         "characters": [{"id": "路人", "extra": True}, {"id": "sidekick", "outfit": "default"}]},
    ]
    project = _gate_project(tmp_path, characters, panels)
    sheet = _sheet(project)
    _write_pick(project, "heroine", "default", "full", sheet.name)
    gate = export.qa_gate(project, 1)
    assert gate["ready"] is True and gate["blockers"] == []     # 缺定裝圖不擋
    rows = [row for row in gate["warnings"] if row["stage"] == "reference"]
    assert len(rows) == 1
    assert rows[0]["code"] == "missing_reference" and rows[0]["page"] == 1 and rows[0]["panel"] == "p001_k2"
    assert "小幫手" in rows[0]["message"] and "定裝圖" in rows[0]["message"]
    assert "路人" not in rows[0]["message"] and "heroine" not in rows[0]["message"]

    # 補上 sidekick 的定裝圖後，提醒消失
    side = _sheet(project, "ref_c_sidekick_default_full_s1.png")
    _write_pick(project, "sidekick", "default", "full", side.name)
    gate = export.qa_gate(project, 1)
    assert not [row for row in gate["warnings"] if row["stage"] == "reference"]
    assert gate["ready"] is True


def test_qa_gate_without_characters_attr_does_not_break(tmp_path):
    panels = [{"slot": 1, "id": "p001_k1", "shot": "medium", "bubbles": []},
              {"slot": 2, "id": "p001_k2", "shot": "medium", "bubbles": []}]
    project = _gate_project(tmp_path, {}, panels)
    del project.characters
    gate = export.qa_gate(project, 1)
    assert gate["ready"] is True
    assert not [row for row in gate["warnings"] if row["stage"] == "reference"]
