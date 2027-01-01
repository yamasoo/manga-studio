"""組版：把每格選好的圖裁進格子、畫框、排成一整頁 PNG。

資料與規則見 docs/02_資料格式.md 第 8、9 節：
- picks/chNNN.json 記每格選哪張候選（image）與裁切焦點（focus、zoom）；選圖時還沒有卡片的角色記在 explore（P4）。
- 格子位置來自 t2c/data/pages.json 的模板（比例），換算成像素只在 layout.panel_rect_px() 做。
- 只用標準函式庫與 Pillow（核心規則：不依賴 FastAPI、fekit）。
"""
import json
import re
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from . import layout

PICKS_VERSION = 1
CANDIDATE_RE = re.compile(r"^(?P<id>.+)_s\d+(?:_[A-Za-z0-9-]+)?(?:__[A-Za-z0-9-]+)?\.png$")
ZOOM_MIN, ZOOM_MAX = 0.5, 4.0
PLACEHOLDER = 200      # 沒有圖的格子的灰底


class ComposeError(Exception):
    """給人看的錯誤訊息（會寫出是哪一頁哪一格）。"""


# ---- 選圖紀錄 ----------------------------------------------------------------------

def chapter_name(chapter):
    return "ch%03d" % int(chapter)


def picks_path(project, chapter):
    return project.root / "picks" / (chapter_name(chapter) + ".json")


def renders_dir(project, chapter):
    return project.root / "renders" / chapter_name(chapter)


def pages_dir(project, chapter):
    """頁面 PNG 的位置：統一專案的 adapter 有 pages_dir()（create/composed）就用它；
    舊專案或舊書的根目錄 pages/chNNN 仍可讀（canonical 不存在時退回舊位置）。"""
    name = chapter_name(chapter)
    legacy = project.root / "pages" / name
    override = getattr(project, "pages_dir", None)
    if callable(override):
        try:
            base = Path(override())
        except TypeError:
            base = None
        if base is not None:
            canonical = base / name
            if not canonical.is_dir():
                return legacy if legacy.is_dir() else canonical
            if not legacy.is_dir():
                return canonical
            def newest(folder):
                return max((p.stat().st_mtime for p in folder.iterdir() if p.is_file()), default=0.0)
            # 新舊兩邊都有頁面時，用檔案較新的那一邊（舊專案用舊介面產生的新頁面不會被舊副本蓋掉）
            return canonical if newest(canonical) > newest(legacy) else legacy
    return legacy


def check_pick(panel_id, entry):
    """驗證並整理一筆選圖：回傳 {"image", "focus", "zoom"}（focus、zoom 補預設）。

    P4（D30）：選圖時這一格還有角色沒有卡片，就多一個 explore（那幾個角色 id，排序過）；
    之後補上卡片，過期清單會把這一格列出來（stale.chapter）。沒有缺卡就不寫這個鍵（舊的 picks 不用改）。"""
    where = "picks 的「%s」" % panel_id
    if not isinstance(entry, dict):
        raise ComposeError("%s 要是 {image, focus, zoom} 的形式" % where)
    image = entry.get("image")
    if not isinstance(image, str) or not image or Path(image).name != image:
        raise ComposeError("%s：image 要是 renders/ 底下的純檔名（不含路徑），目前是 %r" % (where, image))
    focus = entry.get("focus", [0.5, 0.5])
    try:
        fx, fy = (float(v) for v in focus)
    except (TypeError, ValueError):
        raise ComposeError("%s：focus 要是 [x, y] 兩個 0–1 的數字，目前是 %r" % (where, focus))
    if not (0 <= fx <= 1 and 0 <= fy <= 1):
        raise ComposeError("%s：focus 要在 0–1 之間，目前是 %r" % (where, focus))
    try:
        zoom = float(entry.get("zoom", 1.0))
    except (TypeError, ValueError):
        raise ComposeError("%s：zoom 要是數字，目前是 %r" % (where, entry.get("zoom")))
    if not (ZOOM_MIN <= zoom <= ZOOM_MAX):
        raise ComposeError("%s：zoom 要在 %g–%g 之間，目前是 %g" % (where, ZOOM_MIN, ZOOM_MAX, zoom))
    out = {"image": image, "focus": [fx, fy], "zoom": zoom}
    fit_bg = entry.get("fit_bg")
    if fit_bg not in (None, "", "white"):
        if fit_bg not in ("white", "blur", "blur_dark", "edge_grad", "tone", "focus_lines", "black"):
            raise ComposeError("%s：fit_bg 不認得，目前是 %r" % (where, fit_bg))
        out["fit_bg"] = fit_bg
    explore = entry.get("explore")
    if explore not in (None, []):
        if not isinstance(explore, list) or not all(isinstance(x, str) and x for x in explore):
            raise ComposeError("%s：explore 要是角色 id 的清單（選圖時還沒有卡片的角色），目前是 %r" % (where, explore))
        out["explore"] = sorted(set(explore))
    return out


