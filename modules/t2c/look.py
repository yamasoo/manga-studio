"""角色外觀的分段（docs/06 決策記錄 D4、docs/07 微調簡報步驟 2、docs/reports/01 的「卡片要分八段」）。

一個角色的外觀有兩種寫法，兩種都要能讀：
    sections: {head, body, upper, lower, accessory}      新的：每一段是英文短語清單
    look_en: 一整句英文                                  舊的：整段逐字貼進提示詞
有 sections 就用 sections，沒有就退回 look_en。服裝同理：
    outfits: {id: {top: [...], bottom: [...], set: [...], notes: 中文說明}}
    outfits: {id: "He wears …"}                          舊的：一整句

`caption_parts()` 是唯一決定「這一格要送哪幾段」的地方：分鏡的 shot 決定段，動作／表情由分鏡給。
`fingerprint()` 給帳單軌用：記下這一格用了哪幾段、每段的指紋，卡片改了就算得出哪幾格過期。
只用標準函式庫。
"""
import hashlib
from pathlib import Path

SECTIONS = ("head", "body", "upper", "lower", "accessory")
OUTFIT_PARTS = ("top", "bottom", "set")
SECTION_TEXT = {"head": "頭部", "body": "身形", "upper": "上半身", "lower": "下半身", "accessory": "飾品"}
OUTFIT_TEXT = {"top": "上著", "bottom": "下著", "set": "套裝"}

# 分鏡的 shot → 送哪幾段（docs/reports/01_build_book_flow.md 的「按鏡頭挑段落」）。
# 特寫送全身外觀會稀釋提示詞；同一個角色的臉在任何鏡頭都來自同一段 head 文字。
SHOT_SECTIONS = {
    "extreme_close": ("head",),
    "close": ("head", "accessory"),
    "medium": ("head", "upper", "accessory"),
    "full": ("head", "body", "upper", "lower", "accessory"),
    "wide": ("head", "body", "upper", "lower", "accessory"),
    "extreme_wide": SECTIONS,
}
SHOT_OUTFIT = {
    "extreme_close": (),
    "close": (),
    "medium": ("top",),
    "full": ("top", "bottom"),
    "wide": ("top", "bottom"),
    "extreme_wide": OUTFIT_PARTS,
}
DEFAULT_SHOT = "medium"


def _phrases(value):
    """字串或字串清單 → 乾淨的短語清單（空白收斂、去掉空字串）。"""
    items = value if isinstance(value, (list, tuple)) else ([value] if value else [])
    out = []
    for item in items:
        text = " ".join(str(item or "").split())
        if text:
            out.append(text)
    return tuple(out)


def sections(card):
    """卡片的 sections：{段名: (短語…)}，只留真的有內容的段。沒有 sections 就是空的。"""
    raw = (card or {}).get("sections")
    if not isinstance(raw, dict):
        return {}
    out = {}
    for name in SECTIONS:
        parts = _phrases(raw.get(name))
        if parts:
            out[name] = parts
    return out


def has_sections(card):
    return bool(sections(card))


def look_en(card):
    """整段外觀文字：有 sections 就用全部段落接起來，沒有就用 look_en。
    這是相容層：分鏡提示詞以外的讀者（LLM 的上下文、卡片清單）用它就好。"""
    card = card or {}
    parts = sections(card)
    if parts:
        return ", ".join(phrase for name in SECTIONS for phrase in parts.get(name, ()))
    return " ".join(str(card.get("look_en") or "").split())


def variants(card):
    """角色卡的 variants：{id: {"sections": {段: ("append"|"replace", (短語…))}, "note": 中文說明}}。

    非服裝維度的狀態差分（年齡階段、臨時換髮型、戰損…），編譯時疊在基底 sections 上，不用複製整張角色卡
    （複製會讓五官漂移）。段的值是清單＝接在基底那段後面；寫成 {"replace": [...]} ＝整段取代。
    note 只給人看，不進提示詞。"""
    raw = (card or {}).get("variants")
    out = {}
    if not isinstance(raw, dict):
        return out
    for vid, spec in raw.items():
        if not isinstance(spec, dict):
            continue
        secs = {}
        for name in SECTIONS:
            value = spec.get(name)
            if isinstance(value, dict) and "replace" in value:
                phrases = _phrases(value.get("replace"))
                if phrases:
                    secs[name] = ("replace", phrases)
            else:
                phrases = _phrases(value)
                if phrases:
                    secs[name] = ("append", phrases)
        out[str(vid)] = {"sections": secs, "note": " ".join(str(spec.get("note") or "").split())}
    return out


