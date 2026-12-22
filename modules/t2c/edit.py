"""局部修圖：在一張已出好的候選圖上畫標記（方框／圓圈／畫筆），請「編輯模型」只改標記處，其餘不動。

和 restyle.py 的分工：restyle 是整張低降噪 img2img 換畫風；edit 是不改構圖、只修局部瑕疵
（多一根手指、背景雜物、糊掉的狀聲詞…），用 Qwen Image Edit／Flux Kontext 這類編輯模型。

編輯 workflow 是使用者自己的 ComfyUI API JSON，用佔位符接線（見 comfy.py 的宣告式佔位符）：
  必要：{{prompt}}、{{image}}、{{seed}}；其餘 {{名稱:預設}} 由 config.json 的 comfy.edit_params 覆蓋。
config.json：  "comfy": {"edit_workflow": "路徑/edit.api.json", "edit_params": {"steps": 20}}

流程：標記（原圖像素座標）→ 合成到圖上當 {{image}} → 標記轉成強約束的自然語言 → 結果存成新候選
<原檔名去掉.png>__editNN.png（和出圖候選同一個資料夾，可直接選圖），溯源記在 build/edit/<檔名>.meta.json。
連續修圖會糊，所以在修圖版上再修時，會沿 base 鏈回到原始出圖版修（回傳 note 提醒）。
"""
import hashlib
import json
import re
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from . import comfy, restyle

META_DIR = ("build", "edit")
MAX_SIDE = 2048
MAX_MARKS = 40
COLORS = {                      # 名稱 → (RGB, 描述用的中文)
    "red": ((255, 0, 0), "紅色"), "orange": ((255, 140, 0), "橙色"), "green": ((0, 180, 0), "綠色"),
    "blue": ((0, 90, 255), "藍色"), "purple": ((150, 0, 220), "紫色"), "black": ((0, 0, 0), "黑色"),
}
SHAPES = {"rect": "方框", "ellipse": "圓圈", "stroke": "塗鴉"}
EDIT_RE = re.compile(r"^(?P<root>.+?)__edit(?P<n>\d+)$")


class EditError(Exception):
    """給人看的錯誤訊息。"""


def normalize_marks(raw, size):
    """[{shape, color, box:[x0,y0,x1,y1] | points:[[x,y]…], width}] → 夾進圖內的標記清單。"""
    if not isinstance(raw, list) or not raw:
        raise EditError("請先在圖上畫至少一個標記")
    if len(raw) > MAX_MARKS:
        raise EditError("標記太多（上限 %d 個）" % MAX_MARKS)
    w, h = size
    out = []
    for i, mark in enumerate(raw, 1):
        if not isinstance(mark, dict):
            raise EditError("第 %d 個標記格式不對" % i)
        shape, color = mark.get("shape"), mark.get("color", "red")
        if shape not in SHAPES:
            raise EditError("第 %d 個標記的 shape 只能是 %s" % (i, "、".join(SHAPES)))
        if color not in COLORS:
            raise EditError("第 %d 個標記的顏色只能是 %s" % (i, "、".join(COLORS)))
        try:
            width = max(1, min(int(mark.get("width") or max(3, round(max(size) / 250))), 80))
            if shape == "stroke":
                pts = [[min(max(float(x), 0), w), min(max(float(y), 0), h)] for x, y in mark["points"]]
                if len(pts) < 2:
                    raise EditError("第 %d 個塗鴉至少要兩個點" % i)
                out.append({"shape": shape, "color": color, "points": pts, "width": width})
            else:
                x0, y0, x1, y1 = (float(v) for v in mark["box"])
                box = [min(max(min(x0, x1), 0), w), min(max(min(y0, y1), 0), h),
                       min(max(max(x0, x1), 0), w), min(max(max(y0, y1), 0), h)]
                if box[2] - box[0] < 2 or box[3] - box[1] < 2:
                    raise EditError("第 %d 個標記太小" % i)
                out.append({"shape": shape, "color": color, "box": box, "width": width})
        except (KeyError, TypeError, ValueError):
            raise EditError("第 %d 個標記的座標格式不對（方框／圓圈要 box:[x0,y0,x1,y1]，塗鴉要 points:[[x,y]…]）" % i)
    return out


def describe_marks(marks):
    """「紅色方框和藍色塗鴉」——同色同形只說一次。"""
    seen = []
    for m in marks:
        label = COLORS[m["color"]][1] + SHAPES[m["shape"]]
        if label not in seen:
            seen.append(label)
    return "和".join(seen) if len(seen) <= 2 else "、".join(seen[:-1]) + "和" + seen[-1]


