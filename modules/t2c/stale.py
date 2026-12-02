"""帳單軌（docs/reports/01_build_book_flow.md、docs/06 D1）：哪幾格因為卡片或畫風改了而過期。

出圖時 `compile` 把「這一格用了哪幾段、每段指紋」寫進 build/<章>/<格>.prompt.json（`save_job` 存的），
這裡拿它跟現在的卡片重算一次比對：不一樣就是過期，並說出是哪一個角色、哪一段。

規則（D30，取代 D2 的「探索用不列入」）：
- 探索用的格（有角色還沒有卡片）照樣比對：畫風、地點、其他角色改了一樣算過期。
- 出圖或選圖時還沒有卡片的角色（指紋檔與 picks 的 explore），現在補上卡片、標成臨時角色或從這一格拿掉了，
  這一格就過期，理由寫「角色○○補上卡片了」：那張圖的外觀是猜的。
- 沒出過圖、也沒有選圖紀錄的格不列入（沒有圖可以過期）。
- 分鏡改了（角色換人、新增角色、場景改寫）也算過期，理由寫「分鏡改了」。

只用標準函式庫。
"""
import json

from . import compose, look

SECTION_TEXT = look.SECTION_TEXT
FORMAT_TEXT = {"": "MOSS 的 JSON", "anima": "Anima 的標籤＋句子"}
OUTFIT_TEXT = look.OUTFIT_TEXT


def build_dir(project, chapter):
    return project.root / "build" / compose.chapter_name(chapter)


def stored(project, chapter):
    """這一章每一格出圖時記下的指紋：{格 id: {"fingerprint": …, "explore": […]}}。沒出過圖的格不會有。"""
    out = {}
    folder = build_dir(project, chapter)
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.prompt.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        fp = data.get("fingerprint")
        if isinstance(fp, dict):
            out[str(data.get("id") or path.name.split(".")[0])] = {"fingerprint": fp, "explore": data.get("explore") or []}
    return out


def _part_text(source):
    """指紋的來源 → 給人看的那一段名字。"""
    if source in SECTION_TEXT:
        return SECTION_TEXT[source]
    if source == "look_en":
        return "整段外觀（舊格式）"
    if source.startswith("outfits."):
        bits = source.split(".")
        if len(bits) == 2:
            return "服裝「%s」" % bits[1]
        return "服裝「%s」的%s" % (bits[1], OUTFIT_TEXT.get(bits[2], bits[2]))
    return source


def compare(old, new, skip=(), missing=()):
    """兩份指紋 → 過期原因清單 [{"source", "level", "message"}]。空清單＝沒有過期。
    skip：不用報「新增到這一格」的指紋鍵（當初沒有卡片、現在補上的角色，理由由 explore_reasons 寫）；
    missing：現在沒有卡片的角色 id（當初有卡、後來卡片不見的，理由改寫成「卡片不見了」）。"""
    out = []
    if old.get("style") != new.get("style"):
        out.append({"source": "style", "level": "warn", "message": "畫風（style／meta／狀聲詞）換了：整章都要重畫"})
    if (old.get("location") or "") != (new.get("location") or ""):
        out.append({"source": "location", "level": "warn", "message": "地點的描述改了"})
    old_cards = old.get("characters") or {}
    new_cards = new.get("characters") or {}
    for cid in sorted(set(old_cards) | set(new_cards)):
        was, now = old_cards.get(cid), new_cards.get(cid)
        if was is None and cid in skip:
            continue
        if now is None and cid in missing:
            out.append({"source": "characters", "level": "warn",
                        "message": "角色「%s」的卡片不見了（這一格變成探索用）" % cid})
            continue
        if was is None or now is None:
            out.append({"source": "characters", "level": "warn",
                        "message": "角色「%s」%s這一格" % (cid, "不在" if now is None else "新增到")})
            continue
        if was.get("outfit") != now.get("outfit"):
            out.append({"source": "outfits.%s" % cid, "level": "ok",
                        "message": "角色「%s」換了服裝（%s → %s）" % (cid, was.get("outfit"), now.get("outfit"))})
        old_parts, new_parts = was.get("parts") or {}, now.get("parts") or {}
        for source in sorted(set(old_parts) | set(new_parts)):
            if old_parts.get(source) == new_parts.get(source):
                continue
            level = "warn" if source in ("head", "look_en") else "ok"
            out.append({"source": source, "level": level,
                        "message": "角色「%s」的%s改了" % (cid, _part_text(source))})
    if (old.get("format") or "") != (new.get("format") or ""):
        now = (new.get("format") or "").split("|")[0]
        was = (old.get("format") or "").split("|")[0]
        if now == was:
            message = "Anima 的前綴標籤改了"
        else:
            message = "提示詞格式換了（%s → %s）" % (FORMAT_TEXT.get(was, was), FORMAT_TEXT.get(now, now))
        out.append({"source": "format", "level": "ok", "message": message})
    if (old.get("prompt_edit") or "") != (new.get("prompt_edit") or ""):
        out.append({"source": "prompt_edit", "level": "ok", "message": "這一格的提示詞手動改了"})
    if (old.get("negative") or "") != (new.get("negative") or ""):
        out.append({"source": "negative", "level": "ok", "message": "這一格的負向提示詞手動改了"})
    if not out and old.get("prompt") != new.get("prompt"):
        out.append({"source": "prompt", "level": "ok", "message": "分鏡或台詞改了，提示詞跟著變"})
    return out


