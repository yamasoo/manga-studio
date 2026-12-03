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

PALETTES_FILE = Path(__file__).resolve().parent / "data" / "comic_palettes.json"

FINISH_MODES = ("off", "screentone", "palette")
TONE_STYLES = ("dots", "hatch", "crosshatch", "bayer", "flat")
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
    }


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


def _apply_screentone(rgb_img, spec):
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

    if style == "flat":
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


def apply_finish(image, raw_spec):
    """把限定色碼或漫畫網點套到單張圖上；``mode == 'off'`` 時原樣回傳。"""
    spec = normalize_finish(raw_spec)
    if spec["mode"] == "off":
        return image
    blend = float(spec["blend"])
    if blend <= 0.0:
        return image
    orig_mode = image.mode
    rgb_img = image.convert("RGB")
    result = _apply_screentone(rgb_img, spec) if spec["mode"] == "screentone" else _apply_palette(rgb_img, spec)
    if blend < 1.0:
        result = Image.blend(rgb_img, result, blend)
    return result.convert(orig_mode) if orig_mode in ("L", "RGBA") else result
