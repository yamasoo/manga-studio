"""事後重繪（AI 換畫風）：把一張已經畫好的圖送進 ComfyUI 做低強度 img2img。

做法：拿「出圖 profile」的 workflow（和出圖同一組模型、取樣預設、LoRA），把 KSampler 的空白 latent
換成「LoadImage → VAEEncode」，denoise 調低，提示詞換成畫風描述（可以再接這一格原本的提示詞）。
重繪強度（denoise）越低越像原圖：0.25–0.35 只改筆觸質感，0.4–0.55 換畫風但構圖不變，0.6 以上臉和服裝容易跑掉。

結果存在 <作品>/build/restyle/<key>.png，key 由「原圖（路徑、大小、修改時間）＋重繪設定＋profile 的模型」算出，
同一張圖、同一組設定不會重算；改了設定就是新的 key。本檔只用標準函式庫＋Pillow。
"""
import hashlib
import json
import uuid
from io import BytesIO
from pathlib import Path

from PIL import Image

from . import comfy

CACHE_DIR = ("build", "restyle")
UPLOAD_SUBFOLDER = "t2c_restyle"
DENOISE_RANGE = (0.05, 1.0)
MAX_SIDE = 2048                     # 超過就先縮小再送（VRAM 與時間）；結果再放大回原尺寸


def default_restyle():
    return {
        "enabled": False,
        "profile": "",              # 出圖 profile 名稱；空的＝預設 profile
        "preset": "",               # 出圖預設（steps／cfg／sampler…）；空的＝profile 的預設
        "style_prompt": "",         # 畫風描述，例如 "monochrome manga, heavy ink, gekiga style, dramatic shadows"
        "negative": "",             # 追加的負向提示詞（接在 profile 的負向後面）
        "use_panel_prompt": True,   # 作品組版時：把這一格原本的提示詞接在畫風描述後面
        "denoise": 0.45,
        "seed": 0,                  # 0＝依原圖算一個固定的 seed（同一張圖每次一樣）
        "lora": "",                 # 額外的畫風 LoRA（ComfyUI 列出的檔名）
        "lora_strength": 0.8,
    }


def normalize_restyle(raw):
    base = default_restyle()
    if not raw:
        return base
    if not isinstance(raw, dict):
        raise ValueError("restyle 要是物件")
    out = dict(base)
    out["enabled"] = bool(raw.get("enabled", False))
    for key in ("profile", "preset", "style_prompt", "negative", "lora"):
        value = raw.get(key, base[key])
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError("restyle.%s 要是文字" % key)
        out[key] = value.strip()
    if len(out["style_prompt"]) > 2000 or len(out["negative"]) > 2000:
        raise ValueError("restyle 的提示詞太長（上限 2000 字）")
    out["use_panel_prompt"] = bool(raw.get("use_panel_prompt", base["use_panel_prompt"]))
    out["denoise"] = _num(raw.get("denoise", base["denoise"]), DENOISE_RANGE, "restyle.denoise")
    out["lora_strength"] = _num(raw.get("lora_strength", base["lora_strength"]), (-2.0, 2.0), "restyle.lora_strength")
    try:
        out["seed"] = max(0, int(raw.get("seed", 0) or 0))
    except (TypeError, ValueError):
        raise ValueError("restyle.seed 要是整數")
    return out


def _num(value, rng, label):
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s 要是數字" % label)
    return round(min(max(v, rng[0]), rng[1]), 3)


# ---------------------------------------------------------------------------------------- 快取

def _fingerprint(source):
    st = Path(source).stat()
    return "%s|%d|%d" % (Path(source).resolve(), st.st_size, int(st.st_mtime))


