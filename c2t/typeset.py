"""漫畫嵌字引擎（純標準函式庫＋Pillow）：自動取色擦原字、繁中直／橫排排版、框內自適應字級。

參考 text2comics/t2c/letter.py 的直排標點、斷欄禁則與字型搜尋，針對「已繪製漫畫的譯文嵌字」設計：
- 每個 item 使用 0–1000 正規化 bbox [ymin, xmin, ymax, xmax] 定位。
- 對話／內心框預設橢圓塗底色、旁白預設矩形塗底色、狀聲詞／告示預設外框描邊（不破壞原畫）。
- 原圖唯讀不動，嵌字成品輸出為獨立 PNG 或記憶體位元組。
"""
import glob
import math
import os
import re
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIRS = [
    "C:/Windows/Fonts",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft/Windows/Fonts") if os.environ.get("LOCALAPPDATA") else "",
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    os.path.expanduser("~/.fonts"),
    os.path.expanduser("~/.local/share/fonts"),
    "/Library/Fonts",
    "/System/Library/Fonts",
    os.path.expanduser("~/Library/Fonts"),
]

FONT_PATTERNS = {
    "dialogue": [
        "NotoSansCJK-Medium.ttc", "NotoSansCJKtc-Medium.otf", "NotoSansTC-Medium.*",
        "NotoSansCJK-Regular.ttc", "NotoSansCJKtc-Regular.otf", "NotoSansTC-Regular.*",
        "SourceHanSansTC-Medium.*", "SourceHanSansTC-Regular.*", "msjh.ttc",
    ],
    "narration": [
        "NotoSerifCJK-Medium.ttc", "NotoSerifCJK-Regular.ttc", "NotoSerifTC-Medium.*",
        "SourceHanSerifTC-Medium.*", "mingliu.ttc", "msjh.ttc",
    ],
    "sfx": [
        "NotoSansCJK-Black.ttc", "NotoSansCJK-Bold.ttc", "NotoSansTC-Black.*",
        "SourceHanSansTC-Heavy.*", "msjhbd.ttc", "kaiu.ttf", "msjh.ttc",
    ],
    "sans": [
        "NotoSansCJK-Medium.ttc", "NotoSansTC-Medium.*", "msjh.ttc",
    ],
    "bold": [
        "NotoSansCJK-Black.ttc", "NotoSansCJK-Bold.ttc", "NotoSansTC-Bold.*", "msjhbd.ttc", "msyhbd.ttc",
    ],
    "serif": [
        "NotoSerifCJK-Medium.ttc", "NotoSerifTC-Medium.*", "mingliu.ttc", "simsun.ttc",
    ],
    "kai": [
        "kaiu.ttf", "DFKai-SB*", "TW-Kai*", "Kaiti*", "simkai.ttf",
    ],
    "light": [
        "msjhl.ttc", "NotoSansCJK-Light.ttc", "NotoSansTC-Light.*",
    ],
}

FONT_PRESETS = [
    ("auto", "字體：依種類自動"),
    ("sans", "黑體（正黑／思源黑體）"),
    ("bold", "粗黑體（喊叫／狀聲詞）"),
    ("kai", "標楷體（手寫／狀聲詞／古風）"),
    ("serif", "明體／宋體（旁白／內心）"),
    ("light", "細黑體（輕聲／旁註）"),
]

FALLBACK_FONT_PATTERNS = [
    "seguisym.ttf",
    "msjh.ttc",
    "mingliu.ttc",
    "msyh.ttc",
    "NotoSansSymbols2-Regular.*",
    "NotoSansSymbols-Regular.*",
    "Symbola.*",
    "arial.ttf",
]

TC_FACE = re.compile(r"\bTC\b|Traditional|JhengHei|正黑|MingLiU|明", re.I)

# 常見易缺字符號正規化（例如 U+22EF ⋯ 在部分系統字型會變方框，換成標準 …）
CHAR_NORMALIZE = str.maketrans({
    "⋯": "…",
    "〜": "～",
    "―": "—",
    "‐": "-",
    "‑": "-",
    "‧": "・",
    "･": "・",
})

