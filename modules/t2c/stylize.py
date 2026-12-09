"""畫風濾鏡（固定濾鏡，不用 AI）：純線稿、賽璐璐平塗、鉛筆素描、復古印刷，加上描邊與紙材。

和網點一樣是「同一組參數、每一格結果一致」的處理，只用 Pillow（t2c 核心不依賴 numpy）。
順序（見 finish.apply_finish）：畫風濾鏡 → 網點／限定色碼 → 描邊 → 紙材。

  lineart      純線稿：差分高斯（DoG）抽出墨線，keep_shading 決定留多少原本的明暗（0＝純線稿；
               0.3–0.5 再接網點模式＝「線稿＋淡網點」的傳統漫畫）
  cel          賽璐璐平塗：先保邊平滑，再收成 colors 種顏色，最後描上墨線
  pencil       鉛筆素描：柔和的灰階線條＋排線陰影，石墨灰色
  retro_print  復古印刷：色版錯位（misregister）＋輕微減色，像老漫畫雜誌的套色不準
  watercolor   水彩：色塊暈開、邊緣積色（水彩乾掉時邊緣比較深）、顆粒、淡淡的鉛筆線
  ink_wash     水墨：灰階分幾層墨色、暈開，再加一點乾筆的線
  woodcut      木刻版畫：純黑白，暗部是實心黑，中間調刻成橫向刀痕
  riso         孔版印刷（Riso）：兩色油墨、各自用網點顆粒印，色版錯位
  pixel        像素風：縮成大格子、限定顏色數
  dither       點陣（1-bit）：只有黑白兩色，用抖色表現灰階，像早期電腦或掌機
  stipple      點描：用大小一樣的墨點表現明暗，暗處點密
  crosshatch   排線：明暗分四層，用斜線、交叉線、橫線、實心黑表現
  pop_art      普普風：顏色鮮豔、色數少，中間調加大圓點（Ben-Day dots），粗墨線
紙材 paper：newsprint（新聞紙）、washi（和紙纖維）、watercolor（水彩紙暈染）、aged（泛黃舊紙）、
canvas（畫布織紋）、kraft（牛皮紙），
用「相乘」疊在最後，留白處最明顯。紙紋用固定亂數產生，每次都一樣。
"""
import random
from functools import lru_cache

from PIL import Image, ImageChops, ImageFilter, ImageOps

FILTERS = ("none", "lineart", "cel", "pencil", "retro_print",
           "watercolor", "ink_wash", "woodcut", "riso", "pixel", "dither", "stipple", "crosshatch", "pop_art")
PAPERS = ("none", "newsprint", "washi", "watercolor", "aged", "canvas", "kraft")
# 孔版印刷的兩色油墨：（第一色＝彩色部分，第二色＝暗部）
INKS = {
    "pink_blue": ((255, 72, 176), (0, 120, 191)),
    "red_teal": ((255, 102, 94), (0, 131, 138)),
    "orange_navy": ((255, 108, 47), (36, 50, 112)),
    "green_purple": ((0, 169, 92), (118, 91, 165)),
    "yellow_black": ((255, 213, 0), (40, 40, 44)),
}


def default_style():
    return {
        "filter": "none",
        "strength": 1.0,        # 濾鏡結果和輸入的混合（0..1）
        "edge": 0.5,            # 線條靈敏度（0..1，越大抓到越多細線）
        "line_width": 1,        # 線寬（1..4）
        "keep_shading": 0.0,    # 純線稿：保留原本明暗的比例（0..1）
        "colors": 10,           # 賽璐璐：顏色數（3..24）
        "smooth": 2,            # 賽璐璐：平滑程度（0..6）
        "misregister": 3,       # 復古印刷、孔版：色版錯位（像素，0..10）
        "cell": 6,              # 像素、點陣、點描、排線、普普圓點：格子／點／線距的大小（2..32 px）
        "threshold": 0.5,       # 木刻：黑白分界（0..1，越大黑的越多）
        "ink": "pink_blue",     # 孔版：兩色油墨的組合
        "outline": False,       # 最後再描一次墨線（任何模式都能用，平塗／色表常用）
        "paper": "none",
        "paper_strength": 0.5,
    }


def _clamp(raw, lo, hi, default, label, integer=False):
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        raise ValueError("finish.style.%s 要是數字（收到 %r）" % (label, raw))
    v = min(max(v, lo), hi)
    return int(round(v)) if integer else round(v, 3)


