"""看圖校對（V6b）：用看得懂圖的模型（llama.cpp 跑 Qwen3-VL、Gemini…）檢查每張候選圖，再算分數排序。

只用標準函式庫與 Pillow：
- 「彩色殘留」直接用 Pillow 量彩度，不必問模型（快、結果穩定、沒設定看圖模型也能做）。
- 「人數」「多出的字」「同一人畫兩次」問看圖模型，走 t2c/llm.py 既有的 OpenAI 相容路徑
  （訊息內容用 [{"type": "text"}, {"type": "image_url"}] 陣列；Gemini 由 llm.py 轉成 inline_data）。

模型只回報「看到什麼」；「應該是什麼」（這一格該有幾個人、准不准有字、是不是黑白）由分鏡與專案設定決定，
分數在讀取時才算（t2c/qa.py 的 review_score），所以改了分鏡或設定不必重問模型。格式見 docs/02_資料格式.md 第 23 節。
"""
import base64
import io
import re
import time

from PIL import Image, ImageChops

from . import compose, finish, llm, qa, styles
from .compile import CompileError, compile_chapter
from .project import ProjectError

STAGE = "qa"                    # config.json 的 stage_providers.qa：看圖用哪一個 provider
DEFAULT_MAX_SIDE = 768          # 送給模型的圖縮到長邊幾像素（Qwen3-VL 的 token 數和像素數成正比）
COLOR_CHROMA = 32               # 彩度（RGB 最大減最小）超過這個值的像素算「有顏色」
DEFAULT_COLOR_THRESHOLD = 0.01  # 有顏色的像素超過 1% 就算彩色殘留
COLOR_SIDE = 256                # 量彩度前先縮到這個大小（夠準，快很多）

MONO_WORDS = re.compile(r"black[ -]and[ -]white|monochrome|grayscale|greyscale|no colou?r", re.I)

SYSTEM = (
    "You check images generated for a comic. Report only what you can actually see in the image. "
    "Answer with one JSON object and nothing else."
)

QUESTION = """Look at this single comic panel image and answer in JSON:
{"people": <integer>, "crowd": <true|false>, "duplicate": <true|false>, "text": <true|false>, "text_where": "<string>"}

- people: how many distinct characters are drawn — humans, or creatures and robots that act as characters.
  Count partially visible ones (a hand or a back of a head counts). Do NOT count figures on posters, screens,
  photos, statues or reflections, and do NOT count a tiny crowd far in the background.
- crowd: true if there is a background crowd that you did not count.
- duplicate: true if the same person seems to be drawn twice in this one image.
- text: true if the image contains any letters, words, numbers, speech bubbles, captions or sign text,
  even if it is gibberish that only looks like writing. Screentone, speed lines and sound-effect-like scribbles
  without letter shapes do not count.
- text_where: if text is true, where it is and what it looks like, in at most 12 words; otherwise "".
"""


class VisionError(Exception):
    pass


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def provider(cfg):
    """看圖用的 provider：只認 stage_providers.qa（不退回 default_provider——DeepSeek 看不了圖）。
    回傳 (provider 或 None, 原因)。"""
    wanted = str((cfg.get("stage_providers") or {}).get(STAGE) or "").strip()
    if not wanted:
        return None, ("還沒指定看圖模型：到「設定」把「看圖校對」指定給支援看圖的 provider"
                      "（例如 llama.cpp 跑 Qwen3-VL，或 Gemini）。沒指定時只做彩色檢查。")
    try:
        return llm.find_provider(cfg, provider_id=wanted), ""
    except llm.LLMError as error:
        return None, str(error)


def settings_of(cfg):
    qa_cfg = (cfg or {}).get("qa") or {}
    try:
        threshold = float(qa_cfg.get("color_threshold") or DEFAULT_COLOR_THRESHOLD)
    except (TypeError, ValueError):
        threshold = DEFAULT_COLOR_THRESHOLD
    try:
        side = int(qa_cfg.get("vision_max_side") or DEFAULT_MAX_SIDE)
    except (TypeError, ValueError):
        side = DEFAULT_MAX_SIDE
    return {"color_threshold": min(max(threshold, 0.0), 1.0), "max_side": min(max(side, 256), 2048)}