def load_picks(project, chapter):
    """讀 picks/chNNN.json；檔案不存在就回傳空的 {}。"""
    path = picks_path(project, chapter)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ComposeError("%s 不是合法的 JSON：%s" % (path, error))
    if not isinstance(data, dict) or not isinstance(data.get("picks", {}), dict):
        raise ComposeError("%s 要是 {\"version\": 1, \"picks\": {格 id: {...}}}" % path)
    if data.get("version", PICKS_VERSION) != PICKS_VERSION:
        raise ComposeError("%s：不認得的格式版本 %r（目前是 %d）" % (path, data.get("version"), PICKS_VERSION))
    return {pid: check_pick(pid, entry) for pid, entry in (data.get("picks") or {}).items()}


def save_picks(project, chapter, picks):
    path = picks_path(project, chapter)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": PICKS_VERSION, "chapter": int(chapter),
            "picks": {pid: picks[pid] for pid in sorted(picks)}}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def candidates(project, chapter, panel_id):
    """renders/chNNN/ 裡這一格的候選檔名（<格 id>_s<數字>.png，含草稿後綴的），依檔名排序。"""
    folder = renders_dir(project, chapter)
    if not folder.is_dir():
        return []
    prefix = panel_id + "_s"
    names = []
    for path in folder.glob(prefix + "*.png"):
        match = CANDIDATE_RE.match(path.name)
        if match and match.group("id") == panel_id:
            names.append(path.name)
    return sorted(names)


def default_candidate(project, chapter, panel_id):
    """沒有選圖時暫用的候選：不帶預設後綴的（定稿）優先，其次依檔名第一個。"""
    names = candidates(project, chapter, panel_id)
    plain = [n for n in names if re.fullmatch(r".+_s\d+\.png", n)]
    return (plain or names or [None])[0]


# ---- 裁切 --------------------------------------------------------------------------

def crop_box(src_size, size, focus=(0.5, 0.5), zoom=1.0):
    """cover 裁切在原圖上取的範圍 (left, top, right, bottom)，像素。
    先蓋滿格子（取寬、高縮放比的較大者）、再乘 zoom；框盡量以 focus 為中心，不超出原圖。"""
    w, h = int(size[0]), int(size[1])
    if w <= 0 or h <= 0:
        raise ComposeError("格子尺寸不合理：%r" % (size,))
    src_w, src_h = src_size
    scale = max(w / src_w, h / src_h) * float(zoom)      # 原圖 → 格子的縮放倍率
    crop_w, crop_h = min(w / scale, float(src_w)), min(h / scale, float(src_h))
    left = min(max(focus[0] * src_w - crop_w / 2.0, 0.0), max(0.0, src_w - crop_w))
    top = min(max(focus[1] * src_h - crop_h / 2.0, 0.0), max(0.0, src_h - crop_h))
    return (left, top, min(left + crop_w, float(src_w)), min(top + crop_h, float(src_h)))


def crop_window(src_size, size, focus=(0.5, 0.5), zoom=1.0):
    """同 crop_box，但換成原圖的比例 [x0, y0, x1, y1]（嵌字用來把分鏡座標換到格子上）。"""
    left, top, right, bottom = crop_box(src_size, size, focus, zoom)
    return [left / src_size[0], top / src_size[1], right / src_size[0], bottom / src_size[1]]