def normalize_style(raw):
    base = default_style()
    if not raw:
        return base
    if not isinstance(raw, dict):
        raise ValueError("finish.style 要是物件")
    filt = str(raw.get("filter") or "none").strip().lower()
    if filt not in FILTERS:
        raise ValueError("finish.style.filter 只能是 %s（收到 %r）" % ("、".join(FILTERS), raw.get("filter")))
    paper = str(raw.get("paper") or "none").strip().lower()
    if paper not in PAPERS:
        raise ValueError("finish.style.paper 只能是 %s（收到 %r）" % ("、".join(PAPERS), raw.get("paper")))
    return {
        "filter": filt,
        "strength": _clamp(raw.get("strength"), 0.0, 1.0, base["strength"], "strength"),
        "edge": _clamp(raw.get("edge"), 0.0, 1.0, base["edge"], "edge"),
        "line_width": _clamp(raw.get("line_width"), 1, 4, base["line_width"], "line_width", integer=True),
        "keep_shading": _clamp(raw.get("keep_shading"), 0.0, 1.0, base["keep_shading"], "keep_shading"),
        "colors": _clamp(raw.get("colors"), 3, 24, base["colors"], "colors", integer=True),
        "smooth": _clamp(raw.get("smooth"), 0, 6, base["smooth"], "smooth", integer=True),
        "misregister": _clamp(raw.get("misregister"), 0, 10, base["misregister"], "misregister", integer=True),
        "cell": _clamp(raw.get("cell"), 2, 32, base["cell"], "cell", integer=True),
        "threshold": _clamp(raw.get("threshold"), 0.0, 1.0, base["threshold"], "threshold"),
        "ink": _ink(raw.get("ink"), base["ink"]),
        "outline": bool(raw.get("outline", False)),
        "paper": paper,
        "paper_strength": _clamp(raw.get("paper_strength"), 0.0, 1.0, base["paper_strength"], "paper_strength"),
    }


def _ink(raw, default):
    ink = str(raw or default).strip().lower()
    if ink not in INKS:
        raise ValueError("finish.style.ink 只能是 %s（收到 %r）" % ("、".join(INKS), raw))
    return ink


def active(style):
    return style["filter"] != "none" or style["outline"] or style["paper"] != "none"


# ---------------------------------------------------------------------------------------- 線條

def _scale(size):
    """依圖的大小調整模糊半徑（以長邊 1000 px 為基準）。"""
    return max(0.6, max(size) / 1000.0)


def line_map(rgb, edge=0.5, width=1, soft=False):
    """DoG 線條：回傳 L 圖，255＝紙、0＝墨。soft=True 時保留濃淡（鉛筆用），否則二值化。"""
    gray = rgb.convert("L")
    s = _scale(gray.size)
    g1 = gray.filter(ImageFilter.GaussianBlur(0.8 * s))
    g2 = gray.filter(ImageFilter.GaussianBlur(1.6 * s))
    diff = ImageChops.subtract(g2, g1)                  # 細的暗線：周圍比線本身亮 → 正值
    gain = 3.0 + 22.0 * float(edge)                     # 靈敏度：越大越多細線
    if soft:
        lines = diff.point(lambda v: max(0, 255 - int(v * gain)))
    else:
        cut = max(1, int(round(14 - 12 * float(edge))))   # edge 0.5 → 約 8
        lines = diff.point(lambda v: 0 if v * (gain / 10.0) >= cut else 255)
    if width > 1:
        lines = lines.filter(ImageFilter.MinFilter(2 * (width - 1) + 1))
    return lines


def _solid_blacks(rgb, level=24):
    return rgb.convert("L").point(lambda v: 0 if v < level else 255)


# ---------------------------------------------------------------------------------------- 濾鏡

def _lineart(rgb, st):
    lines = line_map(rgb, st["edge"], st["line_width"])
    ink = ImageChops.darker(lines, _solid_blacks(rgb))
    k = float(st["keep_shading"])
    if k > 0:
        shade = rgb.convert("L").point(lambda v: int(255 - (255 - v) * k))
        ink = ImageChops.multiply(ink, shade)
    return ink.convert("RGB")


