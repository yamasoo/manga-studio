"""分鏡 JSON → 每一格的 MOSS-Image layout prompt。

設計重點（依據見 docs/01_架構與流程.md）：
1. 一格一張圖。整頁一次生成時角色容易跑錯格，解析度也被壓縮。
2. 角色外觀只從視覺聖經取，**逐字**貼進該格；LLM 寫分鏡時只寫角色 id，不寫外觀。
3. 每格的 summary 只描述這一格，並寫明這格有幾個人；不在場的角色完全不出現。
4. 台詞、旁白預設不交給 MOSS 畫（之後由嵌字程式疊上）；狀聲詞可選擇交給 MOSS（sfx_mode = "moss"）。
5. 比例座標只在這裡換成 MOSS 的 bbox（見 layout.to_moss_bbox）。
"""
import hashlib
import json
import re

from . import base_styles, cast, dialect, layout, look, promptfmt, styles

_BUILTIN = dialect.builtin()
SHOT = _BUILTIN["shot"]           # 鏡頭／角度詞表在 data/prompt_dialect.json（可被 config.json／project.yaml 的 prompt_dialect 覆寫）
ANGLE = _BUILTIN["angle"]
BUBBLE_KINDS = {"speech", "thought", "shout", "whisper", "radio", "narration"}
OFFSCREEN_KINDS = {"speech", "shout", "whisper", "radio"}   # 可以 offscreen 的種類（M1 修正）
SFX_MODES = {"overlay", "moss"}
NUMBERS = {1: "one person", 2: "two people", 3: "three people", 4: "four people", 5: "five people"}


class CompileError(Exception):
    """給人看的錯誤訊息（會列出是哪一頁哪一格）。"""


def _sentence(text):
    text = " ".join(str(text or "").split())
    if text and text[-1] not in ".!?":
        text += "."
    return text[:1].upper() + text[1:]


def _digest(text):
    return hashlib.sha1(" ".join(str(text or "").split()).encode("utf-8")).hexdigest()[:12]


def _seed(panel_id, index, base=0):
    """同一格同一個候選編號永遠得到同一個 seed，重跑結果可重現。"""
    digest = hashlib.sha256(("%s#%d" % (panel_id, index)).encode("utf-8")).hexdigest()
    return (int(digest[:8], 16) + int(base)) % 2_147_483_647


def cast_sentence(count, dia=None):
    dia = dia or _BUILTIN
    if count == 0:
        return dia["cast_none"]
    who = NUMBERS.get(count, "%d people" % count)
    return dia["cast_some"].replace("{who}", who)


NO_FRAME = _BUILTIN["no_frame"]
# 臨時角色（D9）：沒有卡片時的通用外觀。不猜性別、髮型、年齡——猜錯比空泛更貴（S1 實測）。
EXTRA_LOOK = _BUILTIN["extra_look"]
NO_LETTERING = _BUILTIN["no_lettering"]


def side_of_frame(box):
    """比例框的水平位置：left／center／right（以中心點判斷）。"""
    center = (box[0] + box[2]) / 2.0
    if center < 0.4:
        return "left"
    if center > 0.6:
        return "right"
    return "center"


def _subject(card):
    """從整段外觀判斷用 She／He／This character（S1 實測：多角色時要寫明左右，見 docs/qa/S1_出圖實測.md）。
    外觀可能是 sections（步驟 2 起）或舊的 look_en，一律走 look.look_en()。"""
    words = set(re.findall(r"[a-z]+", look.look_en(card).lower()))
    if words & {"woman", "girl", "female", "lady"}:
        return "She"
    if words & {"man", "boy", "male", "guy"}:
        return "He"
    return "This character"


def _gender(card):
    """Anima 的人數標籤用（1girl／1boy／1other），判斷和 _subject 相同。"""
    return {"She": "girl", "He": "boy"}.get(_subject(card), "other")


def _side_text(side):
    return "in the center of the frame" if side == "center" else "on the %s side of the frame" % side


def side_sentence(card, side):
    return "%s is %s." % (_subject(card), _side_text(side))


def outfit_state_spec(outfit_state, rating="all_ages", states=None):
    """回傳 (outfit_mode, positive, negative)。"""
    tbl = states if states is not None else look.load_outfit_states()
    return look.resolve_outfit_state(tbl, outfit_state, rating)


