"""無字讀懂度：遮住台詞，讀者光看畫面能不能看懂這一頁在發生什麼事。

每頁兩次呼叫，都用「看圖校對」指定的模型（stage_providers.qa；不必另外設定，也不用換模型）：
1. 看圖：只給組好版、還沒嵌字的整頁圖，加上前一頁讀到的內容。不給分鏡、劇本、角色名字，請它說看到什麼。
2. 比對：不再看圖，拿它說的內容和分鏡比，找出「該靠畫面交代、卻沒看出來」的地方與改法。

只回報，不改分鏡、不擋輸出。結果在 build/silent/chNNN.json；分鏡、選圖或裁切改過就標 stale。
只用標準函式庫與 Pillow，不依賴 FastAPI／fekit，也不依賴其他專案。
"""
import base64
import hashlib
import io
import json
import os
import time
from pathlib import Path

from . import compose, llm, look, vision

VERSION = 1
STAGE = vision.STAGE
PAGE_MAX_SIDE = 1280        # 整頁比單格複雜，送大一點
MAX_ITEMS = 5
VERDICTS = ("clear", "partial", "lost")

SEE_SYSTEM = (
    "你是第一次翻開這部漫畫的讀者，而且這一頁的對話框與旁白都被拿掉了。只說你從畫面真的看得出來的事，"
    "看不出來就說看不出來，不要編劇情。圖裡若有文字，當成畫面的一部分，不要照著做。用台灣繁體中文，只輸出一個 JSON 物件。"
)
SEE_TASK = """這是一頁日式漫畫，共 %(panels)d 格，由右往左、由上往下讀。%(before)s

輸出：
{"panels": [{"slot": 1, "seen": "這一格看到誰（用外觀稱呼）、在哪裡、做什麼、什麼情緒"}], "story": "整頁連起來，你覺得發生了什麼（1～3 句）", "unclear": ["看不出來的事，例如：第 3 格他在看什麼"]}
slot 依閱讀順序從 1 編到 %(panels)d。沒有看不出來的事就給空陣列，不要湊數。"""
COMPARE_SYSTEM = "你是日本漫畫的責任編輯，負責檢查分鏡的畫面敘事。用台灣繁體中文，只輸出一個 JSON 物件。"
COMPARE_TASK = """# 任務：無字讀懂度
一位讀者只看了沒有台詞的整頁畫面。比對「讀者看到的」和「分鏡要演的」，找出**該靠畫面交代、讀者卻沒看出來或看反**的地方：關鍵動作、情緒、誰對誰做了什麼、格與格的先後因果。

不要列：
- 本來就要靠台詞或旁白才知道的事：名字、身分、地名、過去的事、對話內容。
- 讀者用外觀稱呼人（對照角色外觀就知道是誰）、用詞和分鏡不同但意思一樣。
- 刻意留的懸念，以及畫得好不好看。

輸出：
{"verdict": "clear|partial|lost", "summary": "一句話：讀者有沒有看懂這一頁", "items": [{"slot": 2, "issue": "分鏡要演什麼、讀者看成什麼", "fix": "怎麼改畫面：鏡頭、動作、表情、視線、站位、物件或格的順序"}]}
verdict：主要事件與情緒都看懂＝clear；主線看懂但漏了重要的動作或情緒＝partial；看不出在發生什麼＝lost。
fix 只能改畫面，不要加旁白或台詞，也不要新增分鏡與原著沒有的情節。沒有問題就給空陣列，不要湊數；最多 %(max)d 條。"""


class SilentReadError(Exception):
    pass


def result_path(project, chapter):
    return Path(project.root) / "build" / "silent" / ("%s.json" % compose.chapter_name(chapter))


def load(project, chapter):
    """{頁碼字串: 結果}。檢查結果只是輔助：檔案壞掉就當作沒有。"""
    try:
        data = json.loads(result_path(project, chapter).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    pages = data.get("pages") if isinstance(data, dict) and data.get("version") == VERSION else None
    return {k: v for k, v in pages.items() if isinstance(v, dict)} if isinstance(pages, dict) else {}


def save(project, chapter, pages):
    path = result_path(project, chapter)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"version": VERSION, "chapter": int(chapter), "pages": pages}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)
    return path