HALF_TO_FULL = {"!": "！", "?": "？", ",": "，", ";": "；", ":": "："}
TCY_PAIRS = {"!!", "?!", "!?", "??", "！！", "？！", "！？", "？？"}
CENTER_PUNCT = set("，。、！？；：")
ROTATE = set("—–…‥⋯～~（）()「」『』【】《》〈〉〔〕—")
RUNS = set("—…⋯～")
NO_START = set("，。、！？；：」』）)】》〉…‥⋯—～")
NO_END = set("「『（(【《〈")
BREAK_AFTER = set("，。、！？；：…‥⋯—」』）")
ASCII_RUN = re.compile(r"[A-Za-z0-9!?.,:;+-]+")

_FONT_SPEC_CACHE = {}
_FONT_OBJ_CACHE = {}
_FALLBACK_SPECS = None
_NOTDEF_SIG = {}
_GLYPH_HAS_CACHE = {}


class TypesetError(Exception):
    pass


def _ttc_index(path):
    for idx in range(32):
        try:
            name = " ".join(ImageFont.truetype(path, 16, index=idx).getname())
        except OSError:
            break
        if TC_FACE.search(name):
            return idx
    return 0


def find_font_spec(role="dialogue"):
    if role in _FONT_SPEC_CACHE:
        return _FONT_SPEC_CACHE[role]
    patterns = FONT_PATTERNS.get(role) or FONT_PATTERNS["dialogue"]
    for pat in patterns:
        for folder in FONT_DIRS:
            if not folder or not os.path.isdir(folder):
                continue
            hits = sorted(glob.glob(os.path.join(folder, "**", pat), recursive=True))
            if hits:
                path = hits[0]
                idx = _ttc_index(path) if path.lower().endswith(".ttc") else 0
                _FONT_SPEC_CACHE[role] = (path, idx)
                return _FONT_SPEC_CACHE[role]
    _FONT_SPEC_CACHE[role] = None
    return None


def available_fonts():
    """回傳前端可選字體清單（包含預設角色與本機實際找到的字型檔名）。"""
    out = [{"id": "auto", "label": "字體：依種類自動"}]
    for key, label in FONT_PRESETS[1:]:
        spec = find_font_spec(key)
        if spec:
            out.append({"id": key, "label": label, "file": Path(spec[0]).name})
    return out


def load_font(role, size):
    size = max(8, int(round(size)))
    spec = find_font_spec(role)
    if not spec:
        return ImageFont.load_default()
    return _load_font_by_spec(spec, size)


def _load_font_by_spec(spec, size):
    size = max(8, int(round(size)))
    key = (spec[0], spec[1], size)
    if key not in _FONT_OBJ_CACHE:
        try:
            _FONT_OBJ_CACHE[key] = ImageFont.truetype(spec[0], size, index=spec[1])
        except OSError:
            return ImageFont.load_default()
    return _FONT_OBJ_CACHE[key]


def _fallback_specs():
    global _FALLBACK_SPECS
    if _FALLBACK_SPECS is not None:
        return _FALLBACK_SPECS
    found, seen = [], set()
    for pat in FALLBACK_FONT_PATTERNS:
        for folder in FONT_DIRS:
            if not folder or not os.path.isdir(folder):
                continue
            for hit in sorted(glob.glob(os.path.join(folder, "**", pat), recursive=True)):
                low = hit.lower()
                if low in seen:
                    continue
                seen.add(low)
                idx = _ttc_index(hit) if low.endswith(".ttc") else 0
                found.append((hit, idx))
                break
    _FALLBACK_SPECS = found
    return found