def _cel(rgb, st):
    """平滑與減色在半尺寸做（快很多），色塊放大回來後再描上全尺寸的墨線。"""
    w, h = rgb.size
    small = rgb.resize((max(1, w // 2), max(1, h // 2)), Image.BILINEAR)
    for _ in range(int(st["smooth"])):
        small = small.filter(ImageFilter.MedianFilter(3)).filter(ImageFilter.ModeFilter(3))
    flat = small.quantize(colors=int(st["colors"]), method=Image.Quantize.MEDIANCUT, kmeans=3, dither=Image.Dither.NONE)
    flat = flat.convert("RGB").resize((w, h), Image.NEAREST).filter(ImageFilter.ModeFilter(3))
    lines = line_map(rgb, st["edge"], st["line_width"])
    return ImageChops.multiply(flat, lines.convert("RGB"))


def _pencil(rgb, st):
    gray = ImageOps.autocontrast(rgb.convert("L"), cutoff=1)
    lines = line_map(rgb, min(1.0, st["edge"] + 0.3), st["line_width"], soft=True)
    shade = gray.point(lambda v: int(95 + v * 160 / 255.0))       # 陰影壓淡，紙面不會太灰
    hatch = _hatch_layer(gray)
    out = ImageChops.multiply(ImageChops.multiply(lines, shade), hatch)
    graphite = ImageOps.colorize(out, black=(58, 58, 64), white=(250, 249, 245))
    return graphite


def _hatch_layer(gray):
    """暗的地方疊斜向排線（越暗越密：中暗一層、很暗再加反方向一層）。"""
    from PIL import ImageDraw
    w, h = gray.size
    step = max(3, int(round(5 * _scale(gray.size))))
    diag = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(diag)
    for k in range(-h, w, step):
        d.line((k, 0, k + h, h), fill=150)
    cross = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(cross)
    for k in range(0, w + h, step):
        d.line((k, 0, k - h, h), fill=150)
    white = Image.new("L", (w, h), 255)
    out = Image.composite(diag, white, gray.point(lambda v: 255 if v < 115 else 0))
    return Image.composite(ImageChops.multiply(out, cross), out, gray.point(lambda v: 255 if v < 60 else 0))


def _retro_print(rgb, st):
    r, g, b = ImageOps.posterize(rgb, 5).split()
    d = int(st["misregister"])
    if d:
        r = ImageChops.offset(r, d, 0)
        b = ImageChops.offset(b, -d // 2 or -1, d // 2)
    out = Image.merge("RGB", (r, g, b))
    out = ImageOps.autocontrast(out, cutoff=1)
    warm = Image.new("RGB", out.size, (246, 236, 214))
    return ImageChops.multiply(out, warm)


# ---------------------------------------------------------------------------------------- 更多濾鏡

def _flat_colors(rgb, colors, smooth, half=True):
    """（半尺寸）保邊平滑＋減色，回傳原尺寸的色塊圖。"""
    w, h = rgb.size
    small = rgb.resize((max(1, w // 2), max(1, h // 2)), Image.BILINEAR) if half else rgb
    for _ in range(int(smooth)):
        small = small.filter(ImageFilter.MedianFilter(3)).filter(ImageFilter.ModeFilter(3))
    flat = small.quantize(colors=int(colors), method=Image.Quantize.MEDIANCUT, kmeans=1, dither=Image.Dither.NONE)
    return flat.convert("RGB").resize((w, h), Image.BILINEAR if half else Image.NEAREST)


def _watercolor(rgb, st):
    from PIL import ImageEnhance
    s = _scale(rgb.size)
    base = ImageOps.autocontrast(rgb, cutoff=1)
    base = ImageEnhance.Color(base).enhance(0.85)
    flat = _flat_colors(base, max(5, int(st["colors"]) - 2), max(2, int(st["smooth"]) + 1))
    flat = flat.filter(ImageFilter.GaussianBlur(2.2 * s))                # 顏料暈開
    # 顏料是透明的：整體提亮，暗部也不會死黑
    flat = flat.point(lambda v: int(70 + (v / 255.0) ** 0.8 * 185))
    # 邊緣積色：色塊邊界畫一圈深色（水彩乾掉時邊緣比較深）
    edges = flat.convert("L").filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(0.8 * s))
    rim = edges.point(lambda v: 255 - min(110, v * 6))
    out = ImageChops.multiply(flat, Image.merge("RGB", (rim, rim, rim)))
    # 顆粒（顏料沉在紙紋裡）
    grain = _noise(rgb.size, 61, 1.4 * s).point(lambda v: 228 + (v - 128) // 4)
    out = ImageChops.multiply(out, Image.merge("RGB", (grain, grain, grain)).point(lambda v: min(255, v + 22)))
    # 底下淡淡的鉛筆線
    sketch = line_map(rgb, max(0.0, st["edge"] - 0.1), 1, soft=True).point(lambda v: 120 + v * 135 // 255)
    return ImageChops.multiply(out, Image.merge("RGB", (sketch, sketch, sketch)))


def _ink_wash(rgb, st):
    s = _scale(rgb.size)
    gray = ImageOps.equalize(rgb.convert("L"))                           # 先把明暗拉開
    for _ in range(max(1, int(st["smooth"]))):
        gray = gray.filter(ImageFilter.MedianFilter(5))
    levels = max(3, min(6, int(st["colors"]) // 2))
    step = 256 / levels
    tones = gray.point(lambda v: int(min(255, int(v / step) * step * levels / (levels - 1))))
    wash = tones.filter(ImageFilter.GaussianBlur(2.5 * s))              # 墨色暈開
    wash = wash.point(lambda v: int(255 * (v / 255.0) ** 0.6))           # 淡墨多、濃墨少，留白多
    lines = line_map(rgb, st["edge"], st["line_width"])
    dry = _noise(rgb.size, 67, 0.6).point(lambda v: 255 if v > 150 else 0)      # 乾筆：線條斷斷續續
    lines = ImageChops.lighter(lines, dry.point(lambda v: v // 3))
    ink = ImageChops.multiply(wash, lines)
    return ImageOps.colorize(ink, black=(14, 14, 18), white=(250, 247, 240))


def _cut_level(gray, fraction):
    """回傳「有 fraction 比例的像素比它暗」的灰階值（依整張圖的明暗分布，暗圖亮圖都適用）。"""
    hist = gray.histogram()
    total = sum(hist) or 1
    acc = 0
    for v, n in enumerate(hist):
        acc += n
        if acc >= total * fraction:
            return v
    return 255


def _woodcut(rgb, st):
    s = _scale(rgb.size)
    gray = ImageOps.autocontrast(rgb.convert("L"), cutoff=2)
    for _ in range(max(1, int(st["smooth"]))):
        gray = gray.filter(ImageFilter.MedianFilter(5))
    k = float(st["threshold"])
    lo = _cut_level(gray, 0.15 + 0.4 * k)            # 比 lo 暗：實心黑
    hi = _cut_level(gray, 0.45 + 0.45 * k)           # lo～hi：刻刀痕
    black = gray.point(lambda v: 0 if v < lo else 255)
    mid = gray.point(lambda v: 255 if lo <= v < hi else 0)
    # 中間調：橫向刀痕（線距 cell），帶一點起伏
    from PIL import ImageDraw
    w, h = gray.size
    gouge = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(gouge)
    gap = max(3, int(st["cell"]))
    rnd = random.Random(71)
    for y in range(0, h, gap):
        wav = rnd.uniform(-1.5, 1.5) * s
        d.line((0, y + wav, w, y - wav), fill=0, width=max(1, gap // 2))
    out = ImageChops.darker(black, Image.composite(gouge, Image.new("L", (w, h), 255), mid))
    lines = line_map(rgb, st["edge"], max(2, int(st["line_width"]) + 1))
    out = ImageChops.darker(out, lines)
    out = out.filter(ImageFilter.MedianFilter(3))                       # 刀口的毛邊
    return ImageOps.colorize(out, black=(20, 18, 16), white=(242, 236, 222))


def _riso(rgb, st):
    w, h = rgb.size
    ink1, ink2 = INKS[st["ink"]]
    rgb = ImageOps.autocontrast(rgb, cutoff=2)
    r, g, b = rgb.split()
    hi, lo = ImageChops.lighter(ImageChops.lighter(r, g), b), ImageChops.darker(ImageChops.darker(r, g), b)
    sat = ImageChops.subtract(hi, lo)                                     # 彩度
    dark = ImageChops.invert(rgb.convert("L"))
    dens1 = ImageChops.add(sat, dark.point(lambda v: v // 3))           # 第一色：彩色部分＋一點暗部
    dens2 = dark.point(lambda v: max(0, int((v - 40) * 1.25)))          # 第二色：暗部
    cell = max(2, int(st["cell"]) // 2)
    def grain(dens):
        small = dens.resize((max(1, w // cell), max(1, h // cell)), Image.BOX)
        dot = ImageChops.invert(small).convert("1")                       # Floyd–Steinberg 抖色：孔版的顆粒
        return ImageChops.invert(dot.convert("L")).resize((w, h), Image.NEAREST)
    m1, m2 = grain(dens1), grain(dens2)
    d = int(st["misregister"])
    if d:
        m2 = ImageChops.offset(m2, d, d // 2)
    paper = (250, 246, 236)
    layer1 = Image.composite(Image.new("RGB", (w, h), ink1), Image.new("RGB", (w, h), (255, 255, 255)), m1)
    layer2 = Image.composite(Image.new("RGB", (w, h), ink2), Image.new("RGB", (w, h), (255, 255, 255)), m2)
    return ImageChops.multiply(ImageChops.multiply(layer1, layer2), Image.new("RGB", (w, h), paper))


def _pixel(rgb, st):
    w, h = rgb.size
    cell = max(2, int(st["cell"]))
    small = rgb.resize((max(1, w // cell), max(1, h // cell)), Image.BOX)
    small = small.quantize(colors=int(st["colors"]), method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    return small.convert("RGB").resize((w, h), Image.NEAREST)


def _dither(rgb, st):
    w, h = rgb.size
    cell = max(1, int(st["cell"]) // 2)
    gray = ImageOps.autocontrast(rgb.convert("L"), cutoff=1)
    small = gray.resize((max(1, w // cell), max(1, h // cell)), Image.BOX).convert("1")
    return small.convert("L").resize((w, h), Image.NEAREST).convert("RGB")


def _stipple(rgb, st):
    """抖色決定哪裡打點（比亂數均勻），每一點畫成圓點。"""
    from PIL import ImageDraw
    w, h = rgb.size
    s = _scale(rgb.size)
    cell = max(2, int(st["cell"]) // 2)
    gray = ImageOps.autocontrast(rgb.convert("L"), cutoff=2).filter(ImageFilter.GaussianBlur(0.6 * s))
    gray = gray.point(lambda v: int(255 * (v / 255.0) ** 0.7))          # 偏亮一點，點不會擠成一片黑
    small = gray.resize((max(1, w // cell), max(1, h // cell)), Image.BOX).convert("1")
    out = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(out)
    r = max(0.6, cell * 0.42)
    px = small.load()
    sw, sh = small.size
    for y in range(sh):
        cy = y * cell + cell / 2
        for x in range(sw):
            if px[x, y] == 0:
                cx = x * cell + cell / 2
                d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)
    lines = line_map(rgb, st["edge"], st["line_width"])
    return ImageChops.darker(out, lines).convert("RGB")


def _hatch(size, gap, angle, fill=0, width=1):
    """整張的平行線（angle：diag／anti／horiz）。"""
    from PIL import ImageDraw
    w, h = size
    img = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(img)
    if angle == "horiz":
        for y in range(0, h, gap):
            d.line((0, y, w, y), fill=fill, width=width)
    elif angle == "diag":
        for k in range(-h, w, gap):
            d.line((k, 0, k + h, h), fill=fill, width=width)
    else:
        for k in range(0, w + h, gap):
            d.line((k, 0, k - h, h), fill=fill, width=width)
    return img


def _crosshatch(rgb, st):
    s = _scale(rgb.size)
    gray = ImageOps.autocontrast(rgb.convert("L"), cutoff=1).filter(ImageFilter.GaussianBlur(1.0 * s))
    gap = max(3, int(st["cell"]))
    size = gray.size
    white = Image.new("L", size, 255)
    out = white
    for limit, layer in ((190, _hatch(size, gap, "diag")), (135, _hatch(size, gap, "anti")),
                         (85, _hatch(size, max(3, gap - 1), "horiz")), (38, Image.new("L", size, 0))):
        mask = gray.point(lambda v, lim=limit: 255 if v < lim else 0)
        out = ImageChops.darker(out, Image.composite(layer, white, mask))
    lines = line_map(rgb, st["edge"], st["line_width"])
    return ImageChops.darker(out, lines).convert("RGB")


@lru_cache(maxsize=8)
def _dot_tile(cell):
    """Ben-Day 圓點的小磚（cell×cell，中間一個圓）。"""
    from PIL import ImageDraw
    n = cell * 8
    tile = Image.new("L", (n, n), 255)
    d = ImageDraw.Draw(tile)
    r = cell * 0.32
    for j in range(8):
        for i in range(8):
            cx = i * cell + cell / 2 + (cell / 2 if j % 2 else 0)
            cy = j * cell + cell / 2
            for ox in (0, -n):
                d.ellipse((cx + ox - r, cy - r, cx + ox + r, cy + r), fill=0)
    return tile


def _pop_art(rgb, st):
    w, h = rgb.size
    from PIL import ImageEnhance
    vivid = ImageEnhance.Color(ImageOps.autocontrast(rgb, cutoff=2)).enhance(1.8)
    vivid = ImageEnhance.Contrast(vivid).enhance(1.25)
    flat = _flat_colors(vivid, max(3, min(8, int(st["colors"]))), max(1, int(st["smooth"])))
    flat = flat.filter(ImageFilter.ModeFilter(3))
    tile = _dot_tile(max(4, int(st["cell"])))
    dots = Image.new("L", (w, h))
    for y in range(0, h, tile.height):
        for x in range(0, w, tile.width):
            dots.paste(tile, (x, y))
    lum = flat.convert("L")
    mid = lum.point(lambda v: 255 if 70 < v < 200 else 0)
    shade = Image.composite(dots.point(lambda v: 150 if v < 128 else 255), Image.new("L", (w, h), 255), mid)
    out = ImageChops.multiply(flat, Image.merge("RGB", (shade, shade, shade)))
    lines = line_map(rgb, st["edge"], max(2, int(st["line_width"]) + 1))
    return ImageChops.multiply(out, lines.convert("RGB"))


FILTER_FUNCS = {"lineart": _lineart, "cel": _cel, "pencil": _pencil, "retro_print": _retro_print,
                "watercolor": _watercolor, "ink_wash": _ink_wash, "woodcut": _woodcut, "riso": _riso,
                "pixel": _pixel, "dither": _dither, "stipple": _stipple, "crosshatch": _crosshatch,
                "pop_art": _pop_art}


def apply_filter(rgb, style):
    """畫風濾鏡（在網點／色表之前）。filter 是 none 就原樣回傳。"""
    if style["filter"] == "none":
        return rgb
    out = FILTER_FUNCS[style["filter"]](rgb, style)
    k = float(style["strength"])
    return out if k >= 1.0 else Image.blend(rgb, out, k)


def apply_outline(result, source, style):
    """在最後結果上描墨線（線條從濾鏡前的圖抓，才不會被網點干擾）。"""
    if not style["outline"]:
        return result
    lines = line_map(source, style["edge"], style["line_width"])
    return ImageChops.multiply(result, lines.convert(result.mode) if result.mode != "L" else lines)


# ---------------------------------------------------------------------------------------- 紙材

def _noise(size, seed, sigma=1.0):
    rnd = random.Random(seed)
    w, h = size
    return Image.frombytes("L", size, rnd.randbytes(w * h)).filter(ImageFilter.GaussianBlur(sigma))


@lru_cache(maxsize=16)
def _paper_tile(kind):
    """512×512 的紙紋（RGB，接近白）。固定 seed，所以每次一樣。"""
    n = 512
    if kind == "newsprint":
        base = Image.new("RGB", (n, n), (238, 232, 218))
        grain = _noise((n, n), 11, 0.6).point(lambda v: 225 + (v - 128) // 6)
        return ImageChops.multiply(base, Image.merge("RGB", (grain, grain, grain)).point(lambda v: min(255, v + 30)))
    if kind == "washi":
        base = Image.new("RGB", (n, n), (246, 241, 228))
        fib = Image.new("L", (n, n), 255)
        rnd = random.Random(23)
        from PIL import ImageDraw
        d = ImageDraw.Draw(fib)
        for _ in range(260):
            x, y = rnd.randrange(n), rnd.randrange(n)
            length = rnd.randrange(20, 90)
            dx, dy = rnd.uniform(-1, 1), rnd.uniform(-1, 1)
            d.line((x, y, x + dx * length, y + dy * length), fill=rnd.randrange(205, 235), width=1)
        fib = fib.filter(ImageFilter.GaussianBlur(0.7))
        grain = _noise((n, n), 29, 1.2).point(lambda v: 240 + (v - 128) // 10)
        mix = ImageChops.multiply(fib, grain)
        return ImageChops.multiply(base, Image.merge("RGB", (mix, mix, mix)).point(lambda v: min(255, v + 12)))
    if kind == "watercolor":
        blot = _noise((n // 16, n // 16), 37, 0.0).resize((n, n), Image.BICUBIC).filter(ImageFilter.GaussianBlur(18))
        blot = ImageOps.autocontrast(blot).point(lambda v: 212 + v * 43 // 255)
        grain = _noise((n, n), 41, 0.9).point(lambda v: 238 + (v - 128) // 6)
        mix = ImageChops.multiply(blot, grain).point(lambda v: min(255, v + 8))
        return Image.merge("RGB", (mix, mix.point(lambda v: max(0, v - 2)), mix.point(lambda v: max(0, v - 6))))
    if kind == "canvas":
        # 畫布：經緯交錯的織紋
        from PIL import ImageDraw
        weave = Image.new("L", (n, n), 240)
        d = ImageDraw.Draw(weave)
        for i in range(0, n, 4):
            d.line((0, i, n, i), fill=222)
            d.line((i, 0, i, n), fill=228)
        weave = weave.filter(ImageFilter.GaussianBlur(0.6))
        grain = _noise((n, n), 83, 0.8).point(lambda v: 240 + (v - 128) // 8)
        mix = ImageChops.multiply(weave, grain).point(lambda v: min(255, v + 22))
        return Image.merge("RGB", (mix, mix.point(lambda v: max(0, v - 3)), mix.point(lambda v: max(0, v - 10))))
    if kind == "kraft":
        base = Image.new("RGB", (n, n), (214, 186, 146))
        fib = _noise((n, n), 89, 0.5).point(lambda v: 225 + (v - 128) // 4)
        blot = _noise((n // 8, n // 8), 97, 0.0).resize((n, n), Image.BICUBIC).filter(ImageFilter.GaussianBlur(12))
        blot = ImageOps.autocontrast(blot).point(lambda v: 232 + v * 23 // 255)
        mix = ImageChops.multiply(fib, blot).point(lambda v: min(255, v + 16))
        return ImageChops.multiply(base, Image.merge("RGB", (mix, mix, mix))).point(lambda v: min(255, v + 18))
    if kind == "aged":
        base = Image.new("RGB", (n, n), (240, 226, 196))
        spots = _noise((n // 8, n // 8), 53, 0.0).resize((n, n), Image.BICUBIC).filter(ImageFilter.GaussianBlur(10))
        spots = ImageOps.autocontrast(spots).point(lambda v: 228 + v * 27 // 255)
        return ImageChops.multiply(base, Image.merge("RGB", (spots, spots, spots)).point(lambda v: min(255, v + 10)))
    return Image.new("RGB", (n, n), (255, 255, 255))


def paper_texture(size, kind):
    tile = _paper_tile(kind)
    w, h = size
    out = Image.new("RGB", size)
    for y in range(0, h, tile.height):
        for x in range(0, w, tile.width):
            out.paste(tile, (x, y))
    if kind in ("aged", "watercolor"):
        out = _vignette(out, 0.12 if kind == "aged" else 0.06)
    return out


def _vignette(img, amount):
    w, h = img.size
    small = Image.radial_gradient("L").resize((w, h), Image.BILINEAR)     # 中心 0、外圍 255
    mask = small.point(lambda v: 255 - int(v * amount))
    return ImageChops.multiply(img, Image.merge("RGB", (mask, mask, mask)))


def apply_paper(result, style):
    if style["paper"] == "none" or style["paper_strength"] <= 0:
        return result
    mode = result.mode
    rgb = result.convert("RGB")
    tex = paper_texture(rgb.size, style["paper"])
    k = float(style["paper_strength"])
    if k < 1.0:
        tex = Image.blend(Image.new("RGB", rgb.size, (255, 255, 255)), tex, k)
    out = ImageChops.multiply(rgb, tex)
    return out if mode == "RGB" else out.convert(mode)