def outfit_state_hint(outfit_state, rating="all_ages", states=None):
    _, pos, _ = outfit_state_spec(outfit_state, rating, states)
    return pos


def character_caption(card, entry, side=None, shot=None, rating="all_ages", states=None):
    """角色 item 的 caption：（多角色時的左右位置）＋這一格用得上的外觀段（逐字）＋服裝／著裝狀態＋姿勢、表情。
    outfit 為 "none" 或 outfit_mode 為 "skip" 時會跳過視覺聖經服裝段。"""
    parts = [side_sentence(card, side)] if side else []
    outfits = card.get("outfits") or {}
    outfit_id = entry.get("outfit") or "default"
    if outfit_id not in ("default", look.OUTFIT_NONE) and outfit_id not in outfits:
        raise KeyError("服裝「%s」不在角色「%s」的 outfits 裡" % (outfit_id, card.get("id")))
    outfit_state = entry.get("outfit_state") or "normal"
    outfit_mode, state_pos, _ = outfit_state_spec(outfit_state, rating, states)
    for part in look.caption_parts(card, shot, outfit_id, outfit_state, outfit_mode=outfit_mode, variant_ids=look.variant_ids(entry.get("variant"))):
        parts.append(_sentence(part["text"]))
    if state_pos:
        parts.append(_sentence(state_pos))
    if entry.get("pose"):
        parts.append(_sentence(entry["pose"]))
    if entry.get("expression"):
        parts.append(_sentence("Facial expression: " + entry["expression"]))
    return " ".join(p for p in parts if p)


def bubble_error(project, bubble, cast):
    """對話框與這一格角色的一致性（不合就丟 KeyError）。cast：這一格 characters 的 id。
    說話者必須在這一格；`offscreen: true` 時反過來，必須是聖經角色、而且**不在**這一格（資料格式第 5 節）。"""
    kind = bubble.get("kind", "speech")
    if kind not in BUBBLE_KINDS:
        raise KeyError("對話框種類「%s」不認得（可用：%s）" % (kind, "、".join(sorted(BUBBLE_KINDS))))
    speaker, offscreen = bubble.get("speaker"), bubble.get("offscreen", False)
    if not isinstance(offscreen, bool):
        raise KeyError("offscreen 只能是 true 或 false")
    if offscreen:
        if kind not in OFFSCREEN_KINDS:
            raise KeyError("%s 的對話框不能 offscreen（可以的種類：%s）" % (kind, "、".join(sorted(OFFSCREEN_KINDS))))
        if not speaker:
            raise KeyError("offscreen 的對話框也要寫 speaker")
        if speaker not in project.characters:
            raise KeyError("說話的角色「%s」不在 bible/characters" % speaker)
        if speaker in cast:
            raise KeyError("「%s」標了 offscreen，但他列在這一格的 characters（會被畫出來）；畫面外就從 characters 拿掉" % speaker)
    elif speaker and speaker not in cast and kind != "narration":
        raise KeyError("說話的角色「%s」不在這一格（人在畫面外或透過通訊說話，對話框加 \"offscreen\": true）" % speaker)


# 出圖分頁的「這一格的提示詞」（1.23.0）：分鏡格子的 prompt 欄位，由人在介面編輯，LLM 不會產生。
#   add：接在自動產生的整格描述（summary.caption）後面；negative_add：接在負向提示詞後面。
#   replace：整段取代送出的正向提示詞（原樣送出，不再跟著視覺聖經變）；negative_replace：整段取代負向。
PROMPT_EDIT_KEYS = ("add", "negative_add", "replace", "negative_replace")


def prompt_edit(panel):
    """分鏡格子的 prompt 欄位 → 只留非空字串的 dict（沒有就是 {}）。格式不對丟 KeyError（compile 會轉成 CompileError）。"""
    raw = panel.get("prompt")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise KeyError("prompt 要是物件（add、negative_add、replace、negative_replace）")
    out = {}
    for key, value in raw.items():
        if key not in PROMPT_EDIT_KEYS:
            raise KeyError("prompt 只能有 %s（多了「%s」）" % ("、".join(PROMPT_EDIT_KEYS), key))
        if value is None:
            continue
        if not isinstance(value, str):
            raise KeyError("prompt.%s 要是文字" % key)
        if value.strip():
            out[key] = value.strip()
    return out


