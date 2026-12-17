"""漫畫嵌字引擎（純標準函式庫＋Pillow）：自動取色擦原字、繁中直／橫排排版、框內自適應字級。

參考 text2comics/t2c/letter.py 的直排標點、斷欄禁則與字型搜尋，針對「已繪製漫畫的譯文嵌字」設計：
- 每個 item 使用 0–1000 正規化 bbox [ymin, xmin, ymax, xmax] 定位。
- 對話／內心框預設橢圓塗底色、旁白預設矩形塗底色、狀聲詞／告示預設外框描邊（不破壞原畫）。
- 原圖唯讀不動，嵌字成品輸出為獨立 PNG 或記憶體位元組。
"""
import glob
import itertools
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
NO_START = set("，。、！？；：」』）)】》〉…‥⋯—～♪♡☆★♥❤")
NO_END = set("「『（(【《〈")
BREAK_AFTER = set("，。、！？；：…‥⋯—」』）")
ASCII_RUN = re.compile(r"[A-Za-z0-9!?.,:;+-]+")
# 嵌字規則：行尾的逗號、句號（含頓號）不印，換行本身就是停頓
DROP_AT_LINE_END = set("，。、,.．")
# 這些字黏著前一個字，不適合當一行的開頭（換行成本高）
CLING_START = set("的了嗎呢吧啊喔呀啦著過們地得嘛哦唷囉喲咧耶♪♡☆★♥❤")
# 直排時要把字形「墨跡」放在欄正中央的單位（標點與刪節號、破折號、波浪號）
INK_CENTER = set("，。、！？；：…‥—～")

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
        text = re.sub(r"\.{3}|。{3}|・{3}", "…", text)   # 「...」「。。。」當作刪節號
        text = re.sub(r"\.{2}", "‥", text)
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
            if len(run) <= 4:
                # 短英文／數字（JSA、2024、1.5…）：縦中横，轉正橫寫（畫的時候會縮到欄寬內）
                units.append(["t", run, 1.0])
            else:
                # 長英文詞：維持直排慣例的 90° 旋轉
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


def _limit_at(limit, idx):
    if isinstance(limit, (list, tuple)):
        if not limit:
            return 1
        return max(1, int(limit[min(idx, len(limit) - 1)]))
    return max(1, int(limit))


def break_lines(units, limit):
    """依禁則斷行。limit 可為整數，或「每一行各自的字數上限」序列（最後一個值套用到其餘行）。"""
    lines, used = [[]], 0.0
    for unit in units:
        if unit[0] == "br":
            lines.append([])
            used = 0.0
            continue
        span = unit[2]
        lim = _limit_at(limit, len(lines) - 1)
        if used + span > lim and lines[-1]:
            head = unit[1][:1]
            if head in NO_START and span <= 1.0 and used + span <= lim + 1.0:
                lines[-1].append(unit)
                used += span
                continue
            carry = [] if head in NO_START else _soft_carry(lines[-1], lim)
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


COL_GAP = 0.16   # 直排欄距（字級倍數）
ROW_GAP = 0.24   # 橫排行距（字級倍數）
LIGHT_CHARS = NO_START | NO_END | set("・♪♫☆★♡♥❤～~ー！？!? 　")


def _unit_weight(unit):
    """一個單位算幾個「實字」：標點、符號、刪節號不算，用來判斷是否只剩一個字一行。"""
    kind, txt = unit[0], unit[1]
    if kind == "br" or all(ch in LIGHT_CHARS for ch in txt):
        return 0.0
    if kind == "r" and len(txt) > 1:
        return 2.0
    return 0.5 if (len(txt) == 1 and ord(txt) < 0x2E80) else 1.0


def has_widow(lines):
    """是否有某一行只剩一個實字（例如「付☆」「了。」），整段本來就很短時不算。"""
    if len(lines) < 2:
        return False
    weights = [sum(_unit_weight(u) for u in line) for line in lines]
    if sum(weights) <= 2.0:
        return False
    return any(w <= 1.0 for w in weights)


