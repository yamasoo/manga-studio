"""漫畫單頁 OCR ＋ 翻譯 ＋ 劇本結構抽取（支援本機 CTD+manga-ocr+llama.cpp 與 VLM）。"""
import re
from pathlib import Path

from . import fit_length
from . import glossary as glossary_mod
from . import vision_local, vlm

ITEM_KINDS = ("speech", "thought", "narration", "sfx", "sign", "mask")
BG_MODES = ("auto", "ellipse", "rect", "white_ellipse", "white_rect", "bubble", "box", "outline", "none")
FG_MODES = ("auto", "black", "white")

_OPENCC_CACHE = {}
CHINESE_MODES = {
    "tw": "s2twp",   # 簡體 → 繁體中文（台灣用語）
    "hk": "s2t",     # 簡體 → 通用繁體
    "sc": "t2s",     # 繁體 → 簡體中文
    "none": "",      # 不轉換
}


def _wants_traditional(target_lang):
    t = str(target_lang or "").lower()
    return any(k in t for k in ("繁", "台灣", "臺灣", "traditional", "zh-tw", "zh-hant"))


def convert_chinese(text, mode="tw"):
    """依 mode（tw / hk / sc / none）執行 OpenCC 繁簡轉換；未安裝 OpenCC 時原樣回傳。"""
    s = str(text or "")
    cfg_name = CHINESE_MODES.get(str(mode or "").strip().lower(), "")
    if not s or not cfg_name:
        return s
    try:
        conv = _OPENCC_CACHE.get(cfg_name)
        if conv is None:
            from opencc import OpenCC
            conv = OpenCC(cfg_name)
            _OPENCC_CACHE[cfg_name] = conv
        return conv.convert(s)
    except Exception:
        return s


def to_traditional_tw(text):
    return convert_chinese(text, "tw")


def convert_page_chinese(doc, mode="tw"):
    if not isinstance(doc, dict) or not CHINESE_MODES.get(str(mode or "").strip().lower()):
        return doc
    if doc.get("scene"):
        doc["scene"] = convert_chinese(doc["scene"], mode)
    for p in doc.get("panels") or []:
        if not isinstance(p, dict):
            continue
        if p.get("scene"):
            p["scene"] = convert_chinese(p["scene"], mode)
        for it in p.get("items") or []:
            if not isinstance(it, dict):
                continue
            if it.get("translation"):
                it["translation"] = convert_chinese(it["translation"], mode)
            if it.get("speaker"):
                it["speaker"] = convert_chinese(it["speaker"], mode)
    return doc

SYSTEM_PROMPT = """你是專業的漫畫編輯、日漫／美漫閱讀順序專家與繁體中文譯者。
請仔細閱讀使用者提供的單頁漫畫圖片，嚴格遵守指定的閱讀順序（日式右翻：由右上到左下；左翻：由左上到右下），抽取所有格子的畫面簡述與所有文字（包含對話框、內心獨白、旁白方框、手寫狀聲詞與招牌／告示），並標出每段文字在整頁中的座標框。

請只輸出合法 JSON 物件，格式如下（不要加 Markdown 圍欄或任何多餘說明）：
{
  "scene": "這一頁整體場景的一句簡述（繁體中文）",
  "panels": [
    {
      "slot": 1,
      "scene": "這一格的畫面、角色動作與表情簡述（繁體中文）",
      "items": [
        {
          "kind": "speech | thought | narration | sfx | sign",
          "speaker": "說話者名稱或代稱（旁白／狀聲詞／告示留空字串）",
          "original": "畫面上的原文文字（保留換行或以空格分隔）",
          "translation": "自然流暢的目標語言翻譯（符合漫畫口語節奏）",
          "bbox": [120, 450, 260, 560]
        }
      ]
    }
  ]
}
規則：
1. 每個對話框、旁白框、狀聲詞各自成為 items 的一項，依該格內閱讀順序排列。
2. bbox 為該段文字在整頁圖片中的位置 [ymin, xmin, ymax, xmax]，座標為 0 到 1000 的整數（0,0 在左上角，1000,1000 在右下角）；請緊貼對話框內文字範圍（不要包到對話框外的黑線或人物）。
3. 若該頁是純彩頁／跨頁／無字格，仍保留 panels 與 scene，items 放空陣列 []。
4. 不可臆測未出現在圖上的台詞；看不清的字可用「？」標記。"""