def crop_cover(img, size, focus=(0.5, 0.5), zoom=1.0, fit_bg="white"):
    """把 img 裁成 size=(w, h)（zoom>=1 用 cover 裁切；zoom<1 依 fit_bg 留白／模糊背景／黑底）。"""
    w, h = int(size[0]), int(size[1])
    z = float(zoom)
    if z >= 1.0:
        box = crop_box(img.size, (w, h), focus, z)
        return img.resize((w, h), Image.LANCZOS, box=box)
    src_w, src_h = img.size
    scale = max(w / src_w, h / src_h) * max(ZOOM_MIN, z)
    nw = max(1, int(round(src_w * scale)))
    nh = max(1, int(round(src_h * scale)))
    resized = img.resize((nw, nh), Image.LANCZOS)
    if fit_bg in ("blur", "blur_dark"):
        from PIL import ImageFilter, ImageEnhance, ImageDraw

        cover_box = crop_box(img.size, (w, h), focus, 1.0)
        canvas = img.resize((w, h), Image.LANCZOS, box=cover_box)
        radius = max(8, int(round(min(w, h) * 0.04)))
        canvas = canvas.filter(ImageFilter.GaussianBlur(radius=radius))
        if fit_bg == "blur_dark":
            canvas = ImageEnhance.Brightness(canvas).enhance(0.62 if img.mode in ("L", "1") else 0.58)
            vignette = Image.new("L", (w, h), 0)
            vd = ImageDraw.Draw(vignette)
            pad_x, pad_y = int(w * 0.08), int(h * 0.08)
            vd.ellipse((pad_x, pad_y, w - pad_x, h - pad_y), fill=150)
            vignette = vignette.filter(ImageFilter.GaussianBlur(radius=max(16, min(w, h) // 4)))
            dark = Image.new(canvas.mode, (w, h), 0 if canvas.mode in ("L", "1") else (0, 0, 0))
            inv_mask = Image.eval(vignette, lambda v: max(0, min(140, 210 - v)))
            canvas = Image.composite(dark, canvas, inv_mask)
        else:
            canvas = ImageEnhance.Brightness(canvas).enhance(0.92 if img.mode in ("L", "1") else 0.85)
    elif fit_bg == "edge_grad":
        # 取原圖上下緣平均色做垂直平滑漸層，相容灰階與彩色
        is_gray = img.mode in ("L", "1")
        work = img.convert("L" if is_gray else "RGB")
        band = max(1, min(8, work.height // 12))
        top_px = work.crop((0, 0, work.width, band)).resize((1, 1), Image.BOX).getpixel((0, 0))
        bot_px = work.crop((0, work.height - band, work.width, work.height)).resize((1, 1), Image.BOX).getpixel((0, 0))
        grad = Image.new("L" if is_gray else "RGB", (1, h))
        for y in range(h):
            t = y / max(1, h - 1)
            if is_gray:
                grad.putpixel((0, y), int(round(top_px * (1 - t) + bot_px * t)))
            else:
                grad.putpixel((0, y), tuple(int(round(a * (1 - t) + b * t)) for a, b in zip(top_px, bot_px)))
        canvas = grad.resize((w, h), Image.NEAREST).convert(img.mode)
    elif fit_bg == "tone":
        # 淡灰白底 + 規則網點半色調（screentone），營造黑白漫畫質感
        from PIL import ImageDraw

        is_gray = img.mode in ("L", "1")
        base = 248 if is_gray else (248, 248, 248, 255) if img.mode == "RGBA" else (248, 248, 248)
        dot_color = 200 if is_gray else (200, 200, 200, 255) if img.mode == "RGBA" else (200, 200, 200)
        canvas = Image.new(img.mode, (w, h), base)
        td = ImageDraw.Draw(canvas)
        step = max(6, int(round(min(w, h) * 0.018)))
        r = max(1, int(round(step * 0.24)))
        for row, y in enumerate(range(0, h + step, step)):
            ox = (step // 2) if (row % 2) else 0
            for x in range(-step, w + step, step):
                px = x + ox
                td.ellipse((px - r, y - r, px + r, y + r), fill=dot_color)
    elif fit_bg == "focus_lines":
        # 白底 + 輻射集中線，指向 focus 中心
        import math
        from PIL import ImageDraw

        is_gray = img.mode in ("L", "1")
        base = 255 if is_gray else (255, 255, 255, 255) if img.mode == "RGBA" else (255, 255, 255)
        ink = 32 if is_gray else (32, 32, 32, 255) if img.mode == "RGBA" else (32, 32, 32)
        canvas = Image.new(img.mode, (w, h), base)
        fd = ImageDraw.Draw(canvas)
        fcx = w * float(focus[0])
        fcy = h * float(focus[1])
        outer = math.hypot(w, h) * 1.1
        inner = min(w, h) * 0.26
        count = 64
        for i in range(count):
            ang = (2.0 * math.pi * i) / count
            spread = (2.0 * math.pi / count) * (0.16 if (i % 3 == 0) else 0.08)
            p_in = (fcx + math.cos(ang) * inner, fcy + math.sin(ang) * inner)
            p_o1 = (fcx + math.cos(ang - spread) * outer, fcy + math.sin(ang - spread) * outer)
            p_o2 = (fcx + math.cos(ang + spread) * outer, fcy + math.sin(ang + spread) * outer)
            fd.polygon((p_in, p_o1, p_o2), fill=ink)
    elif fit_bg == "black":
        bg = 0 if img.mode in ("L", "1") else (0, 0, 0, 255) if img.mode == "RGBA" else (0, 0, 0)
        canvas = Image.new(img.mode, (w, h), bg)
    else:
        bg = 255 if img.mode in ("L", "1") else (255, 255, 255, 255) if img.mode == "RGBA" else (255, 255, 255)
        canvas = Image.new(img.mode, (w, h), bg)
    # 依 focus 決定縮小後的畫面在格子內的對齊偏移，避免超出時被裁掉
    if nw >= w:
        src_x = int(round(min(max(focus[0] * nw - w / 2.0, 0.0), nw - w)))
        dst_x = 0
        crop_w = w
    else:
        src_x = 0
        dst_x = (w - nw) // 2
        crop_w = nw
    if nh >= h:
        src_y = int(round(min(max(focus[1] * nh - h / 2.0, 0.0), nh - h)))
        dst_y = 0
        crop_h = h
    else:
        src_y = 0
        dst_y = (h - nh) // 2
        crop_h = nh
    patch = resized.crop((src_x, src_y, src_x + crop_w, src_y + crop_h))
    canvas.paste(patch, (dst_x, dst_y))
    return canvas


# ---- 組版 --------------------------------------------------------------------------

def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                                     # Pillow < 10.1
        return ImageFont.load_default()


def _label(draw, rect, text, fill, size):
    """在格子右上角寫一個編號／標記（只用 ASCII，不依賴 CJK 字型）。"""
    font = _font(size)
    box = draw.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    x1, y0 = rect[2] - 14, rect[1] + 10
    pad = size // 4
    draw.rectangle((x1 - tw - 2 * pad, y0, x1, y0 + th + 2 * pad), fill=255)
    draw.text((x1 - tw - pad - box[0], y0 + pad - box[1]), text, fill=fill, font=font)


def page_panels(project, chapter, page, pages_data, picks):
    """一頁每一格的組版資訊（依 slot 排序），組版與嵌字共用：
    [{"slot", "id", "where", "panel"（分鏡的格）, "rect"（整頁像素）, "source"（Path 或 None）,
      "focus", "zoom", "window"（裁切範圍，原圖比例；沒有圖時是 [0, 0, 1, 1]）}]、warnings。"""
    tpl = pages_data["templates"].get(str(page.get("template")))
    if tpl is None:
        raise ComposeError("第 %s 頁：沒有這個格子模板「%s」（見 t2c/data/pages.json）" % (page.get("page"), page.get("template")))
    boxes = tpl["panels"]
    panels = {p.get("slot"): p for p in page.get("panels") or []}
    if sorted(panels) != list(range(1, len(boxes) + 1)):
        raise ComposeError("第 %s 頁：模板「%s」有 %d 格，分鏡的 slot 要剛好是 1–%d，目前是 %s"
                           % (page["page"], page["template"], len(boxes), len(boxes), sorted(panels)))
    cfg = pages_data["page"]
    shapes = layout.template_shapes(tpl)
    bleeds = layout.template_bleeds(tpl)
    layers = layout.template_layers(tpl)
    result, warnings = [], []
    for slot, box in enumerate(boxes, 1):
        panel = panels[slot]
        pid = panel.get("id") or "p%03d_k%d" % (page["page"], slot)
        where = "第 %s 頁第 %d 格（%s）" % (page["page"], slot, pid)
        edges = set(bleeds[slot - 1])
        if isinstance(panel.get("bleed"), list):
            edges.update(e for e in panel["bleed"] if e in ("left", "top", "right", "bottom"))
        if panel.get("border") is False:
            # 無框出血格（向下相容）：貼著頁面內框的外緣延伸至整頁紙邊
            x0, y0, x1, y1 = box
            if x0 <= 0:
                edges.add("left")
            if y0 <= 0:
                edges.add("top")
            if x1 >= 1:
                edges.add("right")
            if y1 >= 1:
                edges.add("bottom")
        z_layer = int(panel.get("z") if panel.get("z") is not None else layers[slot - 1])
        poly = None
        try:
            if shapes[slot - 1] is None:
                rect = layout.panel_rect_px(cfg, box)
                if edges:
                    rect = layout.apply_bleed_rect(cfg, rect, edges)
            else:                                        # 斜格（V3）：rect 是扣掉白邊後多邊形的外接矩形
                poly, rect = layout.panel_poly_px(cfg, box, shapes[slot - 1])
                if edges:
                    poly = layout.apply_bleed_poly(cfg, poly, edges)
                    rect = (
                        round(min(p[0] for p in poly)),
                        round(min(p[1] for p in poly)),
                        round(max(p[0] for p in poly)),
                        round(max(p[1] for p in poly)),
                    )
        except layout.LayoutError as error:
            raise ComposeError("%s：%s" % (where, error))
        size = (rect[2] - rect[0], rect[3] - rect[1])

        pick = picks.get(pid)
        name = pick["image"] if pick else None
        if pick is None:
            name = default_candidate(project, chapter, pid)
            if name:
                warnings.append("%s：沒有選圖紀錄，暫用 %s" % (where, name))
        source = renders_dir(project, chapter) / name if name else None
        if source is not None and not source.is_file():
            raise ComposeError("%s：選的圖不存在：%s" % (where, source))
        focus = pick["focus"] if pick else [0.5, 0.5]
        zoom = pick["zoom"] if pick else 1.0
        fit_bg = pick.get("fit_bg", "white") if pick else "white"
        window = [0.0, 0.0, 1.0, 1.0]
        if source is None:
            warnings.append("%s：沒有任何候選圖（renders/%s/ 裡找不到 %s_s*.png），先放灰底" % (where, chapter_name(chapter), pid))
        else:
            try:
                with Image.open(source) as img:               # 只讀檔頭拿尺寸
                    window = crop_window(img.size, size, focus, zoom)
            except OSError as error:
                raise ComposeError("%s：讀不了圖 %s（%s）" % (where, source.name, error))
        result.append({"slot": slot, "id": pid, "where": where, "panel": panel, "rect": rect, "source": source,
                       "focus": focus, "zoom": zoom, "fit_bg": fit_bg, "window": window,
                       "bleed": sorted(edges), "z": z_layer,
                       "poly": None if poly is None else [[round(x, 2), round(y, 2)] for x, y in poly]})
    return result, warnings


def auto_gray(project):
    """組版要不要轉灰階：預設保留原色（所見即所出），只有 project.yaml 明寫 output.gray: true 才轉。

    不依畫風預設集自動判斷：1.12.1 試過「mono 就轉灰階」，但沒寫 style_preset 的舊專案會被當成 mono，
    出圖彩色、頁面卻變黑白（1.12.2 改掉）。畫風預設集的 gray 只是那個畫風的建議值，要不要套用由人決定。"""
    output = project.config.get("output") if isinstance(project.config.get("output"), dict) else {}
    return output.get("gray") is True


def auto_finish(project):
    """從 project.yaml 讀組版後處理設定（網點／限定色碼表）；沒寫或格式無效就回傳 off。"""
    from . import finish as finish_mod
    raw = project.config.get("finish") if isinstance(project.config, dict) else None
    try:
        return finish_mod.normalize_finish(raw)
    except ValueError:
        return finish_mod.default_finish()


SUPERSAMPLE = 4             # 斜格遮罩先放大畫再縮小：斜邊才不會有鋸齒


def polygon_mask(size, points, ss=SUPERSAMPLE):
    """size=(w, h) 的 L 遮罩，points（相對於左上角的像素座標）裡面是 255；邊緣反鋸齒。"""
    w, h = size
    big = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(big).polygon([(x * ss, y * ss) for x, y in points], fill=255)
    return big.resize((w, h), Image.BOX)              # BOX＝每個像素的覆蓋率；LANCZOS 會在邊緣外振鈴


def crop_cover_labels(img, size, focus=(0.5, 0.5), zoom=1.0):
    """標籤圖（parts）的 cover 裁切：用最近鄰縮放，不會混出不存在的標籤值。"""
    box = crop_box(img.size, size, focus, zoom)
    return img.resize((int(size[0]), int(size[1])), Image.NEAREST, box=box)


def _region_masks(project, source, kinds, size, info, where, missing, errors):
    """這一格要用的分區遮罩（已裁成和格子一樣）：{"person": L, "depth": L, "parts": L}；拿不到的不放。"""
    out = {}
    if not kinds:
        return out
    from . import regions as regions_mod
    for kind in kinds:
        try:
            full = regions_mod.get_mask(project, source, kind)
        except Exception as err:                          # noqa: BLE001  遮罩失敗不能讓整頁組不出來
            full = None
            errors.append("%s：%s" % (where, err))
        if full is None:
            missing.setdefault(kind, []).append(where)
            if kind == "person":
                return {}                                 # 沒有人物範圍，其他分區也沒意義
            continue
        crop = crop_cover_labels if kind == "parts" else crop_cover
        out[kind] = crop(full, size, info["focus"], info["zoom"])
    return out


def compose_page(project, chapter, page, pages_data, picks, gray=None, numbers=False, finish=None):
    """組一頁（不含嵌字）。page 是分鏡裡的一頁。回傳 (PIL.Image, warnings)。"""
    from . import finish as finish_mod
    infos, warnings = page_panels(project, chapter, page, pages_data, picks)
    cfg = pages_data["page"]
    width, height = layout.page_size(cfg)
    fin = auto_finish(project) if finish is None else finish_mod.normalize_finish(finish)
    use_finish = ((fin["mode"] in ("screentone", "palette") and float(fin.get("blend", 1.0)) > 0.0)
                  or finish_mod.stylize.active(fin["style"]))
    need_masks = finish_mod.needed_masks(fin) if use_finish else []
    region_missing, region_errors = {}, []
    gray = False if use_finish else (auto_gray(project) if gray is None else bool(gray))
    mode, white, black = ("L", 255, 0) if gray else ("RGB", (255, 255, 255), (0, 0, 0))
    dark_bg = str(page.get("bg") or "").strip().lower() == "black"
    bg_color = black if dark_bg else white
    frame_color = white if dark_bg else black
    canvas = Image.new(mode, (width, height), bg_color)
    draw = ImageDraw.Draw(canvas)
    frame = int(cfg.get("frame_px", 0))

    # 依圖層順序繪製（z=0 底層／滿版出血格先畫，z>0 疊格畫中畫後畫並加外白邊）
    ordered_infos = sorted(infos, key=lambda inf: (int(inf.get("z") or 0), inf["slot"]))
    for info in ordered_infos:
        slot, rect, source, where = info["slot"], info["rect"], info["source"], info["where"]
        size = (rect[2] - rect[0], rect[3] - rect[1])
        bleed_edges = set(info.get("bleed") or [])
        z_layer = int(info.get("z") or 0)
        if source is None:
            tile = Image.new(mode, size, PLACEHOLDER if gray else (PLACEHOLDER,) * 3)
        else:
            try:
                with Image.open(source) as img:
                    img.load()
                    tile = crop_cover(img.convert("L" if gray else "RGB"), size, info["focus"], info["zoom"], fit_bg=info.get("fit_bg", "white"))
                    if use_finish:
                        masks = _region_masks(project, source, need_masks, size, info, where, region_missing, region_errors)
                        tile = finish_mod.apply_finish(tile, fin, **masks)
                    if info["panel"].get("effect"):
                        from . import effects as effects_mod
                        try:
                            tile = effects_mod.apply_effect(tile, info["panel"].get("effect"), seed=info["id"])
                        except ValueError as err:
                            warnings.append("%s：效果線設定無效已略過（%s）" % (where, err))
            except OSError as error:
                raise ComposeError("%s：讀不了圖 %s（%s）" % (where, source.name, error))
        draw_frame = frame > 0 and info["panel"].get("border") is not False
        if info.get("poly") is None:
            if z_layer > 0:
                halo = max(frame * 2, 10)
                draw.rectangle(
                    (max(0, rect[0] - halo), max(0, rect[1] - halo),
                     min(width - 1, rect[2] - 1 + halo), min(height - 1, rect[3] - 1 + halo)),
                    fill=bg_color,
                )
            canvas.paste(tile, (rect[0], rect[1]))
            if draw_frame:
                if not bleed_edges:
                    draw.rectangle((rect[0], rect[1], rect[2] - 1, rect[3] - 1), outline=frame_color, width=frame)
                else:
                    # 單邊出血格：只在非出血的內側邊畫框線
                    x0, y0, x1, y1 = rect[0], rect[1], rect[2] - 1, rect[3] - 1
                    if "top" not in bleed_edges:
                        draw.rectangle((x0, y0, x1, min(y1, y0 + frame - 1)), fill=frame_color)
                    if "bottom" not in bleed_edges:
                        draw.rectangle((x0, max(y0, y1 - frame + 1), x1, y1), fill=frame_color)
                    if "left" not in bleed_edges:
                        draw.rectangle((x0, y0, min(x1, x0 + frame - 1), y1), fill=frame_color)
                    if "right" not in bleed_edges:
                        draw.rectangle((max(x0, x1 - frame + 1), y0, x1, y1), fill=frame_color)
        else:                                            # 斜格（V3）：矩形的圖用多邊形遮罩貼上，框線是一圈內縮的環
            local = [(x - rect[0], y - rect[1]) for x, y in info["poly"]]
            outer = polygon_mask(size, local)
            canvas.paste(tile, (rect[0], rect[1]), outer)
            if draw_frame:
                inner = polygon_mask(size, layout.inset_polygon(local, [frame] * len(local)))
                ring = ImageChops.subtract(outer, inner)
                canvas.paste(Image.new(mode, size, frame_color), (rect[0], rect[1]), ring)
        if numbers:
            _label(draw, rect, str(slot), 0, max(36, size[1] // 10 if size[1] < 600 else 60))
        if source is None:
            _label(draw, (rect[0], rect[1], rect[2], rect[3]), "no image", 0, 36)
    if region_errors:
        warnings.extend("網點分區遮罩計算失敗（%s），這格改用較少的分區" % e for e in region_errors)
    if region_missing:
        from . import regions as regions_mod
        names = {"person": "人物", "depth": "深度", "parts": "皮膚／頭髮／衣服"}
        for kind, wheres in region_missing.items():
            warnings.append("網點分區：%d 格沒有%s遮罩（%s）%s" % (
                len(wheres), names.get(kind, kind), regions_mod.generator_error(kind),
                "，改用整格同一組網點" if kind == "person" else "，這部分不分區"))
    return canvas, warnings


def page_dpi(cfg):
    width, _ = layout.page_size(cfg)
    return round(width / (float(cfg["width_mm"]) / 25.4))


def find_page(storyboard, page_no):
    for page in storyboard.get("pages") or []:
        if int(page["page"]) == int(page_no):
            return page
    raise ComposeError("分鏡裡沒有第 %s 頁" % page_no)


def _lettering(lettering):
    from . import letter                                   # 延後載入：只組版時不需要字型
    return lettering if isinstance(lettering, letter.Settings) else letter.Settings.from_config(lettering)


def render_page(project, chapter, page, pages_data=None, picks=None, gray=None, numbers=False, lettering=None,
                letters=None, guides=False, art=None, finish=None):
    """一頁：組版（＋嵌字）。回傳 (PIL.Image, plan 或 None, warnings)。
    art 是已經組好的頁面（介面拖曳預覽時重用，避免每次重新裁圖）；會複製一份，不會改到它。"""
    pages_data = pages_data or project.pages()
    picks = load_picks(project, chapter) if picks is None else picks
    if art is None:
        canvas, warnings = compose_page(project, chapter, page, pages_data, picks, gray=gray, numbers=numbers, finish=finish)
    else:
        canvas, warnings = art.copy(), []
    plan = None
    if lettering is not None:
        from . import letter
        settings = _lettering(lettering)
        letters = letter.load_letters(project, chapter) if letters is None else letters
        plan = letter.plan_page(project, chapter, page, pages_data, picks, letters, settings)
        letter.draw_page(canvas, plan, settings, guides=guides)
        warnings = warnings + plan["warnings"]
    return canvas, plan, warnings


def save_page(canvas, path, pages_data):
    dpi = page_dpi(pages_data["page"])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, dpi=(dpi, dpi))
    return Path(path)


def compose_chapter(project, chapter, storyboard, pages_data=None, only_page=None, picks=None, gray=None,
                    numbers=False, out_dir=None, lettering=None, letters=None, guides=False, finish=None):
    """整章（或 only_page）→ pages/chNNN/pNNN.png。回傳 [(頁碼, 路徑)]、警告清單。

    lettering 是 letter.Settings（或 config.json 的 lettering dict）時，組版後接著嵌字（t2c/letter.py）；
    None 表示只組版。letters 是嵌字微調（None 就讀 letters/chNNN.json）。guides 畫臉框與 anchor（檢查用）。"""
    pages_data = pages_data or project.pages()
    picks = load_picks(project, chapter) if picks is None else picks
    warnings = []
    if lettering is not None:
        from . import letter
        lettering = _lettering(lettering)
        letters = letter.load_letters(project, chapter) if letters is None else letters
        warnings += lettering.notes
    out = Path(out_dir) if out_dir else pages_dir(project, chapter)
    out.mkdir(parents=True, exist_ok=True)

    written, known = [], set()
    for page in storyboard.get("pages") or []:
        for panel in page.get("panels") or []:
            known.add(panel.get("id") or "p%03d_k%d" % (page["page"], panel.get("slot")))
        if only_page is not None and int(page["page"]) != int(only_page):
            continue
        canvas, _, warns = render_page(project, chapter, page, pages_data, picks, gray=gray, numbers=numbers,
                                       lettering=lettering, letters=letters, guides=guides, finish=finish)
        warnings += warns
        written.append((int(page["page"]), save_page(canvas, out / ("p%03d.png" % int(page["page"])), pages_data)))
    if only_page is not None and not written:
        raise ComposeError("分鏡裡沒有第 %s 頁" % only_page)
    for pid in sorted(set(picks) - known):
        warnings.append("picks 裡的「%s」不在這一章的分鏡裡，已忽略" % pid)
    if lettering is not None:
        for pid in sorted(set(letters) - known):
            warnings.append("letters 裡的「%s」不在這一章的分鏡裡，已忽略" % pid)
    return written, warnings