def explore_reasons(filled, job):
    """當初沒有卡片、現在不是探索用的角色 → 過期原因。filled 是那幾個角色 id（分鏡寫的）。"""
    keys = job.get("cast") or {}
    out = []
    for raw in sorted(filled):
        key = keys.get(raw)
        if key is None and raw not in keys:
            message = "角色「%s」不在這一格了（當初是探索用）" % raw
        elif str(key).startswith("extra:"):
            message = "角色「%s」標成臨時角色了（當初是探索用）" % raw
        elif key == raw:
            message = "角色「%s」補上卡片了（當初是探索用，外觀是猜的）" % raw
        else:
            message = "角色「%s」對應到卡片「%s」了（當初是探索用，外觀是猜的）" % (raw, key)
        out.append({"source": "explore", "level": "warn", "message": message})
    return out


def _picks(project, chapter_no):
    try:
        return compose.load_picks(project, chapter_no)
    except compose.ComposeError:                       # picks 壞掉不要讓過期清單跟著壞（組版那邊會報）
        return {}


def chapter(project, chapter_no, jobs=None, profile=None):
    """這一章過期的格：
    [{"id", "page", "slot", "shot", "files", "reasons": [{"source", "level", "message"}]}]。
    jobs 可以傳已經編好的（compile_chapter 的結果），省一次重算。
    profile：這一章出圖用的 profile（comfy.resolve_profile）；決定拿哪一種提示詞格式比對（P3），None＝MOSS。"""
    from .compile import apply_formats, compile_chapter
    jobs = jobs if jobs is not None else compile_chapter(project, project.load_storyboard(chapter_no))
    if profile is not None:
        apply_formats(jobs, profile)
    seen = stored(project, chapter_no)
    picks = _picks(project, chapter_no)
    out = []
    for job in jobs:
        mine = seen.get(job["id"])
        pick = picks.get(job["id"]) or {}
        # 當初沒有卡片的角色：出圖時的指紋檔＋選圖紀錄（P4）；現在不再是探索用的，就是「補上卡片了」
        was_explore = set((mine or {}).get("explore") or []) | set(pick.get("explore") or [])
        now_explore = set(job.get("explore") or [])
        filled = was_explore - now_explore
        if mine is None and not filled:
            continue
        reasons = explore_reasons(filled, job)
        if mine is not None:
            keys = job.get("cast") or {}
            skip = {keys[raw] for raw in filled if keys.get(raw)}
            more = compare(mine["fingerprint"], job["fingerprint"], skip=skip, missing=now_explore)
            if reasons:                                # 提示詞當然變了：理由已經寫在「補上卡片」
                more = [r for r in more if r["source"] != "prompt"]
            reasons += more
        if not reasons:
            continue
        out.append({"id": job["id"], "page": job["page"], "slot": job["slot"], "shot": job.get("fingerprint", {}).get("shot"),
                    "files": sorted(compose.candidates(project, chapter_no, job["id"])), "reasons": reasons})
    return out


def _storyboard_chapters(project, chapters=None):
    """要補記的章節編號：呼叫端給了就照給的，沒給就掃 storyboard/ch*.json。"""
    if chapters is not None:
        return [int(n) for n in chapters]
    folder = project.root / "storyboard"
    return sorted(int(p.stem[2:]) for p in folder.glob("ch*.json") if p.stem[2:].isdigit())