# ---------------------------------------------------------------------------
# 圖片
# ---------------------------------------------------------------------------
def color_ratio(image):
    """有明顯顏色的像素比例（0–1）。純黑白、灰階、淡淡的米色紙張都接近 0。"""
    if not isinstance(image, Image.Image):
        with Image.open(image) as opened:
            return color_ratio(opened.copy())
    rgb = image.convert("RGB")
    rgb.thumbnail((COLOR_SIDE, COLOR_SIDE))
    r, g, b = rgb.split()
    high = ImageChops.lighter(ImageChops.lighter(r, g), b)
    low = ImageChops.darker(ImageChops.darker(r, g), b)
    chroma = ImageChops.subtract(high, low)
    hist = chroma.histogram()
    total = rgb.size[0] * rgb.size[1]
    return round(sum(hist[COLOR_CHROMA + 1:]) / float(total or 1), 4)


def data_url(path, max_side=DEFAULT_MAX_SIDE):
    """圖 → 縮到長邊 max_side 的 JPEG data URL（給 OpenAI 相容的 image_url）。"""
    with Image.open(path) as image:
        rgb = image.convert("RGB")
    rgb.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def messages_for(path, max_side=DEFAULT_MAX_SIDE):
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": [{"type": "text", "text": QUESTION},
                                         {"type": "image_url", "image_url": {"url": data_url(path, max_side)}}]}]


def _int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0, int(value))
    match = re.match(r"\s*(\d+)", str(value or ""))
    return int(match.group(1)) if match else None


def _bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1")
    return bool(value)


def normalize_answer(data):
    """模型回答 → {"people", "crowd", "duplicate", "text", "text_where"}；欄位不對丟 VisionError。"""
    if not isinstance(data, dict):
        raise VisionError("看圖模型的回答不是 JSON 物件")
    people = _int(data.get("people"))
    if people is None:
        raise VisionError("看圖模型沒有回答人數（people）：%s" % str(data)[:80])
    where = " ".join(str(data.get("text_where") or "").split())[:120]
    return {"people": min(people, 99), "crowd": _bool(data.get("crowd")), "duplicate": _bool(data.get("duplicate")),
            "text": _bool(data.get("text")), "text_where": where}


def ask(prov, path, chat_json=None, max_side=DEFAULT_MAX_SIDE, should_stop=None):
    """問看圖模型一張圖；回傳 normalize_answer() 的結果。chat_json 預設用 llm.chat_json（宿主可以換掉）。"""
    call = chat_json or llm.chat_json
    data, _reply = call(prov, messages_for(path, max_side), fix_rounds=1, stage=STAGE, temperature=0.0,
                        max_tokens=1024, should_stop=should_stop)
    return normalize_answer(data)


# ---------------------------------------------------------------------------
# 每一格「應該是什麼」
# ---------------------------------------------------------------------------
def mono_expected(project):
    """這部作品要不要黑白、出圖後會不會再轉黑白。回傳 {"mono", "converted"}。"""
    from . import base_styles
    look = styles.resolve(project.config)
    try:
        names = base_styles.normalize(project.config.get("base_styles"))
    except ValueError:
        names = []
    # 以基本畫風為優先：和 compile 一樣先拿掉畫風預設集裡衝突的說法，再加上基本畫風本身
    style = base_styles.trim_style(look["style"], names)
    meta = base_styles.drop_conflicts(look["meta"], names, keep_panel=True)
    mono = bool(MONO_WORDS.search(style) or any(MONO_WORDS.search(m) for m in meta)
                or MONO_WORDS.search(base_styles.tags(names)))
    converted = bool(look.get("gray"))
    try:
        converted = converted or finish.normalize_finish(project.config.get("finish"))["mode"] != "off"
    except (ValueError, TypeError):
        pass
    return {"mono": mono, "converted": converted}