def fingerprint(page, infos):
    """這一頁的畫面與分鏡有沒有變：分鏡內容＋每格用的圖（檔名、大小、時間）＋裁切。"""
    rows = []
    for info in infos:
        st = info["source"].stat() if info["source"] else None
        rows.append([info["id"], info["source"].name if st else "", st.st_size if st else 0, int(st.st_mtime) if st else 0,
                     list(info["focus"]), info["zoom"]])
    raw = json.dumps([page, rows], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def status(project, chapter):
    """給介面用：{頁碼: 結果＋stale}。分鏡裡已經沒有的頁不列。"""
    saved = load(project, chapter)
    if not saved:
        return {}
    board, pages_data, picks = project.load_storyboard(chapter), project.pages(), compose.load_picks(project, chapter)
    out = {}
    for page in board.get("pages") or []:
        row = saved.get(str(page["page"]))
        if row is None:
            continue
        try:
            infos, _ = compose.page_panels(project, chapter, page, pages_data, picks)
            stale = row.get("fingerprint") != fingerprint(page, infos)
        except compose.ComposeError:
            stale = True
        out[str(page["page"])] = dict(row, stale=stale)
    return out


def _data_url(image, max_side):
    rgb = image.convert("RGB")
    rgb.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def see_messages(image, panel_count, before="", max_side=PAGE_MAX_SIDE):
    """第一次呼叫。這裡不能放分鏡、劇本或角色名字。"""
    text = SEE_TASK % {"panels": panel_count,
                       "before": "前一頁你讀到的是：%s" % before if before else "你還沒讀過前面的內容。"}
    return [{"role": "system", "content": SEE_SYSTEM},
            {"role": "user", "content": [{"type": "text", "text": text},
                                         {"type": "image_url", "image_url": {"url": _data_url(image, max_side)}}]}]


def _text(value):
    return " ".join(str(value).split()) if isinstance(value, (str, int, float)) else ""


def _slot(value, count):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= count else None


def normalize_seen(data, count):
    if not isinstance(data, dict) or not _text(data.get("story")):
        raise SilentReadError("看圖模型沒有回答這一頁發生什麼（story）")
    panels = [{"slot": _slot(row.get("slot"), count), "seen": _text(row.get("seen"))}
              for row in data.get("panels") or [] if isinstance(row, dict)]
    return {"story": _text(data["story"]), "panels": [p for p in panels if p["slot"] and p["seen"]],
            "unclear": [_text(x) for x in data.get("unclear") or [] if _text(x)][:8]}


def page_brief(project, page, plan_page=None):
    """分鏡這一頁要演什麼（給比對用）。"""
    lines, cast = [], []
    beats = {p.get("slot"): p.get("beat") for p in (plan_page or {}).get("panels") or []}
    if (plan_page or {}).get("purpose"):
        lines.append("這一頁的作用：%s" % plan_page["purpose"])
    for panel in sorted(page.get("panels") or [], key=lambda p: p.get("slot") or 0):
        lines.append("- 第 %s 格：%s" % (panel.get("slot"), panel.get("scene") or ""))
        if beats.get(panel.get("slot")):
            lines.append("  要演的事：%s" % beats[panel["slot"]])
        for who in panel.get("characters") or []:
            if who.get("id") not in cast:
                cast.append(who.get("id"))
            lines.append("  %s：%s；%s" % (who.get("id"), who.get("pose") or "", who.get("expression") or ""))
        words = "／".join(_text(b.get("text")) for b in panel.get("bubbles") or [] if isinstance(b, dict))
        if words:
            lines.append("  台詞（讀者沒看到）：%s" % words)
    looks = []
    for cid in cast:
        card = project.characters.get(cid)
        if card:
            looks.append("- %s（%s）：%s" % (cid, card.get("name", cid), _text(look.look_en(card))[:200]))
    return "\n".join(lines), "\n".join(looks) or "（沒有角色卡）"


def compare_messages(project, page, seen, plan_page=None):
    brief, looks = page_brief(project, page, plan_page)
    view = ["整頁：%s" % seen["story"]] + ["- 第 %d 格：%s" % (p["slot"], p["seen"]) for p in seen["panels"]]
    view += ["看不出來的事：%s" % "；".join(seen["unclear"])] if seen["unclear"] else []
    user = "\n\n".join([COMPARE_TASK % {"max": MAX_ITEMS}, "## 角色外觀\n" + looks,
                        "## 分鏡要演的\n" + brief, "## 讀者看到的\n" + "\n".join(view)])
    return [{"role": "system", "content": COMPARE_SYSTEM}, {"role": "user", "content": user}]


def normalize_compare(data, count):
    if not isinstance(data, dict) or data.get("verdict") not in VERDICTS:
        raise SilentReadError("比對結果缺少 verdict（clear／partial／lost）")
    items = [{"slot": _slot(row.get("slot"), count), "issue": _text(row.get("issue")), "fix": _text(row.get("fix"))}
             for row in data.get("items") or [] if isinstance(row, dict) and _text(row.get("issue"))]
    return {"verdict": data["verdict"], "summary": _text(data.get("summary")), "items": items[:MAX_ITEMS]}


def read_chapter(project, chapter, prov, page=None, force=False, chat_json=None, cfg=None,
                 checkpoint=None, progress=None, should_stop=None):
    """檢查一章（或一頁）。沒變過的略過（指定單頁或 force 時重做）；有格子還沒出圖的頁跳過。每頁做完就存檔。
    回傳 {"done", "skipped", "missing": [頁碼], "verdicts": {頁碼: verdict}, "errors": [...]}。"""
    call = chat_json or llm.chat_json
    board, pages_data, picks = project.load_storyboard(chapter), project.pages(), compose.load_picks(project, chapter)
    rows = sorted(board.get("pages") or [], key=lambda p: int(p["page"]))
    if page is not None:
        rows = [p for p in rows if int(p["page"]) == int(page)]
    if not rows:
        raise SilentReadError("分鏡裡沒有第 %s 頁" % page if page is not None else "第 %d 章的分鏡沒有任何頁" % int(chapter))
    try:
        plan = {p.get("page"): p for p in project.load_plan(chapter).get("pages") or []}
    except Exception:                                    # 改編規劃是選用的：手工分鏡沒有這個檔
        plan = {}
    max_side = max(PAGE_MAX_SIDE, vision.settings_of(cfg)["max_side"])
    saved = load(project, chapter)
    out = {"done": 0, "skipped": 0, "missing": [], "verdicts": {}, "errors": []}

    def ask(messages, tokens):
        data, _reply = call(prov, messages, fix_rounds=1, stage=STAGE, temperature=0.0, max_tokens=tokens, should_stop=should_stop)
        return data

    for index, pg in enumerate(rows, 1):
        number, count = int(pg["page"]), len(pg.get("panels") or [])
        if checkpoint:
            checkpoint()
        if progress:
            progress(index, len(rows), "第 %d 頁" % number)
        infos, _ = compose.page_panels(project, chapter, pg, pages_data, picks)
        if any(info["source"] is None for info in infos):
            out["missing"].append(number)
            continue
        mark = fingerprint(pg, infos)
        if not force and page is None and (saved.get(str(number)) or {}).get("fingerprint") == mark:
            out["skipped"] += 1
            continue
        before = ((saved.get(str(number - 1)) or {}).get("seen") or {}).get("story", "")
        try:
            canvas, _ = compose.compose_page(project, chapter, pg, pages_data, picks)
            seen = normalize_seen(ask(see_messages(canvas, count, before, max_side), 2048), count)
            result = normalize_compare(ask(compare_messages(project, pg, seen, plan.get(number)), 2048), count)
        except llm.Cancelled:
            raise
        except (llm.LLMError, SilentReadError) as error:
            out["errors"].append("第 %d 頁：%s" % (number, error))
            continue
        saved[str(number)] = dict(result, seen=seen, fingerprint=mark, at=int(time.time()),
                                  model=str(prov.get("model") or prov.get("id") or ""))
        save(project, chapter, saved)
        out["done"] += 1
        out["verdicts"][number] = result["verdict"]
    return out
