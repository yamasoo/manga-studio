"""組版測試／單圖處理（#/finish-lab）：上傳一張圖，調網點／限定色碼表與分區設定，看結果和各種遮罩。

和組版用的是同一條路：cover 裁成格子大小 → 遮罩用同樣的裁切 → finish.apply_finish。
上傳的圖與它們的遮罩快取放在 .studio/finish_lab/（不屬於任何作品）；
調好的設定可以在前端直接存進某個作品（走原本的 POST /api/project/finish）。
"""
import base64
import binascii
import hashlib
import json
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter, Body, Query
from fastapi.responses import FileResponse, Response
from fekit import ApiError
from PIL import Image, ImageOps

from modules.t2c import comfy, compose, finish, regions, restyle

from .common import ROOT

router = APIRouter()

LAB = ROOT / ".studio" / "finish_lab"
UPLOADS = LAB / "uploads"
INDEX = LAB / "index.json"
MAX_BYTES = 40 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_WIDTH = 6000
KEEP = 60
FORMATS = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "BMP": ".bmp"}
VIEWS = ("result", "original", "restyled", "person", "depth", "parts")


def _lab_project():
    """遮罩快取的位置：regions 只用到 project.root（快取在 root/build/regions/）。"""
    return SimpleNamespace(root=LAB)