class TextRegion:
    """可放字的範圍：一張布林遮罩（True＝可放字）與它在畫布上的左上角座標。"""

    def __init__(self, mask, ox=0, oy=0):
        import numpy as np
        mask = np.asarray(mask, dtype=bool)
        ys, xs = np.nonzero(mask)
        if not len(xs):
            mask = np.ones((max(1, mask.shape[0]), max(1, mask.shape[1])), dtype=bool)
            ys, xs = np.nonzero(mask)
        y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        self.mask = mask[y0:y1, x0:x1]
        self.ox, self.oy = float(ox + x0), float(oy + y0)
        self.h, self.w = self.mask.shape
        self.cx, self.cy = self._center()
        self.area = float(self.mask.sum())
        bad = (~self.mask).astype(np.int32)
        # 累積「不能放字」的像素數，讓任一欄／列帶的檢查是 O(長度)
        self._bad_x = np.concatenate([np.zeros((self.h, 1), np.int32), np.cumsum(bad, axis=1)], axis=1)
        self._bad_y = np.concatenate([np.zeros((1, self.w), np.int32), np.cumsum(bad, axis=0)], axis=0)

    def _center(self):
        """排字中心：離邊界最遠的那一小塊（最大內切圓附近）的重心。
        帶尾巴、被切開或連在一起的泡泡，都會落在主要那一塊的正中間。"""
        import numpy as np
        try:
            import cv2
        except ImportError:  # pragma: no cover
            cv2 = None
        if cv2 is None or self.mask.all():
            return self.w / 2.0, self.h / 2.0
        padded = np.pad(self.mask, 1).astype(np.uint8)
        dist = cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1]
        peak = float(dist.max())
        _n, labels = cv2.connectedComponents((dist >= peak * 0.85).astype(np.uint8), connectivity=8)
        py, px = np.unravel_index(int(dist.argmax()), dist.shape)
        ys, xs = np.nonzero(labels == labels[py, px])
        return float(xs.mean()) + 0.5, float(ys.mean()) + 0.5

    @classmethod
    def rect(cls, w, h, ox=0, oy=0):
        import numpy as np
        return cls(np.ones((max(1, int(round(h))), max(1, int(round(w)))), dtype=bool), ox, oy)

    @classmethod
    def ellipse(cls, w, h, ox=0, oy=0):
        import numpy as np
        w, h = max(1, int(round(w))), max(1, int(round(h)))
        yy, xx = np.mgrid[0:h, 0:w]
        nx = (xx + 0.5 - w / 2.0) / (w / 2.0)
        ny = (yy + 0.5 - h / 2.0) / (h / 2.0)
        return cls(nx * nx + ny * ny <= 1.0, ox, oy)

    @staticmethod
    def _run(ok, center):
        """以 center 為中心、左右對稱的最長可用區段，回傳 (start, end)；各欄因此共用同一條中線，排起來整齊。"""
        import numpy as np
        c = int(round(center))
        if c <= 0 or c >= len(ok) or not ok[c - 1] or not ok[c]:
            return c, c
        bad_after = np.nonzero(~ok[c:])[0]
        bad_before = np.nonzero(~ok[:c][::-1])[0]
        up = int(bad_after[0]) if len(bad_after) else len(ok) - c
        down = int(bad_before[0]) if len(bad_before) else c
        r = min(up, down)
        return c - r, c + r

    def slots(self, cell, n, vertical, strict=True):
        """n 欄（直排）或 n 行（橫排）時，每一欄／行的位置與可用長度。
        回傳 [(中心座標, 起點, 終點)]（區域內座標）；strict 時超出範圍回傳 None。"""
        out = []
        if vertical:
            total = n * cell + (n - 1) * COL_GAP * cell
            if strict and total > self.w + 0.5:
                return None
            right = self.cx + total / 2.0
            for i in range(n):
                x = right - cell / 2.0 - i * cell * (1.0 + COL_GAP)
                a, b = int(math.floor(x - cell / 2.0)), int(math.ceil(x + cell / 2.0))
                if a < 0 or b > self.w:
                    if strict:
                        return None
                    a, b = max(0, min(a, self.w - 1)), max(1, min(b, self.w))
                    a = min(a, b - 1)
                ok = (self._bad_x[:, b] - self._bad_x[:, a]) == 0
                s, e = self._run(ok, self.cy)
                if not strict and e - s < cell:
                    s, e = 0, self.h
                out.append((x, s, e))
        else:
            total = n * cell + (n - 1) * ROW_GAP * cell
            if strict and total > self.h + 0.5:
                return None
            top = self.cy - total / 2.0
            for i in range(n):
                y = top + cell / 2.0 + i * cell * (1.0 + ROW_GAP)
                a, b = int(math.floor(y - cell / 2.0)), int(math.ceil(y + cell / 2.0))
                if a < 0 or b > self.h:
                    if strict:
                        return None
                    a, b = max(0, min(a, self.h - 1)), max(1, min(b, self.h))
                    a = min(a, b - 1)
                ok = (self._bad_y[b, :] - self._bad_y[a, :]) == 0
                s, e = self._run(ok, self.cx)
                if not strict and e - s < cell:
                    s, e = 0, self.w
                out.append((y, s, e))
        return out


class TextLayout:
    """排好的一段字：cell＝字級，lines＝每欄（行）的單位，slots＝每欄（行）的中線與可用範圍，
    starts＝每欄（行）第一個字的起點（區域內座標；直排為上緣、橫排為左緣，所有欄共用同一個起點）。"""

    def __init__(self, cell, lines, slots, region, vertical, fits=True, starts=None, cost=0.0):
        self.cell, self.lines, self.slots = cell, lines, slots
        self.region, self.vertical, self.fits = region, vertical, fits
        self.widow = has_widow(lines)
        self.cost = cost
        self.starts = starts if starts is not None else _aligned_starts(lines, slots, cell, region, vertical)