def page_context(doc, max_lines=3, max_chars=400):
    """從已完成頁面取出給下一頁的脈絡提示：優先用 scene，否則取最後幾句原文→譯文。"""
    if not isinstance(doc, dict):
        return ""
    scene = str(doc.get("scene") or "").strip()
    if scene and scene != "無文字頁":
        return scene[:max_chars]
    lines = []
    for p in doc.get("panels") or []:
        if not isinstance(p, dict):
            continue
        for it in p.get("items") or []:
            if not isinstance(it, dict):
                continue
            orig = str(it.get("original") or "").strip()
            tr = str(it.get("translation") or "").strip()
            if orig and tr:
                lines.append("%s → %s" % (orig, tr))
    return "；".join(lines[-max_lines:])[:max_chars]


def build_user_prompt(page_no, *, source_lang="日文", target_lang="繁體中文（台灣用語）", reading="rtl", context=""):
    order_desc = "日式右翻（由右到左、由上到下）" if reading != "ltr" else "左翻（由左到右、由上到下）"
    lines = [
        "這是第 %d 頁漫畫。" % int(page_no),
        "閱讀方向：%s" % order_desc,
        "來源語言：%s" % (source_lang or "日文"),
        "翻譯目標語言：%s" % (target_lang or "繁體中文（台灣用語）"),
    ]
    if context:
        lines.append("前頁脈絡提示（僅供人名與語境參考）：%s" % str(context).strip()[:400])
    lines.append("請依規定 JSON 格式輸出本頁辨識與翻譯結果。")
    return "\n".join(lines)


def _norm_bbox(raw):
    """正規化 [ymin, xmin, ymax, xmax]（0–1000 整數）；無效回傳 None。"""
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        vals = [int(round(float(v))) for v in raw]
    except (TypeError, ValueError):
        return None
    y0, x0, y1, x1 = (max(0, min(1000, v)) for v in vals)
    if y1 <= y0 or x1 <= x0:
        return None
    return [y0, x0, y1, x1]


def _norm_layout(raw):
    """正規化嵌字微調設定（只保留合法欄位，維持向後相容）。"""
    if not isinstance(raw, dict):
        return {}
    out = {}
    if isinstance(raw.get("vertical"), bool):
        out["vertical"] = raw["vertical"]
    if "scale" in raw and raw["scale"] is not None:
        try:
            sc = float(raw["scale"])
            out["scale"] = round(max(0.4, min(3.0, sc)), 2)
        except (TypeError, ValueError):
            pass
    if "angle" in raw and raw["angle"] is not None:
        try:
            ang = float(raw["angle"])
            ang = max(-180.0, min(180.0, ang))
            if abs(ang) >= 0.1:
                out["angle"] = round(ang, 1)
        except (TypeError, ValueError):
            pass
    bg = str(raw.get("bg") or "").strip().lower()
    if bg in BG_MODES and bg != "auto":
        out["bg"] = bg
    fg = str(raw.get("fg") or "").strip().lower()
    if fg in FG_MODES and fg != "auto":
        out["fg"] = fg
    font = str(raw.get("font") or "").strip()
    if font and font.lower() != "auto":
        out["font"] = font[:80]
    if isinstance(raw.get("skip"), bool):
        out["skip"] = raw["skip"]
    return out