def cache_key(source, spec, profile, panel_prompt=""):
    """同一張原圖＋同一組會影響結果的設定 → 同一個 key。"""
    parts = {
        "src": _fingerprint(source),
        "spec": {k: spec[k] for k in ("style_prompt", "negative", "denoise", "seed", "lora", "lora_strength", "preset")},
        "panel_prompt": panel_prompt if spec.get("use_panel_prompt") else "",
        "profile": {"name": profile.get("name"), "kind": profile.get("kind"), "models": profile.get("models"),
                    "workflow": str(profile.get("workflow")), "loras": profile.get("loras")},
    }
    return hashlib.sha1(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:20]


def cache_path(root, key):
    return Path(root).joinpath(*CACHE_DIR) / (key + ".png")


def resolve(cfg, spec, project_config=None):
    """(profile, preset_name, preset) —— 這組重繪設定要用的出圖 profile 與預設。"""
    profile = comfy.resolve_profile(cfg, spec.get("profile") or None, project_config)
    name, preset, _default = comfy.resolve_preset(profile, spec.get("preset") or None)
    return profile, name, preset


def cached(root, source, spec, profile, panel_prompt=""):
    path = cache_path(root, cache_key(source, spec, profile, panel_prompt))
    return path if path.is_file() else None


# ---------------------------------------------------------------------------------------- workflow

def prompts(spec, profile, panel_prompt=""):
    parts = [spec.get("style_prompt") or ""]
    if spec.get("use_panel_prompt") and panel_prompt:
        parts.append(panel_prompt)
    positive = ", ".join(p.strip().strip(",") for p in parts if p and p.strip())
    negative = ", ".join(p for p in (profile.get("negative") or "", spec.get("negative") or "") if p)
    return positive, negative


def seed_for(source, spec):
    if spec.get("seed"):
        return int(spec["seed"])
    return int(hashlib.sha1(_fingerprint(source).encode("utf-8")).hexdigest()[:8], 16)


def to_img2img(wf, image_name, denoise):
    """已經 prepare 過的 workflow → img2img（就地修改並回傳）：空白 latent 換成 LoadImage → VAEEncode。"""
    sid = comfy._sampler(wf)
    ins = wf[sid]["inputs"]
    decoders = [n for n in wf.values() if n.get("class_type") == "VAEDecode"]
    if not decoders:
        raise comfy.ComfyError("workflow 裡找不到 VAEDecode，沒辦法做重繪（img2img）")
    vae = decoders[0]["inputs"]["vae"]
    old_latent = ins["latent_image"][0]
    wf["t2c_restyle_load"] = {"class_type": "LoadImage", "_meta": {"title": "重繪的原圖"},
                              "inputs": {"image": image_name}}
    wf["t2c_restyle_encode"] = {"class_type": "VAEEncode", "_meta": {"title": "原圖編碼"},
                                "inputs": {"pixels": ["t2c_restyle_load", 0], "vae": vae}}
    ins["latent_image"] = ["t2c_restyle_encode", 0]
    ins["denoise"] = float(denoise)
    still_used = any(isinstance(v, list) and v and v[0] == old_latent
                     for node in wf.values() for v in node.get("inputs", {}).values())
    if not still_used:
        wf.pop(old_latent, None)
    return wf


def build_workflow(profile, preset, spec, image_name, size, seed, panel_prompt=""):
    """回傳 (workflow, 輸出節點 id)。size 是送進去的圖的大小。"""
    wf = comfy.load_workflow(profile["workflow"])
    loras = list(profile.get("loras") or [])
    if spec.get("lora"):
        loras.append({"name": spec["lora"], "strength": float(spec.get("lora_strength", 0.8))})
    positive, negative = prompts(spec, profile, panel_prompt)
    wf, out_id = comfy.prepare(wf, positive, negative, seed, size[0], size[1], models=profile.get("models"),
                               prefix="text2comics/restyle", preset=preset, loras=loras, profile_name=profile.get("name"),
                               params=profile.get("params"))
    return to_img2img(wf, image_name, spec["denoise"]), out_id


# ---------------------------------------------------------------------------------------- 執行

