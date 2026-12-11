"""漫畫組版後處理：限定色碼表（Palette）與程序化漫畫網點（Screentone）。

只用標準函式庫與 Pillow（符合 t2c 核心規則：不依賴 numpy、FastAPI、fekit）。
色表預設集中在 ``t2c/data/comic_palettes.json``，依 mtime 自動重載；
在 ``t2c/compose.py`` 把單格裁切縮放到最終頁面像素尺寸之後、疊上對話框與狀聲詞之前套用，
避免網點經縮放產生摩爾紋，且調參數只需重新組版（不破壞原圖、不重跑 ComfyUI）。
"""
import json
import math
import re
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

from . import stylize

PALETTES_FILE = Path(__file__).resolve().parent / "data" / "comic_palettes.json"

FINISH_MODES = ("off", "screentone", "palette")
TONE_STYLES = ("dots", "hatch", "crosshatch", "bayer", "flat", "sheet")
# sheet＝網點紙（四階）：明暗先分成「紙白／淺網／深網／實黑」四塊平塗區，小碎塊併進周圍，
# 原圖是平滑漸層的地方改用漸層網；讀明暗時先把線條遮掉（線旁不會多一圈點），實黑裡的主要摺痕挖成白線。
# 分區網點：人物／背景（第 1 階段）、背景遠近（第 2 階段，深度）、人物的皮膚／頭髮／衣服（第 3 階段）。
# same＝沿用上面的主設定；custom＝這一區自己的樣式／大小／角度；lines＝不上網點，只留線稿與實黑；
# solid＝整區塗墨（只留高光與線稿），例如黑髮
REGION_NAMES = ("person", "background", "far", "skin", "hair", "clothes")
REGION_TONES = ("same", "custom", "lines", "solid")
PART_INDEX = {"skin": 1, "hair": 2, "clothes": 3}
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")

# 4x4 Bayer 矩陣，值域 0..15
_BAYER4_FLAT = (
    0, 8, 2, 10,
    12, 4, 14, 6,
    3, 11, 1, 9,
    15, 7, 13, 5,
)

_PALETTE_CACHE = {"path": None, "mtime": None, "data": {}}
_CELL_RES = 32


def parse_hex_color(raw, default="#141414"):
    """正規化單一 Hex 色碼為 ``#RRGGBB``；不合法則丟 ValueError。"""
    text = str(raw or "").strip()
    if not text:
        return default
    m = _HEX_RE.match(text)
    if not m:
        raise ValueError("色碼必須是 6 位十六進位（例如 #141414），收到：%r" % (raw,))
    return "#" + m.group(1).upper()


def hex_to_rgb(code):
    clean = parse_hex_color(code)[1:]
    return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)