def normalize_page_result(raw, page_no):
    """將 VLM 回傳或使用者編輯的單頁 JSON 正規化為一致結構。"""
    if not isinstance(raw, dict):
        raw = {}
    panels_in = raw.get("panels")
    if not isinstance(panels_in, list):
        panels_in = []
    panels_out = []
    for idx, p in enumerate(panels_in, 1):
        if not isinstance(p, dict):
            continue
        try:
            slot = int(p.get("slot") or idx)
        except (TypeError, ValueError):
            slot = idx
        items_out = []
        for it in (p.get("items") or []):
            if not isinstance(it, dict):
                continue
            kind = str(it.get("kind") or "speech").strip().lower()
            if kind not in ITEM_KINDS:
                kind = "speech"
            entry = {
                "kind": kind,
                "speaker": str(it.get("speaker") or "").strip(),
                "original": str(it.get("original") or "").strip(),
                "translation": str(it.get("translation") or "").strip(),
            }
            bbox = _norm_bbox(it.get("bbox"))
            if bbox is not None:
                entry["bbox"] = bbox
            layout = _norm_layout(it.get("layout"))
            if layout:
                entry["layout"] = layout
            if it.get("review") is True:
                entry["review"] = True  # 機器翻譯失敗、需人工校對
            if it.get("speaker_review") is True and entry["speaker"]:
                entry["speaker_review"] = True  # 自動說話者不太確定、需人工確認
            items_out.append(entry)
        panels_out.append({
            "slot": slot,
            "scene": str(p.get("scene") or "").strip(),
            "items": items_out,
        })
    return {
        "page": int(page_no),
        "scene": str(raw.get("scene") or "").strip(),
        "panels": panels_out,
    }


LOCAL_TRANSLATE_SYSTEM = """你是專業的漫畫編輯、日漫／美漫閱讀順序專家與繁體中文譯者。
你會收到由 OCR 引擎從單頁漫畫抽取出的原文文字區塊與座標（bbox 格式為 [ymin, xmin, ymax, xmax]，座標 0–1000）。
請根據各區塊的位置與指定的閱讀方向排序，將相鄰的對白整理成漫畫分格劇本並翻譯為自然流暢的目標語言。

請只輸出合法 JSON 物件，格式如下（不要加 Markdown 圍欄或任何多餘說明）：
{
  "scene": "依據台詞脈絡簡述本頁情境（繁體中文）",
  "panels": [
    {
      "slot": 1,
      "scene": "該格情境簡述（繁體中文）",
      "items": [
        {
          "kind": "speech | thought | narration | sfx | sign",
          "speaker": "說話者名稱或代稱（旁白／狀聲詞／告示留空字串）",
          "original": "保留 OCR 原文",
          "translation": "自然流暢的目標語言翻譯（符合漫畫口語節奏）",
          "bbox": [120, 450, 260, 560]
        }
      ]
    }
  ]
}
規則：
1. 請盡量保留並沿用輸入區塊對應的 bbox 座標（若合併相鄰碎片可取其聯集外框）。
2. 嚴格遵守閱讀方向（日式右翻：由右上到左下；左翻：由左上到右下）排列各格與台詞。
3. 不要遺漏有效台詞，也不要編造輸入中沒有的句子。"""


SAKURA_SYSTEM = "你是一个轻小说翻译模型，可以流畅通顺地以日本轻小说的风格将日文翻译成繁体中文，并联系上下文正确使用人称代词，不擅自添加原文中没有的代词。只输出译文，不要加任何解释。"


SAKURA_BATCH_LINES = 20