def _merge_neg(base, extra):
    """將著裝狀態負面詞併入既有負面提示詞（自動去重、保留原順序）。"""
    seen = set()
    out = []
    for chunk in (base, extra):
        for part in str(chunk or "").split(","):
            s = part.strip()
            if not s:
                continue
            key = s.lower()
            if key not in seen:
                seen.add(key)
                out.append(s)
    return ", ".join(out)


def final_negative(job, profile=None):
    """送給 ComfyUI 的負向提示詞：專案的 negative（沒有就用 profile 的），再套這一格的 negative_add／negative_replace。"""
    edit = job.get("prompt_edit") or {}
    if edit.get("negative_replace"):
        return edit["negative_replace"]
    base = job.get("negative") or (profile or {}).get("negative") or ""
    add = edit.get("negative_add") or ""
    if not add:
        return base
    return "%s, %s" % (base.rstrip(" ,"), add) if base.strip() else add


BREAK_FRAME_DIRS = ("top", "bottom", "left", "right", "all")
BREAK_FRAME_MARGIN = 0.18
BREAK_FRAME_HINT = _BUILTIN["break_frame_hint"]


def normalize_break_frame(value):
    s = str(value or "").strip().lower()
    return s if s in BREAK_FRAME_DIRS else ""


def break_frame_canvas(aspect, megapixels, direction):
    """依破格方向調整生圖畫布比例（多留約 18% 空間，確保原圖真的有畫面可伸出框外）。"""
    mp = float(megapixels or 1.0)
    if direction in ("top", "bottom"):
        aspect = aspect / (1.0 + BREAK_FRAME_MARGIN)
    elif direction in ("left", "right"):
        aspect = aspect * (1.0 + BREAK_FRAME_MARGIN)
    elif direction == "all":
        mp = mp * 1.15
    return layout.gen_size(aspect, mp)