def _index():
    try:
        data = json.loads(INDEX.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_index(items):
    LAB.mkdir(parents=True, exist_ok=True)
    tmp = INDEX.with_name("index.json.tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(INDEX)


def _entry(image_id):
    image_id = str(image_id or "").strip()
    if not image_id or not image_id.isalnum():
        raise ApiError(400, "圖片代號不對", "bad_image")
    for item in _index():
        if item.get("id") == image_id:
            path = UPLOADS / item["file"]
            if path.is_file():
                return item, path
    raise ApiError(404, "找不到這張測試圖（可能已經刪掉了）", "no_image")


def _decode(data):
    raw = str(data or "")
    if raw.startswith("data:"):
        raw = raw.split(",", 1)[-1]
    try:
        blob = base64.b64decode(raw, validate=False)
    except (binascii.Error, ValueError):
        raise ApiError(400, "圖片資料不是有效的 base64", "bad_image")
    if not blob:
        raise ApiError(400, "沒有收到圖片資料", "bad_image")
    if len(blob) > MAX_BYTES:
        raise ApiError(400, "圖片太大（上限 %d MB）" % (MAX_BYTES // 1024 // 1024), "too_big")
    return blob


def _open_image(blob):
    try:
        img = Image.open(BytesIO(blob))
        fmt = img.format
        if img.size[0] * img.size[1] > MAX_PIXELS:
            raise ApiError(400, "圖片像素太多（上限 4000 萬像素）", "too_big")
        img.load()
    except ApiError:
        raise
    except Exception:                                     # noqa: BLE001
        raise ApiError(400, "讀不了這個圖檔（支援 PNG／JPG／WebP／BMP）", "bad_image")
    return img, fmt


def _public(item):
    return {k: item.get(k) for k in ("id", "name", "width", "height", "added")}


@router.get("/api/finish_lab/images")
def lab_images():
    items = [i for i in _index() if (UPLOADS / i.get("file", "")).is_file()]
    return {"images": [_public(i) for i in items], "folder": str(LAB)}


@router.post("/api/finish_lab/upload")
def lab_upload(body: dict = Body(...)):
    blob = _decode(body.get("data"))
    img, fmt = _open_image(blob)
    image_id = hashlib.sha1(blob).hexdigest()[:16]
    UPLOADS.mkdir(parents=True, exist_ok=True)
    if fmt in FORMATS:
        name = image_id + FORMATS[fmt]
        path = UPLOADS / name
        if not path.is_file():
            path.write_bytes(blob)
    else:                                                 # 其他格式（GIF、TIFF…）轉成 PNG 存
        name = image_id + ".png"
        path = UPLOADS / name
        if not path.is_file():
            ImageOps.exif_transpose(img).convert("RGB").save(path, format="PNG")
    items = [i for i in _index() if i.get("id") != image_id]
    item = {"id": image_id, "file": name, "name": str(body.get("name") or name)[:120],
            "width": img.size[0], "height": img.size[1], "added": int(time.time())}
    items.insert(0, item)
    for old in items[KEEP:]:                              # 只留最近 KEEP 張，舊的連遮罩一起刪
        old_path = UPLOADS / old.get("file", "")
        if old_path.is_file():
            regions.forget(_lab_project(), old_path)
            old_path.unlink()
    _write_index(items[:KEEP])
    return {"image": _public(item)}


@router.delete("/api/finish_lab/image")
def lab_delete(id: str = Query("")):
    item, path = _entry(id)
    regions.forget(_lab_project(), path)
    path.unlink()
    _write_index([i for i in _index() if i.get("id") != item["id"]])
    return {"ok": True}


@router.get("/api/finish_lab/thumb")
def lab_thumb(id: str = Query(""), size: int = Query(160)):
    _, path = _entry(id)
    size = max(48, min(int(size), 600))
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        img.thumbnail((size, size))
        buf = BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=85)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


def _target_size(src_size, width, aspect):
    """輸出大小：width 0＝原圖寬；aspect 是「寬:高」，空的＝照原圖比例。"""
    sw, sh = src_size
    w = int(width or 0) or sw
    w = max(64, min(w, MAX_WIDTH))
    if aspect:
        try:
            a, b = (float(x) for x in str(aspect).split(":", 1))
            if a <= 0 or b <= 0:
                raise ValueError
        except ValueError:
            raise ApiError(400, "格子比例要寫成「寬:高」，例如 3:4", "bad_aspect")
        return w, max(16, int(round(w * b / a)))
    return w, max(16, int(round(w * sh / float(sw))))


def _clamp(value, lo, hi, default):
    try:
        return min(max(float(value), lo), hi)
    except (TypeError, ValueError):
        return default


def _crop(img, size, focus, zoom, labels=False):
    if labels:
        return compose.crop_cover_labels(img, size, focus, zoom)
    return compose.crop_cover(img, size, focus, zoom)


def _png_data(img):
    buf = BytesIO()
    img.save(buf, format="PNG", optimize=False)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


@router.post("/api/finish_lab/preview")
def lab_preview(body: dict = Body(...)):
    """依設定處理一張測試圖。view：result（結果）／original（裁切後原圖）／person／depth／parts（遮罩）。"""
    _, orig_path = _entry(body.get("id"))
    path = orig_path
    view = str(body.get("view") or "result")
    if view not in VIEWS:
        raise ApiError(400, "不認得的檢視：%s" % view, "bad_view")
    try:
        spec = finish.normalize_finish(body.get("finish") or {})
    except ValueError as err:
        raise ApiError(400, str(err), "bad_finish")
    focus = (_clamp(body.get("focus_x"), 0, 1, 0.5), _clamp(body.get("focus_y"), 0, 1, 0.5))
    zoom = _clamp(body.get("zoom"), 1.0, 4.0, 1.0)
    started = time.time()
    warnings = []
    restyled = None
    if body.get("use_restyle") or view == "restyled":
        restyled, note = _restyled_path(orig_path, body.get("restyle"))
        if restyled is not None:
            path = restyled                                # 結果、遮罩都改用重繪後的圖
        else:
            warnings.append(note)
    if view == "original":
        path = orig_path
    if view == "restyled" and restyled is None:
        return {"width": 0, "height": 0, "warnings": warnings, "ms": 0, "view": view, "image": "",
                "regions_active": finish.regions_active(spec), "needed": finish.needed_masks(spec), "restyled": False}
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        img.load()
        src = img.convert("RGB")
    size = _target_size(src.size, body.get("width"), str(body.get("aspect") or "").strip())
    tile = _crop(src, size, focus, zoom)

    project = _lab_project()
    if view == "result":
        kinds = finish.needed_masks(spec)
    else:
        kinds = [] if view in ("original", "restyled") else [view]
    masks = {}
    for kind in dict.fromkeys(kinds):
        full = regions.get_mask(project, path, kind)
        if full is None:
            warnings.append("沒有%s遮罩：%s" % ({"person": "人物", "depth": "深度", "parts": "皮膚／頭髮／衣服"}[kind],
                                              regions.generator_error(kind) or "模型沒有準備好"))
            if kind == "person" and view == "result":
                masks = {}
                break
            continue
        masks[kind] = _crop(full, size, focus, zoom, labels=kind == "parts")

    if view in ("original", "restyled"):
        out = tile
    elif view == "result":
        out = finish.apply_finish(tile, spec, **masks)
    elif view not in masks:
        out = None
    elif view == "parts":
        out = regions.parts_image(masks["parts"]).convert("RGB")
        out = Image.blend(tile, out, 0.6)
    else:
        out = masks[view].convert("RGB")
        if view == "person":                               # 人物以外變暗，比較看得出邊界準不準
            dark = Image.blend(tile, Image.new("RGB", tile.size, (20, 20, 40)), 0.75)
            out = Image.composite(tile, dark, masks["person"])
    reply = {"width": size[0], "height": size[1], "warnings": warnings,
             "ms": int((time.time() - started) * 1000), "view": view,
             "regions_active": finish.regions_active(spec), "needed": finish.needed_masks(spec),
             "restyled": restyled is not None}
    reply["image"] = _png_data(out) if out is not None else ""
    return reply


@router.get("/api/finish_lab/mask")
def lab_mask(id: str = Query(""), kind: str = Query("person")):
    """下載原圖大小的遮罩（拿去修圖軟體修正用）；還沒算過會先算。"""
    if kind not in regions.KINDS:
        raise ApiError(400, "不認得的遮罩種類", "bad_kind")
    item, path = _entry(id)
    project = _lab_project()
    if regions.get_mask(project, path, kind) is None:
        raise ApiError(400, "算不出遮罩：%s" % (regions.generator_error(kind) or "模型沒有準備好"), "no_mask")
    mask_file = regions.mask_path(project, path, kind)
    stem = Path(item.get("name") or item["id"]).stem
    return FileResponse(mask_file, media_type="image/png", filename="%s.%s.png" % (stem, kind))


@router.post("/api/finish_lab/mask")
def lab_mask_upload(body: dict = Body(...)):
    """把修好的遮罩傳回來（大小不同會縮放到原圖大小）。"""
    kind = str(body.get("kind") or "")
    if kind not in regions.KINDS:
        raise ApiError(400, "不認得的遮罩種類", "bad_kind")
    _, path = _entry(body.get("id"))
    img, _ = _open_image(_decode(body.get("data")))
    regions.save_mask(_lab_project(), path, kind, img)
    return {"ok": True}


@router.post("/api/finish_lab/masks/reset")
def lab_masks_reset(body: dict = Body(...)):
    """刪掉這張圖的遮罩快取（例如手動修壞了、或換了模型），下次預覽時重算。"""
    _, path = _entry(body.get("id"))
    kinds = [k for k in (body.get("kinds") or regions.KINDS) if k in regions.KINDS]
    return {"removed": regions.forget(_lab_project(), path, kinds)}


@router.post("/api/finish_lab/workflow")
def lab_workflow(body: dict = Body(...)):
    """目前的設定 → ComfyUI workflow（要裝 ComfyUI-Manga-Screentone 節點包）。"""
    from vendor.manga_screentone import workflow
    try:
        spec = finish.normalize_finish(body.get("finish") or {})
    except ValueError as err:
        raise ApiError(400, str(err), "bad_finish")
    from vendor.manga_screentone import spec as pack_spec
    st = spec.get("style") or {}
    missing = [x for x, known in ((st.get("filter"), pack_spec.STYLE_FILTERS), (st.get("paper"), pack_spec.PAPERS))
               if x and x != "none" and x not in known]
    if missing:
        raise ApiError(400, "「%s」還沒放進 ComfyUI 節點包（目前只有 MS 能用），請先換成其他濾鏡或紙材再匯出" % "、".join(missing),
                       "not_in_pack")
    image = "example.png"
    if body.get("id"):
        item, _ = _entry(body.get("id"))
        image = item.get("name") or image
    return {"workflow": workflow.build(spec, image=image), "filename": "manga_screentone_workflow.json"}


# ---------------------------------------------------------------------------------------- 事後重繪（AI 換畫風）

def _restyle_setup(raw):
    from server import common as cs_common
    try:
        spec = restyle.normalize_restyle(raw or {})
    except ValueError as err:
        raise ApiError(400, str(err), "bad_restyle")
    cfg = cs_common.cfg()
    try:
        profile, _name, _preset = restyle.resolve(cfg, spec)
    except comfy.ComfyError as err:
        raise ApiError(400, str(err), "bad_profile")
    return cfg, spec, profile


def _restyled_path(orig_path, raw):
    """(重繪結果路徑, 說明)：這張圖用這組設定重繪過就回傳快取的路徑，否則 (None, 為什麼)。"""
    try:
        _cfg, spec, profile = _restyle_setup(raw)
    except ApiError as err:
        return None, "重繪設定有問題：%s" % err
    hit = restyle.cached(LAB, orig_path, spec, profile)
    if hit is None:
        return None, "這組重繪設定還沒有結果：按「▶ 重繪這張」產生（預覽先用原圖）"
    return hit, ""


@router.get("/api/finish_lab/restyle/options")
def lab_restyle_options():
    """重繪設定的選項：出圖 profile 與各自的預設；ComfyUI 開著的話再附上 LoRA 清單。"""
    from server import common as cs_common
    cfg = cs_common.cfg()
    names = list(comfy.profile_table(cfg)) or [comfy.LEGACY_PROFILE]
    profiles = []
    for name in names:
        try:
            prof = comfy.resolve_profile(cfg, name)
        except comfy.ComfyError as err:
            profiles.append({"name": name, "error": str(err), "presets": [], "default_preset": ""})
            continue
        profiles.append({"name": name, "kind": prof["kind"], "presets": sorted(prof.get("presets") or {}),
                         "default_preset": prof.get("default_preset") or ""})
    loras, comfy_ok, comfy_error = [], False, ""
    try:
        base = str((cfg.get("comfy") or {}).get("url") or "http://127.0.0.1:8188")
        info = comfy.object_info(base, "LoraLoaderModelOnly", timeout=4)
        loras = comfy._choices(info, "LoraLoaderModelOnly", "lora_name")
        comfy_ok = True
    except Exception as err:                              # noqa: BLE001  ComfyUI 沒開也要能顯示表單
        comfy_error = str(err)
    from modules.t2c import base_styles
    return {"profiles": profiles, "default_profile": comfy.default_profile_name(cfg),
            "loras": loras, "comfy_ok": comfy_ok, "comfy_error": comfy_error,
            "defaults": restyle.default_restyle(),
            "style_pack": base_styles.pack_catalog()}


@router.post("/api/finish_lab/restyle")
def lab_restyle(body: dict = Body(...)):
    """背景任務：把這張測試圖用目前的重繪設定送進 ComfyUI（結果快取在 .studio/finish_lab/build/restyle/）。"""
    from server import common as cs_common
    item, path = _entry(body.get("id"))
    cfg, spec, profile = _restyle_setup(body.get("restyle"))
    if not spec["style_prompt"]:
        raise ApiError(400, "請先寫畫風描述，例如「monochrome manga, heavy ink lines, gekiga style」", "no_prompt")
    force = bool(body.get("force"))

    def task(job):
        job.say("原圖：%s" % item.get("name"))
        out = restyle.run(cfg, LAB, path, spec, should_stop=lambda: job.stopping, log=job.say, force=force)
        job.say("完成：%s" % out.name)
        return {"lab_image": item["id"], "restyled": out.name}

    job = cs_common.runner.start(task, kind="finish_lab_restyle", title="事後重繪：%s" % item.get("name"))
    return {"job": job.summary()}


@router.get("/api/finish_lab/status")
def lab_status():
    """各種遮罩能不能算（前端顯示「要先下載哪個模型」）。"""
    from server import common as cs_common
    from server.t2c_server.common import _find_model
    from t2c_extra import parts, segment
    return {
        "onnx": segment.available(),
        "person_model": bool(_find_model("anime_seg", segment.model_path(cs_common.cfg(), ROOT))),
        "depth_model": bool(_find_model("depth_anything_v2_small", None)),
        "parts": parts.available(),
        "errors": {k: regions.generator_error(k) for k in regions.KINDS},
    }