def expectations(project, chapter, cfg=None):
    """{格 id: {"people": 人數, "text": 准不准有字, "mono", "converted", "color_threshold"}}。分鏡要能編譯。"""
    try:
        board = project.load_storyboard(chapter)
        jobs = compile_chapter(project, board)
    except (ProjectError, CompileError) as error:
        raise VisionError(str(error))
    counts = {}
    for page in board.get("pages") or []:
        for panel in page.get("panels") or []:
            pid = panel.get("id") or "p%03d_k%d" % (page["page"], panel["slot"])
            counts[pid] = len(panel.get("characters") or [])
    mono = dict(mono_expected(project), color_threshold=settings_of(cfg)["color_threshold"])
    out = {}
    for job in jobs:
        has_text = any(item.get("label") == "text" for item in job["layout"].get("items") or [])
        out[job["id"]] = dict(mono, people=counts.get(job["id"], 0), text=has_text)
    return out


def image_panels(project, chapter, expect, picks_only=False):
    """[(圖檔路徑, 格 id)]：這一章要校對的圖（候選圖，或只有選定的圖）。"""
    folder = compose.renders_dir(project, chapter)
    if not folder.is_dir():
        return []
    picks = compose.load_picks(project, chapter) if picks_only else {}
    out = []
    for pid in expect:
        names = compose.candidates(project, chapter, pid)
        if picks_only:                       # 選定的圖；還沒選就是組版時會暫用的那張
            chosen = (picks.get(pid) or {}).get("image") or compose.default_candidate(project, chapter, pid)
            names = [chosen] if chosen in names else []
        out += [(folder / name, pid) for name in names if (folder / name).is_file()]
    return out


# ---------------------------------------------------------------------------
# 整章
# ---------------------------------------------------------------------------
def review_chapter(project, chapter, prov=None, chat_json=None, cfg=None, picks_only=False, force=False,
                   checkpoint=None, progress=None, should_stop=None):
    """校對一章：每張圖量彩度；有 prov 時再問看圖模型。結果寫進 build/qa/chNNN.json 的 review。

    已校對過、圖沒換、而且這次要做的項目都做過的略過（force 全部重做）。prov 是 None＝只做彩色檢查。
    回傳 {"done", "skipped", "failed", "issues", "path", "errors": [前幾個錯誤]}。
    checkpoint()：每張之前呼叫（停止任務用）；progress(i, total, name)。看圖模型對某一張失敗時記下來、繼續下一張。"""
    opts = settings_of(cfg or {})
    expect = expectations(project, chapter, cfg)
    data = qa.load(project, chapter)
    items = image_panels(project, chapter, expect, picks_only)
    need_vision = prov is not None
    todo = [(path, pid) for path, pid in items
            if force or qa.review_missing(data, path, need_vision)]
    model = str((prov or {}).get("model") or (prov or {}).get("id") or "") if prov else ""
    failed, errors, flagged = 0, [], 0
    for index, (path, pid) in enumerate(todo, 1):
        if checkpoint:
            checkpoint()
        if progress:
            progress(index, len(todo), path.name)
        seen = {"color": color_ratio(path)}
        if need_vision:
            try:
                seen.update(ask(prov, path, chat_json=chat_json, max_side=opts["max_side"], should_stop=should_stop))
            except llm.Cancelled:
                qa.save(project, chapter, data)
                raise
            except (llm.LLMError, VisionError, OSError) as error:
                failed += 1
                if len(errors) < 5:
                    errors.append("%s：%s" % (path.name, error))
                old = qa.review_for(data, path)         # 這一張問不到：保留舊的模型答案（如果圖沒換）
                if old and "people" in old:
                    seen.update({k: old[k] for k in qa.VISION_KEYS if k in old})
        entry = qa.record_review(data, path, pid, seen, model=model if "people" in seen else "",
                                 at=int(time.time()))
        if qa.review_score(entry, expect.get(pid))["issues"]:
            flagged += 1
        if index % 10 == 0:
            qa.save(project, chapter, data)
    if model:
        data["review_model"] = model
    saved = qa.save(project, chapter, data) if todo or not qa.qa_path(project, chapter).is_file() else qa.qa_path(project, chapter)
    return {"done": len(todo) - failed, "skipped": len(items) - len(todo), "failed": failed, "issues": flagged,
            "path": saved, "errors": errors, "vision": need_vision}