def compile_panel(project, page, panel, template_box, settings, default_break_frame=""):
    """回傳一格的生圖工作：{id, page, slot, width, height, layout, prompt, negative, seeds}。"""
    pid = panel.get("id") or "p%03d_k%d" % (page["page"], panel["slot"])
    where = "第 %s 頁第 %s 格（%s）" % (page["page"], panel.get("slot"), pid)
    try:
        page_cfg = settings["page"]
        rect = layout.panel_rect_px(page_cfg, template_box)
        aspect = (rect[2] - rect[0]) / float(rect[3] - rect[1])
        raw_bf = panel.get("break_frame")
        if raw_bf == "none":
            bf = ""
        else:
            bf = normalize_break_frame(raw_bf) or normalize_break_frame(default_break_frame)
        width, height = break_frame_canvas(aspect, settings.get("megapixels", 1.0), bf)

        chars = panel.get("characters") or []
        dia = settings.get("dialect") or _BUILTIN
        mono = bool(settings.get("mono"))
        filter_colors = mono and dia.get("mono_color_filter")
        color_map = dia.get("mono_color_map")
        warnings = []

        def mono_text(text, where):
            """黑白專案：顏色詞會讓 MOSS 局部溢色。預設只警告，mono_color_filter 開了才淨化。"""
            if not mono or not text:
                return text
            found = dialect.find_color_words(text, color_map)
            if found:
                warnings.append("%s 有顏色詞（%s），黑白網點頁容易溢色%s" % (where, "、".join(found), "；已依對照表改成黑白語意" if filter_colors else "；可在 prompt_dialect 開 mono_color_filter 自動淨化"))
                if filter_colors:
                    return dialect.mono_sanitize(text, color_map)
            return text

        caption = [
            _sentence(settings["style"]),
            _sentence("%s, %s" % (dia["shot"].get(panel.get("shot"), dia["shot"]["medium"]), dia["angle"].get(panel.get("angle"), dia["angle"]["eye"]))),
        ]
        location = None
        if panel.get("location"):
            card = project.locations.get(panel["location"])
            if card is None:
                raise KeyError("地點「%s」不在 bible/locations" % panel["location"])
            location = card
            caption.append(_sentence("Setting: " + mono_text(look.look_en(card), "地點「%s」" % panel["location"])))
        caption.append(_sentence(mono_text(panel.get("scene", ""), "這一格的 scene")))
        if bf:
            caption.append(dia["break_frame_hint"][bf])
        caption.append(cast_sentence(len(chars), dia))
        caption.append(dia["no_frame"])
        caption.append(dia["no_lettering"])

        items = []
        subjects = []          # P3：給 Anima 格式用的同一份內容（比例框＋逐字的外觀段），不送給 MOSS
        if location is not None:
            items.append({"label": "object", "caption": _sentence(mono_text(look.look_en(location), "地點")) + " Background of the whole panel.",
                          "bbox": layout.to_moss_bbox([0, 0, 1, 1], width, height)})
        seen = set()
        shot = panel.get("shot")
        # 探索用（D2）＝待補的具名角色；臨時角色（D9）＝標了 extra 的龍套，可以出圖與選圖；
        # 帳單軌（D1）的指紋。這三件事以前混成一種，微5 把它們分開。
        explore, unresolved, fingerprints = [], [], {}
        keys = {}              # P4：分鏡寫的 id → 指紋的鍵（卡片 id、"extra:<id>"；探索用是 None），過期清單判斷「補上卡片了」用
        reference_chars = []   # 這一格用到的定案角色（id、服裝）；出圖時找定裝圖參考（bible.reference_image）
        proj_cfg = getattr(project, "config", None) or {}
        rating = str(proj_cfg.get("rating") or "all_ages").strip().lower()
        states_file = str(proj_cfg.get("outfit_states_file") or "").strip()
        # 使用者自選的本機 JSON（可在專案外）照原樣交給 look 讀；不套 layout 的專案內夾限
        states = look.load_outfit_states(states_file or None, getattr(project, "root", None))
        extra_negs = []
        for entry in chars:
            raw = entry.get("id")
            if raw in seen:
                raise KeyError("角色「%s」在同一格出現兩次" % raw)
            seen.add(raw)
            cid, grade, suggests = cast.grade(project, entry)
            if cid is not None:
                seen.add(cid)                    # 對話框的 speaker 寫的是卡片 id
            box = entry.get("box", [0.25, 0.1, 0.75, 1])
            side = side_of_frame(layout.check_box(box)) if len(chars) >= 2 else None
            if grade == "missing":               # 解析失敗又沒有旗標：照樣算人數，沒有外觀可貼（探索用）
                keys[raw] = None
                explore.append(raw)
                unresolved.append({"id": raw, "suggest": suggests})
                continue
            if grade == "extra":                 # 臨時角色：通用外觀，指紋記常數所以不會永遠算過期
                caption = [dia["extra_look"]] + (["This character is " + _side_text(side)] if side else [])
                caption += [entry["pose"]] if entry.get("pose") else []
                caption += ["Facial expression: " + entry["expression"]] if entry.get("expression") else []
                fingerprints["extra:%s" % raw] = {"outfit": "extra", "parts": {"extra": ""}}
                keys[raw] = "extra:%s" % raw
                items.append({"label": "character", "caption": " ".join(_sentence(c) for c in caption),
                              "bbox": layout.to_moss_bbox(box, width, height)})
                subjects.append({"kind": "character", "id": raw, "gender": "other", "box": list(box), "look": [dia["extra_look"]],
                                 "pose": entry.get("pose") or "", "expression": entry.get("expression") or ""})
                continue
            card = project.characters[cid]
            keys[raw] = cid
            outfit_id = entry.get("outfit") or "default"
            reference_chars.append({"id": cid, "outfit": outfit_id})
            outfit_state = entry.get("outfit_state") or "normal"
            outfit_mode, state_pos, state_neg = outfit_state_spec(outfit_state, rating, states)
            if rating == "all_ages" and (outfit_mode == "none" or outfit_id == look.OUTFIT_NONE):
                raise KeyError("角色「%s」（%s）在 all_ages 分級不准裸露（服裝「%s」、著裝狀態「%s」、outfit_mode %s）；"
                               "請改用其他著裝狀態，或把作品分級改成 ecchi／nsfw"
                               % (card.get("name") or cid, cid, outfit_id, outfit_state, outfit_mode))
            if state_neg and state_neg not in extra_negs:
                extra_negs.append(state_neg)
            fingerprints[cid] = {"outfit": outfit_id, "parts": look.fingerprint(card, shot, outfit_id, outfit_state, outfit_mode=outfit_mode, variant_ids=look.variant_ids(entry.get("variant")))}
            char_caption = mono_text(character_caption(card, entry, side, shot, rating=rating, states=states), "角色「%s」" % cid)
            label = "character"
            if entry.get("detail") and shot == "extreme_close":
                # 局部特寫（手、眼、嘴、武器）：label 為 character 時 MOSS 會把框當成「要畫完整人物」而長出多餘的頭
                label = "object"
                char_caption = "%s %s." % (dia["detail_prefix"], (entry.get("pose") or entry.get("expression") or "the detail").rstrip(". "))
            elif dia.get("contrast_prefix") and len(chars) >= 2 and entry is not chars[0]:
                # 多角色防串味：第二位起明講「對比」，避免第一位的服裝或臉型外溢
                char_caption = "%s %s" % (dia["contrast_prefix"].strip(), char_caption[:1].lower() + char_caption[1:])
            items.append({"label": label, "caption": char_caption, "bbox": layout.to_moss_bbox(box, width, height)})
            subj_look = [part["text"] for part in look.caption_parts(card, shot, outfit_id, outfit_state, outfit_mode=outfit_mode, variant_ids=look.variant_ids(entry.get("variant")))]
            if state_pos:
                subj_look.append(state_pos)
            subjects.append({"kind": "character", "id": cid, "gender": _gender(card), "box": list(box),
                             "look": subj_look,
                             "pose": entry.get("pose") or "", "expression": entry.get("expression") or ""})
        for obj in panel.get("objects") or []:
            items.append({"label": "object", "caption": _sentence(obj["caption"]),
                          "bbox": layout.to_moss_bbox(obj["box"], width, height)})
            subjects.append({"kind": "object", "box": list(obj["box"]), "text": obj["caption"]})
        if settings.get("sfx_mode") == "moss":
            for sfx in panel.get("sfx") or []:
                items.append({"label": "text", "caption": settings.get("sfx") or styles.resolve()["sfx"],
                              "text": sfx["text"], "bbox": layout.to_moss_bbox(sfx["box"], width, height)})
                subjects.append({"kind": "text", "box": list(sfx["box"]), "text": sfx["text"]})
        for bubble in panel.get("bubbles") or []:
            bubble_error(project, bubble, seen)
        edit = prompt_edit(panel)
    except (KeyError, layout.LayoutError) as error:
        raise CompileError("%s：%s" % (where, error.args[0] if error.args else error))

    base_tags = settings.get("base_tags") or ""
    plain_caption = " ".join(c for c in caption if c)
    # 基本畫風：MOSS 放在整格描述的第一句（不要跳脫反斜線）；Anima 由 apply_format 放在最前面
    base_moss = settings.get("base_moss")
    moss_head = base_moss if base_moss is not None else (base_styles.plain(base_tags) if base_tags else "")
    moss_caption = (_sentence(moss_head) + " " + plain_caption).strip() if moss_head else plain_caption
    doc = {
        "summary": {"meta": list(settings.get("meta", ["manga panel"])), "caption": moss_caption},
        "items": items,
        "bbox_coord_space": layout.MOSS_COORD_SPACE,
        "bbox_format": layout.MOSS_BBOX_FORMAT,
    }
    doc_caption = plain_caption
    count = int(settings.get("candidates", 1))
    seeds = list(panel.get("seeds") or [])[:count]
    seeds += [_seed(pid, i, settings.get("seed_base", 0)) for i in range(len(seeds), count)]
    auto_prompt = json.dumps(doc, ensure_ascii=False)
    prompt = _moss_prompt(auto_prompt, edit)
    if edit.get("add") and not edit.get("replace"):
        doc = json.loads(prompt)
    issues = validate_moss_doc(edit["replace"] if edit.get("replace") else doc, width, height)
    neg_edit = "|".join(edit.get(k, "") for k in ("negative_add", "negative_replace"))
    return {
        "id": pid, "page": page["page"], "slot": panel["slot"],
        "rect_px": list(rect), "width": width, "height": height,
        "layout": doc, "validation": issues, "warnings": warnings, "prompt": prompt, "auto_prompt": auto_prompt, "prompt_edit": edit,
        # P3：moss_prompt 永遠是 MOSS 的 JSON（換格式時從這裡與 subjects 重算）；format 是 prompt／auto_prompt 目前的格式
        "moss_prompt": auto_prompt, "subjects": subjects, "caption": doc_caption, "format": "moss", "base_tags": base_tags,
        "base_names": list(settings.get("base_names") or []),
        "negative": _merge_neg(settings.get("negative", ""), ", ".join(extra_negs)) if extra_negs else settings.get("negative", ""), "seeds": seeds,
        "explore": sorted(explore),
        "cast": keys,
        "characters": reference_chars,
        # 待補的具名角色與「你是不是要對應到 X」的建議（D11 只給建議，不自動套用）
        "unresolved": unresolved,
        # 帳單軌：這一格用了哪幾段、每段的指紋（卡片改了就算得出哪幾格過期）
        "fingerprint": {
            # 基本畫風有選才加進去（沒選時和舊指紋一樣，舊圖不會全部變過期）
            "style": _digest("%s|%s|%s" % (settings["style"], settings.get("meta"), settings.get("sfx"))
                             + ("|base:" + base_tags if base_tags else "")),
            "shot": look.shot_key(shot),
            "characters": fingerprints,
            "location": (_digest(look.look_en(location)) if location is not None else ""),
            "prompt": _digest(prompt),
            # 1.23.0：人手動改的提示詞（沒改是空字串，舊的指紋也是空的，所以不會讓舊圖全部變過期）
            "prompt_edit": _digest(edit.get("add", "") + "|" + edit.get("replace", "")) if (edit.get("add") or edit.get("replace")) else "",
            "negative": _digest(neg_edit) if neg_edit.strip("|") else "",
            # P3：提示詞格式（moss 是空字串，舊指紋沒有這個鍵也一樣，所以 MOSS 的圖不受影響）
            "format": "",
        },
    }