def _prepare_image(source):
    """原圖 → 送 ComfyUI 的 PNG bytes（長邊超過 MAX_SIDE 先縮小；兩邊取 16 的倍數）。回傳 (bytes, 送出的大小, 原圖大小)。"""
    with Image.open(source) as img:
        img = img.convert("RGB")
        orig = img.size
        scale = min(1.0, MAX_SIDE / float(max(orig)))
        w = max(64, int(round(orig[0] * scale / 16.0)) * 16)
        h = max(64, int(round(orig[1] * scale / 16.0)) * 16)
        if (w, h) != orig:
            img = img.resize((w, h), Image.LANCZOS)
        buf = BytesIO()
        img.save(buf, format="PNG")
    return buf.getvalue(), (w, h), orig


def upload(base, data, filename, req=None):
    """把圖上傳到 ComfyUI 的 input/（/upload/image）。回傳 LoadImage 要用的名稱（subfolder/name）。"""
    boundary = "----t2c" + uuid.uuid4().hex
    parts = []
    for name, value in (("overwrite", "true"), ("subfolder", UPLOAD_SUBFOLDER), ("type", "input")):
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, name, value)).encode())
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"image\"; filename=\"%s\"\r\n"
                  "Content-Type: image/png\r\n\r\n" % (boundary, filename)).encode() + data + b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode())
    body = b"".join(parts)
    send = req or _post_multipart
    result = send(base, "/upload/image", body, "multipart/form-data; boundary=" + boundary)
    name = result.get("name") or filename
    sub = result.get("subfolder") or ""
    return (sub + "/" + name) if sub else name


def _post_multipart(base, path, body, content_type, timeout=60):
    import urllib.error
    import urllib.request
    url = base.rstrip("/") + path
    request = urllib.request.Request(url, data=body, headers={"Content-Type": content_type})
    try:
        with comfy._opener(url).open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as error:
        raise comfy.ComfyError("上傳圖片到 ComfyUI 失敗（%d）：%s" % (error.code, error.read().decode("utf-8", "replace")[:300]))
    except (urllib.error.URLError, OSError) as error:
        raise comfy.ComfyError("連不到 ComfyUI（%s）：%s。ComfyUI 有開嗎？" % (base, error))


def run(cfg, root, source, raw_spec, project_config=None, panel_prompt="", should_stop=lambda: False, log=None,
        force=False, transport=None):
    """重繪一張圖並存進快取；回傳結果路徑。已經有快取（且沒有 force）就直接回傳。

    transport：測試用，{"upload": fn(base, path, body, content_type), "run": fn(base, wf, out_id, should_stop)}。
    """
    spec = normalize_restyle(raw_spec)
    if not spec["style_prompt"] and not (spec["use_panel_prompt"] and panel_prompt):
        raise ValueError("請先寫畫風描述（style_prompt），例如「monochrome manga, heavy ink lines, gekiga style」")
    profile, preset_name, preset = resolve(cfg, spec, project_config)
    key = cache_key(source, spec, profile, panel_prompt)
    out = cache_path(root, key)
    if out.is_file() and not force:
        return out
    say = log or (lambda *_a, **_k: None)
    data, size, orig = _prepare_image(source)
    seed = seed_for(source, spec)
    say("重繪：profile %s（%s）、預設 %s、重繪強度 %.2f、seed %d、送出 %d×%d"
        % (profile["name"], profile["kind"], preset_name or "（workflow 預設）", spec["denoise"], seed, size[0], size[1]))
    transport = transport or {}
    image_name = upload(profile["base_url"], data, key + ".png", req=transport.get("upload"))
    wf, out_id = build_workflow(profile, preset, spec, image_name, size, seed, panel_prompt)
    runner = transport.get("run") or comfy.run
    result = runner(profile["base_url"], wf, out_id, should_stop)
    img = Image.open(BytesIO(result)).convert("RGB")
    if img.size != orig:
        img = img.resize(orig, Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    img.save(tmp, format="PNG")
    tmp.replace(out)
    return out