def _aligned_starts(lines, slots, cell, region, vertical):
    """所有欄（行）對齊同一個起點：整塊盡量置中，但不能超出任何一欄的可用範圍。"""
    if not slots:
        return []
    spans = [_span(line) * cell for line in lines]
    longest = max(spans, default=0.0)
    lo = max(s for _c, s, _e in slots)
    hi = min(e - sp for (_c, _s, e), sp in zip(slots, spans))
    center = region.cy if vertical else region.cx
    start = center - longest / 2.0
    if hi >= lo:
        start = min(max(start, lo), hi)
    return [start] * len(lines)


def _visible(line):
    """去掉行尾不印的逗號、句號、頓號。"""
    end = len(line)
    while end > 0 and line[end - 1][0] == "p" and line[end - 1][1] in DROP_AT_LINE_END:
        end -= 1
    return line[:end]


def _break_cost(prev, nxt):
    """在 prev 與 nxt 之間換行的成本；None＝禁止（禁則）。越小越像自然的語意停頓。"""
    p, n = prev[1][-1:], nxt[1][:1]
    if n in NO_START or p in NO_END:
        return None
    if p in DROP_AT_LINE_END:
        return -3.0                 # 逗號、句號後面：最自然的斷點
    if prev[0] == "t" or p in BREAK_AFTER or p in "！？!?♪♡☆★♥❤":
        return 0.0
    cost = 4.0                      # 一般兩個字之間：可能切斷詞
    if n in CLING_START:
        cost += 5.0
    if p in CLING_START:
        cost -= 1.5                 # 語助詞之後換行比較自然
    if ord(p or " ") < 0x80 and ord(n or " ") < 0x80:
        cost += 10.0
    return cost


_WORDS = None


def _zh_words():
    """常用詞表（2～4 字，繁簡都有），用來避免把一個詞拆到兩行。取自 jieba 詞典（MIT），見 c2t/data/README。"""
    global _WORDS
    if _WORDS is None:
        import gzip
        path = Path(__file__).with_name("data") / "zh_words.txt.gz"
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                _WORDS = frozenset(fh.read().split())
        except OSError:
            _WORDS = frozenset()
    return _WORDS


def _inside_word(text, pos):
    """在 text[pos] 前面換行會不會切開一個常用詞。"""
    words = _zh_words()
    if not words or pos <= 0 or pos >= len(text):
        return False
    for a in range(max(0, pos - 3), pos):
        for b in range(pos + 1, min(len(text), a + 4) + 1):
            if text[a:b] in words:
                return True
    return False


WORD_SPLIT_COST = 6.0


def _weight(line):
    return sum(_unit_weight(u) for u in line)


def break_semantic(units, caps):
    """把 units 斷成恰好 len(caps) 行（欄），每行不超過 caps[i] 個字（行尾不印的逗號句號不算）。

    硬性條件：禁則、手動換行、最後一行不能只有一個字（整段很短時除外）。
    在此之上挑成本最低的：在逗號句號等語意停頓處斷、不切開語助詞、各行長度平均。
    回傳 (lines, cost)；排不下回傳 (None, None)。"""
    n = len(caps)
    if n < 1:
        return None, None
    forced, seq = set(), []
    for u in units:
        if u[0] == "br":
            if seq:
                forced.add(len(seq))
            continue
        seq.append(u)
    N = len(seq)
    if N == 0:
        return [[] for _ in range(n)], 0.0
    if N < n:
        return None, None
    bcost = [None] * (N + 1)
    flat, offs = "", []
    for u in seq:
        offs.append(len(flat))
        flat += u[1]
    for k in range(1, N):
        if k in forced:
            bcost[k] = 0.0
            continue
        c = _break_cost(seq[k - 1], seq[k])
        if c is not None and c > 0 and _inside_word(flat, offs[k]):
            c += WORD_SPLIT_COST
        bcost[k] = c
    total_w = _weight(seq)
    total_span = sum(_span(_visible([u])) if u[0] != "p" else u[2] for u in seq)
    mean = total_span / n
    forced_sorted = sorted(forced)
    INF = float("inf")
    best = [[INF] * (n + 1) for _ in range(N + 1)]
    back = [[-1] * (n + 1) for _ in range(N + 1)]
    best[0][0] = 0.0
    for m in range(1, n + 1):
        last = m == n
        cap = caps[m - 1] + 1e-6
        for j in range(1, N + 1):
            if j < N and (bcost[j] is None):
                continue
            if last and j != N:
                continue
            for i in range(j - 1, -1, -1):
                if best[i][m - 1] == INF:
                    if any(i < f < j for f in forced_sorted):
                        break
                    continue
                if any(i < f < j for f in forced_sorted):
                    break       # 不能跨過手動換行
                line = seq[i:j]
                vis = _visible(line)
                sp = _span(vis)
                if sp > cap:
                    break       # 再往前只會更長
                if not vis:
                    continue
                w = _weight(vis)
                cost = best[i][m - 1] + (bcost[j] if j < N else 0.0)
                if last:
                    if n > 1 and w <= 1.0 and total_w > 2.0:
                        continue          # 末行至少要兩個字
                    cost += BALANCE * max(0.0, sp - mean) ** 2
                else:
                    cost += BALANCE * (sp - mean) ** 2
                    if w <= 1.0 and total_w > 2.0:
                        cost += 8.0
                if cost < best[j][m]:
                    best[j][m] = cost
                    back[j][m] = i
    if best[N][n] == INF:
        return None, None
    lines, j = [], N
    for m in range(n, 0, -1):
        i = back[j][m]
        lines.append(_visible(seq[i:j]))
        j = i
    return lines[::-1], best[N][n]