def chapter_scores(project, chapter, cfg=None):
    """出圖頁用：{格 id: {檔名: {"score", "issues", "checked", "people", "model"}}}。
    沒有 build/qa 或分鏡編譯不了回傳 {}（校對是輔助，不能擋住出圖頁）。"""
    try:
        data = qa.load(project, chapter)
    except qa.QaError:
        return {}
    if not data.get("images"):
        return {}
    try:
        expect = expectations(project, chapter, cfg)
    except VisionError:
        return {}
    folder = compose.renders_dir(project, chapter)
    out = {}
    for pid, want in expect.items():
        rows = {}
        for name in compose.candidates(project, chapter, pid):
            review = qa.review_for(data, folder / name)
            if review is None:
                continue
            row = qa.review_score(review, want)
            row["people"] = review.get("people")
            row["model"] = review.get("model", "")
            rows[name] = row
        if rows:
            out[pid] = rows
    return out


# ---------------------------------------------------------------------------
# 準確度（拿人工標記當答案）
# ---------------------------------------------------------------------------
EVAL_CODES = ("people", "text", "duplicate", "color")


def load_labels(path):
    """人工標記檔：{"images": {檔名: [問題代碼…]}}（[]＝看過、沒問題）。代碼：people／text／duplicate／color。"""
    import json
    from pathlib import Path
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise VisionError("讀不了人工標記檔 %s：%s" % (path, error))
    images = raw.get("images") if isinstance(raw, dict) else None
    if not isinstance(images, dict):
        raise VisionError("%s 要是 {\"images\": {檔名: [問題代碼]}}" % path)
    out = {}
    for name, codes in images.items():
        if not isinstance(codes, list) or any(c not in EVAL_CODES for c in codes):
            raise VisionError("%s 的「%s」要是清單，代碼只能是 %s" % (path, name, "、".join(EVAL_CODES)))
        out[str(name)] = set(codes)
    return out


def predicted(project, chapter, cfg=None):
    """{檔名: {問題代碼}}：校對過的圖（color_soft 不算問題）。"""
    out = {}
    for rows in chapter_scores(project, chapter, cfg).values():
        for name, row in rows.items():
            out[name] = {i["code"] for i in row["issues"] if i["code"] in EVAL_CODES}
    return out


def evaluate(pred, labels):
    """每種問題（加上「任何問題」any）的抓到率與誤報率。只算兩邊都有的圖。

    抓到率＝人工標「有」的圖裡，校對也標「有」的比例；誤報率＝人工標「沒有」的圖裡，校對卻標「有」的比例。"""
    names = sorted(set(pred) & set(labels))
    rows = {}
    for code in EVAL_CODES + ("any",):
        def has(codes):
            return bool(codes) if code == "any" else code in codes
        pos = [n for n in names if has(labels[n])]
        neg = [n for n in names if not has(labels[n])]
        hit = sum(1 for n in pos if has(pred[n]))
        false = sum(1 for n in neg if has(pred[n]))
        rows[code] = {"positives": len(pos), "hits": hit, "recall": round(hit / len(pos), 3) if pos else None,
                      "negatives": len(neg), "false_alarms": false,
                      "false_rate": round(false / len(neg), 3) if neg else None,
                      "missed": [n for n in pos if not has(pred[n])], "false": [n for n in neg if has(pred[n])]}
    return {"images": len(names), "unlabeled": len(set(pred) - set(labels)),
            "unreviewed": len(set(labels) - set(pred)), "codes": rows}


def attach_scores(project, chapter, panels_data, cfg=None):
    """workspace.panels_status() 的結果 → 每個候選多一個 qa（{score, issues, …} 或 None）。
    宿主（本工具的 API、t2vn）共用這一個函式，就地修改並回傳 panels_data。"""
    scores = chapter_scores(project, chapter, cfg)
    for row in panels_data.get("panels") or []:
        mine = scores.get(row.get("id")) or {}
        row["candidates"] = [dict(c, qa=mine.get(c.get("file"))) for c in row.get("candidates") or []]
    return panels_data