def _font_has_char(font, ch):
    """檢測字型是否具備該字元（透過比對 .notdef 豆腐框與字元 mask）。"""
    if not ch or ch.isspace() or not isinstance(font, ImageFont.FreeTypeFont):
        return True
    fkey = (getattr(font, "path", ""), getattr(font, "index", 0), getattr(font, "size", 0))
    ckey = (fkey, ch)
    if ckey in _GLYPH_HAS_CACHE:
        return _GLYPH_HAS_CACHE[ckey]
    if fkey not in _NOTDEF_SIG:
        try:
            m0 = font.getmask("\uffff")
            _NOTDEF_SIG[fkey] = (m0.size, bytes(m0))
        except Exception:
            _NOTDEF_SIG[fkey] = None
    try:
        m = font.getmask(ch)
        has = bool(m.size[0] and m.size[1]) and ((m.size, bytes(m)) != _NOTDEF_SIG[fkey])
    except Exception:
        has = False
    _GLYPH_HAS_CACHE[ckey] = has
    return has


def pick_font_for_text(role, size, text):
    """優先用主字型；若有特殊符號缺字，自動切換到支援該符號的備援字型（避免方框）。"""
    primary = load_font(role, size)
    chars = [c for c in str(text or "") if not c.isspace()]
    if not chars or all(_font_has_char(primary, c) for c in chars):
        return primary
    for spec in _fallback_specs():
        fb = _load_font_by_spec(spec, size)
        if all(_font_has_char(fb, c) for c in chars):
            return fb
    return primary


# ---- 直排／橫排繁中排版（參考 t2c/letter.py） -------------------------------------------

def _is_cjk(ch):
    return bool(ch) and ord(ch) >= 0x2E80


def _neighbors(chars, i):
    left = next((c for c in reversed(chars[:i]) if not c.isspace()), "")
    right = next((c for c in chars[i + 1:] if not c.isspace()), "")
    return left, right


def vertical_punct(text):
    chars = list(str(text or "").replace("“", "「").replace("”", "」"))
    for i, ch in enumerate(chars):
        if ch in HALF_TO_FULL:
            left, right = _neighbors(chars, i)
            if _is_cjk(left) or (not left and _is_cjk(right)):
                chars[i] = HALF_TO_FULL[ch]
    quotes = [i for i, ch in enumerate(chars) if ch == '"']
    if quotes:
        stripped = "".join(chars).strip()
        closing_first = len(quotes) % 2 == 1 and not stripped.startswith('"') and stripped.endswith('"')
        for n, i in enumerate(quotes):
            opening = (n % 2 == 1) if closing_first else (n % 2 == 0)
            chars[i] = "「" if opening else "」"
    return "".join(chars)


def tokenize(text, vertical=True):
    text = str(text or "").replace("\r\n", "\n").translate(CHAR_NORMALIZE).strip()
    if vertical:
        text = vertical_punct(text)
    units, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\n":
            units.append(["br", "", 0])
            i += 1
            continue
        if not vertical:
            units.append(["c", ch, 0.55 if ord(ch) < 0x2E80 else 1.0])
            i += 1
            continue
        pair = text[i:i + 2]
        if pair in TCY_PAIRS:
            units.append(["t", pair, 1.0])
            i += 2
            continue
        if ch in RUNS:
            j = i
            while j < len(text) and text[j] == ch and (j - i) < 4:
                j += 1
            units.append(["r", text[i:j], float(j - i)])
            i = j
            continue
        m = ASCII_RUN.match(text, i)
        if m and ord(ch) < 0x80:
            run = m.group(0)[:16]
            if len(run) <= 2 and (run.isdigit() or run in TCY_PAIRS or run in ("!", "?")):
                units.append(["t", run, 1.0])
            else:
                units.append(["r", run, float(max(1, math.ceil(len(run) * 0.55)))])
            i += len(run)
            continue
        if ch in CENTER_PUNCT:
            units.append(["p", ch, 1.0])
        elif ch in ROTATE:
            units.append(["r", ch, 1.0])
        else:
            units.append(["c", ch, 1.0])
        i += 1
    return units


def _span(line):
    return sum(u[2] for u in line)