def parse_hex_list(raw):
    """把逗號／空白／換行分隔的色碼字串或陣列正規化成去重後的 ``['#RRGGBB', ...]``。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[\s,，;；\n]+", raw) if p.strip()]
    elif isinstance(raw, list):
        parts = [str(p).strip() for p in raw if str(p).strip()]
    else:
        raise ValueError("colors 要是色碼字串或陣列")
    out = []
    for item in parts:
        code = parse_hex_color(item)
        if code not in out:
            out.append(code)
    return out


def default_finish():
    return {
        "mode": "off",
        "preset": "",
        "tone_style": "dots",
        "tone_cell": 4.5,
        "tone_angle": 45.0,
        "black_cut": 0.18,
        "white_cut": 0.86,
        "contrast": 1.0,
        "sharpen": 0.0,
        "line_strength": 1.0,
        "line_crisp": False,
        "ink_color": "#141414",
        "paper_color": "#FFFFFF",
        "colors": ["#141414", "#555555", "#B8B8B8", "#FFFFFF"],
        "dither": 0.05,
        "blend": 1.0,
        # 網點紙（四階）專用
        "sheet_light": 0.18,      # 淺網的網點覆蓋率
        "sheet_dark": 0.42,       # 深網的網點覆蓋率
        "gradation": 1.0,         # 漸層網：原圖平滑漸層的地方，網點跟著明暗連續變化（0＝只用平塗四階）
        "white_lines": 0.4,       # 實黑裡的主要摺痕、接縫挖成白線（0＝不挖）
        "pen_threshold": 0.3,     # 接了外部線稿（pen_lines）時，比這個強的線才畫上去
        "regions": default_regions(),
        "style": stylize.default_style(),
    }


def default_regions():
    """預設關閉；打開後背景網點換角度（避免和人物重疊處產生摩爾紋）並稍微淡一點。"""
    def r(tone="same", style="dots", cell=4.5, angle=45.0, lighten=0.0):
        return {"tone": tone, "tone_style": style, "tone_cell": cell, "tone_angle": angle, "lighten": lighten}
    return {
        "enabled": False,
        "use_depth": False,
        "depth_split": 0.35,
        "use_parts": False,
        "person": r(),
        "background": r("custom", cell=4.0, angle=75.0, lighten=0.25),
        "far": r("custom", cell=3.5, angle=75.0, lighten=0.55),
        "skin": r(lighten=0.5),
        "hair": r(),
        "clothes": r(),
    }


def _normalize_region(raw, base, label):
    if raw in (None, ""):
        return dict(base)
    if not isinstance(raw, dict):
        raise ValueError("%s 要是物件" % label)
    tone = str(raw.get("tone") or base["tone"]).strip().lower()
    if tone not in REGION_TONES:
        raise ValueError("%s.tone 只能是 %s（收到 %r）" % (label, "、".join(REGION_TONES), raw.get("tone")))
    style = str(raw.get("tone_style") or base["tone_style"]).strip().lower()
    if style not in TONE_STYLES:
        raise ValueError("%s.tone_style 只能是 %s（收到 %r）" % (label, "、".join(TONE_STYLES), raw.get("tone_style")))
    return {
        "tone": tone,
        "tone_style": style,
        "tone_cell": _clamp_float(raw.get("tone_cell"), 2.0, 16.0, base["tone_cell"], label + ".tone_cell"),
        "tone_angle": _clamp_float(raw.get("tone_angle"), 0.0, 90.0, base["tone_angle"], label + ".tone_angle"),
        "lighten": _clamp_float(raw.get("lighten"), 0.0, 0.9, base["lighten"], label + ".lighten"),
    }


def normalize_regions(raw):
    base = default_regions()
    if not raw:
        return base
    if not isinstance(raw, dict):
        raise ValueError("finish.regions 要是物件")
    out = {
        "enabled": bool(raw.get("enabled", False)),
        "use_depth": bool(raw.get("use_depth", False)),
        "depth_split": _clamp_float(raw.get("depth_split"), 0.05, 0.95, base["depth_split"], "finish.regions.depth_split"),
        "use_parts": bool(raw.get("use_parts", False)),
    }
    for name in REGION_NAMES:
        out[name] = _normalize_region(raw.get(name), base[name], "finish.regions." + name)
    return out


def _used_regions(reg):
    names = ["person", "background"]
    if reg.get("use_depth"):
        names.append("far")
    if reg.get("use_parts"):
        names += ["skin", "hair", "clothes"]
    return names


def _trivial(region):
    return region["tone"] == "same" and region["lighten"] <= 0


def regions_active(spec):
    """這組設定需不需要遮罩（網點模式、開了分區、而且用到的區不是全部「沿用、不淡化」）。"""
    reg = spec.get("regions") or {}
    if spec.get("mode") != "screentone" or not reg.get("enabled"):
        return False
    return any(not _trivial(reg[n]) for n in _used_regions(reg))


def needed_masks(spec):
    """組版要準備哪些遮罩：person 一定要；開了遠近要 depth；開了部位要 parts。"""
    if not regions_active(spec):
        return []
    reg = spec["regions"]
    out = ["person"]
    if reg.get("use_depth"):
        out.append("depth")
    if reg.get("use_parts"):
        out.append("parts")
    return out


def _clamp_float(val, lo, hi, fallback, label):
    if val in (None, ""):
        return fallback
    if isinstance(val, bool):
        raise ValueError("%s 要是數字：%r" % (label, val))
    try:
        num = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError("%s 要是數字：%r" % (label, val)) from exc
    if not math.isfinite(num):
        raise ValueError("%s 要是有限數字：%r" % (label, val))
    return max(lo, min(hi, num))


def normalize_finish(raw):
    """驗證並補齊漫畫組版後處理設定。"""
    base = default_finish()
    if not raw:
        return base
    if not isinstance(raw, dict):
        raise ValueError("finish 要是物件")
    mode = str(raw.get("mode") or "off").strip().lower()
    if mode not in FINISH_MODES:
        raise ValueError("finish.mode 只能是 %s（收到 %r）" % ("、".join(FINISH_MODES), raw.get("mode")))
    tone_style = str(raw.get("tone_style") or base["tone_style"]).strip().lower()
    if tone_style not in TONE_STYLES:
        raise ValueError("finish.tone_style 只能是 %s（收到 %r）" % ("、".join(TONE_STYLES), raw.get("tone_style")))
    black_cut = _clamp_float(raw.get("black_cut"), 0.0, 0.7, base["black_cut"], "black_cut")
    white_cut = _clamp_float(raw.get("white_cut"), 0.3, 1.0, base["white_cut"], "white_cut")
    if white_cut <= black_cut + 0.05:
        white_cut = min(1.0, black_cut + 0.1)
    colors = parse_hex_list(raw.get("colors")) if "colors" in raw else list(base["colors"])
    if mode == "palette" and len(colors) < 2:
        raise ValueError("限定色碼模式至少需要 2 個色碼")
    return {
        "mode": mode,
        "preset": str(raw.get("preset") or "").strip(),
        "tone_style": tone_style,
        "tone_cell": _clamp_float(raw.get("tone_cell"), 2.0, 16.0, base["tone_cell"], "tone_cell"),
        "tone_angle": _clamp_float(raw.get("tone_angle"), 0.0, 90.0, base["tone_angle"], "tone_angle"),
        "black_cut": black_cut,
        "white_cut": white_cut,
        "contrast": _clamp_float(raw.get("contrast"), 0.5, 2.5, base["contrast"], "contrast"),
        "sharpen": _clamp_float(raw.get("sharpen"), 0.0, 3.0, base["sharpen"], "sharpen"),
        "line_strength": _clamp_float(raw.get("line_strength"), 0.0, 3.0, base["line_strength"], "line_strength"),
        "line_crisp": bool(raw.get("line_crisp", base["line_crisp"])),
        "ink_color": parse_hex_color(raw.get("ink_color"), base["ink_color"]),
        "paper_color": parse_hex_color(raw.get("paper_color"), base["paper_color"]),
        "colors": colors or list(base["colors"]),
        "dither": _clamp_float(raw.get("dither"), 0.0, 0.25, base["dither"], "dither"),
        "blend": _clamp_float(raw.get("blend"), 0.0, 1.0, base["blend"], "blend"),
        "sheet_light": _clamp_float(raw.get("sheet_light"), 0.02, 0.9, base["sheet_light"], "sheet_light"),
        "sheet_dark": _clamp_float(raw.get("sheet_dark"), 0.02, 0.95, base["sheet_dark"], "sheet_dark"),
        "gradation": _clamp_float(raw.get("gradation"), 0.0, 1.0, base["gradation"], "gradation"),
        "white_lines": _clamp_float(raw.get("white_lines"), 0.0, 1.0, base["white_lines"], "white_lines"),
        "pen_threshold": _clamp_float(raw.get("pen_threshold"), 0.05, 0.95, base["pen_threshold"], "pen_threshold"),
        "regions": normalize_regions(raw.get("regions")),
        "style": stylize.normalize_style(raw.get("style")),
    }


def load_palettes(path=None):
    """讀取 ``t2c/data/comic_palettes.json``（依 mtime 快取）；使用者改檔立即生效。"""
    target = Path(path) if path else PALETTES_FILE
    if not target.is_file():
        return {}
    mtime = target.stat().st_mtime
    if _PALETTE_CACHE["path"] == str(target) and _PALETTE_CACHE["mtime"] == mtime:
        return dict(_PALETTE_CACHE["data"])
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw_palettes = doc.get("palettes") if isinstance(doc, dict) else None
    if not isinstance(raw_palettes, dict):
        return {}
    out = {}
    for key, item in raw_palettes.items():
        if not isinstance(item, dict):
            continue
        try:
            norm = normalize_finish(item)
        except ValueError:
            continue
        out[str(key)] = {
            **norm,
            "id": str(key),
            "name": str(item.get("name") or key),
            "description": str(item.get("description") or ""),
        }
    _PALETTE_CACHE.update(path=str(target), mtime=mtime, data=out)
    return dict(out)


def _tile_image(tile, w, h):
    """用倍增貼圖把小 tile 鋪滿 (w, h)，純 Pillow C 速度。"""
    cur = tile
    while cur.width < w or cur.height < h:
        nw = min(cur.width * 2, max(w, cur.width))
        nh = min(cur.height * 2, max(h, cur.height))
        nxt = Image.new(cur.mode, (nw, nh))
        nxt.paste(cur, (0, 0))
        if cur.width < nw:
            nxt.paste(cur, (cur.width, 0))
        if cur.height < nh:
            nxt.paste(cur, (0, cur.height))
        if cur.width < nw and cur.height < nh:
            nxt.paste(cur, (cur.width, cur.height))
        cur = nxt
    return cur.crop((0, 0, w, h))


def _make_bayer_img(w, h):
    """4x4 Bayer 門檻圖（L 模式 0..255，對應 (bayer/16 - 0.5)*0.95 + 0.5）。"""
    vals = bytes(max(0, min(255, int(round(((v / 16.0 - 0.5) * 0.95 + 0.5) * 255.0)))) for v in _BAYER4_FLAT)
    tile = Image.frombytes("L", (4, 4), vals)
    return _tile_image(tile, w, h)


def _make_cell_tile(style):
    """建立 32x32 單格網點門檻圖（L 模式 0..255）。
    門檻值越高表示越暗才需要塗墨；當像素亮度 t > thresh 時為紙色（白），否則為墨色（黑）。
    """
    n = _CELL_RES
    buf = bytearray(n * n)
    for y in range(n):
        dv = (y + 0.5) / n - 0.5
        row = y * n
        for x in range(n):
            du = (x + 0.5) / n - 0.5
            if style == "hatch":
                # dist = |du| * 2 in [0, 1]; paper iff dist > 1 - t <=> t > 1 - dist
                dist = abs(du) * 2.0
                thresh = 1.0 - dist
            else:
                # dots: paper iff r^2 > (1 - t) * 0.36 <=> t > 1 - r^2 / 0.36
                r2 = du * du + dv * dv
                thresh = 1.0 - (r2 / 0.36)
            buf[row + x] = max(0, min(255, int(round(thresh * 255.0))))
    return Image.frombytes("L", (n, n), bytes(buf))


def _make_rotated_pattern(w, h, style, cell, angle):
    """將單格網點依 tone_cell 與 tone_angle 旋轉鋪滿 (w, h)。
    利用網點以 _CELL_RES 為週期的特性分塊旋轉貼圖，避免 cell 小、畫布大時
    單張中間圖超過 Pillow 的 DecompressionBombError 上限與記憶體暴漲。
    """
    tile = _make_cell_tile(style)
    rad = math.radians(float(angle))
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    scale = _CELL_RES / max(2.0, float(cell))
    # 控制單塊中間圖邊長在 ~3000 px 以內（< 10 MB），遠低於 Pillow 179M 像素上限
    span_factor = max(1.0, abs(cos_a) + abs(sin_a)) * scale
    chunk = max(64, int(2800.0 / span_factor))
    cw, ch = min(w, chunk), min(h, chunk)
    # 每個 (x, y) 對應到 tile 座標：
    # u = (x * cos_a + y * sin_a) * scale
    # v = (-x * sin_a + y * cos_a) * scale
    corners = [(0, 0), (cw, 0), (0, ch), (cw, ch)]
    us = [(x * cos_a + y * sin_a) * scale for x, y in corners]
    vs = [(-x * sin_a + y * cos_a) * scale for x, y in corners]
    u_min, u_max = math.floor(min(us)), math.ceil(max(us))
    v_min, v_max = math.floor(min(vs)), math.ceil(max(vs))
    # 平移到正數範圍並以 _CELL_RES 為邊界對齊，多留一個週期給分塊偏移 (u0 % _CELL_RES)
    base_u = -math.floor(u_min / _CELL_RES) * _CELL_RES
    base_v = -math.floor(v_min / _CELL_RES) * _CELL_RES
    extra = _CELL_RES if (w <= cw and h <= ch) else (2 * _CELL_RES)
    big_w = max(_CELL_RES, int(u_max + base_u) + extra)
    big_h = max(_CELL_RES, int(v_max + base_v) + extra)
    big = _tile_image(tile, big_w, big_h)

    if w <= cw and h <= ch:
        coeffs = (cos_a * scale, sin_a * scale, base_u, -sin_a * scale, cos_a * scale, base_v)
        return big.transform((w, h), Image.Transform.AFFINE, coeffs, resample=Image.Resampling.BILINEAR)

    out = Image.new("L", (w, h))
    for y0 in range(0, h, ch):
        bh = min(ch, h - y0)
        for x0 in range(0, w, cw):
            bw = min(cw, w - x0)
            rem_u = ((x0 * cos_a + y0 * sin_a) * scale) % _CELL_RES
            rem_v = ((-x0 * sin_a + y0 * cos_a) * scale) % _CELL_RES
            coeffs = (
                cos_a * scale, sin_a * scale, base_u + rem_u,
                -sin_a * scale, cos_a * scale, base_v + rem_v,
            )
            block = big.transform((bw, bh), Image.Transform.AFFINE, coeffs, resample=Image.Resampling.BILINEAR)
            out.paste(block, (x0, y0))
    return out


def _extract_lineart_mask(lum, strength=1.0, crisp=False):
    """用局部暗度對比（DoG）偵測細墨線，回傳 L 遮罩（0＝背景、255＝細墨線），避免純白門檻吃掉細五官線條。
    strength：偵測與壓黑強度（1.0＝預設；>1.0 對彩圖轉黑白的細線更敏感）；
    crisp：True 時二值化為硬邊墨線，去除邊緣灰暈。
    """
    strength = max(0.05, float(strength))
    local_bg = lum.filter(ImageFilter.GaussianBlur(radius=2.2))
    diff = ImageChops.subtract(local_bg, lum)
    lo = max(0.01, 0.045 / strength)
    span = max(0.03, 0.14 / strength)
    if crisp:
        thr = lo + span * 0.5
        lut = [255 if (i / 255.0) >= thr else 0 for i in range(256)]
    else:
        lut = [
            max(0, min(255, int(round(((i / 255.0) - lo) / span * 255.0))))
            for i in range(256)
        ]
    return diff.point(lut)


def _sheet_scale(size):
    return max(0.35, size[0] / 1024.0)


def _odd(n):
    n = max(3, int(round(n)))
    return n if n % 2 else n + 1


def _sheet_value(lum, ink, k):
    """讀明暗時把線條遮掉：線條像素用周圍較亮的值補上（不會在線旁留暗暈），原圖已有的網點與細灰順便平均掉，
    再用中值濾波保邊壓平。"""
    v = lum
    for _ in range(3):                                   # 線條由外往內用鄰近的亮值填掉
        v = Image.composite(v.filter(ImageFilter.MaxFilter(_odd(3 * k))), lum, ink)
        lum = v
    v = v.filter(ImageFilter.GaussianBlur(2.5 * k))
    for _ in range(2):
        v = v.filter(ImageFilter.MedianFilter(_odd(5 * k)))
    return v


def _sheet_levels(value, white, black, k):
    """明暗 → 四階（0 紙白、1 淺網、2 深網、3 實黑），小碎塊用多數決併進周圍。回傳 L 圖（值 0..3）。"""
    split = (white + black) / 2.0
    w_t, s_t, b_t = int(white * 255), int(split * 255), int(black * 255)
    lut = [0 if i >= w_t else 1 if i >= s_t else 2 if i >= b_t else 3 for i in range(256)]
    level = value.point(lut)
    w, h = level.size
    small = level.resize((max(1, w // 2), max(1, h // 2)), Image.NEAREST)
    for _ in range(2):                                   # 半尺寸做多數決，速度快、碎塊併得乾淨
        small = small.filter(ImageFilter.ModeFilter(_odd(5 * k)))
    return small.resize((w, h), Image.NEAREST).filter(ImageFilter.ModeFilter(3))


def _sheet_ramp(value, k):
    """原圖是大範圍平滑漸層（不是銳利邊界、也不是細碎紋理）的地方：L 遮罩 0..255。

    在很模糊的明暗上看坡度：坡度小但穩定＝漸層（例如陰影慢慢變暗）；陡的是色塊邊界，交給四階處理。"""
    vs = value.filter(ImageFilter.GaussianBlur(6 * k))
    step = max(3, int(round(4 * k)))
    gx = ImageChops.difference(vs, ImageChops.offset(vs, step, 0))
    gy = ImageChops.difference(vs, ImageChops.offset(vs, 0, step))
    grad = ImageChops.lighter(gx, gy)
    band = grad.point([0 if i < 2 else 255 if i <= 8 else max(0, 255 - (i - 8) * 50) for i in range(256)])
    band = band.filter(ImageFilter.MinFilter(_odd(7 * k)))          # 要連成一大片才算漸層
    return band.filter(ImageFilter.GaussianBlur(5 * k))


def _apply_sheet(rgb_img, spec, lighten=0.0, lines_only=False, solid=False):
    """網點紙（四階）。和 _apply_screentone 一樣回傳 RGB（墨色／紙色）。"""
    w, h = rgb_img.size
    k = _sheet_scale((w, h))
    lum = rgb_img.convert("L")
    sharpen = float(spec.get("sharpen", 0.0))
    if sharpen > 0.0:
        lum = lum.filter(ImageFilter.UnsharpMask(radius=1.4, percent=int(round(sharpen * 120.0)), threshold=2))
    contrast = float(spec.get("contrast", 1.0))
    if abs(contrast - 1.0) > 1e-3:
        lum = lum.point([max(0, min(255, int(round(((i / 255.0 - 0.5) * contrast + 0.5) * 255.0)))) for i in range(256)])
    black = float(spec["black_cut"])
    white = float(spec["white_cut"])
    # 線條（細墨線）與實黑：實黑用稍微模糊後的亮度判斷，雜點不會變成黑塊
    lines = _extract_lineart_mask(lum, strength=max(0.3, float(spec.get("line_strength", 1.0))), crisp=True)
    lines = lines.filter(ImageFilter.MedianFilter(3))                 # 孤立雜點（原圖的網點）去掉
    b_thr = int(round(black * 255.0))
    solid_ink = lum.filter(ImageFilter.GaussianBlur(1.5 * k)).point(lambda v: 255 if v <= b_thr else 0)
    pen = spec.get("_pen")
    if pen is not None:
        pen = pen.convert("L")
        if pen.size != (w, h):
            pen = pen.resize((w, h), Image.BILINEAR)
        p_thr = int(round(float(spec.get("pen_threshold", 0.3)) * 255))
        lines = ImageChops.lighter(lines, pen.point(lambda v: 255 if v > p_thr else 0))
    ink = ImageChops.lighter(lines, solid_ink)

    value = _sheet_value(lum, ink, k)
    if lighten > 0.0:
        kk = float(lighten)
        value = value.point(lambda v: int(round(v + (255 - v) * kk)))
    level = _sheet_levels(value, white, black, k)

    if solid:
        page = Image.new("L", (w, h), 255)               # 255＝墨
        page = ImageChops.multiply(page, value.point(lambda v: 0 if v >= int(white * 255) else 255))
    elif lines_only:
        page = level.point(lambda v: 255 if v == 3 else 0)
    else:
        light, dark = float(spec["sheet_light"]), float(spec["sheet_dark"])
        # 每一階的網點覆蓋率 → 給網點圖案比較用的「亮度」（越亮點越小）
        cover = level.point([int(round(255 * (1 - c))) for c in (0.0, light, dark, 1.0)] + [255] * 252)
        grad = float(spec.get("gradation", 0.0))
        if grad > 0.0:
            span = max(1, int(white * 255) - int(black * 255))
            cont = value.point(lambda v: max(0, min(255, int(round((v - black * 255) / span * 255)))))
            ramp = _sheet_ramp(value, k).point(lambda v: int(v * grad))
            ramp = ImageChops.multiply(ramp, level.point(lambda v: 255 if v in (1, 2) else 0))   # 只在網點區
            cover = Image.composite(cont, cover, ramp)
        pattern = _make_rotated_pattern(w, h, "dots", spec["tone_cell"], spec["tone_angle"])
        paper = ImageChops.subtract(cover, pattern).point(lambda v: 255 if v > 0 else 0)
        page = ImageChops.invert(paper)
        page = ImageChops.lighter(page, level.point(lambda v: 255 if v == 3 else 0))
    page = ImageChops.lighter(page, ink)

    wl = float(spec.get("white_lines", 0.0))
    if wl > 0.0 and not lines_only:
        # 實黑裡看不見的黑線：主要的摺痕、接縫挖成細白線；實黑區先縮一圈，外輪廓保持黑
        beta = level.point(lambda v: 255 if v == 3 else 0).filter(ImageFilter.MinFilter(_odd(3 * k)))
        dark_lum = lum.point(lambda v: min(255, v * 4))                 # 把暗部拉開才看得到摺痕
        cuts = _extract_lineart_mask(dark_lum, strength=0.6 + 1.6 * wl, crisp=True)
        if pen is not None:
            cuts = pen.point(lambda v: 255 if v > int((1 - wl) * 255) else 0)
        cuts = cuts.filter(ImageFilter.MedianFilter(3)).filter(ImageFilter.MinFilter(3) if k >= 1.6 else ImageFilter.MedianFilter(3))
        cuts = ImageChops.multiply(cuts, beta)
        page = ImageChops.subtract(page, cuts)

    ink_img = Image.new("RGB", (w, h), hex_to_rgb(spec["ink_color"]))
    paper_img = Image.new("RGB", (w, h), hex_to_rgb(spec["paper_color"]))
    return Image.composite(ink_img, paper_img, page)


def _apply_screentone(rgb_img, spec, lighten=0.0, lines_only=False, solid=False):
    """lighten：把中間調往白推（0..0.9，網點變稀）；lines_only：不上網點，只留線稿與實黑；
    solid：整區塗墨，只留高光（亮過白切的地方）。"""
    if spec["tone_style"] == "sheet":
        return _apply_sheet(rgb_img, spec, lighten=lighten, lines_only=lines_only, solid=solid)
    w, h = rgb_img.size
    lum = rgb_img.convert("L")
    sharpen = float(spec.get("sharpen", 0.0))
    if sharpen > 0.0:
        lum = lum.filter(ImageFilter.UnsharpMask(radius=1.4, percent=int(round(sharpen * 120.0)), threshold=2))
    contrast = float(spec.get("contrast", 1.0))
    if abs(contrast - 1.0) > 1e-3:
        c_lut = [
            max(0, min(255, int(round(((i / 255.0 - 0.5) * contrast + 0.5) * 255.0))))
            for i in range(256)
        ]
        lum = lum.point(c_lut)
    ink = hex_to_rgb(spec["ink_color"])
    paper = hex_to_rgb(spec["paper_color"])
    black_cut = float(spec["black_cut"])
    white_cut = float(spec["white_cut"])
    span = max(0.05, white_cut - black_cut)
    style = spec["tone_style"]

    # 中間灰階正規化到 0..255（0＝最暗、255＝最亮）
    t_lut = [
        max(0, min(255, int(round(((i / 255.0) - black_cut) / span * 255.0))))
        for i in range(256)
    ]
    t_img = lum.point(t_lut)
    if lighten > 0.0:
        k = float(lighten)
        t_img = t_img.point(lambda v: int(round(v + (255 - v) * k)))
    if solid:
        mask = Image.new("L", (w, h), 0)                 # 全部當墨色；高光在下面留白
    elif lines_only:
        mask = Image.new("L", (w, h), 255)               # 全部當紙色；實黑與線稿在下面壓回
    elif style == "flat":
        mask = t_img
    elif style == "crosshatch":
        # 交叉排線（借鏡 aibrushmanga）：亮灰單向排線、暗灰加上垂直 90° 第二層交叉排線
        p1 = _make_rotated_pattern(w, h, "hatch", spec["tone_cell"], spec["tone_angle"])
        p2 = _make_rotated_pattern(w, h, "hatch", spec["tone_cell"], (float(spec["tone_angle"]) + 90.0) % 180.0)
        m1 = ImageChops.subtract(t_img, p1).point(lambda v: 255 if v > 0 else 0)
        # 第二層只在暗部（t < 0.55）出現，亮度映射到 [0, 0.55] -> [0, 255]
        t_dark = t_img.point(lambda v: max(0, min(255, int(round(v / 0.55)))))
        m2 = ImageChops.subtract(t_dark, p2).point(lambda v: 255 if v > 0 else 0)
        mask = ImageChops.darker(m1, m2)
    else:
        if style == "bayer":
            pattern = _make_bayer_img(w, h)
        else:
            pattern = _make_rotated_pattern(w, h, style, spec["tone_cell"], spec["tone_angle"])
        # t > pattern => 255（紙色），否則 0（墨色）
        diff = ImageChops.subtract(t_img, pattern)
        mask = diff.point(lambda v: 255 if v > 0 else 0)

    # 實黑與純白保護區
    b_thr = int(round(black_cut * 255.0))
    w_thr = int(round(white_cut * 255.0))
    not_black = lum.point(lambda v: 0 if v <= b_thr else 255)
    is_white = lum.point(lambda v: 255 if v >= w_thr else 0)
    mask = ImageChops.darker(mask, not_black)
    mask = ImageChops.lighter(mask, is_white)

    # 細墨線局部保護：壓回最上層（不被純白門檻吃掉，也不被網點打碎）
    line_strength = float(spec.get("line_strength", 1.0))
    if style != "bayer" and line_strength > 0.0:
        line_ink = _extract_lineart_mask(lum, strength=line_strength, crisp=bool(spec.get("line_crisp", False)))
        keep_paper = ImageChops.invert(line_ink)
        mask = ImageChops.multiply(mask, keep_paper)

    ink_img = Image.new("RGB", (w, h), ink)
    paper_img = Image.new("RGB", (w, h), paper)
    return Image.composite(paper_img, ink_img, mask)


def _apply_palette(rgb_img, spec):
    w, h = rgb_img.size
    c_img = rgb_img
    dither = float(spec["dither"])
    if dither > 0.0:
        # 加上 Bayer 4x4 有號微抖動：offset in [-dither*0.5, +dither*0.5]
        # 拆成正值 add 與負值 sub（ImageChops.add / subtract 皆自動 clamp 0..255）
        pos_vals = bytes(max(0, min(255, int(round(max(0.0, (v / 16.0 - 0.5) * dither) * 255.0)))) for v in _BAYER4_FLAT)
        neg_vals = bytes(max(0, min(255, int(round(max(0.0, -(v / 16.0 - 0.5) * dither) * 255.0)))) for v in _BAYER4_FLAT)
        pos_tile = _tile_image(Image.frombytes("L", (4, 4), pos_vals), w, h)
        neg_tile = _tile_image(Image.frombytes("L", (4, 4), neg_vals), w, h)
        pos_rgb = Image.merge("RGB", (pos_tile, pos_tile, pos_tile))
        neg_rgb = Image.merge("RGB", (neg_tile, neg_tile, neg_tile))
        c_img = ImageChops.subtract(ImageChops.add(c_img, pos_rgb), neg_rgb)

    colors = [hex_to_rgb(code) for code in spec["colors"]]
    pal_img = Image.new("P", (1, 1))
    flat_pal = []
    for r, g, b in colors:
        flat_pal.extend((r, g, b))
    # 補滿 256 色（重複最後一個顏色，確保輸出只含 colors 裡的色碼）
    last = colors[-1]
    while len(flat_pal) < 256 * 3:
        flat_pal.extend(last)
    pal_img.putpalette(flat_pal)
    return c_img.quantize(palette=pal_img, dither=Image.Dither.NONE).convert("RGB")


def _region_tone(rgb_img, spec, region):
    sub = dict(spec)
    if region["tone"] == "custom":
        sub.update(tone_style=region["tone_style"], tone_cell=region["tone_cell"], tone_angle=region["tone_angle"])
    return _apply_screentone(rgb_img, sub, lighten=region["lighten"],
                             lines_only=region["tone"] == "lines", solid=region["tone"] == "solid")


def _hard_mask(person, size, grow=True):
    """遮罩 → 純黑白；grow 時往外擴 1–2 像素：輪廓線旁不會冒出背景網點的鋸齒。"""
    m = person.convert("L")
    if m.size != size:
        m = m.resize(size, Image.BILINEAR)
    m = m.point(lambda v: 255 if v >= 128 else 0)
    if not grow:
        return m
    return m.filter(ImageFilter.MaxFilter(3 if max(size) < 1600 else 5))


def _label_mask(parts, label, size):
    p = parts.convert("L")
    if p.size != size:
        p = p.resize(size, Image.NEAREST)
    return p.point(lambda v: 255 if v == label else 0)


def apply_regions(rgb_img, spec, person, depth=None, parts=None):
    """分區上網點：背景 →（遠景）→ 人物 →（皮膚／頭髮／衣服）依序疊上。同樣設定的區只算一次。"""
    reg = spec["regions"]
    size = rgb_img.size
    cache = {}

    def tone(name):
        r = reg[name]
        key = json.dumps(r, sort_keys=True)
        if key not in cache:
            cache[key] = _region_tone(rgb_img, spec, r)
        return cache[key]

    person_m = _hard_mask(person, size)
    result = tone("background")
    if reg.get("use_depth") and depth is not None:
        d = depth.convert("L")
        if d.size != size:
            d = d.resize(size, Image.BILINEAR)
        cut = int(round(float(reg["depth_split"]) * 255))
        far = d.point(lambda v: 255 if v < cut else 0)
        far = ImageChops.subtract(far, person_m)            # 人物永遠不算遠景
        result = Image.composite(tone("far"), result, far)
    result = Image.composite(tone("person"), result, person_m)
    if reg.get("use_parts") and parts is not None:
        inside = _hard_mask(person, size, grow=False)
        for name, label in PART_INDEX.items():
            lm = ImageChops.multiply(_label_mask(parts, label, size), inside)
            if lm.getbbox():
                result = Image.composite(tone(name), result, lm)
    return result


def apply_finish(image, raw_spec, person=None, depth=None, parts=None, pen=None):
    """把限定色碼或漫畫網點套到單張圖上；``mode == 'off'`` 時原樣回傳。

    person／depth／parts：這張圖的遮罩（已經和 image 對齊；見 t2c/regions.py）。網點模式且開了分區時，
    各區用 finish.regions 的設定；沒給人物遮罩就整張用主設定。
    pen：外部線稿（白線黑底，例如 Manga Lineart），只有網點紙（四階）會用：比 pen_threshold 強的線畫在最上層。"""
    spec = normalize_finish(raw_spec)
    if pen is not None:
        spec["_pen"] = pen
    style = spec["style"]
    toning = spec["mode"] != "off" and float(spec["blend"]) > 0.0
    if not toning and not stylize.active(style):
        return image
    orig_mode = image.mode
    source = image.convert("RGB")
    rgb_img = stylize.apply_filter(source, style)            # 畫風濾鏡（網點之前）
    if not toning:
        result = rgb_img
    else:
        blend = float(spec["blend"])
        if spec["mode"] == "screentone" and person is not None and regions_active(spec):
            result = apply_regions(rgb_img, spec, person, depth=depth, parts=parts)
        else:
            result = _apply_screentone(rgb_img, spec) if spec["mode"] == "screentone" else _apply_palette(rgb_img, spec)
        if blend < 1.0:
            result = Image.blend(rgb_img, result, blend)
    result = stylize.apply_outline(result.convert("RGB"), source, style)   # 描邊（網點之後）
    result = stylize.apply_paper(result, style)                            # 紙材（最後）
    return result.convert(orig_mode) if orig_mode in ("L", "RGBA") else result