def build_prompt(request, marks):
    request = " ".join(str(request or "").split())
    if not request:
        raise EditError("請寫要改什麼（例如「把多出來的第六根手指拿掉」）")
    if len(request) > 1000:
        raise EditError("修改說明太長（上限 1000 字）")
    return ("在這張漫畫裡，只改圖中%s標出來的地方：%s。這些標記只是給你指位置，不要把標記畫進畫面。"
            "標出的區域以外一律保持原樣：構圖、人物位置、線條與畫風不變。" % (describe_marks(marks), request))


def composite(img, marks):
    """把標記畫到圖上（原圖像素座標）。回傳新圖。"""
    img = img.convert("RGB").copy()
    draw = ImageDraw.Draw(img)
    for m in marks:
        rgb = COLORS[m["color"]][0]
        if m["shape"] == "rect":
            draw.rectangle(m["box"], outline=rgb, width=m["width"])
        elif m["shape"] == "ellipse":
            draw.ellipse(m["box"], outline=rgb, width=m["width"])
        else:
            pts = [tuple(p) for p in m["points"]]
            draw.line(pts, fill=rgb, width=m["width"], joint="curve")
            for p in (pts[0], pts[-1]):
                r = m["width"] / 2.0
                draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=rgb)
    return img


# ---------------------------------------------------------------------------------------- 溯源

def meta_path(root, name):
    return Path(root).joinpath(*META_DIR) / (Path(name).stem + ".meta.json")


def read_meta(root, name):
    path = meta_path(root, name)
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None


def root_of(root, name):
    """沿 base 鏈回到原始出圖版的檔名。回傳 (原始檔名, 這張是不是修圖版)。"""
    seen, current, edited = set(), name, False
    while current not in seen:
        seen.add(current)
        meta = read_meta(root, current)
        if not meta or meta.get("kind") != "edit" or not meta.get("base"):
            break
        current, edited = meta["base"], True
    return current, edited


def next_name(folder, root_name):
    stem = Path(root_name).stem
    n = 1
    while (Path(folder) / ("%s__edit%02d.png" % (stem, n))).exists():
        n += 1
    return "%s__edit%02d.png" % (stem, n)


# ---------------------------------------------------------------------------------------- 設定與執行

def edit_settings(cfg):
    """(workflow 路徑, 額外參數, ComfyUI 位址)。沒設定就丟 EditError 並說明怎麼設。"""
    block = (cfg or {}).get("comfy") or {}
    path = str(block.get("edit_workflow") or "").strip()
    if not path:
        raise EditError("還沒設定修圖 workflow：在 config.json 的 comfy.edit_workflow 填 ComfyUI 編輯模型（Qwen Image Edit、"
                        "Flux Kontext…）的 API JSON，裡面用 {{prompt}}、{{image}}、{{seed}} 當佔位符")
    params = block.get("edit_params") or {}
    if not isinstance(params, dict):
        raise EditError("config.json 的 comfy.edit_params 要是物件")
    return Path(path), params, str(block.get("url") or "http://127.0.0.1:8188")


def check_workflow(wf):
    """回傳 (缺的必要佔位符, 警告)。"""
    names = {e["name"] for e in comfy.scan_placeholders(wf)}
    missing = [n for n in ("prompt", "image") if n not in names]
    warnings = []
    if "seed" not in names:
        warnings.append("修圖 workflow 沒有 {{seed}}：每次修圖用固定種子，連續修圖結果可能一樣或發糊")
    return missing, warnings


