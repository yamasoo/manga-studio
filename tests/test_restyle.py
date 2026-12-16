"""事後重繪（AI 換畫風）：img2img workflow 轉換、快取、單圖處理頁的端點。ComfyUI 用假的 transport 代替。"""
from __future__ import annotations

import base64
import json
from io import BytesIO

import pytest
from PIL import Image

from modules.t2c import comfy, restyle

CFG = {"comfy": {"url": "http://127.0.0.1:9", "default_profile": "anima", "profiles": {
    "anima": {"kind": "anima", "models": {"unet": "anima.safetensors", "clip": "qwen.safetensors", "vae": "vae.safetensors"},
              "presets": {"fast": {"steps": 8, "cfg": 1.5}}, "default_preset": "fast"}}}}


def _png(size=(300, 200), color=(30, 60, 200)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _fake(calls):
    def upload(base, path, body, ctype):
        calls.append(("upload", path, ctype.split(";")[0]))
        return {"name": "x.png", "subfolder": "t2c_restyle", "type": "input"}

    def run(base, wf, out_id, should_stop):
        calls.append(("run", wf))
        load = wf["t2c_restyle_load"]["inputs"]["image"]
        assert load == "t2c_restyle/x.png"
        return _png((304, 208), (200, 200, 200))         # ComfyUI 回來的大小可能和原圖不同
    return {"upload": upload, "run": run}


def test_normalize_and_validation():
    s = restyle.normalize_restyle({"denoise": 3, "style_prompt": "  ink  ", "seed": "12"})
    assert s["denoise"] == 1.0 and s["style_prompt"] == "ink" and s["seed"] == 12
    with pytest.raises(ValueError):
        restyle.normalize_restyle({"denoise": "a lot"})
    with pytest.raises(ValueError):
        restyle.normalize_restyle({"style_prompt": 5})


def test_to_img2img_rewires_latent():
    prof = comfy.resolve_profile(CFG)
    _name, preset, _d = comfy.resolve_preset(prof)
    spec = restyle.normalize_restyle({"style_prompt": "gekiga style", "denoise": 0.4, "lora": "style.safetensors"})
    wf, out_id = restyle.build_workflow(prof, preset, spec, "t2c_restyle/a.png", (512, 768), 7, panel_prompt="ignored")
    ks = next(n for n in wf.values() if n["class_type"] == "KSampler")["inputs"]
    assert ks["latent_image"] == ["t2c_restyle_encode", 0] and ks["denoise"] == 0.4 and ks["seed"] == 7 and ks["steps"] == 8
    assert wf["t2c_restyle_encode"]["inputs"]["vae"] == ["3", 0]
    assert not any(n["class_type"] == "EmptySD3LatentImage" for n in wf.values())
    assert any(n["class_type"] == "LoraLoaderModelOnly" and n["inputs"]["lora_name"] == "style.safetensors" for n in wf.values())
    pos = wf[ks["positive"][0]]["inputs"]["text"]
    assert pos == "gekiga style, ignored"              # use_panel_prompt 預設開：這一格的提示詞接在後面
    spec2 = dict(spec, use_panel_prompt=False)
    wf2, _ = restyle.build_workflow(prof, preset, spec2, "a.png", (512, 768), 7, panel_prompt="a knight")
    ks2 = next(n for n in wf2.values() if n["class_type"] == "KSampler")["inputs"]
    assert wf2[ks2["positive"][0]]["inputs"]["text"] == "gekiga style"


def test_panel_prompt_is_appended_when_enabled():
    prof = comfy.resolve_profile(CFG)
    pos, neg = restyle.prompts(restyle.normalize_restyle({"style_prompt": "ink", "negative": "blurry"}), prof, "a knight")
    assert pos == "ink, a knight" and neg.endswith("blurry")


def test_run_caches_and_resizes(tmp_path):
    src = tmp_path / "a.png"
    src.write_bytes(_png())
    calls = []
    spec = {"style_prompt": "watercolor", "denoise": 0.5}
    out = restyle.run(CFG, tmp_path, src, spec, transport=_fake(calls))
    assert out.parent == tmp_path / "build" / "restyle" and Image.open(out).size == (300, 200)
    assert [c[0] for c in calls] == ["upload", "run"] and calls[0][2] == "multipart/form-data"
    again = restyle.run(CFG, tmp_path, src, spec, transport=_fake(calls))
    assert again == out and len(calls) == 2                 # 快取
    other = restyle.run(CFG, tmp_path, src, dict(spec, denoise=0.3), transport=_fake(calls))
    assert other != out and len(calls) == 4                 # 改設定＝新的結果
    restyle.run(CFG, tmp_path, src, spec, transport=_fake(calls), force=True)
    assert len(calls) == 6
    with pytest.raises(ValueError):
        restyle.run(CFG, tmp_path, src, {"style_prompt": ""}, transport=_fake(calls))


def test_finish_lab_uses_restyled_image(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app as cs_app
    from server import common as cs_common
    from server.t2c_server import finish_lab_api as lab
    import modules.t2c.restyle as live_restyle
    monkeypatch.setattr(lab, "LAB", tmp_path / "lab")
    monkeypatch.setattr(lab, "UPLOADS", tmp_path / "lab" / "uploads")
    monkeypatch.setattr(lab, "INDEX", tmp_path / "lab" / "index.json")
    monkeypatch.setattr(cs_common, "cfg", lambda: CFG)
    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": cs_app.fe.token}
    data = "data:image/png;base64," + base64.b64encode(_png((300, 200), (30, 60, 200))).decode()
    image_id = client.post("/api/finish_lab/upload", json={"name": "a.png", "data": data}, headers=headers).json()["image"]["id"]
    spec = {"style_prompt": "watercolor", "denoise": 0.5}
    body = {"id": image_id, "view": "restyled", "restyle": spec, "finish": {"mode": "off"}, "width": 300}
    r = client.post("/api/finish_lab/preview", json=body, headers=headers).json()
    assert r["image"] == "" and "重繪" in r["warnings"][0]
    # 模擬重繪完成：直接用假的 transport 產生快取
    src = lab.UPLOADS / (image_id + ".png")
    live_restyle.run(CFG, lab.LAB, src, spec, transport=_fake([]))
    r = client.post("/api/finish_lab/preview", json=body, headers=headers).json()
    px = Image.open(BytesIO(base64.b64decode(r["image"].split(",", 1)[1]))).convert("RGB").getpixel((10, 10))
    assert r["restyled"] and px == (200, 200, 200)
    orig = client.post("/api/finish_lab/preview", json=dict(body, view="original", use_restyle=True), headers=headers).json()
    px = Image.open(BytesIO(base64.b64decode(orig["image"].split(",", 1)[1]))).convert("RGB").getpixel((10, 10))
    assert px == (30, 60, 200)                              # 原圖檢視永遠是原圖
    opt = client.get("/api/finish_lab/restyle/options", headers=headers).json()
    assert opt["profiles"][0]["name"] == "anima" and opt["profiles"][0]["presets"] == ["fast"] and opt["comfy_ok"] is False
    r = client.post("/api/finish_lab/restyle", json={"id": image_id, "restyle": {"style_prompt": ""}}, headers=headers)
    assert r.status_code == 400