def _max_repeat(text):
    """回傳字串中最長的「同一小段連續重複」次數（例如「啊啊啊啊」→ 4）。"""
    best = 1
    for m in re.finditer(r"(.{1,8}?)\1+", text or "", flags=re.S):
        unit = m.group(1)
        if unit:
            best = max(best, len(m.group(0)) // len(unit))
    return best


def is_degenerate(source, output, threshold=12):
    """小模型常見的退化輸出：同一小段重複遠超過原文（例如「。。。。」或同一句跑十幾次）。"""
    out = str(output or "")
    if not out.strip():
        return True
    src_rep = _max_repeat(source)
    out_rep = _max_repeat(out)
    if out_rep >= max(threshold, src_rep * 2 + 4):
        return True
    # 輸出長度暴增（原文 1 行，譯文卻是原文 8 倍以上且超過 200 字）
    src_len = len(str(source or ""))
    return src_len > 0 and len(out) > max(200, src_len * 8)


def _sakura_prompt(text, target_lang, glossary=None):
    """Sakura v1.0 提示格式；有術語表時改用官方「根据以下术语表」版本。"""
    target = target_lang or "繁體中文"
    hits = glossary_mod.match(glossary, [text]) if glossary else []
    if hits:
        return "根据以下术语表（可以为空）：\n%s\n将下面的日文文本根据对应关系和备注翻译成%s：\n%s" % (
            glossary_mod.sakura_lines(hits), target, text)
    return "将下面的日文文本翻译成%s：\n%s" % (target, text)


def _sakura_translate_one(prov, text, *, target_lang, root=None, should_stop=None, attempts=2, glossary=None):
    prompt = _sakura_prompt(text, target_lang, glossary)
    for _ in range(max(1, attempts)):
        tr = vlm.chat_text(prov, SAKURA_SYSTEM, prompt, root=root, should_stop=should_stop, force_json=False).strip()
        if not is_degenerate(text, tr):
            return tr, False
    return text, True


def _sakura_translate_batch(prov, texts, *, target_lang, root=None, should_stop=None, glossary=None):
    """多行一次送出；行數對不上或輸出退化就回傳 None，由呼叫端退回逐框。"""
    joined = "\n".join(texts)
    prompt = _sakura_prompt(joined, target_lang, glossary)
    tr = vlm.chat_text(prov, SAKURA_SYSTEM, prompt, root=root, should_stop=should_stop, force_json=False)
    lines = [ln.strip() for ln in str(tr or "").strip().split("\n") if ln.strip()]
    if len(lines) != len(texts):
        return None
    if any(is_degenerate(src, out) for src, out in zip(texts, lines)):
        return None
    return lines


def _translate_blocks_line_by_line(prov, blocks, page_no, *, target_lang="繁體中文（台灣用語）", root=None, should_stop=None,
                                   glossary=None):
    """SakuraLLM 等輕量翻譯模型專用翻譯：保留 100% 原始 bbox，不依賴複雜 JSON 輸出。

    同一頁的台詞每 SAKURA_BATCH_LINES 行合併成一次請求（讓模型看得到前後句、也少很多往返），
    回傳行數對不上或出現重複退化時，自動退回逐框翻譯；逐框仍退化則保留原文並標記待校對。
    """
    entries = []
    for blk in blocks:
        orig = " ".join(str(blk.get("text") or "").split())
        if orig:
            entries.append((orig, blk.get("bbox")))

    translations = [None] * len(entries)
    review = [False] * len(entries)
    for start in range(0, len(entries), SAKURA_BATCH_LINES):
        if should_stop and should_stop():
            raise vlm.VLMError("已取消")
        chunk = [e[0] for e in entries[start:start + SAKURA_BATCH_LINES]]
        got = None
        if len(chunk) > 1:
            got = _sakura_translate_batch(prov, chunk, target_lang=target_lang, root=root, should_stop=should_stop,
                                          glossary=glossary)
        if got is None:
            got = []
            for text in chunk:
                if should_stop and should_stop():
                    raise vlm.VLMError("已取消")
                tr, bad = _sakura_translate_one(prov, text, target_lang=target_lang, root=root, should_stop=should_stop,
                                                glossary=glossary)
                got.append(tr)
                review[start + len(got) - 1] = bad
        for i, tr in enumerate(got):
            translations[start + i] = tr

    items = []
    for (orig, bbox), tr, bad in zip(entries, translations, review):
        item = {
            "kind": "speech",
            "speaker": "",
            "original": orig,
            "translation": tr or "",
            "bbox": bbox,
        }
        if bad:
            item["review"] = True
        items.append(item)
    return normalize_page_result({
        "scene": "",
        "panels": [{"slot": 1, "scene": "", "items": items}] if items else [],
    }, page_no)


def _is_sakura_hint(prov, llama_model_path=""):
    hint = ("%s %s" % (prov.get("model") or "", llama_model_path or "")).lower()
    return "sakura" in hint or str(prov.get("translate_mode") or "").lower() == "line_by_line"


def _ocr_page_local(prov, image_path, page_no, *, source_lang="日文", target_lang="繁體中文（台灣用語）",
                    reading="rtl", context="", root=None, models_dir=None, llama_model_path="", should_stop=None,
                    glossary=None, fit=True):
    mdir = Path(models_dir) if models_dir else (Path(root) / "models" if root else Path("models"))
    try:
        det = vision_local.detect_comic_text(image_path, mdir, reading=reading)
        blocks = vision_local.ocr_manga_page_boxes(image_path, det["boxes"], mdir, should_stop=should_stop)
    except vision_local.VisionLocalError as err:
        raise vlm.VLMError(str(err))

    if not blocks:
        return normalize_page_result({"scene": "無文字頁", "panels": []}, page_no)

    if _is_sakura_hint(prov, llama_model_path):
        return _translate_blocks_line_by_line(
            prov, blocks, page_no, target_lang=target_lang, root=root, should_stop=should_stop, glossary=glossary,
        )

    order_desc = "日式右翻（由右到左、由上到下）" if reading != "ltr" else "左翻（由左到右、由上到下）"
    lines = [
        "這是第 %d 頁漫畫的本機 CTD ＋ manga-ocr 抽取結果。" % int(page_no),
        "閱讀方向：%s" % order_desc,
        "來源語言：%s" % (source_lang or "日文"),
        "翻譯目標語言：%s" % (target_lang or "繁體中文（台灣用語）"),
    ]
    if context:
        lines.append("前頁脈絡提示（僅供人名與語境參考）：%s" % str(context).strip()[:400])
    hits = glossary_mod.match(glossary, [b.get("text") for b in blocks]) if glossary else []
    if hits:
        lines.append("術語表（以下原文務必使用指定譯法）：")
        lines.append(glossary_mod.prompt_lines(hits))
    if fit:
        lines.append(fit_length.RULE)
    lines.append("OCR 區塊清單（JSON）：")
    lines.append(vlm.json.dumps(fit_length.with_limits(blocks, target_lang) if fit else blocks, ensure_ascii=False))
    lines.append("請將上述每一條日文翻譯為自然流暢的目標語言，並依規定 JSON 格式輸出（務必保留原始 bbox 座標）。")

    try:
        raw = vlm.chat_json(
            prov, LOCAL_TRANSLATE_SYSTEM, "\n".join(lines),
            root=root, should_stop=should_stop,
        )
        return normalize_page_result(raw, page_no)
    except vlm.VLMError as err:
        # 若小模型回傳的不是合法 JSON，自動降級為逐框翻譯，避免整頁失敗
        if "不是有效 JSON" in str(err):
            return _translate_blocks_line_by_line(
                prov, blocks, page_no, target_lang=target_lang, root=root, should_stop=should_stop, glossary=glossary,
            )
        raise


def ocr_page(prov, image_path, page_no, *, source_lang="日文", target_lang="繁體中文（台灣用語）",
             reading="rtl", context="", root=None, models_dir=None, llama_model_path="",
             chinese_mode="", max_edge=1600, jpeg_quality=88, should_stop=None, glossary=None, fit=True):
    """辨識並翻譯一頁。fit：控制譯文長度（見 fit_length.py）；Sakura 這類逐行翻譯模型聽不懂長度要求，不套用。"""
    if vlm.is_local_ocr(prov):
        res = _ocr_page_local(
            prov, image_path, page_no,
            source_lang=source_lang, target_lang=target_lang, reading=reading,
            context=context, root=root, models_dir=models_dir, llama_model_path=llama_model_path,
            should_stop=should_stop, glossary=glossary, fit=fit,
        )
    else:
        user_prompt = build_user_prompt(
            page_no, source_lang=source_lang, target_lang=target_lang, reading=reading, context=context
        )
        if glossary:
            # 看圖模式拿不到原文，先送出前 80 條（長詞優先）
            top = sorted(glossary, key=lambda e: -len(e.get("src") or ""))[:80]
            user_prompt += "\n術語表（畫面上出現這些原文時務必使用指定譯法）：\n" + glossary_mod.prompt_lines(top)
        raw = vlm.vision_json(
            prov, image_path, SYSTEM_PROMPT + ("\n" + fit_length.VISION_RULE if fit else ""), user_prompt,
            root=root, max_edge=max_edge, jpeg_quality=jpeg_quality, should_stop=should_stop,
        )
        res = normalize_page_result(raw, page_no)
    if fit and not _is_sakura_hint(prov, llama_model_path):
        fit_length.shorten(prov, res, target_lang=target_lang, root=root, should_stop=should_stop, glossary=glossary)
    mode = str(chinese_mode or "").strip().lower()
    if not mode:
        mode = "tw" if _wants_traditional(target_lang) else "none"
    if mode != "none":
        res = convert_page_chinese(res, mode)
    return res


def retranslate_page(prov, ocr_data, page_no, *, target_lang="繁體中文（台灣用語）", reading="rtl",
                     root=None, should_stop=None, glossary=None, llama_model_path="", chinese_mode="", fit=True):
    """用既有 OCR 的原文重新翻譯一次（不重跑 OCR）：套用目前的術語表，回傳更新後的頁面資料。

    只更新 items[].translation（以及 review 旗標）；kind、speaker、bbox、layout 等通通保留。
    """
    import copy

    doc = copy.deepcopy(ocr_data if isinstance(ocr_data, dict) else {})
    doc.setdefault("page", int(page_no))
    blocks, targets = [], []
    for panel in doc.get("panels") or []:
        for item in panel.get("items") or []:
            orig = " ".join(str(item.get("original") or "").split())
            if not orig:
                continue
            blocks.append({"text": orig, "bbox": item.get("bbox")})
            targets.append(item)
    if not blocks:
        return doc
    if _is_sakura_hint(prov, llama_model_path):
        res = _translate_blocks_line_by_line(prov, blocks, page_no, target_lang=target_lang, root=root,
                                             should_stop=should_stop, glossary=glossary)
    else:
        order_desc = "日式右翻（由右到左、由上到下）" if reading != "ltr" else "左翻（由左到右、由上到下）"
        lines = [
            "這是第 %d 頁漫畫的既有 OCR 結果（原文已辨識，不要重新辨識）。" % int(page_no),
            "閱讀方向：%s" % order_desc,
            "翻譯目標語言：%s" % (target_lang or "繁體中文（台灣用語）"),
        ]
        hits = glossary_mod.match(glossary, [b.get("text") for b in blocks]) if glossary else []
        if hits:
            lines.append("術語表（以下原文務必使用指定譯法，沒有列出的詞照一般譯法）：")
            lines.append(glossary_mod.prompt_lines(hits))
        if fit:
            lines.append(fit_length.RULE)
        lines.append("OCR 區塊清單（JSON，text 是原文）：")
        lines.append(vlm.json.dumps(fit_length.with_limits(blocks, target_lang) if fit else blocks, ensure_ascii=False))
        lines.append("請將上述每一條原文翻譯為自然流暢的目標語言，並依規定 JSON 格式輸出（務必保留原始 bbox 座標）。")
        try:
            raw = vlm.chat_json(prov, LOCAL_TRANSLATE_SYSTEM, "\n".join(lines), root=root, should_stop=should_stop)
            res = normalize_page_result(raw, page_no)
        except vlm.VLMError as err:
            if "不是有效 JSON" not in str(err):
                raise
            res = _translate_blocks_line_by_line(prov, blocks, page_no, target_lang=target_lang, root=root,
                                                 should_stop=should_stop, glossary=glossary)
    translated = [it for p in (res.get("panels") or []) for it in (p.get("items") or []) if isinstance(it, dict)]
    if len(translated) != len(targets):
        raise vlm.VLMError("重新翻譯回傳 %d 句，和原本的 %d 句對不上（第 %d 頁）" % (len(translated), len(targets), int(page_no)))
    for item, got in zip(targets, translated):
        tr = str(got.get("translation") or "").strip()
        if tr:
            item["translation"] = tr
        if got.get("review") is True:
            item["review"] = True
        else:
            item.pop("review", None)
    if fit and not _is_sakura_hint(prov, llama_model_path):
        fit_length.shorten(prov, doc, target_lang=target_lang, root=root, should_stop=should_stop, glossary=glossary)
    mode = str(chinese_mode or "").strip().lower()
    if mode and mode != "none":
        doc = convert_page_chinese(doc, mode)
    return doc