def backfill(project, chapters=None, force=False, dry_run=False, profile=None):
    """一次性補記指紋（微7-6）：舊專案已經畫好的圖沒有 build/<章>/<格>.prompt.json，這裡用現在的卡片補出來，
    過期清單（chapter）才會對那些格有意義。

    只補「磁碟上有候選圖（compose.candidates）而且還沒有指紋檔」的格；探索用的格也補（指紋檔記下 explore，
    之後補上卡片就列成過期，P4）。force＝已經有指紋檔的格也重寫；dry_run＝只算不寫。
    chapters＝只處理這幾章（None＝storyboard 裡的全部章）。profile＝出圖用的 profile（決定指紋的提示詞格式，P3；None＝MOSS）。
    回傳給 CLI 直接印的摘要：{"chapters": [{"chapter", "added", "skipped", "dry_run"}], "added", "skipped"}。
    """
    from .compile import apply_formats, compile_chapter, save_job
    out = []
    added_total = skipped_total = 0
    for number in _storyboard_chapters(project, chapters):
        jobs = apply_formats(compile_chapter(project, project.load_storyboard(number)), profile)
        folder = build_dir(project, number)
        added = skipped = 0
        for job in jobs:
            path = folder / ("%s.prompt.json" % job["id"])
            # 沒有候選圖的格沒有東西能過期；已經有指紋的格預設不動（force 才重寫）
            if not compose.candidates(project, number, job["id"]) or (path.exists() and not force):
                skipped += 1
                continue
            added += 1
            if dry_run:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            save_job(folder, job)
        out.append({"chapter": number, "added": added, "skipped": skipped, "dry_run": bool(dry_run)})
        added_total += added
        skipped_total += skipped
    return {"chapters": out, "added": added_total, "skipped": skipped_total}


def project_chapters(project, limit=None, profile=None):
    """整部專案過期的格，依章分組：[{"chapter", "title", "panels": […], "count": n}]（只列有過期的章）。"""
    folder = project.root / "storyboard"
    numbers = sorted(int(p.stem[2:]) for p in folder.glob("ch*.json") if p.stem[2:].isdigit())
    if limit:
        numbers = numbers[:int(limit)]
    out = []
    for n in numbers:
        try:
            panels = chapter(project, n, profile=profile)
        except Exception as error:                     # 分鏡壞掉不要讓整份清單消失
            out.append({"chapter": n, "title": "", "panels": [], "count": 0, "error": str(error)})
            continue
        if panels:
            try:
                title = (project.load_storyboard(n).get("title") or "")
            except Exception:
                title = ""
            out.append({"chapter": n, "title": title, "panels": panels, "count": len(panels)})
    return out


def explore_panels(project, chapter_no, jobs=None):
    """這一章現在還是探索用、而且有圖會進頁面的格（選了圖，或組版會暫用第一張候選；P4 輸出時的提醒）：
    [{"id", "page", "slot", "explore": [角色 id], "picked": bool}]。分鏡編不過就丟 CompileError（呼叫端決定要不要擋）。"""
    from .compile import compile_chapter
    jobs = jobs if jobs is not None else compile_chapter(project, project.load_storyboard(chapter_no))
    picks = _picks(project, chapter_no)
    out = []
    for job in jobs:
        if not job.get("explore"):
            continue
        picked = job["id"] in picks
        if not picked and not compose.candidates(project, chapter_no, job["id"]):
            continue                                   # 沒有圖：組版放灰底，那邊已經有提醒
        out.append({"id": job["id"], "page": job["page"], "slot": job["slot"], "explore": list(job["explore"]),
                    "picked": picked})
    return out


def explore_warning(rows):
    """explore_panels 的結果 → 一句提醒（沒有就是空字串）。輸出頁面、下載 PDF 共用。"""
    if not rows:
        return ""
    names = sorted({cid for row in rows for cid in row["explore"]})
    where = "、".join("第 %d 頁第 %d 格" % (row["page"], row["slot"]) for row in rows[:6]) + ("…" if len(rows) > 6 else "")
    return ("有 %d 格用的是沒有卡片的角色（%s；%s）：外觀是猜的，補上卡片後這幾格會列成過期"
            % (len(rows), "、".join(names), where))