# ---------------------------------------------------------------------------
# MOSS Layout JSON 預檢：送進 ComfyUI 前先攔下線格式錯誤（error＝擋下出圖，warn＝可出圖但有風險）
# ---------------------------------------------------------------------------
MOSS_TOP_KEYS = {"summary", "items", "bbox_coord_space", "bbox_format"}
MOSS_FORBIDDEN_KEYS = {"children", "parent", "id", "elements", "boxes", "layout"}
MOSS_LABELS = {"object", "character", "text"}
MOSS_MIN_BOX_PX = 40
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _issue(level, path, message):
    return {"level": level, "path": path, "message": message}


def validate_moss_doc(doc, width=None, height=None):
    """檢查 MOSS Layout JSON（dict 或 JSON 字串），回傳 [{level: "error"|"warn", path, message}]。空清單＝通過。"""
    out = []
    if isinstance(doc, str):
        try:
            doc = json.loads(doc)
        except ValueError as error:
            return [_issue("error", "", "不是合法的 JSON：%s" % error)]
    if not isinstance(doc, dict):
        return [_issue("error", "", "最外層要是物件")]
    for key in doc:
        if key in MOSS_FORBIDDEN_KEYS:
            out.append(_issue("error", key, "「%s」是 MOSS 會解析失敗的欄位，請移除" % key))
        elif key not in MOSS_TOP_KEYS:
            out.append(_issue("error", key, "最外層只能有 %s（多了「%s」）" % ("、".join(sorted(MOSS_TOP_KEYS)), key)))
    if doc.get("bbox_coord_space") != layout.MOSS_COORD_SPACE:
        out.append(_issue("error", "bbox_coord_space", "必須是 %s" % layout.MOSS_COORD_SPACE))
    if doc.get("bbox_format") != layout.MOSS_BBOX_FORMAT:
        out.append(_issue("error", "bbox_format", "必須是 %s" % layout.MOSS_BBOX_FORMAT))
    summary = doc.get("summary")
    if not isinstance(summary, dict) or not str(summary.get("caption") or "").strip():
        out.append(_issue("error", "summary.caption", "缺少整格描述 summary.caption"))
    for name, value in (("width", width), ("height", height)):
        if value is not None and int(value) % 16:
            out.append(_issue("error", name, "畫布%s %s 不是 16 的倍數" % ("寬" if name == "width" else "高", value)))
    items = doc.get("items")
    if not isinstance(items, list):
        out.append(_issue("error", "items", "items 要是陣列"))
        return out
    for i, item in enumerate(items):
        at = "items[%d]" % i
        if not isinstance(item, dict):
            out.append(_issue("error", at, "要是物件"))
            continue
        for key in item:
            if key in MOSS_FORBIDDEN_KEYS:
                out.append(_issue("error", "%s.%s" % (at, key), "「%s」是 MOSS 會解析失敗的欄位，請移除" % key))
        label = item.get("label")
        if label not in MOSS_LABELS:
            out.append(_issue("error", at + ".label", "label 只能是 %s（目前 %r）" % ("、".join(sorted(MOSS_LABELS)), label)))
        if label == "text":
            if not str(item.get("text") or "").strip():
                out.append(_issue("error", at + ".text", "label 為 text 的框一定要有 text"))
            palette = item.get("palette")
            if palette is not None and not (isinstance(palette, list) and all(isinstance(c, str) and _HEX_COLOR.match(c) for c in palette)):
                out.append(_issue("error", at + ".palette", "palette 要是 #RRGGBB 的陣列"))
        elif not str(item.get("caption") or "").strip():
            out.append(_issue("warn", at + ".caption", "沒有 caption，模型不知道要畫什麼"))
        box = item.get("bbox")
        if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, int) and not isinstance(v, bool) for v in box)):
            out.append(_issue("error", at + ".bbox", "bbox 要是四個整數 [y_min, x_min, y_max, x_max]"))
            continue
        y0, x0, y1, x1 = box
        if not (y0 < y1 and x0 < x1):
            out.append(_issue("error", at + ".bbox", "bbox 座標反了或寬高為 0（要 y_min<y_max 且 x_min<x_max）：%s" % box))
        elif label != "text" and width and height and (
                (y1 - y0) < MOSS_MIN_BOX_PX or (x1 - x0) < MOSS_MIN_BOX_PX):
            out.append(_issue("warn", at + ".bbox", "框小於 %dpx，模型可能畫不出內容" % MOSS_MIN_BOX_PX))
    return out