def run(cfg, root, renders_dir, image_name, request, raw_marks, seed=None, should_stop=lambda: False, log=None,
        transport=None, denoise=None, source_img=None, workflow_path=None):
    """修一張候選圖或整張重繪／改畫風，結果存成新候選。回傳 {name, base, requested_base, note, warnings, seed}。

    raw_marks 為空清單時視為整張重繪／改畫風；denoise 可覆寫 workflow 的 {{denoise:...}}；
    source_img 若有提供（例如已裁切畫面）則優先使用，不再從 renders_dir 讀原圖；
    workflow_path 若有提供則覆寫 config.json 的 comfy.edit_workflow（例如切換至 img2img）。
    transport：測試用，{"upload": fn, "run": fn}（同 restyle.run）。"""
    say = log or (lambda *_a, **_k: None)
    renders_dir = Path(renders_dir)
    if Path(image_name).name != image_name or not image_name.lower().endswith(".png"):
        raise EditError("image 要是候選圖的檔名（PNG）")
    if workflow_path:
        block = (cfg or {}).get("comfy") or {}
        params = block.get("edit_params") or {}
        if not isinstance(params, dict):
            raise EditError("config.json 的 comfy.edit_params 要是物件")
        wf_path = Path(workflow_path)
        if not wf_path.is_absolute() and cfg and cfg.get("_path"):
            wf_path = Path(cfg["_path"]).resolve().parent / wf_path
        base_url = str(block.get("url") or "http://127.0.0.1:8188")
    else:
        wf_path, params, base_url = edit_settings(cfg)
    try:
        wf = comfy.load_workflow(wf_path)
    except (comfy.ComfyError, OSError, ValueError) as error:
        raise EditError("讀不到修圖 workflow（%s）：%s" % (wf_path, error))
    missing, warnings = check_workflow(wf)
    if missing:
        raise EditError("修圖 workflow 缺少必要的佔位符：%s" % "、".join("{{%s}}" % n for n in missing))
    base_name, was_edit = root_of(root, image_name)
    source = renders_dir / base_name
    if source_img is None and not source.is_file():
        raise EditError("找不到原始出圖版 %s" % base_name)
    note = ""
    if was_edit and source_img is None:
        note = "%s 本身是修圖版；為了避免連續修圖越修越糊，這次改從原始出圖版 %s 重新修（要保留上一次的修改，請把兩次的要求寫在一起）" % (image_name, base_name)
    if source_img is not None:
        img = source_img.convert("RGB")
        orig = img.size
        if raw_marks:
            marks = normalize_marks(raw_marks, orig)
            overlay = composite(img, marks)
        else:
            marks = []
            overlay = img
    else:
        with Image.open(source) as im:
            img = im.convert("RGB")
            orig = img.size
            if raw_marks:
                marks = normalize_marks(raw_marks, orig)
                overlay = composite(img, marks)
            else:
                marks = []
                overlay = img
    if marks:
        prompt = build_prompt(request, marks)
    else:
        prompt = " ".join(str(request or "").split())
        if not prompt:
            raise EditError("請寫要改什麼，或先按「看圖反推 Prompt」")
        if len(prompt) > 2000:
            raise EditError("提示詞太長（上限 2000 字）")
    send = overlay
    scale = min(1.0, MAX_SIDE / float(max(orig)))
    if scale < 1.0:
        send = overlay.resize((max(1, round(orig[0] * scale)), max(1, round(orig[1] * scale))), Image.LANCZOS)
    buf = BytesIO()
    send.save(buf, format="PNG")
    data = buf.getvalue()
    if seed is None:
        seed = int(hashlib.sha1(("%s|%s|%s" % (base_name, prompt, json.dumps(marks, sort_keys=True))).encode("utf-8")).hexdigest()[:8], 16)
    transport = transport or {}
    mode_label = "局部修圖（%d 個標記）" % len(marks) if marks else "整張重繪／改畫風"
    say("%s：%s（seed %d）" % (mode_label, base_name, seed))
    try:
        uploaded = restyle.upload(base_url, data, "edit_%s.png" % hashlib.sha1(data).hexdigest()[:12], req=transport.get("upload"))
        values = dict(params, prompt=prompt, image=uploaded, negative="", seed=int(seed), width=send.size[0], height=send.size[1])
        if denoise not in (None, ""):
            try:
                values["denoise"] = max(0.15, min(0.95, float(denoise)))
            except (TypeError, ValueError):
                pass
        filled, out_id = comfy.prepare(wf, prompt, "", seed, send.size[0], send.size[1], prefix="text2comics/edit", params=values)
        result = (transport.get("run") or comfy.run)(base_url, filled, out_id, should_stop)
    except comfy.ComfyError as error:
        raise EditError(str(error))
    out_img = Image.open(BytesIO(result)).convert("RGB")
    if out_img.size != orig:
        out_img = out_img.resize(orig, Image.LANCZOS)
    name = next_name(renders_dir, base_name)
    renders_dir.mkdir(parents=True, exist_ok=True)
    tmp = renders_dir / (name + ".tmp")
    out_img.save(tmp, format="PNG")
    tmp.replace(renders_dir / name)
    mp = meta_path(root, name)
    mp.parent.mkdir(parents=True, exist_ok=True)
    overlay_name = Path(name).stem + ".overlay.png"
    overlay.save(mp.parent / overlay_name, format="PNG")
    mp.write_text(json.dumps({"kind": "edit", "base": base_name, "requested_base": image_name, "edit_prompt": prompt,
                              "request": request, "marks": marks, "overlay": overlay_name, "seed": int(seed),
                              "denoise": values.get("denoise")},
                             ensure_ascii=False, indent=2), encoding="utf-8")
    return {"name": name, "base": base_name, "requested_base": image_name, "note": note, "warnings": warnings, "seed": int(seed)}
