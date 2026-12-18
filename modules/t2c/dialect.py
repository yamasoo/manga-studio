"""MOSS 提示詞方言：句式、詞表與黑白專案的實戰防呆規則。

詞表放在 data/prompt_dialect.json，優先序「內建 ← config.json 的 prompt_dialect ← project.yaml 的 prompt_dialect
（或 prompt_dialect_file 指到的 JSON）」，字串整句取代、物件逐鍵疊加。compile.py 的 SHOT／ANGLE／NO_FRAME 等
模組常數仍然存在（取自內建），沒有覆寫時行為與以前完全一樣。

防呆規則（來源：評估報告引用的 MOSS 實測）：
1. 黑白網點專案的顏色詞會讓 MOSS 局部溢色 → find_color_words() 偵測、mono_sanitize() 依對照表淨化（預設只警告，
   mono_color_filter 開了才改寫提示詞）。
2. 局部特寫（分鏡 characters 的 detail: true）編成 label "object"，避免模型把框理解成「要畫完整人物」而長出多餘的頭。
3. 多角色時從第二位起可加對比句（contrast_prefix；預設空＝關閉，打開會讓既有圖變成「過期」）。
4. 髮型別名混用（ponytail／pony tail）→ hair_aliases() 找出來，bible_check 提醒統一。
"""
import copy
import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
DEFAULT_FILE = DATA / "prompt_dialect.json"
HAIR_FILE = DATA / "hair_tags.json"
OBJECT_KEYS = ("shot", "angle", "break_frame_hint", "mono_color_map")
STRING_KEYS = ("no_frame", "no_lettering", "extra_look", "cast_none", "cast_some", "detail_prefix", "contrast_prefix")
MONO_HINTS = re.compile(r"black and white|black-and-white|monochrome|greyscale|grayscale|screentone|b/w", re.I)


class DialectError(Exception):
    """給人看的錯誤訊息。"""


def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DialectError("找不到提示詞方言檔：%s" % path)
    except (OSError, ValueError) as error:
        raise DialectError("提示詞方言檔 %s 讀不了：%s" % (path, error))
    if not isinstance(data, dict):
        raise DialectError("提示詞方言檔 %s 最外層要是物件" % path)
    return data


_DEFAULT = None
GLOBAL_CFG = {}          # 伺服器每次讀到 config.json 時由 set_global() 更新，compile 用它疊「全域覆寫」


def set_global(cfg):
    global GLOBAL_CFG
    GLOBAL_CFG = cfg if isinstance(cfg, dict) else {}


def builtin():
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = {k: v for k, v in _load(DEFAULT_FILE).items() if not k.startswith("_")}
    return copy.deepcopy(_DEFAULT)


def _apply(base, override, label):
    if override is None:
        return base
    if not isinstance(override, dict):
        raise DialectError("%s 要是物件" % label)
    for key, value in override.items():
        if str(key).startswith("_"):
            continue
        if key in OBJECT_KEYS:
            if not isinstance(value, dict):
                raise DialectError("%s.%s 要是物件" % (label, key))
            base[key].update({str(k): str(v) for k, v in value.items()})
        elif key in STRING_KEYS:
            if not isinstance(value, str):
                raise DialectError("%s.%s 要是文字" % (label, key))
            base[key] = value.strip()
        elif key == "mono_color_filter":
            if not isinstance(value, bool):
                raise DialectError("%s.mono_color_filter 要是 true／false" % label)
            base[key] = value
        else:
            raise DialectError("%s 不認得的鍵「%s」（可用：%s）" % (label, key, "、".join(OBJECT_KEYS + STRING_KEYS + ("mono_color_filter",))))
    return base


def resolve(global_cfg=None, project_cfg=None, project_root=None):
    """合併後的方言 dict。"""
    out = _apply(builtin(), (global_cfg or {}).get("prompt_dialect"), "config.json 的 prompt_dialect")
    pc = project_cfg or {}
    file = str(pc.get("prompt_dialect_file") or "").strip()
    if file:
        path = Path(file)
        if not path.is_absolute() and project_root:
            path = Path(project_root) / path
        out = _apply(out, _load(path), "prompt_dialect_file")
    return _apply(out, pc.get("prompt_dialect"), "project.yaml 的 prompt_dialect")


# ---------------------------------------------------------------------------------------- 黑白防呆

def is_mono(style_text="", meta=(), gray=False):
    """這個專案是不是黑白網點：畫風預設集的 gray 旗標，或畫風／meta 提到黑白、網點。"""
    return bool(gray) or bool(MONO_HINTS.search(" ".join([str(style_text or "")] + [str(m) for m in meta or ()])))


def _color_pattern(color_map):
    keys = sorted(color_map, key=len, reverse=True)
    return re.compile(r"\b(%s)\b" % "|".join(re.escape(k) for k in keys), re.I) if keys else None


def find_color_words(text, color_map=None):
    """text 裡會讓黑白頁溢色的詞（小寫、去重、依出現順序）。black／white 本身不算。"""
    color_map = color_map or builtin()["mono_color_map"]
    skip = {k for k, v in color_map.items() if k == v}
    pattern = _color_pattern(color_map)
    seen = []
    for m in (pattern.finditer(str(text or "")) if pattern else []):
        word = m.group(1).lower()
        if word not in skip and word not in seen:
            seen.append(word)
    return seen


def mono_sanitize(text, color_map=None):
    """依對照表把顏色詞換成黑白語意（長詞優先）。"""
    color_map = color_map or builtin()["mono_color_map"]
    pattern = _color_pattern(color_map)
    if not pattern:
        return text
    return pattern.sub(lambda m: color_map[m.group(1).lower()] if m.group(1).lower() in color_map else m.group(1), str(text or ""))


# ---------------------------------------------------------------------------------------- 髮型詞庫

_HAIR = None


def hair_table():
    global _HAIR
    if _HAIR is None:
        _HAIR = {k: v for k, v in _load(HAIR_FILE).items() if not k.startswith("_")}
    return _HAIR


def _has(low, term):
    return re.search(r"(?<![a-z-])%s(?![a-z-])" % re.escape(term), low) is not None


def hair_aliases(text):
    """text 裡用到的髮型別名 → [(別名, 標準詞)]。已經寫了標準詞、或別名只是標準詞的一部分（bob／bob cut）就不報。"""
    low = str(text or "").lower()
    out = []
    for canon, aliases in hair_table()["canonical"].items():
        for alias in aliases:
            if _has(low, alias) and not (alias in canon and _has(low, canon)):
                out.append((alias, canon))
    return out


def hair_hints(text):
    """(有硬辨識標記嗎, 抽象氣質詞清單)。"""
    table = hair_table()
    low = str(text or "").lower()
    has_marker = any(re.search(r"\b%s\b" % re.escape(w), low) for w in table["hard_markers"])
    abstract = [w for w in table["abstract_words"] if re.search(r"\b%s\b" % re.escape(w), low)]
    return has_marker, abstract