def moss_errors(issues):
    return [i for i in issues if i["level"] == "error"]


def _moss_prompt(auto_prompt, edit):
    """MOSS 格式的送出內容：整段取代原樣送；追加接在 summary.caption 後面（JSON 結構不動）。"""
    if edit.get("replace"):
        return edit["replace"]
    if edit.get("add"):
        doc = json.loads(auto_prompt)                      # 複本：自動產生的那份不動
        doc["summary"]["caption"] = ("%s %s" % (doc["summary"]["caption"], _sentence(edit["add"]))).strip()
        return json.dumps(doc, ensure_ascii=False)
    return auto_prompt


def apply_format(job, profile=None):
    """依出圖 profile 把這一格的 prompt／auto_prompt 換成那種格式（P3；就地修改並回傳 job）。

    profile：comfy.resolve_profile 的結果；None＝moss（和 1.23.0 以前一樣）。可以重複呼叫、換來換去。
    指紋的 format 記下格式（anima 連前綴標籤一起），prompt 跟著實際送出的內容變；所以 Anima 的圖換格式後會過期，
    MOSS 的圖 format 是空字串、prompt 不變，不受影響。"""
    fmt, tags = promptfmt.resolve(profile)
    edit = job.get("prompt_edit") or {}
    moss = job.get("moss_prompt") or job["auto_prompt"]
    if fmt == "anima":
        auto = promptfmt.anima(job.get("caption", ""), job.get("subjects") or [], tags, job.get("base_tags") or "",
                               job.get("base_names") or [])
        prompt = edit["replace"] if edit.get("replace") else promptfmt.append(auto, edit.get("add"), fmt)
    else:
        auto, prompt = moss, _moss_prompt(moss, edit)
    job.update(auto_prompt=auto, prompt=prompt, format=fmt, moss_prompt=moss)
    fp = job.setdefault("fingerprint", {})
    fp["prompt"] = _digest(prompt)
    fp["format"] = "anima|%s" % _digest(tags) if fmt == "anima" else ""
    return job