def _aligned_caps(slots, cell):
    """各欄對齊同一個起點時，每欄最多放幾個字。"""
    lo = max(s for _c, s, _e in slots)
    return [max(0.0, (e - lo) / cell) for _c, _s, e in slots]


def _layouts_at(units, region, cell, vertical, total_span):
    """固定字級下每種欄（行）數的最佳排法。"""
    found = []
    extent = region.w if vertical else region.h
    gap = COL_GAP if vertical else ROW_GAP
    n_max = max(1, int((extent + gap * cell) / (cell * (1.0 + gap)) + 1e-6))
    for n in range(1, n_max + 1):
        slots = region.slots(cell, n, vertical)
        if slots is None:
            continue
        caps = _aligned_caps(slots, cell)
        if min(caps) < 1 or sum(caps) + 1.0 < total_span * 0.8:
            continue
        lines, cost = break_semantic(units, caps)
        if lines is None:
            continue
        found.append(TextLayout(cell, lines, slots, region, vertical, cost=cost))
    return found


def _pick(layouts):
    """同一字級下挑成本最低的排法（成本相同時欄數少的優先）。"""
    if not layouts:
        return None
    return min(layouts, key=lambda l: (l.cost + 0.3 * len(l.lines), len(l.lines)))


def _forced_layout(units, region, cell, vertical):
    """字級已固定（例如使用者放大）而放不下時，仍給一個排法，允許超出。"""
    lines = None
    for n in range(1, 200):
        slots = region.slots(cell, n, vertical, strict=False)
        caps = [max(1, int((e - s) / cell + 1e-6)) for _c, s, e in slots]
        lines = [_visible(line) or line for line in break_lines(units, caps)]
        if len(lines) <= n:
            slots = region.slots(cell, len(lines), vertical, strict=False)
            return TextLayout(cell, lines, slots, region, vertical, fits=False)
    return TextLayout(cell, lines, region.slots(cell, len(lines), vertical, strict=False), region, vertical, fits=False)


# 字級與斷行的取捨：字級每縮小 1%，要換到 0.6 分以上的斷行成本才值得（切開一個詞約 10 分），最多縮到 85%
SIZE_TRADE = 60.0
BALANCE = 0.15   # 各行長度不平均的成本權重
SIZE_FLOOR = 0.85


def layout_text(text, region, vertical=True, scale=1.0, max_cell=88.0, min_cell=9.0):
    """在 region 內找最好的排法。優先順序：放得下與禁則、各欄起點對齊、末行不只一個字（硬性）
    → 字級盡量大 → 在語意停頓處換行、各行平均。回傳 TextLayout。"""
    units = tokenize(text, vertical=vertical)
    if not units:
        return TextLayout(14.0, [[]], [], region, vertical)
    total = max(1.0, sum(u[2] for u in units if u[0] != "br"))
    upper = min(float(max_cell), math.sqrt(region.area / total), float(max(region.w, region.h)))
    upper = max(upper, min_cell)
    best, chosen, cell = None, None, upper
    while cell >= min_cell - 1e-6:
        lay = _pick(_layouts_at(units, region, cell, vertical, total))
        if lay is not None:
            if best is None:
                best = chosen = lay
            score = lay.cost + SIZE_TRADE * (1.0 - lay.cell / best.cell)
            if score < chosen.cost + SIZE_TRADE * (1.0 - chosen.cell / best.cell) - 1e-6:
                chosen = lay
        if best is not None and cell < best.cell * SIZE_FLOOR:
            break
        cell -= max(0.5, cell * 0.015)
    if chosen is None:
        chosen = _forced_layout(units, region, min_cell, vertical)
    scale = float(scale or 1.0)
    if abs(scale - 1.0) > 1e-3:
        target = max(8.0, min(160.0, chosen.cell * scale))
        lay = _pick(_layouts_at(units, region, target, vertical, total))
        chosen = lay if lay is not None else _forced_layout(units, region, target, vertical)
    return chosen


def block_size(lines, cell, vertical=True):
    if vertical:
        cols = len(lines)
        w = cols * cell + max(0, cols - 1) * COL_GAP * cell
        h = max((_span(l) for l in lines), default=1.0) * cell
        return w, h
    rows = len(lines)
    w = max((_span(l) for l in lines), default=1.0) * cell
    h = rows * cell + max(0, rows - 1) * ROW_GAP * cell
    return w, h