def _soft_carry(line, limit):
    slack = max(1, int(limit // 3))
    moved = 0.0
    for k in range(len(line) - 1, 0, -1):
        if line[k - 1][1][-1:] in BREAK_AFTER and line[k - 1][0] != "t" and line[k][1][:1] not in NO_START:
            return line[k:] if moved + line[k][2] <= slack else []
        moved += line[k][2]
        if moved > slack:
            break
    return []


def break_lines(units, limit):
    limit = max(1, int(limit))
    lines, used = [[]], 0.0
    for unit in units:
        if unit[0] == "br":
            lines.append([])
            used = 0.0
            continue
        span = unit[2]
        if used + span > limit and lines[-1]:
            head = unit[1][:1]
            if head in NO_START and span <= 1.0 and used + span <= limit + 1.0:
                lines[-1].append(unit)
                used += span
                continue
            carry = [] if head in NO_START else _soft_carry(lines[-1], limit)
            if carry:
                del lines[-1][len(lines[-1]) - len(carry):]
            while len(lines[-1]) > 1 and lines[-1][-1][1][-1:] in NO_END:
                carry.insert(0, lines[-1].pop())
            if not carry and head in NO_START:
                while len(lines[-1]) > 1:
                    carry.insert(0, lines[-1].pop())
                    if carry[0][1][:1] not in NO_START:
                        break
                if carry and carry[0][1][:1] in NO_START:
                    lines[-1].extend(carry)
                    lines[-1].append(unit)
                    used += _span(carry) + span
                    continue
            lines.append(carry)
            used = _span(carry)
        lines[-1].append(unit)
        used += span
    return [line for line in lines if line] or [[]]


def block_size(lines, cell, vertical=True):
    if vertical:
        cols = len(lines)
        w = cols * cell + max(0, cols - 1) * 0.16 * cell
        h = max((_span(l) for l in lines), default=1.0) * cell
        return w, h
    rows = len(lines)
    w = max((_span(l) for l in lines), default=1.0) * cell
    h = rows * cell + max(0, rows - 1) * 0.24 * cell
    return w, h


def fit_text_in_box(text, box_w, box_h, vertical=True, scale=1.0, fill_ratio=0.90):
    """在指定寬高的方框內自動計算最適字級與斷行。回傳 (cell, lines)。"""
    units = tokenize(text, vertical=vertical)
    if not units:
        return 14.0, [[]]
    usable_w = max(12.0, box_w * float(fill_ratio))
    usable_h = max(12.0, box_h * float(fill_ratio))
    total_units = max(1.0, sum(u[2] for u in units if u[0] != "br"))

    # 以面積估算起始字級，再逐步縮小直到完整塞進框內
    approx = math.sqrt((usable_w * usable_h) / (total_units * 1.15))
    max_cell = max(12.0, min(usable_w, usable_h, approx * 1.45, 72.0))
    min_cell = 9.0

    best = None
    steps = 24
    for s in range(steps + 1):
        cell = max_cell - (max_cell - min_cell) * (s / steps)
        limit = max(1, int((usable_h if vertical else usable_w) / max(cell, 1.0)))
        lines = break_lines(units, limit)
        tw, th = block_size(lines, cell, vertical=vertical)
        if tw <= usable_w and th <= usable_h:
            best = (cell, lines)
            break
    if best is None:
        cell = min_cell
        limit = max(1, int((usable_h if vertical else usable_w) / cell))
        best = (cell, break_lines(units, limit))

    final_cell = max(8.0, min(88.0, best[0] * float(scale or 1.0)))
    if abs(scale - 1.0) > 1e-3:
        limit = max(1, int((usable_h if vertical else usable_w) / final_cell))
        lines = break_lines(units, limit)
        return final_cell, lines
    return final_cell, best[1]


# ---- 底色取樣與擦字 ----------------------------------------------------------------------

def sample_bg_color(img, box_px):
    """取樣文字框邊緣像素的中位數顏色，避免被黑字干擾。"""
    x0, y0, x1, y1 = box_px
    w, h = img.size
    x0, y0 = max(0, min(w - 1, x0)), max(0, min(h - 1, y0))
    x1, y1 = max(x0 + 1, min(w, x1)), max(y0 + 1, min(h, y1))
    samples = []
    step_x = max(1, (x1 - x0) // 16)
    step_y = max(1, (y1 - y0) // 16)
    for x in range(x0, x1, step_x):
        samples.append(img.getpixel((x, y0)))
        samples.append(img.getpixel((x, max(y0, y1 - 1))))
    for y in range(y0, y1, step_y):
        samples.append(img.getpixel((x0, y)))
        samples.append(img.getpixel((max(x0, x1 - 1), y)))
    if not samples:
        return (255, 255, 255)
    # 偏白或偏黑時取較亮半部的中位數（對話框內多數為白底＋少數黑字）
    lums = sorted(((0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2], c) for c in samples), key=lambda t: t[0])
    # 取第 65 百分位：白底對話框即使邊緣碰到一點黑字也會穩定回到白色，黑底框則仍是黑色
    pick = lums[min(len(lums) - 1, int(len(lums) * 0.65))][1]
    return (int(pick[0]), int(pick[1]), int(pick[2]))


def _is_dark(rgb):
    return (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) < 120


def _default_bg_mode(kind):
    if kind == "mask":
        return "white_ellipse"
    if kind in ("speech", "thought"):
        return "ellipse"
    if kind == "narration":
        return "rect"
    return "outline"


def _draw_bg_shape(draw, box_px, bg_mode, bg_rgb):
    """在指定畫布與框內繪製底色遮罩或帶框對話框。"""
    x0, y0, x1, y1 = box_px
    bw, bh = max(1, x1 - x0), max(1, y1 - y0)
    border_w = max(2, min(5, int(round(min(bw, bh) * 0.025))))
    if bg_mode in ("ellipse", "white_ellipse"):
        px = max(2, int(round(bw * 0.04)))
        py = max(2, int(round(bh * 0.04)))
        draw.ellipse((x0 - px, y0 - py, x1 + px, y1 + py), fill=(*bg_rgb, 255))
    elif bg_mode in ("rect", "white_rect"):
        r = max(2, min(10, int(min(bw, bh) * 0.08)))
        draw.rounded_rectangle((x0, y0, x1, y1), radius=r, fill=(*bg_rgb, 255))
    elif bg_mode == "bubble":
        draw.ellipse((x0, y0, x1, y1), fill=(255, 255, 255, 255), outline=(18, 18, 18, 255), width=border_w)
    elif bg_mode == "box":
        draw.rectangle((x0, y0, x1, y1), fill=(255, 255, 255, 255), outline=(18, 18, 18, 255), width=border_w)


def _composite_clipped(base, layer, left, top):
    """將 RGBA layer 貼到 base 的 (left, top)，自動處理超出邊界的裁切。"""
    bw, bh = base.size
    lw, lh = layer.size
    src_x0 = max(0, -left)
    src_y0 = max(0, -top)
    src_x1 = min(lw, bw - left)
    src_y1 = min(lh, bh - top)
    if src_x1 <= src_x0 or src_y1 <= src_y0:
        return
    crop = layer.crop((src_x0, src_y0, src_x1, src_y1))
    base.alpha_composite(crop, (max(0, left), max(0, top)))


def _draw_rotated_unit(canvas, text, cx, cy, font, fill, halo_color=None, halo_w=0):
    pad = max(6, halo_w + 4)
    fsize = getattr(font, "size", 16)
    tmp_size = min(2048, max(16, int(fsize * (min(len(text), 20) + 2)) + pad * 2))
    layer = Image.new("RGBA", (tmp_size, tmp_size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    mid = tmp_size / 2
    if halo_color and halo_w > 0:
        d.text((mid, mid), text, font=font, fill=halo_color, anchor="mm", stroke_width=halo_w, stroke_fill=halo_color)
    d.text((mid, mid), text, font=font, fill=fill, anchor="mm")
    rot = layer.rotate(-90, resample=Image.Resampling.BICUBIC, expand=False)
    _composite_clipped(canvas, rot, int(round(cx - mid)), int(round(cy - mid)))


def draw_text_block(canvas, box_px, text, *, role="dialogue", vertical=True, scale=1.0,
                    fg=(18, 18, 18), halo_color=None, halo_w=0, fill_ratio=0.90):
    x0, y0, x1, y1 = box_px
    bw, bh = max(1.0, x1 - x0), max(1.0, y1 - y0)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    cell, lines = fit_text_in_box(text, bw, bh, vertical=vertical, scale=scale, fill_ratio=fill_ratio)
    font = load_font(role, cell)
    tw, th = block_size(lines, cell, vertical=vertical)
    draw = ImageDraw.Draw(canvas)
    fill = (*fg, 255)
    halo = (*halo_color, 255) if halo_color else None

    if vertical:
        pitch = cell * 1.16
        right = cx + tw / 2.0
        for col, line in enumerate(lines):
            x = right - cell / 2.0 - col * pitch
            y = cy - (_span(line) * cell) / 2.0
            for kind, txt, span in line:
                uy = y + span * cell / 2.0
                if kind == "r":
                    u_font = pick_font_for_text(role, cell, txt)
                    _draw_rotated_unit(canvas, txt, x, uy, u_font, fill, halo, halo_w)
                elif kind == "t":
                    t_font = pick_font_for_text(role, max(8, int(round(cell * 0.72))), txt)
                    if halo and halo_w > 0:
                        draw.text((x, uy), txt, font=t_font, fill=halo, anchor="mm", stroke_width=halo_w, stroke_fill=halo)
                    draw.text((x, uy), txt, font=t_font, fill=fill, anchor="mm")
                else:
                    u_font = pick_font_for_text(role, cell, txt)
                    if halo and halo_w > 0:
                        draw.text((x, uy), txt, font=u_font, fill=halo, anchor="mm", stroke_width=halo_w, stroke_fill=halo)
                    draw.text((x, uy), txt, font=u_font, fill=fill, anchor="mm")
                y += span * cell
    else:
        top = cy - th / 2.0
        for row, line in enumerate(lines):
            txt = "".join(u[1] for u in line)
            y = top + row * cell * 1.3 + cell / 2.0
            row_font = pick_font_for_text(role, cell, txt)
            if halo and halo_w > 0:
                draw.text((cx, y), txt, font=row_font, fill=halo, anchor="mm", stroke_width=halo_w, stroke_fill=halo)
            draw.text((cx, y), txt, font=row_font, fill=fill, anchor="mm")
    return {"cell": round(cell, 1), "lines": len(lines)}


def iter_items(ocr_data):
    """依序迭代頁面中所有 (panel_idx, item_idx, item)。"""
    for pi, panel in enumerate((ocr_data or {}).get("panels") or []):
        if not isinstance(panel, dict):
            continue
        for ii, item in enumerate(panel.get("items") or []):
            if isinstance(item, dict):
                yield pi, ii, item


def render_page(image_path, ocr_data, *, reading="rtl", out_path=None, clean_base=False):
    """將一頁 OCR 譯文依各 item 的 bbox 嵌字到圖片上。回傳 PIL Image（RGB）。"""
    with Image.open(image_path) as src:
        src.load()
        base = src.convert("RGBA")
    w, h = base.size
    rgb_ref = base.convert("RGB")
    default_vert = str(reading or "rtl").lower() != "ltr"

    for _pi, _ii, item in iter_items(ocr_data):
        bbox = item.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        layout = item.get("layout") if isinstance(item.get("layout"), dict) else {}
        if layout.get("skip"):
            continue
        kind = str(item.get("kind") or "speech").lower()
        text = str(item.get("translation") or "").strip()
        if not text and kind != "mask":
            continue

        y0 = int(round(bbox[0] * h / 1000.0))
        x0 = int(round(bbox[1] * w / 1000.0))
        y1 = int(round(bbox[2] * h / 1000.0))
        x1 = int(round(bbox[3] * w / 1000.0))
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue

        raw_bg = str(layout.get("bg") or "").strip().lower()
        if raw_bg and raw_bg != "auto":
            bg_mode = raw_bg
        elif clean_base and kind != "mask":
            bg_mode = "outline" if kind in ("sfx", "sign") else "none"
        else:
            bg_mode = _default_bg_mode(kind)
        fg_mode = str(layout.get("fg") or "auto").strip().lower()
        scale = float(layout.get("scale") or 1.0)
        angle = float(layout.get("angle") or 0.0)
        if isinstance(layout.get("vertical"), bool):
            vertical = layout["vertical"]
        else:
            vertical = default_vert if (x1 - x0) <= (y1 - y0) * 1.45 else False

        if bg_mode in ("white_ellipse", "white_rect", "bubble", "box"):
            bg_rgb = (255, 255, 255)
        else:
            bg_rgb = sample_bg_color(rgb_ref, (x0, y0, x1, y1))
        dark = _is_dark(bg_rgb)
        if fg_mode == "white":
            fg_rgb = (248, 248, 248)
        elif fg_mode == "black":
            fg_rgb = (18, 18, 18)
        else:
            fg_rgb = (248, 248, 248) if dark else (18, 18, 18)

        halo_color, halo_w = None, 0
        if bg_mode == "outline":
            halo_color = (18, 18, 18) if fg_rgb[0] > 180 else (255, 255, 255)
            halo_w = min(6, max(2, int(round(min(x1 - x0, y1 - y0) * 0.06))))

        custom_font = str(layout.get("font") or "").strip().lower()
        if custom_font and custom_font in FONT_PATTERNS:
            role = custom_font
        else:
            role = "narration" if kind == "narration" else ("sfx" if kind in ("sfx", "sign") else "dialogue")
        # 透明無底／描邊時底圖已乾淨，盡量貼外框放大字級；橢圓／對話框內則留一點安全邊距
        fill_ratio = 0.97 if bg_mode in ("none", "outline") else (0.92 if bg_mode in ("rect", "white_rect", "box") else 0.88)
        if abs(angle) >= 0.1:
            bw, bh = x1 - x0, y1 - y0
            diag = int(math.ceil(math.hypot(bw, bh))) + 24
            layer = Image.new("RGBA", (diag, diag), (0, 0, 0, 0))
            lx0 = (diag - bw) // 2
            ly0 = (diag - bh) // 2
            lbox = (lx0, ly0, lx0 + bw, ly0 + bh)
            _draw_bg_shape(ImageDraw.Draw(layer), lbox, bg_mode, bg_rgb)
            if text:
                draw_text_block(
                    layer, lbox, text,
                    role=role, vertical=vertical, scale=scale,
                    fg=fg_rgb, halo_color=halo_color, halo_w=halo_w, fill_ratio=fill_ratio,
                )
            rotated = layer.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
            cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            _composite_clipped(base, rotated, int(round(cx - diag / 2.0)), int(round(cy - diag / 2.0)))
        else:
            _draw_bg_shape(ImageDraw.Draw(base), (x0, y0, x1, y1), bg_mode, bg_rgb)
            if text:
                draw_text_block(
                    base, (x0, y0, x1, y1), text,
                    role=role, vertical=vertical, scale=scale,
                    fg=fg_rgb, halo_color=halo_color, halo_w=halo_w, fill_ratio=fill_ratio,
                )

    result = base.convert("RGB")
    if out_path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_name(out_path.name + ".tmp")
        result.save(tmp, format="PNG")
        tmp.replace(out_path)
    return result


def render_page_png_bytes(image_path, ocr_data, *, reading="rtl", clean_base=False):
    img = render_page(image_path, ocr_data, reading=reading, clean_base=clean_base)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