def apply_formats(jobs, profile=None):
    for job in jobs:
        apply_format(job, profile)
    return jobs


def _base_names(cfg):
    """project.yaml 的 base_styles → 認得的名稱清單。"""
    try:
        return base_styles.normalize(cfg.get("base_styles"))
    except ValueError as error:
        raise CompileError("project.yaml 的 %s" % error)


def compile_chapter(project, storyboard, pages_data=None, only_page=None, overrides=None):
    """整章（或 only_page 指定的那一頁）→ 生圖工作清單。"""
    pages_data = pages_data or project.pages()
    cfg = project.config
    look = styles.resolve(cfg)          # 畫風預設集（N5）：style／meta／sfx 由 project.yaml 的 style_preset 決定
    settings = {
        "page": pages_data["page"],
        "style": look["style"],
        "meta": look["meta"],
        "sfx": look["sfx"],
        "megapixels": cfg.get("megapixels", 1.0),
        "negative": cfg.get("negative", ""),
        "sfx_mode": cfg.get("sfx_mode", "overlay"),
        "candidates": cfg.get("candidates", 1),
        "seed_base": cfg.get("seed_base", 0),
        "base_names": _base_names(cfg),
    }
    try:
        settings["dialect"] = dialect.resolve(dialect.GLOBAL_CFG, cfg, getattr(project, "root", None))
    except dialect.DialectError as error:
        raise CompileError(str(error))
    settings["mono"] = dialect.is_mono(look["style"], look["meta"], look.get("gray"))
    settings["base_tags"] = base_styles.tags(settings["base_names"])
    if any(base_styles.is_pack(n) for n in settings["base_names"]):
        settings["base_moss"] = base_styles.moss_text(settings["base_names"])
    settings.update(overrides or {})
    if settings["sfx_mode"] not in SFX_MODES:
        raise CompileError("sfx_mode 只能是 %s" % "、".join(sorted(SFX_MODES)))
    if not str(settings["style"]).strip():
        raise CompileError("project.yaml 缺少 style（整部作品共用的畫風描述）；畫風預設集「%s」也沒有 style" % look["preset"])
    # 以基本畫風為優先：畫風句子與 meta 裡講同一件事（顏色、上色方式、線條、畫面類型）的部分拿掉
    if settings.get("base_names"):
        settings["style"] = base_styles.trim_style(settings["style"], settings["base_names"])
        settings["meta"] = base_styles.drop_conflicts(settings["meta"], settings["base_names"], keep_panel=True)

    jobs = []
    for page in storyboard.get("pages") or []:
        if only_page is not None and int(page["page"]) != int(only_page):
            continue
        tpl = pages_data["templates"].get(str(page.get("template")))
        if tpl is None:
            raise CompileError("第 %s 頁：沒有這個格子模板「%s」（見 t2c/data/pages.json）" % (page.get("page"), page.get("template")))
        boxes = tpl["panels"]
        slots = [p.get("slot") for p in page.get("panels") or []]
        if sorted(slots) != list(range(1, len(boxes) + 1)):
            raise CompileError("第 %s 頁：模板「%s」有 %d 格，分鏡的 slot 要剛好是 1–%d，目前是 %s"
                               % (page["page"], page["template"], len(boxes), len(boxes), slots))
        tpl_bfs = layout.template_break_frames(tpl)
        for panel in sorted(page["panels"], key=lambda p: p["slot"]):
            idx = panel["slot"] - 1
            jobs.append(compile_panel(project, page, panel, boxes[idx], settings, default_break_frame=tpl_bfs[idx]))
    if only_page is not None and not jobs:
        raise CompileError("分鏡裡沒有第 %s 頁" % only_page)
    return jobs


def save_job(build_dir, job):
    """把一格的工作寫成 build/<章>/<格>.prompt.json（layout 已展開，方便人看；prompt 字串不重複存）。
    t2c_version：寫這份檔的 t2c 版本（出圖或補記指紋時；V1f-3），只供對照紀錄，過期判斷不看它。"""
    from . import __version__
    path = build_dir / ("%s.prompt.json" % job["id"])
    data = {k: v for k, v in job.items() if k not in ("prompt", "auto_prompt", "moss_prompt")}
    data["t2c_version"] = __version__
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