def fit_text_in_box(text, box_w, box_h, vertical=True, scale=1.0, fill_ratio=0.90, max_cell=72.0):
    """在指定寬高的方框內自動計算最適字級與斷行。回傳 (cell, lines)。"""
    region = TextRegion.rect(max(12.0, box_w * float(fill_ratio)), max(12.0, box_h * float(fill_ratio)))
    lay = layout_text(text, region, vertical=vertical, scale=scale, max_cell=max_cell)
    return lay.cell, lay.lines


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


def _tcy_font(role, cell, text):
    """縦中横（短英文／數字）的字型：預設 0.72 字級；比一欄寬就自動縮小，不超出欄寬。"""
    size = max(8, int(round(cell * 0.72)))
    font = pick_font_for_text(role, size, text)
    limit = max(1.0, cell * 0.98)
    try:
        width = float(font.getlength(text))
    except (AttributeError, OSError):
        width = 0.0
    if width > limit:
        size = max(6, int(math.floor(size * limit / width)))
        font = pick_font_for_text(role, size, text)
    return font


def _draw_ink_centered(canvas, text, cx, cy, font, fill, halo_color=None, halo_w=0, rotate=False):
    """把字形實際的墨跡（不是字框）中心放在 (cx, cy)：直排的逗號句號、刪節號、破折號才會在欄正中央。"""
    pad = max(6, halo_w + 4)
    fsize = getattr(font, "size", 16)
    tmp_size = min(2048, max(16, int(fsize * (min(len(text), 20) + 2)) + pad * 2))
    layer = Image.new("RGBA", (tmp_size, tmp_size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    mid = tmp_size / 2
    if halo_color and halo_w > 0:
        d.text((mid, mid), text, font=font, fill=halo_color, anchor="mm", stroke_width=halo_w, stroke_fill=halo_color)
    d.text((mid, mid), text, font=font, fill=fill, anchor="mm")
    if rotate:
        layer = layer.rotate(-90, resample=Image.Resampling.BICUBIC, expand=False)
    bbox = layer.getchannel("A").getbbox()
    if not bbox:
        return
    ix, iy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
    _composite_clipped(canvas, layer, int(round(cx - ix)), int(round(cy - iy)))


def shape_region(box_px, bg_mode, fill_ratio=0.90):
    """沒有偵測到對話框時的可放字範圍：橢圓底就用橢圓，其餘用外框乘上留白比例。"""
    x0, y0, x1, y1 = box_px
    bw, bh = max(1.0, x1 - x0), max(1.0, y1 - y0)
    if bg_mode in ("ellipse", "white_ellipse", "bubble"):
        # 橢圓底比外框略大（見 _draw_bg_shape），內縮一點留給邊線
        grow = 1.08 if bg_mode != "bubble" else 1.0
        k = 0.94 if bg_mode == "bubble" else 0.97
        ew, eh = bw * grow * k, bh * grow * k
        return TextRegion.ellipse(ew, eh, x0 + (bw - ew) / 2.0, y0 + (bh - eh) / 2.0)
    uw, uh = max(12.0, bw * float(fill_ratio)), max(12.0, bh * float(fill_ratio))
    return TextRegion.rect(uw, uh, x0 + (bw - uw) / 2.0, y0 + (bh - uh) / 2.0)


def find_bubble(gray, box_px):
    """在已擦字的底圖上找出這個文字框所在的白色對話框內部。

    gray：整頁灰階 numpy 陣列。回傳 (遮罩, 左, 上)（遮罩為該頁局部範圍的布林陣列），
    白底沒被框線圍住（例如字直接寫在背景上）或底色太深時回傳 None。
    """
    import numpy as np
    try:
        import cv2
    except ImportError:  # pragma: no cover - requirements 已列 opencv
        return None
    ph, pw = gray.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in box_px]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(pw, x1), min(ph, y1)
    bw, bh = x1 - x0, y1 - y0
    if bw < 8 or bh < 8:
        return None
    # 先在框附近找；泡泡比框大很多（或是連在一起的雙泡泡）碰到視窗邊時再放大視窗找一次
    for grow in (0.9, 2.5):
        pad = int(max(bw, bh) * grow) + 16
        wx0, wy0, wx1, wy1 = max(0, x0 - pad), max(0, y0 - pad), min(pw, x1 + pad), min(ph, y1 + pad)
        sub = gray[wy0:wy1, wx0:wx1]
        inner = sub[y0 - wy0:y1 - wy0, x0 - wx0:x1 - wx0]
        level = float(np.median(inner))
        if level < 200:  # 深色或網點底：不是一般白色對話框
            return None
        bright = (sub >= max(150.0, level - 50.0)).astype(np.uint8)
        n, labels = cv2.connectedComponents(bright, connectivity=4)
        counts = np.bincount(labels[y0 - wy0:y1 - wy0, x0 - wx0:x1 - wx0].ravel(), minlength=n)
        counts[0] = 0
        lab = int(counts.argmax())
        if counts[lab] < 0.6 * inner.size:
            return None
        comp = labels == lab
        # 碰到視窗邊（但不是頁面邊）代表白底沒有被框線圍住
        open_edge = (wy0 > 0 and comp[0].any()) or (wy1 < ph and comp[-1].any()) \
            or (wx0 > 0 and comp[:, 0].any()) or (wx1 < pw and comp[:, -1].any())
        if not open_edge:
            break
    else:
        return None
    # 太大的封閉白底多半是整格空白的分格而不是對話框，字會被搬離原位，不採用
    if comp.sum() > 12 * bw * bh:
        return None
    # 補洞：沒擦乾淨的小點、愛心符號等
    hn, hl = cv2.connectedComponents((~comp).astype(np.uint8), connectivity=4)
    keep = np.ones(hn, dtype=bool)
    keep[0] = False
    keep[np.unique(np.concatenate([hl[0], hl[-1], hl[:, 0], hl[:, -1]]))] = False
    comp |= keep[hl]
    return comp, wx0, wy0


def bubble_contains(bubble, box_px):
    """文字框中心是否落在這個對話框裡。"""
    comp, ox, oy = bubble
    cx = int((box_px[0] + box_px[2]) / 2.0) - ox
    cy = int((box_px[1] + box_px[3]) / 2.0) - oy
    return 0 <= cy < comp.shape[0] and 0 <= cx < comp.shape[1] and bool(comp[cy, cx])


def _split_by_lobes(comp, ox, oy, boxes):
    """雙泡泡（中間有細腰）：把泡泡往內縮到斷成幾塊，每個框認領重疊最多的那一塊，再長回原本範圍。"""
    import numpy as np
    import cv2
    dist = cv2.distanceTransform(comp.astype(np.uint8), cv2.DIST_L2, 5)
    peak = float(dist.max())
    if peak < 4:
        return None
    for frac in (0.35, 0.5, 0.6, 0.7, 0.8):
        n, cores = cv2.connectedComponents((dist > peak * frac).astype(np.uint8), connectivity=8)
        if n - 1 < len(boxes):
            continue
        overlap = np.zeros((len(boxes), n))
        for i, (x0, y0, x1, y1) in enumerate(boxes):
            sub = cores[max(0, int(y0) - oy):max(0, int(y1) - oy), max(0, int(x0) - ox):max(0, int(x1) - ox)]
            overlap[i] = np.bincount(sub.ravel(), minlength=n)[:n]
        overlap[:, 0] = 0
        cand = [k for k in range(1, n) if overlap[:, k].max() > 0][:8]
        if len(cand) < len(boxes):
            continue
        # 每個框各認領一塊、總重疊最大的分法
        picks = max(itertools.permutations(cand, len(boxes)),
                    key=lambda ks: (all(overlap[i, k] > 0 for i, k in enumerate(ks)), sum(overlap[i, k] for i, k in enumerate(ks))))
        if not all(overlap[i, k] > 0 for i, k in enumerate(picks)):
            continue
        far = np.stack([cv2.distanceTransform((cores != k).astype(np.uint8), cv2.DIST_L2, 5) for k in picks])
        owner = np.argmin(far, axis=0)
        return [(comp & (owner == i), ox, oy) for i in range(len(boxes))]
    return None


def split_bubble(bubble, boxes):
    """同一個對話框裡有好幾個文字框時切給各框，回傳與 boxes 同順序的 [(遮罩, 左, 上)]。
    連在一起的雙泡泡依細腰切開；同一個圓泡泡裡的多段則依「離哪個框最近」分。"""
    import numpy as np
    comp, ox, oy = bubble
    if len(boxes) <= 1:
        return [bubble]
    lobes = _split_by_lobes(comp, ox, oy, boxes)
    if lobes is not None:
        return lobes
    yy, xx = np.mgrid[0:comp.shape[0], 0:comp.shape[1]]
    xx = xx + ox + 0.5
    yy = yy + oy + 0.5
    scores = []
    for x0, y0, x1, y1 in boxes:
        dx = np.maximum(np.maximum(x0 - xx, 0), xx - x1)
        dy = np.maximum(np.maximum(y0 - yy, 0), yy - y1)
        dc = np.hypot(xx - (x0 + x1) / 2.0, yy - (y0 + y1) / 2.0)
        scores.append(np.hypot(dx, dy) + 1e-3 * dc)  # 框重疊處以中心距離決定
    owner = np.argmin(np.stack(scores), axis=0)
    return [(comp & (owner == k), ox, oy) for k in range(len(boxes))]


def bubble_region(bubble):
    """對話框內部往內留邊（短邊的 5%，3～16px）後當作可放字範圍。"""
    import numpy as np
    import cv2
    comp, ox, oy = bubble
    ys, xs = np.nonzero(comp)
    if not len(xs):
        return None
    short = min(int(ys.max() - ys.min()) + 1, int(xs.max() - xs.min()) + 1)
    margin = int(min(16, max(3, round(0.05 * short))))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * margin + 1, 2 * margin + 1))
    inner = cv2.erode(comp.astype(np.uint8), kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
    if not inner.any():
        return None
    return TextRegion(inner, ox, oy)


def draw_text_block(canvas, box_px, text, *, role="dialogue", vertical=True, scale=1.0,
                    fg=(18, 18, 18), halo_color=None, halo_w=0, fill_ratio=0.90,
                    region=None, max_cell=88.0):
    if region is None:
        region = shape_region(box_px, "rect", fill_ratio)
    lay = layout_text(text, region, vertical=vertical, scale=scale, max_cell=max_cell)
    cell, lines = lay.cell, lay.lines
    draw = ImageDraw.Draw(canvas)
    fill = (*fg, 255)
    halo = (*halo_color, 255) if halo_color else None
    ox, oy = region.ox, region.oy

    if vertical:
        for line, (sx, s, e), top in zip(lines, lay.slots, lay.starts):
            x = ox + sx
            y = oy + top
            for kind, txt, span in line:
                uy = y + span * cell / 2.0
                if txt and all(ch in INK_CENTER for ch in txt):
                    # 標點、刪節號、破折號：字形墨跡放在這一欄的正中央
                    u_font = pick_font_for_text(role, cell, txt)
                    _draw_ink_centered(canvas, txt, x, uy, u_font, fill, halo, halo_w, rotate=kind == "r")
                elif kind == "r":
                    u_font = pick_font_for_text(role, cell, txt)
                    _draw_rotated_unit(canvas, txt, x, uy, u_font, fill, halo, halo_w)
                elif kind == "t":
                    t_font = _tcy_font(role, cell, txt)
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
        for line, (sy, s, e), left in zip(lines, lay.slots, lay.starts):
            txt = "".join(u[1] for u in line)
            x, y = ox + left, oy + sy
            row_font = pick_font_for_text(role, cell, txt)
            if halo and halo_w > 0:
                draw.text((x, y), txt, font=row_font, fill=halo, anchor="lm", stroke_width=halo_w, stroke_fill=halo)
            draw.text((x, y), txt, font=row_font, fill=fill, anchor="lm")
    return {"cell": round(cell, 1), "lines": len(lines), "fits": lay.fits, "widow": lay.widow}


def iter_items(ocr_data):
    """依序迭代頁面中所有 (panel_idx, item_idx, item)。"""
    for pi, panel in enumerate((ocr_data or {}).get("panels") or []):
        if not isinstance(panel, dict):
            continue
        for ii, item in enumerate(panel.get("items") or []):
            if isinstance(item, dict):
                yield pi, ii, item


def _near_box(region, box_px, slack=0.35):
    """排字中心是否還在原本文字框附近（框往外放寬 slack 倍的寬高）。"""
    x0, y0, x1, y1 = box_px
    bw, bh = x1 - x0, y1 - y0
    cx, cy = region.ox + region.cx, region.oy + region.cy
    return x0 - bw * slack <= cx <= x1 + bw * slack and y0 - bh * slack <= cy <= y1 + bh * slack


def anchored_region(bubble, box_px):
    """對話框內可放字範圍，但排字中心必須留在原本的文字框附近。

    白底沒有被框線完全圍住時（例如白色液體連到白色的臉、頭髮的空白），連通的白色範圍會比對話框大得多，
    排字中心（最寬那一塊的正中間）就會跑到框外、蓋在圖上。這時先把範圍限制在框周圍再找一次，
    還是偏掉就回傳 None，改照原本的文字框排。"""
    import numpy as np
    reg = bubble_region(bubble)
    if reg is not None and _near_box(reg, box_px):
        return reg
    comp, ox, oy = bubble
    x0, y0, x1, y1 = box_px
    px, py = 0.25 * (x1 - x0), 0.25 * (y1 - y0)
    near = np.zeros_like(comp)
    a, b = max(0, int(y0 - py) - oy), max(0, int(math.ceil(y1 + py)) - oy)
    c, d = max(0, int(x0 - px) - ox), max(0, int(math.ceil(x1 + px)) - ox)
    near[a:b, c:d] = True
    reg = bubble_region((comp & near, ox, oy))
    if reg is not None and _near_box(reg, box_px):
        return reg
    return None


def _wants_bubble(layout, kind, text):
    """只有透明底（auto／none）、沒有旋轉的對白、心聲與旁白才往外找對話框。"""
    raw_bg = str(layout.get("bg") or "").strip().lower()
    return bool(text) and kind in ("speech", "thought", "narration") and raw_bg in ("", "auto", "none") \
        and abs(float(layout.get("angle") or 0.0)) < 0.1


def _max_cell_for(item, box_px, page_w):
    """字級上限：以原文字數估出原稿字的大小，最多放大到 1.5 倍，避免短句在大泡泡裡變得過大。"""
    x0, y0, x1, y1 = box_px
    cap = max(24.0, float(page_w) * 0.07)
    orig = "".join(ch for ch in str(item.get("original") or "") if not ch.isspace())
    if orig:
        est = math.sqrt(max(1.0, (x1 - x0) * (y1 - y0)) / (len(orig) * 1.1))
        cap = min(cap, max(24.0, est * 1.5))
    return cap


KIND_LABEL = {"speech": "對話", "thought": "內心", "narration": "旁白", "sfx": "狀聲詞", "sign": "告示", "mask": "遮罩"}


def render_page(image_path, ocr_data, *, reading="rtl", out_path=None, clean_base=False, layers=None):
    """將一頁 OCR 譯文依各 item 的 bbox 嵌字到圖片上。回傳 PIL Image（RGB）。

    layers 傳入一個 list 時，每個文字框另外畫在自己的透明圖層上並依序加進去
    （{"name", "image": RGBA, "left", "top"}，只裁出實際有畫的範圍），給分層 PSD 匯出用。"""
    with Image.open(image_path) as src:
        src.load()
        base = src.convert("RGBA")
    w, h = base.size
    rgb_ref = base.convert("RGB")
    default_vert = str(reading or "rtl").lower() != "ltr"

    entries = []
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
        entries.append((item, layout, kind, text, (x0, y0, x1, y1)))

    # 已擦字的底圖：找出每個框所在的對話框。同一個泡泡被偵測成好幾個框（常見於連在一起的雙泡泡）時，
    # 每個像素分給最近的那個框，各自排在自己那一塊，不會互相重疊。
    regions = {}
    if clean_base:
        import numpy as np
        gray = np.asarray(rgb_ref.convert("L"))
        done = set()
        for idx, (item, layout, kind, text, box) in enumerate(entries):
            if idx in done or not _wants_bubble(layout, kind, text):
                continue
            bub = find_bubble(gray, box)
            if bub is None:
                continue
            group = [idx] + [j for j in range(len(entries))
                             if j != idx and j not in done and bubble_contains(bub, entries[j][4])]
            parts = split_bubble(bub, [entries[j][4] for j in group])
            for j, part in zip(group, parts):
                done.add(j)
                # 同泡泡裡不能往外找的框（例如有底色、旋轉）只是佔位，照原本方式排
                reg = anchored_region(part, entries[j][4]) if _wants_bubble(entries[j][1], entries[j][2], entries[j][3]) else None
                if reg is not None:
                    regions[j] = reg

    for idx, (item, layout, kind, text, (x0, y0, x1, y1)) in enumerate(entries):
        target = base if layers is None else Image.new("RGBA", base.size, (0, 0, 0, 0))
        _render_item(base, target, rgb_ref, regions, idx, item, layout, kind, text, (x0, y0, x1, y1),
                     default_vert, clean_base, w)
        if layers is not None:
            base.alpha_composite(target)
            bbox = target.getchannel("A").getbbox()
            if bbox:
                label = KIND_LABEL.get(kind, kind)
                short = text.replace("\n", " ")
                short = short if len(short) <= 16 else short[:15] + "…"
                layers.append({"name": "%02d %s：%s" % (len(layers) + 1, label, short or label),
                               "image": target.crop(bbox), "left": bbox[0], "top": bbox[1]})

    result = base.convert("RGB")
    if out_path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_name(out_path.name + ".tmp")
        result.save(tmp, format="PNG")
        tmp.replace(out_path)
    return result


def _render_item(base, target, rgb_ref, regions, idx, item, layout, kind, text, box, default_vert, clean_base, w):
    """把一個文字框（含底色形狀）畫到 target（一般就是整頁 base；分層匯出時是獨立的透明圖層）。"""
    x0, y0, x1, y1 = box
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
    max_cell = _max_cell_for(item, (x0, y0, x1, y1), w)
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
                region=shape_region(lbox, bg_mode, fill_ratio), max_cell=max_cell,
            )
        rotated = layer.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        _composite_clipped(target, rotated, int(round(cx - diag / 2.0)), int(round(cy - diag / 2.0)))
    else:
        _draw_bg_shape(ImageDraw.Draw(target), (x0, y0, x1, y1), bg_mode, bg_rgb)
        if text:
            # 整個對話框當可放字範圍，字可以比原本的日文框大
            region = regions.get(idx)
            if region is None:
                region = shape_region((x0, y0, x1, y1), bg_mode, fill_ratio)
            draw_text_block(
                target, (x0, y0, x1, y1), text,
                role=role, vertical=vertical, scale=scale,
                fg=fg_rgb, halo_color=halo_color, halo_w=halo_w, fill_ratio=fill_ratio,
                region=region, max_cell=max_cell,
            )

def render_page_png_bytes(image_path, ocr_data, *, reading="rtl", clean_base=False):
    img = render_page(image_path, ocr_data, reading=reading, clean_base=clean_base)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