def variant_ids(entry_value):
    """分鏡裡的 variant 欄位（字串或字串清單）→ id 元組。"""
    if not entry_value:
        return ()
    items = entry_value if isinstance(entry_value, (list, tuple)) else [entry_value]
    return tuple(str(v).strip() for v in items if str(v or "").strip())


def outfit(card, outfit_id="default"):
    """某一套服裝 → {"parts": {top: (…), bottom: (…), set: (…)}, "sentence": 舊格式的整句, "notes": 中文說明}。"""
    outfits = (card or {}).get("outfits") or {}
    raw = outfits.get(outfit_id) if isinstance(outfits, dict) else None
    notes = ((card or {}).get("outfit_notes") or {}).get(outfit_id) or ""
    if isinstance(raw, str):
        return {"parts": {}, "sentence": " ".join(raw.split()), "notes": notes, "legacy": True}
    parts = {}
    if isinstance(raw, dict):
        for name in OUTFIT_PARTS:
            items = _phrases(raw.get(name))
            if items:
                parts[name] = items
        notes = " ".join(str(raw.get("notes") or notes or "").split())
    return {"parts": parts, "sentence": "", "notes": notes, "legacy": False}


def shot_key(shot):
    """不認得的 shot 當成 medium（compile 也會照 medium 寫進提示詞）。"""
    shot = str(shot or "")
    return shot if shot in SHOT_SECTIONS else DEFAULT_SHOT


OUTFIT_NONE = "none"
OUTFIT_STATES = ("normal", "disheveled", "partial", "nude")
OUTFIT_MODES = ("keep", "bottom_only", "skip", "none")   # none＝這個分級禁用（例如 all_ages 不准全裸），compile 會擋
RATINGS = ("all_ages", "ecchi", "nsfw")
OUTFIT_STATES_FILE = Path(__file__).resolve().parent / "data" / "outfit_states.json"


def _read_states_json(path):
    import json
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if not str(k).startswith("_") and isinstance(v, dict)}


def _merge_state_entry(base, override):
    out = dict(base or {})
    for k, v in (override or {}).items():
        if str(k).startswith("_"):
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            merged = dict(out[k])
            merged.update(v)
            out[k] = merged
        else:
            out[k] = v
    return out


def load_outfit_states(extra_file=None, project_root=None):
    """載入著裝狀態詞庫：內建 data/outfit_states.json → 專案指定的額外 JSON 檔 → <專案>/outfit_states.json。"""
    states = _read_states_json(OUTFIT_STATES_FILE)
    if not states:
        states = {"normal": {"label": {"zh-TW": "正常穿著", "en": "Normal", "ja": "通常着衣"}, "outfit_mode": "keep"}}
    extra = str(extra_file or "").strip()
    if extra:
        p = Path(extra)
        if not p.is_absolute() and project_root is not None:
            p = Path(project_root) / p
        for k, v in _read_states_json(p).items():
            states[k] = _merge_state_entry(states.get(k), v)
    if project_root is not None:
        local_p = Path(project_root) / "outfit_states.json"
        for k, v in _read_states_json(local_p).items():
            states[k] = _merge_state_entry(states.get(k), v)
    return states


def resolve_outfit_state(states, state_id, rating="all_ages"):
    """查出某個著裝狀態在指定分級下的 (outfit_mode, positive, negative)。
    分級區塊可寫自己的 outfit_mode 覆寫狀態預設（all_ages 寫 none 表示禁用）；不認得的分級一律當 all_ages。
    安全回退：all_ages 沒有明寫分級區塊、狀態又是跳過服裝的 skip → 當成禁用，不猜成可以。"""
    sid = str(state_id or "normal").strip() or "normal"
    entry = (states or {}).get(sid)
    if not isinstance(entry, dict):
        return "keep", "", ""
    mode = str(entry.get("outfit_mode") or "keep").strip().lower()
    r = str(rating or "all_ages").strip().lower()
    if r not in RATINGS:
        r = "all_ages"
    block = entry.get(r) if isinstance(entry.get(r), dict) else (
        entry.get("default") if isinstance(entry.get("default"), dict) else (
            entry.get("all_ages") if isinstance(entry.get("all_ages"), dict) else {}
        )
    )
    block_mode = str(block.get("outfit_mode") or "").strip().lower()
    if block_mode:
        mode = block_mode
    if mode not in OUTFIT_MODES:
        mode = "keep"
    if r == "all_ages" and mode == "skip" and not isinstance(entry.get("all_ages"), dict):
        mode = "none"
    pos = str(block.get("positive") or "").strip()
    neg = str(block.get("negative") or "").strip()
    return mode, pos, neg


def normalize_outfit_state(value, states=None):
    s = str(value or "").strip()
    if not s:
        return "normal"
    if states is not None:
        return s if s in states else "normal"
    return s.lower() if s.lower() in OUTFIT_STATES else s


def caption_parts(card, shot, outfit_id="default", outfit_state="normal", outfit_mode=None, variant_ids=()):
    """這一格這一個角色要貼上的片段，依序 [{"source", "text"}]。
    source 是「哪一段」：section 名、"outfits.<id>.<part>"、"look_en"。指紋與過期清單都靠它。
    outfit_id == "none" 或 outfit_mode == "skip" 時跳過服裝段（只保留臉／髮／身形）；
    outfit_mode == "bottom_only" 時只保留結構化下身段（bottom），跳過上衣與連身段。"""
    card = card or {}
    shot = shot_key(shot)
    if outfit_mode is None:
        st = str(outfit_state or "normal").strip().lower()
        mode = "skip" if st == "nude" else ("bottom_only" if st == "partial" else "keep")
    else:
        mode = str(outfit_mode).strip().lower()
    parts = sections(card)
    out = []
    table = variants(card)
    for vid in variant_ids:
        if vid not in table:
            raise KeyError("角色「%s」沒有 variant「%s」（有：%s）" % (card.get("id"), vid, "、".join(table) or "無"))
    if parts:
        for name in SHOT_SECTIONS[shot]:
            phrases = list(parts.get(name) or ())
            sources = [name]
            for vid in variant_ids:                       # 依序疊：append 接在後面、replace 整段取代
                mode_v, extra = table[vid]["sections"].get(name, (None, ()))
                if mode_v == "replace":
                    phrases, sources = list(extra), ["variants.%s.%s" % (vid, name)]
                elif mode_v == "append":
                    phrases += list(extra)
                    sources.append("variants.%s.%s" % (vid, name))
            if phrases:
                out.append({"source": "+".join(sources), "text": ", ".join(phrases)})
    else:
        text = look_en(card)
        for vid in variant_ids:                           # 沒有 sections 的舊卡片：差分的短語直接接在整段外觀後面
            for name in SECTIONS:
                mode_v, extra = table[vid]["sections"].get(name, (None, ()))
                if extra:
                    text = "%s, %s" % (text, ", ".join(extra)) if text else ", ".join(extra)
        if text:
            out.append({"source": "look_en" + "".join("+variants.%s" % v for v in variant_ids), "text": text})
    if outfit_id == OUTFIT_NONE or mode in ("skip", "none"):
        return out
    fit = outfit(card, outfit_id)
    if mode == "bottom_only":
        if fit["parts"] and "bottom" in SHOT_OUTFIT[shot]:
            phrases = fit["parts"].get("bottom") or ()
            if phrases:
                out.append({"source": "outfits.%s.bottom" % outfit_id, "text": ", ".join(phrases)})
        return out
    if fit["sentence"]:
        out.append({"source": "outfits.%s" % outfit_id, "text": fit["sentence"]})
    elif fit["parts"]:
        for name in SHOT_OUTFIT[shot]:
            phrases = fit["parts"].get(name) or ()
            if phrases:
                out.append({"source": "outfits.%s.%s" % (outfit_id, name), "text": ", ".join(phrases)})
    return out


def _digest(text):
    return hashlib.sha1(" ".join(str(text or "").split()).encode("utf-8")).hexdigest()[:12]


def fingerprint(card, shot, outfit_id="default", outfit_state="normal", outfit_mode=None, variant_ids=()):
    """這一格這一個角色用到的每一段 → {source: 指紋}。卡片改了哪一段，比對就知道。"""
    return {part["source"]: _digest(part["text"]) for part in caption_parts(card, shot, outfit_id, outfit_state, outfit_mode, variant_ids)}


def all_sources(card, outfit_id="default"):
    """這張卡片全部的段（不受 shot 影響）：過期清單要說「改了哪一段」時用。"""
    sources = {}
    for shot in SHOT_SECTIONS:
        for source, digest in fingerprint(card, shot, outfit_id).items():
            sources.setdefault(source, digest)
    return sources
