"""comics2text 後端：FastAPI 薄層＋fekit 背景任務（批次 VLM OCR／翻譯）。

啟動請用 python run.py（或雙擊 start.bat）。
"""
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))

from urllib.parse import quote  # noqa: E402
from fastapi import Body, FastAPI, Query  # noqa: E402
from fastapi.responses import FileResponse, PlainTextResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from fekit import ApiError, JobError, JobRunner, install  # noqa: E402

from c2t import __version__ as C2T_VERSION  # noqa: E402
from c2t import cast, export, glossary, ingest, llama_mgr, magi_env, ocr, settings, typeset, vision_local, vlm, workspace  # noqa: E402

WEB = ROOT / "web"
FEKIT = ROOT / "vendor" / "fekit"
WORKS = ROOT / "works"
MODELS = ROOT / "models"

runner = JobRunner(queue=True)
app = FastAPI()
fe = install(app, app_name="manga-studio", jobs=runner)


def works_dir():
    return WORKS


def settings_path():
    return ROOT / "config.json"


def _cfg():
    path = settings_path()
    try:
        return settings.load(path=path if path.is_file() else None, root=ROOT)
    except (OSError, ValueError) as err:
        raise ApiError(400, str(err), "no_config")


def _key_status(cfg):
    rows = []
    dotenv = settings.load_dotenv(ROOT)
    for prov in cfg.get("providers") or []:
        if not isinstance(prov, dict):
            continue
        env = str(prov.get("key_env") or "")
        acc = str(prov.get("key_id") or prov.get("id") or "")
        from_env = bool(env and os.environ.get(env, "").strip())
        from_dotenv = bool(env and dotenv.get(env, "").strip())
        from_keyring = bool(env and settings.keyring_get(acc))
        source = "env" if from_env else ("dotenv" if from_dotenv else ("keyring" if from_keyring else ""))
        rows.append({
            "id": prov.get("id"),
            "name": prov.get("name") or prov.get("id"),
            "key_env": env,
            "env_set": from_env or from_dotenv,
            "keyring": from_keyring,
            "source": source,
        })
    return rows


@app.get("/api/info")
def api_info():
    return {"version": C2T_VERSION, "works": str(works_dir())}


@app.get("/api/fonts")
def api_fonts():
    return {"fonts": typeset.available_fonts()}


# ---- 作品與匯入 -----------------------------------------------------------------------

@app.get("/api/works")
def api_list_works():
    return {"works": workspace.list_works(works_dir())}


@app.post("/api/works/import")
def api_import_work(body: dict = Body(...)):
    source_path = str(body.get("source_path") or "").strip()
    if not source_path:
        raise ApiError(400, "請輸入漫畫檔案（.cbz/.zip/.pdf）或圖片資料夾的完整路徑", "bad_path")
    try:
        meta = workspace.create_work(
            works_dir(),
            source_path,
            title=str(body.get("title") or ""),
            source_lang=str(body.get("source_lang") or "日文"),
            target_lang=str(body.get("target_lang") or "繁體中文（台灣用語）"),
            reading=str(body.get("reading") or "rtl"),
            pdf_dpi=int(body.get("pdf_dpi") or 180),
        )
    except (ingest.IngestError, workspace.WorkspaceError, ValueError) as err:
        raise ApiError(400, str(err), "import_failed")
    return {"work": meta}


@app.get("/api/works/{work_id}")
def api_read_work(work_id: str):
    try:
        return {"work": workspace.read_work(works_dir(), work_id)}
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")


@app.get("/api/works/{work_id}/page/{page_no}/image")
def api_page_image(work_id: str, page_no: int):
    try:
        path = workspace.page_image_path(works_dir(), work_id, page_no)
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/works/{work_id}/page/{page_no}/ocr")
def api_read_page_ocr(work_id: str, page_no: int):
    try:
        return workspace.read_page_ocr(works_dir(), work_id, page_no)
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")


@app.post("/api/works/{work_id}/page/{page_no}/ocr")
def api_save_page_ocr(work_id: str, page_no: int, body: dict = Body(...)):
    try:
        saved = workspace.save_page_ocr(works_dir(), work_id, page_no, body)
    except (workspace.WorkspaceError, ValueError) as err:
        raise ApiError(400, str(err), "save_failed")
    return saved


@app.get("/api/works/{work_id}/page/{page_no}/clean")
def api_page_clean_image(work_id: str, page_no: int):
    try:
        path = workspace.page_clean_path(works_dir(), work_id, page_no)
        if not path.is_file():
            raise ApiError(404, "本頁尚未產生無痕擦字底圖", "no_clean")
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/works/{work_id}/page/{page_no}/typeset")
def api_page_typeset(work_id: str, page_no: int, use_clean: bool = True):
    try:
        meta = workspace.read_work(works_dir(), work_id)
        img_path, is_clean = workspace.page_base_image_path(works_dir(), work_id, page_no, use_clean=use_clean)
        ocr_data = workspace.read_page_ocr(works_dir(), work_id, page_no)
        png = typeset.render_page_png_bytes(img_path, ocr_data, reading=meta.get("reading", "rtl"), clean_base=is_clean)
    except (workspace.WorkspaceError, typeset.TypesetError) as err:
        raise ApiError(404, str(err), "typeset_failed")
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/works/{work_id}/page/{page_no}/typeset/preview")
def api_page_typeset_preview(work_id: str, page_no: int, body: dict = Body(...), use_clean: bool = True):
    try:
        meta = workspace.read_work(works_dir(), work_id)
        img_path, is_clean = workspace.page_base_image_path(works_dir(), work_id, page_no, use_clean=use_clean)
        norm = ocr.normalize_page_result(body, page_no)
        png = typeset.render_page_png_bytes(img_path, norm, reading=meta.get("reading", "rtl"), clean_base=is_clean)
    except (workspace.WorkspaceError, typeset.TypesetError, ValueError) as err:
        raise ApiError(400, str(err), "typeset_failed")
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/works/{work_id}/page/{page_no}/typeset/save")
def api_page_typeset_save(work_id: str, page_no: int, body: dict = Body(...), use_clean: bool = True):
    """儲存本頁嵌字微調到 ocr/pNNN.json，並同步輸出成品圖到 rendered/pNNN.png。"""
    try:
        meta = workspace.read_work(works_dir(), work_id)
        saved = workspace.save_page_ocr(works_dir(), work_id, page_no, body)
        img_path, is_clean = workspace.page_base_image_path(works_dir(), work_id, page_no, use_clean=use_clean)
        out_path = workspace.page_rendered_path(works_dir(), work_id, page_no)
        typeset.render_page(img_path, saved, reading=meta.get("reading", "rtl"), out_path=out_path, clean_base=is_clean)
    except (workspace.WorkspaceError, typeset.TypesetError, ValueError) as err:
        raise ApiError(400, str(err), "typeset_save_failed")
    return {"ok": True, "ocr": saved, "rendered": str(out_path)}


@app.post("/api/works/{work_id}/convert_chinese")
def api_convert_chinese(work_id: str, body: dict = Body(...)):
    """一鍵將作品（單頁或全書）既有譯文在繁體中文／簡體中文之間轉換。"""
    mode = str(body.get("mode") or "tw").strip().lower()
    if mode not in ("tw", "hk", "sc"):
        raise ApiError(400, "不支援的繁簡轉換模式：%s" % mode, "bad_mode")
    page_no = int(body["page"]) if body.get("page") else None
    try:
        meta = workspace.read_work(works_dir(), work_id)
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")
    done_pages = meta.get("ocr_done_pages") or []
    targets = [p for p in done_pages if page_no is None or p == page_no]
    converted = 0
    for pno in targets:
        doc = workspace.read_page_ocr(works_dir(), work_id, pno)
        if not doc.get("exists"):
            continue
        ocr.convert_page_chinese(doc, mode)
        workspace.save_page_ocr(works_dir(), work_id, pno, doc)
        converted += 1
    return {"ok": True, "mode": mode, "converted_pages": converted}


# ---- 術語表與全書尋找取代 ----------------------------------------------------------------

def _work_root(work_id):
    try:
        root = workspace.work_dir(works_dir(), work_id)
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")
    if not (root / "work.json").is_file():
        raise ApiError(404, "找不到作品：%s" % work_id, "not_found")
    return root


@app.get("/api/works/{work_id}/glossary")
def api_get_glossary(work_id: str):
    root = _work_root(work_id)
    entries = glossary.load(root)
    return {"entries": entries, "tsv": glossary.to_tsv(entries)}


@app.post("/api/works/{work_id}/glossary")
def api_save_glossary(work_id: str, body: dict = Body(...)):
    """存術語表：body 可給 {"tsv": "原文\t譯文\t備註…"} 或 {"entries": [...]}。"""
    root = _work_root(work_id)
    if isinstance(body.get("entries"), list):
        entries = glossary.parse(glossary.to_tsv([e for e in body["entries"] if isinstance(e, dict)]))
    else:
        entries = glossary.parse(body.get("tsv") or "")
    glossary.save(root, entries)
    return {"ok": True, "entries": entries, "count": len(entries)}


@app.get("/api/works/{work_id}/glossary.tsv")
def api_download_glossary(work_id: str):
    root = _work_root(work_id)
    return PlainTextResponse(
        glossary.to_tsv(glossary.load(root)),
        media_type="text/tab-separated-values; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="glossary.tsv"'},
    )


SPEAKER_NOTE_HINTS = ("角色", "主角", "配角", "人名", "人物", "名字", "姓名", "角色名")


@app.get("/api/works/{work_id}/speakers")
def api_speakers(work_id: str):
    """說話者候選：全書已填過的說話者（依次數排序）＋術語表中備註標成角色的譯名。"""
    _work_root(work_id)
    meta, docs = workspace.all_pages_ocr(works_dir(), work_id)
    counts, pages, unnamed, total = {}, {}, 0, 0
    for doc in docs:
        pno = int(doc.get("page") or 0)
        for _pi, _ii, item in typeset.iter_items(doc):
            if str(item.get("kind") or "speech") in ("mask", "sfx", "sign", "narration"):
                continue
            total += 1
            name = str(item.get("speaker") or "").strip()
            if not name:
                unnamed += 1
                continue
            counts[name] = counts.get(name, 0) + 1
            plist = pages.setdefault(name, [])
            if pno and pno not in plist:
                plist.append(pno)
    used = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    names = [n for n, _ in used]
    from_glossary = []
    for e in glossary.load(workspace.work_dir(works_dir(), work_id)):
        if any(hint in (e.get("note") or "") for hint in SPEAKER_NOTE_HINTS) and e["dst"] not in names:
            names.append(e["dst"])
            from_glossary.append(e["dst"])
    return {"speakers": names, "counts": dict(used), "pages": pages, "from_glossary": from_glossary,
            "unnamed": unnamed, "lines": total}


REPLACE_FIELDS = ("translation", "original", "speaker")


@app.post("/api/works/{work_id}/replace")
def api_find_replace(work_id: str, body: dict = Body(...)):
    """全書尋找取代：{"find", "replace", "field": translation|original|speaker, "dry_run": bool, "whole": bool}。

    whole=True 時只取代「整個欄位剛好等於 find」的項目（說話者改名用，避免「小春」吃到「小春子」）。

    回傳每頁命中次數；dry_run 只預覽不存檔。已出圖的頁面需重新嵌字才會反映新譯文。
    """
    find = str(body.get("find") or "")
    if not find:
        raise ApiError(400, "請輸入要尋找的文字", "bad_request")
    repl = str(body.get("replace") or "")
    field = str(body.get("field") or "translation")
    if field not in REPLACE_FIELDS:
        raise ApiError(400, "不支援的欄位：%s" % field, "bad_request")
    dry = bool(body.get("dry_run"))
    whole = bool(body.get("whole"))
    try:
        meta = workspace.read_work(works_dir(), work_id)
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")
    hits, total = [], 0
    for p in meta.get("pages") or []:
        pno = int(p["page"])
        doc = workspace.read_page_ocr(works_dir(), work_id, pno)
        if not doc.get("exists"):
            continue
        count = 0
        for _pi, _ii, item in typeset.iter_items(doc):
            val = str(item.get(field) or "")
            if whole:
                if val.strip() == find.strip():
                    count += 1
                    item[field] = repl.strip()
                continue
            n = val.count(find)
            if n:
                count += n
                item[field] = val.replace(find, repl)
        if count:
            total += count
            hits.append({"page": pno, "count": count})
            if not dry:
                workspace.save_page_ocr(works_dir(), work_id, pno, doc)
    rendered = set(meta.get("rendered_done_pages") or [])
    return {
        "ok": True,
        "dry_run": dry,
        "total": total,
        "pages": hits,
        "stale_rendered": [h["page"] for h in hits if h["page"] in rendered],
    }


# ---- 選配：自動說話者（Magi v2 角色偵測＋角色圖鑑） ------------------------------------

@app.get("/api/magi/status")
def api_magi_status():
    return magi_env.status(MODELS, _cfg())


def _magi_install_task(job, mdir):
    steps = magi_env.install_steps(mdir)
    job.set(progress=(0, len(steps) + 1))
    magi_env.root(mdir).mkdir(parents=True, exist_ok=True)
    env = magi_env.child_env(mdir)
    for idx, (label, cmd) in enumerate(steps, 1):
        job.checkpoint()
        if idx == 1 and magi_env.python_path(mdir).is_file():
            job.say("已有獨立環境，略過建立", "dim")
            job.set(progress=(idx, len(steps) + 1))
            continue
        job.set(note="%s…" % label)
        job.say(label)
        rc, tail = magi_env.run_streaming(
            cmd, env=env, should_stop=lambda: job.stopping,
            on_line=lambda line, label=label: job.set(note="%s：%s" % (label, line[-120:])),
        )
        job.checkpoint()
        if rc != 0:
            raise JobError("%s失敗（代碼 %s）：\n%s" % (label, rc, "\n".join(tail[-8:])))
        job.set(progress=(idx, len(steps) + 1))
    try:
        versions = magi_env.write_marker(mdir)
    except magi_env.MagiError as err:
        raise JobError(str(err))
    job.set(progress=(len(steps) + 1, len(steps) + 1))
    return {"summary": "自動說話者元件已安裝（PyTorch %s，CPU）" % versions.get("torch", "?"), "refresh": ["settings"]}


@app.post("/api/task/magi/install")
def api_start_magi_install(body: dict = Body(default={})):
    return runner.start(_magi_install_task, str(MODELS), kind="magi_install",
                        title="下載自動說話者元件（Magi v2，CPU）").summary()


def _magi_run_detect(job, wdir, mdir, work_id, targets):
    """在選配環境跑 Magi 偵測指定頁（一次載入模型），回傳偵測到的角色數。"""
    root = workspace.work_dir(wdir, work_id)
    out_dir = cast.magi_dir(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    job_path = out_dir / "job.json"
    job_path.write_text(json.dumps({
        "out_dir": str(out_dir),
        "pages": [{"page": p, "image": str(workspace.page_image_path(wdir, work_id, p))} for p in targets],
    }, ensure_ascii=False), encoding="utf-8")
    job.set(progress=(0, len(targets)), note="載入 Magi 模型（CPU，約數十秒）…")
    stats = {"chars": 0}

    def on_line(line):
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if "page" in ev:
            stats["chars"] += int(ev.get("characters") or 0)
            job.set(progress=(int(ev["done"]), int(ev["total"])),
                    note="偵測角色：第 %d 頁 %d 個角色、%d 個文字框" % (ev["page"], ev.get("characters", 0), ev.get("texts", 0)))
        elif ev.get("event") == "loaded":
            job.say("Magi 模型載入 %.1f 秒" % ev.get("seconds", 0), "dim")

    rc, tail = magi_env.run_streaming(
        magi_env.worker_command(mdir, job_path, ROOT, _cfg()), env=magi_env.child_env(mdir),
        on_line=on_line, should_stop=lambda: job.stopping, cwd=str(ROOT),
    )
    job.checkpoint()
    if rc != 0:
        raise JobError("角色偵測失敗（代碼 %s）：\n%s" % (rc, "\n".join(tail[-10:])))
    return stats["chars"]


def _cast_has_names(root):
    return any(v and v != cast.SKIP for v in cast.load_labels(root).values())


def _cast_autofill(wdir, work_id, pnos, overwrite=False, dry=False, strictness=None):
    """依角色圖鑑替指定頁填說話者（預設只填空白的）。回傳 (changed, flagged, pages)。"""
    root = workspace.work_dir(wdir, work_id)
    strictness = strictness or cast.load_prefs(root).get("strictness") or "normal"
    data = cast.load_detections(root)
    keys, mat, groups, thr = cast.group_faces(root, data, strictness)
    if not keys:
        return 0, 0, []
    if not any(g["name"] and g["name"] != cast.SKIP for g in groups):
        return 0, 0, []
    names = cast.assign_names(keys, mat, groups, thr)
    wanted = None if pnos is None else {int(p) for p in pnos}
    changed = flagged = 0
    pages = []
    for pkey, det in sorted(data["pages"].items(), key=lambda kv: int(kv[0])):
        pno = int(pkey)
        if wanted is not None and pno not in wanted:
            continue
        doc = workspace.read_page_ocr(wdir, work_id, pno)
        if not doc.get("exists"):
            continue
        c, f = cast.apply_to_page(doc, det, pno, names, overwrite=overwrite)
        if c:
            changed += c
            flagged += f
            pages.append({"page": pno, "changed": c, "review": f})
            if not dry:
                doc.pop("exists", None)
                workspace.save_page_ocr(wdir, work_id, pno, doc)
    return changed, flagged, pages


def _cast_prepare(job, wdir, mdir, work_id, pnos):
    """一鍵完成前：作品已建好角色圖鑑（有命名）且裝了 Magi，就先偵測還沒偵測過的頁。回傳是否要自動填說話者。"""
    root = workspace.work_dir(wdir, work_id)
    if not _cast_has_names(root):
        return False
    if not magi_env.status(mdir, _cfg())["ready"]:
        job.say("角色圖鑑已命名，但沒有安裝自動說話者元件，這次不自動填說話者", "dim")
        return False
    done_pages = cast.load_detections(root)["pages"]
    todo = [int(p) for p in pnos if str(int(p)) not in done_pages]
    if todo:
        job.say("依角色圖鑑先偵測 %d 頁的角色" % len(todo))
        try:
            _magi_run_detect(job, wdir, mdir, work_id, todo)
        except JobError as err:
            job.say("角色偵測失敗，這次不自動填說話者：%s" % str(err)[:200], "warn")
            return False
    return True


def _magi_detect_task(job, wdir, mdir, work_id, start=None, end=None, force=False):
    if not magi_env.status(mdir, _cfg())["ready"]:
        raise JobError("尚未安裝自動說話者元件，請先到「設定」頁下載")
    meta = workspace.read_work(wdir, work_id)
    root = workspace.work_dir(wdir, work_id)
    pages = [int(p["page"]) for p in meta.get("pages") or []]
    lo, hi = int(start or pages[0]), int(end or pages[-1])
    targets = [p for p in pages if min(lo, hi) <= p <= max(lo, hi)]
    done_pages = cast.load_detections(root)["pages"]
    if not force:
        targets = [p for p in targets if str(p) not in done_pages]
    if not targets:
        return {"summary": "這些頁面都已偵測過角色（要重跑請勾「重新偵測」）", "work_id": work_id, "refresh": ["cast"]}
    chars = _magi_run_detect(job, wdir, mdir, work_id, targets)
    summary = "已偵測 %d 頁、%d 個角色" % (len(targets), chars)
    if _cast_has_names(root):
        changed, flagged, _p = _cast_autofill(wdir, work_id, targets)
        summary += "；依角色圖鑑自動填了 %d 句說話者（%d 句待確認）" % (changed, flagged)
    else:
        summary += "，請到「角色圖鑑」替各組命名"
    return {"summary": summary, "work_id": work_id, "refresh": ["cast"]}


@app.post("/api/task/magi/detect")
def api_start_magi_detect(body: dict = Body(...)):
    work_id = str(body.get("work_id") or "").strip()
    if not work_id:
        raise ApiError(400, "缺少 work_id", "bad_request")
    _work_root(work_id)
    try:
        start = int(body["start"]) if body.get("start") not in (None, "") else None
        end = int(body["end"]) if body.get("end") not in (None, "") else None
    except (TypeError, ValueError):
        raise ApiError(400, "頁碼範圍必須是數字", "bad_request")
    return runner.start(_magi_detect_task, str(works_dir()), str(MODELS), work_id, start, end, bool(body.get("force")),
                        kind="magi_detect", title="偵測角色：%s" % work_id).summary()


def _cast_state(work_id, strictness="normal"):
    root = _work_root(work_id)
    data = cast.load_detections(root)
    keys, mat, groups, thr = cast.group_faces(root, data, strictness)
    return root, data, keys, mat, groups, thr


@app.get("/api/works/{work_id}/cast")
def api_cast(work_id: str, strictness: str = Query("normal")):
    root, data, keys, _mat, groups, _thr = _cast_state(work_id, strictness)
    meta = workspace.read_work(works_dir(), work_id)
    base = "/api/works/%s/cast/face" % work_id
    out = []
    for gi, g in enumerate(groups):
        faces = [{"key": k, "url": "%s/%s/%s" % (base, *k.split(":")), "sim": round(s, 3)}
                 for k, s in zip(g["keys"], g["sims"])]
        out.append({"id": gi, "name": g["name"], "skip": g["name"] == cast.SKIP, "size": len(g["keys"]),
                    "pages": g["pages"], "keys": g["keys"], "faces": faces[:24]})
    return {
        "groups": out,
        "faces": len(keys),
        "pages_detected": sorted(int(p) for p in data["pages"]),
        "pages_total": len(meta.get("pages") or []),
        "magi": magi_env.status(MODELS, _cfg()),
    }


@app.get("/api/works/{work_id}/cast/face/{pno}/{ci}")
def api_cast_face(work_id: str, pno: int, ci: int):
    path = cast.face_path(_work_root(work_id), pno, ci)
    if not path.is_file():
        raise ApiError(404, "找不到角色裁切圖", "not_found")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/works/{work_id}/cast/context/{pno}/{ci}")
def api_cast_context(work_id: str, pno: int, ci: int):
    """放大檢視：角色所在的那一塊原圖，紅框＝角色、藍框＝判定是他說的台詞。"""
    root = _work_root(work_id)
    det = cast.load_detections(root)["pages"].get(str(int(pno)))
    if not det:
        raise ApiError(404, "這頁還沒偵測角色", "not_found")
    try:
        img = workspace.page_image_path(works_dir(), work_id, pno)
        data = cast.context_crop(img, det, ci)
    except (workspace.WorkspaceError, IndexError) as err:
        raise ApiError(404, str(err), "not_found")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})


@app.post("/api/works/{work_id}/cast/label")
def api_cast_label(work_id: str, body: dict = Body(...)):
    """替一組（或單張）臉命名：{"keys": ["6:0", ...], "name": "小春"}；name 為空＝清除，"__skip__"＝不是角色。"""
    root = _work_root(work_id)
    keys = [str(k) for k in body.get("keys") or []]
    name = str(body.get("name") or "").strip()[:40]
    labels = cast.load_labels(root)
    for k in keys:
        if name:
            labels[k] = name
        else:
            labels.pop(k, None)
    cast.save_labels(root, labels)
    if str(body.get("strictness") or "") in cast.STRICTNESS:
        cast.save_prefs(root, {"strictness": str(body["strictness"])})
    return {"ok": True, "count": len(keys)}


@app.post("/api/works/{work_id}/cast/apply")
def api_cast_apply(work_id: str, body: dict = Body(default={})):
    """依角色圖鑑自動填說話者：{"start", "end", "overwrite", "dry_run", "strictness"}。"""
    root, data, keys, mat, groups, thr = _cast_state(work_id, str(body.get("strictness") or "normal"))
    if not keys:
        raise ApiError(400, "還沒有偵測過角色，請先按「偵測角色」", "bad_request")
    if not any(g["name"] and g["name"] != cast.SKIP for g in groups):
        raise ApiError(400, "還沒有替任何一組角色命名", "bad_request")
    strictness = str(body.get("strictness") or "normal")
    if strictness in cast.STRICTNESS:
        cast.save_prefs(root, {"strictness": strictness})
    overwrite, dry = bool(body.get("overwrite")), bool(body.get("dry_run"))
    lo = int(body["start"]) if body.get("start") not in (None, "") else None
    hi = int(body["end"]) if body.get("end") not in (None, "") else None
    pnos = [int(p) for p in data["pages"] if (not lo or int(p) >= lo) and (not hi or int(p) <= hi)]
    changed, flagged, pages = _cast_autofill(works_dir(), work_id, pnos, overwrite=overwrite, dry=dry, strictness=strictness)
    return {"ok": True, "dry_run": dry, "changed": changed, "review": flagged, "pages": pages}


# ---- 背景任務：單頁／整本 VLM OCR 與翻譯 -----------------------------------------------

def _ocr_task(job, wdir, work_id, page_no=None, force=False, provider_id=None):
    cfg = _cfg()
    try:
        prov = dict(vlm.find_provider(cfg, provider_id))
        meta = workspace.read_work(wdir, work_id)
    except (vlm.VLMError, workspace.WorkspaceError) as err:
        raise JobError(str(err))
    llama_model_path = ""
    if vlm.is_local_ocr(prov) and vlm.is_local_url(prov.get("base_url") or ""):
        linfo = llama_mgr.resolve_config(cfg, MODELS)
        llama_model_path = linfo["model_path"]
        try:
            if not llama_mgr.probe_alive(linfo["host"], linfo["port"], timeout=0.8) and linfo["auto_start"]:
                job.set(note="正在自動啟動本機 llama-server（載入模型中）…")
                llama_mgr.ensure_running(cfg, MODELS)
        except llama_mgr.LlamaError as err:
            raise JobError(str(err))
    ocr_cfg = cfg.get("ocr") if isinstance(cfg.get("ocr"), dict) else {}
    max_edge = int(ocr_cfg.get("max_edge") or 1600)
    jpeg_quality = int(ocr_cfg.get("jpeg_quality") or 88)
    chinese_mode = str(ocr_cfg.get("chinese_mode") or "tw").strip().lower()
    pages = meta.get("pages") or []
    targets = [p for p in pages if page_no is None or int(p["page"]) == int(page_no)]
    if not targets:
        raise JobError("找不到要辨識的頁面")
    job.set(progress=(0, len(targets)))
    done, skipped = 0, 0
    prev_context = ""
    terms = glossary.load(workspace.work_dir(wdir, work_id))
    for idx, p in enumerate(targets, 1):
        job.checkpoint()
        pno = int(p["page"])
        existing = workspace.read_page_ocr(wdir, work_id, pno)
        if existing.get("exists") and not force:
            skipped += 1
            prev_context = ocr.page_context(existing) or prev_context
            job.say("第 %d 頁已辨識，略過" % pno, "dim")
            job.set(progress=(idx, len(targets)), note="第 %d 頁（略過）" % pno)
            continue
        job.set(note="辨識第 %d 頁（%s）" % (pno, prov.get("model") or prov.get("id")))
        img_path = workspace.page_image_path(wdir, work_id, pno)
        try:
            result = ocr.ocr_page(
                prov, img_path, pno,
                source_lang=meta.get("source_lang", "日文"),
                target_lang=meta.get("target_lang", "繁體中文（台灣用語）"),
                reading=meta.get("reading", "rtl"),
                context=prev_context,
                glossary=terms,
                root=ROOT,
                models_dir=MODELS,
                llama_model_path=llama_model_path,
                chinese_mode=chinese_mode,
                max_edge=max_edge,
                jpeg_quality=jpeg_quality,
                should_stop=lambda: job.stopping,
            )
        except vlm.VLMError as err:
            raise JobError("第 %d 頁辨識失敗：%s" % (pno, err))
        workspace.save_page_ocr(wdir, work_id, pno, result)
        prev_context = ocr.page_context(result) or prev_context
        done += 1
        job.say("第 %d 頁完成（%d 格）" % (pno, len(result.get("panels") or [])))
        job.set(progress=(idx, len(targets)))
    return {"summary": "新辨識 %d 頁，略過 %d 頁" % (done, skipped), "work_id": work_id, "refresh": ["work"]}


@app.post("/api/task/ocr")
def api_start_ocr(body: dict = Body(...)):
    work_id = str(body.get("work_id") or "").strip()
    if not work_id:
        raise ApiError(400, "缺少 work_id", "bad_request")
    page_no = int(body["page"]) if body.get("page") else None
    force = bool(body.get("force"))
    provider_id = str(body.get("provider") or "").strip() or None
    title = "辨識翻譯：%s（%s）" % (work_id, ("第 %d 頁" % page_no) if page_no else "整本")
    return runner.start(
        _ocr_task, str(works_dir()), work_id, page_no, force, provider_id,
        kind="ocr", title=title,
    ).summary()


# ---- 匯出 -----------------------------------------------------------------------------

@app.get("/api/works/{work_id}/export")
def api_export_work(work_id: str, fmt: str = Query("script_md", alias="format"), download: bool = False):
    try:
        meta, pages = workspace.all_pages_ocr(works_dir(), work_id)
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")
    fmt = str(fmt or "script_md").strip().lower()
    if fmt == "script_md":
        text, ext, media = export.to_script_markdown(meta, pages, bilingual=False), "md", "text/markdown; charset=utf-8"
    elif fmt == "bilingual_md":
        text, ext, media = export.to_script_markdown(meta, pages, bilingual=True), "md", "text/markdown; charset=utf-8"
    elif fmt == "novel_txt":
        text, ext, media = export.to_novel_text(meta, pages), "txt", "text/plain; charset=utf-8"
    elif fmt == "json":
        text, ext, media = export.to_json_text(meta, pages), "json", "application/json; charset=utf-8"
    else:
        raise ApiError(400, "不支援的匯出格式：%s" % fmt, "bad_format")
    if download:
        fname = "%s_%s.%s" % (meta.get("id") or work_id, fmt, ext)
        return Response(
            text.encode("utf-8"),
            media_type=media,
            headers={"Content-Disposition": 'attachment; filename="%s"' % fname},
        )
    return PlainTextResponse(text, media_type=media)


@app.get("/api/works/{work_id}/export/cbz")
def api_export_cbz(work_id: str, use_clean: bool = True):
    try:
        meta, pages = workspace.all_pages_ocr(works_dir(), work_id)
        pairs = []
        for p in pages:
            img_path, is_clean = workspace.page_base_image_path(works_dir(), work_id, p["page"], use_clean=use_clean)
            pairs.append((p["page"], img_path, p, is_clean))
        raw = export.to_cbz_bytes(meta, pairs)
    except (workspace.WorkspaceError, typeset.TypesetError) as err:
        raise ApiError(404, str(err), "export_failed")
    fname = "%s_translated.cbz" % (meta.get("id") or work_id)
    return Response(
        raw,
        media_type="application/vnd.comicbook+zip",
        headers={"Content-Disposition": 'attachment; filename="%s"' % fname},
    )


def _book_entries(wdir, work_id):
    meta, pages = workspace.all_pages_ocr(wdir, work_id)
    entries = []
    for p in pages:
        pno = int(p["page"])
        base, is_clean = workspace.page_base_image_path(wdir, work_id, pno, use_clean=True)
        entries.append({
            "page": pno, "ocr": p, "base": str(base), "is_clean": is_clean,
            "original": str(workspace.page_image_path(wdir, work_id, pno)),
            "rendered": str(workspace.page_rendered_path(wdir, work_id, pno)),
        })
    return meta, entries


def _export_name(meta, work_id, fmt):
    title = str(meta.get("title") or work_id)
    safe = "".join("_" if ch in '\\/:*?"<>|' or ord(ch) < 32 else ch for ch in title).strip(" .") or work_id
    return "%s_翻譯.%s" % (safe[:80], fmt)


def _export_book_task(job, wdir, work_id, fmt, missing, start=None, end=None):
    try:
        meta, entries = _book_entries(wdir, work_id)
    except (workspace.WorkspaceError, ValueError) as err:
        raise JobError(str(err))
    if start or end:
        lo, hi = int(start or entries[0]["page"]), int(end or entries[-1]["page"])
        lo, hi = min(lo, hi), max(lo, hi)
        entries = [e for e in entries if lo <= e["page"] <= hi]
    if fmt == "psd":
        return _export_psd_zip(job, wdir, work_id, meta, entries)
    try:
        sources = export.book_page_sources(entries, missing)
    except ValueError as err:
        raise JobError(str(err))
    if not sources:
        raise JobError("沒有可匯出的頁面（還沒有任何成品圖，請改選「沒有成品圖的頁：放原圖」）")
    counts = {k: sum(1 for s in sources if s[1] == k) for k in ("rendered", "original", "render")}
    out = workspace.work_dir(wdir, work_id) / "exports" / ("book.%s" % fmt)
    job.set(progress=(0, len(sources)), note="打包 %d 頁…" % len(sources))
    try:
        export.write_book(meta, sources, out, fmt,
                          on_page=lambda i, n, pno: job.set(progress=(i, n), note="第 %d 頁（%d/%d）" % (pno, i, n)),
                          should_stop=lambda: job.stopping)
    except InterruptedError:
        job.checkpoint()
        raise JobError("已取消")
    except (ValueError, OSError, typeset.TypesetError) as err:
        raise JobError("匯出失敗：%s" % err)
    parts = ["成品圖 %d 頁" % counts["rendered"]]
    if counts["original"]:
        parts.append("原圖 %d 頁" % counts["original"])
    if counts["render"]:
        parts.append("當場嵌字 %d 頁" % counts["render"])
    skipped = len(entries) - len(sources)
    if skipped:
        parts.append("略過 %d 頁" % skipped)
    size_mb = out.stat().st_size / 1048576
    return {
        "text": "已匯出 %s（%s，%.1f MB），開始下載。" % (fmt.upper(), "、".join(parts), size_mb),
        "download": "/api/works/%s/export/book/file?format=%s" % (work_id, fmt),
        "work_id": work_id,
    }


def _export_psd_zip(job, wdir, work_id, meta, entries):
    if not entries:
        raise JobError("這個範圍沒有頁面")
    out = workspace.work_dir(wdir, work_id) / "exports" / "book.psd"
    job.set(progress=(0, len(entries)), note="產生分層 PSD…")
    try:
        export.write_psd_zip(meta, entries, out,
                             on_page=lambda i, n, pno: job.set(progress=(i, n), note="第 %d 頁（%d/%d）" % (pno, i, n)),
                             should_stop=lambda: job.stopping)
    except InterruptedError:
        job.checkpoint()
        raise JobError("已取消")
    except (ValueError, OSError, typeset.TypesetError) as err:
        raise JobError("匯出失敗：%s" % err)
    size_mb = out.stat().st_size / 1048576
    return {
        "text": "已匯出分層 PSD：第 %d～%d 頁共 %d 個 .psd（ZIP，%.1f MB），開始下載。" % (
            entries[0]["page"], entries[-1]["page"], len(entries), size_mb),
        "download": "/api/works/%s/export/book/file?format=psd" % work_id,
        "work_id": work_id,
    }


@app.get("/api/works/{work_id}/page/{page_no}/psd")
def api_page_psd(work_id: str, page_no: int):
    """單頁分層 PSD：原圖、無字底圖、每個文字框各一層。"""
    try:
        meta, entries = _book_entries(works_dir(), work_id)
    except workspace.WorkspaceError as err:
        raise ApiError(404, str(err), "not_found")
    entry = next((e for e in entries if e["page"] == int(page_no)), None)
    if entry is None:
        raise ApiError(404, "找不到第 %d 頁" % page_no, "not_found")
    try:
        data = export.page_psd_bytes(meta, entry)
    except (OSError, typeset.TypesetError) as err:
        raise ApiError(500, "產生 PSD 失敗：%s" % err, "export_failed")
    name = _export_name(meta, work_id, "psd").replace("_翻譯.psd", "_p%03d.psd" % int(page_no))
    return Response(data, media_type="image/vnd.adobe.photoshop", headers={
        "Content-Disposition": "attachment; filename=\"p%03d.psd\"; filename*=UTF-8''%s" % (int(page_no), quote(name)),
    })


@app.post("/api/task/export_book")
def api_start_export_book(body: dict = Body(...)):
    """整本匯出：{"work_id", "format": cbz|zip|pdf, "missing": original|skip|render}。"""
    work_id = str(body.get("work_id") or "").strip()
    fmt = str(body.get("format") or "cbz").lower()
    missing = str(body.get("missing") or "original")
    if not work_id:
        raise ApiError(400, "缺少 work_id", "bad_request")
    if fmt not in export.BOOK_FORMATS:
        raise ApiError(400, "不支援的格式：%s" % fmt, "bad_request")
    if missing not in export.MISSING_MODES:
        raise ApiError(400, "未知的缺頁處理方式：%s" % missing, "bad_request")
    _work_root(work_id)
    try:
        start = int(body["start"]) if body.get("start") not in (None, "") else None
        end = int(body["end"]) if body.get("end") not in (None, "") else None
    except (TypeError, ValueError):
        raise ApiError(400, "頁碼範圍必須是數字", "bad_request")
    label = "分層 PSD" if fmt == "psd" else fmt.upper()
    return runner.start(_export_book_task, str(works_dir()), work_id, fmt, missing, start, end,
                        kind="export_book", title="匯出（%s）：%s" % (label, work_id)).summary()


@app.get("/api/works/{work_id}/export/book/file")
def api_export_book_file(work_id: str, fmt: str = Query("cbz", alias="format")):
    fmt = fmt.lower()
    if fmt not in export.BOOK_FORMATS:
        raise ApiError(400, "不支援的格式：%s" % fmt, "bad_request")
    path = _work_root(work_id) / "exports" / ("book.%s" % fmt)
    if not path.is_file():
        raise ApiError(404, "還沒有匯出過這個格式", "not_found")
    meta = workspace.read_work(works_dir(), work_id)
    name = _export_name(meta, work_id, "zip").replace("_翻譯.zip", "_分層PSD.zip") if fmt == "psd" \
        else _export_name(meta, work_id, fmt)
    return FileResponse(path, media_type=export.BOOK_FORMATS[fmt], filename=name)


# ---- 本機視覺引擎：CTD 漫畫文字偵測 ＋ LaMa 無痕擦字 -------------------------------------

@app.get("/api/vision/models")
def api_vision_models():
    return vision_local.models_status(MODELS)


@app.get("/api/llama/status")
def api_llama_status():
    return llama_mgr.status(_cfg(), MODELS)


@app.post("/api/llama/start")
def api_llama_start():
    try:
        return llama_mgr.start(_cfg(), MODELS)
    except llama_mgr.LlamaError as err:
        raise ApiError(400, str(err), "llama_start_failed")


@app.post("/api/llama/stop")
def api_llama_stop():
    return llama_mgr.stop()


def _download_vision_task(job, mdir, keys, force=False):
    st = vision_local.models_status(mdir)["models"]
    job.set(progress=(0, len(keys)))
    for idx, key in enumerate(keys, 1):
        job.checkpoint()
        info = vision_local.MODELS.get(key)
        if not info:
            continue
        if not force and st.get(key, {}).get("exists"):
            job.say("已存在 %s，略過" % info["filename"], "dim")
            job.set(progress=(idx, len(keys)))
            continue
        job.set(note="下載 %s（約 %d MB）…" % (info["filename"], info["size_mb"]))
        try:
            def _prog(done, total):
                if total > 0:
                    pct = int(done * 100 / total)
                    job.set(note="下載 %s：%d%%（%.1f / %.1f MB）" % (info["filename"], pct, done / 1048576, total / 1048576))
            vision_local.download_model(key, mdir, on_progress=_prog, should_stop=lambda: job.stopping)
        except vision_local.VisionLocalError as err:
            raise JobError(str(err))
        job.say("已下載 %s" % info["filename"])
        job.set(progress=(idx, len(keys)))
    return {"summary": "本機視覺與 OCR 模型已就緒", "refresh": ["settings"]}


@app.post("/api/task/vision/download")
def api_start_vision_download(body: dict = Body(default={})):
    req_keys = body.get("models") if isinstance(body, dict) else None
    force = bool(body.get("force")) if isinstance(body, dict) else False
    all_keys = list(vision_local.MODELS.keys())
    keys = [k for k in (req_keys or all_keys) if k in vision_local.MODELS]
    if not keys:
        raise ApiError(400, "沒有指定要下載的模型", "bad_request")
    return runner.start(
        _download_vision_task, str(MODELS), keys, force,
        kind="vision_download", title="下載本機漫畫視覺與 OCR 模型",
    ).summary()


def _clean_task(job, wdir, mdir, work_id, page_no=None, force=False, align_ocr=True):
    try:
        meta = workspace.read_work(wdir, work_id)
    except workspace.WorkspaceError as err:
        raise JobError(str(err))
    st = vision_local.models_status(mdir)
    if not st["ready"]:
        raise JobError("本機視覺模型尚未就緒：請先到「設定」頁下載 CTD 與 LaMa 模型")
    pages = meta.get("pages") or []
    targets = [p for p in pages if page_no is None or int(p["page"]) == int(page_no)]
    if not targets:
        raise JobError("找不到要擦字的頁面")
    reading = meta.get("reading", "rtl")
    job.set(progress=(0, len(targets)))
    done, skipped = 0, 0
    for idx, p in enumerate(targets, 1):
        job.checkpoint()
        pno = int(p["page"])
        clean_path = workspace.page_clean_path(wdir, work_id, pno)
        mask_path = workspace.page_mask_path(wdir, work_id, pno)
        if clean_path.is_file() and not force:
            skipped += 1
            job.say("第 %d 頁已無痕擦字，略過" % pno, "dim")
            job.set(progress=(idx, len(targets)), note="第 %d 頁（略過）" % pno)
            continue
        img_path = workspace.page_image_path(wdir, work_id, pno)
        try:
            job.set(note="第 %d 頁：CTD 偵測文字與遮罩…" % pno)
            det = vision_local.detect_comic_text(img_path, mdir, reading=reading)
            mask_path.parent.mkdir(parents=True, exist_ok=True)
            det["mask"].save(mask_path, format="PNG")
            job.set(note="第 %d 頁：LaMa 無痕擦字修補（偵測到 %d 個文字框）…" % (pno, len(det["boxes"])))
            vision_local.inpaint_comic_page(img_path, det["mask"], mdir, out_path=clean_path)
            if align_ocr and det["boxes"]:
                existing = workspace.read_page_ocr(wdir, work_id, pno)
                updated = vision_local.align_boxes_to_ocr(existing, det["boxes"], det.get("joined"))
                workspace.save_page_ocr(wdir, work_id, pno, updated)
        except vision_local.VisionLocalError as err:
            raise JobError("第 %d 頁無痕擦字失敗：%s" % (pno, err))
        done += 1
        job.say("第 %d 頁完成（偵測 %d 框，已產生無字底圖）" % (pno, len(det["boxes"])))
        job.set(progress=(idx, len(targets)))
    return {"summary": "完成 %d 頁無痕擦字，略過 %d 頁" % (done, skipped), "work_id": work_id, "refresh": ["work"]}


@app.post("/api/task/clean")
def api_start_clean(body: dict = Body(...)):
    work_id = str(body.get("work_id") or "").strip()
    if not work_id:
        raise ApiError(400, "缺少 work_id", "bad_request")
    page_no = int(body["page"]) if body.get("page") else None
    force = bool(body.get("force"))
    align_ocr = body.get("align_ocr", True) is not False
    title = "CTD＋LaMa 無痕擦字：%s（%s）" % (work_id, ("第 %d 頁" % page_no) if page_no else "整本")
    return runner.start(
        _clean_task, str(works_dir()), str(MODELS), work_id, page_no, force, align_ocr,
        kind="clean", title=title,
    ).summary()


def _has_items(doc):
    return any(True for _ in typeset.iter_items(doc))


def _run_one_page_auto(job, cfg, prov, meta, wdir, mdir, work_id, pno, llama_model_path="", prefix="", context="",
                       resume=False):
    """單頁完整流水線：辨識翻譯 → CTD+LaMa 無痕擦字 → 嵌字存檔 rendered/pNNN.png。

    resume=True 時分段續跑：已有 OCR（含手動修改的譯文與框）就直接沿用、不重新辨識也不重新對齊框；
    已有無字底圖就不再擦字。回傳 (成品圖路徑, 最終 OCR 結果)，供全書流程把本頁脈絡帶給下一頁。
    """
    img_path = workspace.page_image_path(wdir, work_id, pno)
    clean_path = workspace.page_clean_path(wdir, work_id, pno)
    mask_path = workspace.page_mask_path(wdir, work_id, pno)
    rendered_path = workspace.page_rendered_path(wdir, work_id, pno)
    reading = meta.get("reading", "rtl")
    ocr_cfg = cfg.get("ocr") if isinstance(cfg.get("ocr"), dict) else {}
    max_edge = int(ocr_cfg.get("max_edge") or 1600)
    jpeg_quality = int(ocr_cfg.get("jpeg_quality") or 88)
    chinese_mode = str(ocr_cfg.get("chinese_mode") or "tw").strip().lower()

    existing = workspace.read_page_ocr(wdir, work_id, pno) if resume else {}
    if resume and existing.get("exists") and _has_items(existing):
        job.set(note="%s第 %d 頁：沿用已有的辨識翻譯…" % (prefix, pno))
        return _finish_page_reusing(job, meta, wdir, mdir, work_id, pno, existing, prefix)

    job.set(note="%s第 %d 頁：辨識原文並翻譯…" % (prefix, pno))
    try:
        result = ocr.ocr_page(
            prov, img_path, pno,
            source_lang=meta.get("source_lang", "日文"),
            target_lang=meta.get("target_lang", "繁體中文（台灣用語）"),
            reading=reading,
            context=context,
            glossary=glossary.load(workspace.work_dir(wdir, work_id)),
            root=ROOT,
            models_dir=mdir,
            llama_model_path=llama_model_path,
            chinese_mode=chinese_mode,
            max_edge=max_edge,
            jpeg_quality=jpeg_quality,
            should_stop=lambda: job.stopping,
        )
    except vlm.VLMError as err:
        raise JobError("第 %d 頁辨識失敗：%s" % (pno, err))
    workspace.save_page_ocr(wdir, work_id, pno, result)
    job.checkpoint()

    st = vision_local.models_status(mdir)
    final_ocr = result
    base_img, is_clean = img_path, False
    if st["ready"]:
        try:
            job.set(note="%s第 %d 頁：CTD 偵測遮罩＋LaMa 無痕擦字…" % (prefix, pno))
            det = vision_local.detect_comic_text(img_path, mdir, reading=reading)
            mask_path.parent.mkdir(parents=True, exist_ok=True)
            det["mask"].save(mask_path, format="PNG")
            vision_local.inpaint_comic_page(img_path, det["mask"], mdir, out_path=clean_path)
            if det["boxes"]:
                final_ocr = vision_local.align_boxes_to_ocr(result, det["boxes"], det.get("joined"))
                workspace.save_page_ocr(wdir, work_id, pno, final_ocr)
            base_img, is_clean = clean_path, True
        except vision_local.VisionLocalError as err:
            raise JobError("第 %d 頁無痕擦字失敗：%s" % (pno, err))
    job.checkpoint()

    job.set(note="%s第 %d 頁：嵌字並存檔成品圖…" % (prefix, pno))
    typeset.render_page(base_img, final_ocr, reading=reading, out_path=rendered_path, clean_base=is_clean)
    return rendered_path, final_ocr


def _finish_page_reusing(job, meta, wdir, mdir, work_id, pno, doc, prefix=""):
    """沿用已有 OCR：缺無字底圖才擦字（不改動框與譯文），最後重新嵌字。"""
    img_path = workspace.page_image_path(wdir, work_id, pno)
    clean_path = workspace.page_clean_path(wdir, work_id, pno)
    mask_path = workspace.page_mask_path(wdir, work_id, pno)
    rendered_path = workspace.page_rendered_path(wdir, work_id, pno)
    reading = meta.get("reading", "rtl")
    doc = {k: v for k, v in doc.items() if k != "exists"}
    if not clean_path.is_file() and vision_local.models_status(mdir)["ready"]:
        try:
            job.set(note="%s第 %d 頁：CTD 偵測遮罩＋LaMa 無痕擦字…" % (prefix, pno))
            det = vision_local.detect_comic_text(img_path, mdir, reading=reading)
            mask_path.parent.mkdir(parents=True, exist_ok=True)
            det["mask"].save(mask_path, format="PNG")
            vision_local.inpaint_comic_page(img_path, det["mask"], mdir, out_path=clean_path)
        except vision_local.VisionLocalError as err:
            raise JobError("第 %d 頁無痕擦字失敗：%s" % (pno, err))
    job.checkpoint()
    is_clean = clean_path.is_file()
    job.set(note="%s第 %d 頁：嵌字並存檔成品圖…" % (prefix, pno))
    typeset.render_page(clean_path if is_clean else img_path, doc, reading=reading,
                        out_path=rendered_path, clean_base=is_clean)
    return rendered_path, doc


def _page_auto_task(job, wdir, mdir, work_id, page_no, force=True, provider_id=None):
    """一頁一鍵完成：① 辨識翻譯 → ② 無痕擦字 → ③ 嵌字存檔 rendered/pNNN.png。"""
    cfg = _cfg()
    try:
        prov = dict(vlm.find_provider(cfg, provider_id))
        meta = workspace.read_work(wdir, work_id)
    except (vlm.VLMError, workspace.WorkspaceError) as err:
        raise JobError(str(err))

    pno = int(page_no)
    job.set(progress=(0, 3))
    llama_model_path = ""
    if vlm.is_local_ocr(prov) and vlm.is_local_url(prov.get("base_url") or ""):
        linfo = llama_mgr.resolve_config(cfg, mdir)
        llama_model_path = linfo["model_path"]
        try:
            if not llama_mgr.probe_alive(linfo["host"], linfo["port"], timeout=0.8) and linfo["auto_start"]:
                job.set(note="啟動本機 llama-server 載入翻譯模型…")
                llama_mgr.ensure_running(cfg, mdir)
        except llama_mgr.LlamaError as err:
            raise JobError(str(err))

    autofill = _cast_prepare(job, wdir, mdir, work_id, [pno])
    job.set(progress=(0, 3))
    prev_context = ocr.page_context(workspace.read_page_ocr(wdir, work_id, pno - 1)) if pno > 1 else ""
    _run_one_page_auto(
        job, cfg, prov, meta, wdir, mdir, work_id, pno,
        llama_model_path=llama_model_path, context=prev_context,
    )
    if autofill:
        changed, flagged, _p = _cast_autofill(wdir, work_id, [pno])
        if changed:
            job.say("依角色圖鑑填了 %d 句說話者（%d 句待確認）" % (changed, flagged))
    job.say("第 %d 頁一鍵完成（已存檔 rendered/p%03d.png）" % (pno, pno))
    job.set(progress=(3, 3))
    return {"summary": "第 %d 頁一鍵完成並已存檔" % pno, "work_id": work_id, "refresh": ["work"]}


def _book_auto_task(job, wdir, mdir, work_id, force=False, provider_id=None, start=None, end=None, retypeset=False):
    """全書（或第 start～end 頁）一鍵完成，分段續跑：逐頁執行辨識翻譯 → 無痕擦字 → 嵌字存檔。

    不帶 force 時沿用每頁已完成的部分（含手動修改的譯文與框）；已有成品圖的頁面略過，
    retypeset=True 則改為用現有譯文重新嵌字。force=True 才會整頁從頭重跑。
    """
    cfg = _cfg()
    try:
        prov = dict(vlm.find_provider(cfg, provider_id))
        meta = workspace.read_work(wdir, work_id)
    except (vlm.VLMError, workspace.WorkspaceError) as err:
        raise JobError(str(err))

    pages = meta.get("pages") or []
    if not pages:
        raise JobError("作品沒有頁面")
    lo = int(start) if start else int(pages[0]["page"])
    hi = int(end) if end else int(pages[-1]["page"])
    if lo > hi:
        lo, hi = hi, lo
    all_pages = pages
    pages = [p for p in pages if lo <= int(p["page"]) <= hi]
    if not pages:
        raise JobError("第 %d～%d 頁不在這本作品的頁碼範圍內" % (lo, hi))

    llama_model_path = ""
    if vlm.is_local_ocr(prov) and vlm.is_local_url(prov.get("base_url") or ""):
        linfo = llama_mgr.resolve_config(cfg, mdir)
        llama_model_path = linfo["model_path"]
        try:
            if not llama_mgr.probe_alive(linfo["host"], linfo["port"], timeout=0.8) and linfo["auto_start"]:
                job.set(note="啟動本機 llama-server 載入翻譯模型…")
                llama_mgr.ensure_running(cfg, mdir)
        except llama_mgr.LlamaError as err:
            raise JobError(str(err))

    run_pnos = [int(p["page"]) for p in pages
                if force or not workspace.page_rendered_path(wdir, work_id, int(p["page"])).is_file()]
    autofill = bool(run_pnos) and _cast_prepare(job, wdir, mdir, work_id, run_pnos)
    speakers = {"changed": 0, "review": 0}
    job.set(progress=(0, len(pages)))
    done, skipped = 0, 0
    prev_context = ""
    if int(pages[0]["page"]) > int(all_pages[0]["page"]):
        prev_context = ocr.page_context(workspace.read_page_ocr(wdir, work_id, int(pages[0]["page"]) - 1))
    for idx, p in enumerate(pages, 1):
        job.checkpoint()
        pno = int(p["page"])
        ren_path = workspace.page_rendered_path(wdir, work_id, pno)
        existing = workspace.read_page_ocr(wdir, work_id, pno) if ren_path.is_file() else {}
        if ren_path.is_file() and not force and retypeset and _has_items(existing):
            _, page_ocr = _finish_page_reusing(job, meta, wdir, mdir, work_id, pno, existing,
                                               prefix="(%d/%d) " % (idx, len(pages)))
            prev_context = ocr.page_context(page_ocr) or prev_context
            done += 1
            job.say("第 %d 頁已用現有譯文重新嵌字" % pno)
            job.set(progress=(idx, len(pages)))
            continue
        if ren_path.is_file() and not force:
            skipped += 1
            existing = workspace.read_page_ocr(wdir, work_id, pno)
            prev_context = ocr.page_context(existing) or prev_context
            job.say("第 %d 頁已有成品檔，略過" % pno, "dim")
            job.set(progress=(idx, len(pages)), note="第 %d 頁（略過）" % pno)
            continue
        _, page_ocr = _run_one_page_auto(
            job, cfg, prov, meta, wdir, mdir, work_id, pno,
            llama_model_path=llama_model_path, prefix="(%d/%d) " % (idx, len(pages)),
            context=prev_context, resume=not force,
        )
        prev_context = ocr.page_context(page_ocr) or prev_context
        if autofill:
            changed, flagged, _p = _cast_autofill(wdir, work_id, [pno])
            speakers["changed"] += changed
            speakers["review"] += flagged
        done += 1
        job.say("第 %d 頁完成並已存檔" % pno)
        job.set(progress=(idx, len(pages)))
    scope = "全書" if len(pages) == len(all_pages) else "第 %d～%d 頁" % (lo, hi)
    summary = "%s完成 %d 頁，略過 %d 頁" % (scope, done, skipped)
    if autofill:
        summary += "；依角色圖鑑填了 %d 句說話者（%d 句待確認）" % (speakers["changed"], speakers["review"])
    return {"summary": summary, "work_id": work_id, "refresh": ["work"]}


@app.post("/api/task/page_auto")
def api_start_page_auto(body: dict = Body(...)):
    work_id = str(body.get("work_id") or "").strip()
    if not work_id or not body.get("page"):
        raise ApiError(400, "缺少 work_id 或 page", "bad_request")
    page_no = int(body["page"])
    provider_id = str(body.get("provider") or "").strip() or None
    return runner.start(
        _page_auto_task, str(works_dir()), str(MODELS), work_id, page_no, True, provider_id,
        kind="page_auto", title="⚡ 一鍵完成：%s（第 %d 頁）" % (work_id, page_no),
    ).summary()


@app.post("/api/task/book_auto")
def api_start_book_auto(body: dict = Body(...)):
    work_id = str(body.get("work_id") or "").strip()
    if not work_id:
        raise ApiError(400, "缺少 work_id", "bad_request")
    force = bool(body.get("force"))
    provider_id = str(body.get("provider") or "").strip() or None
    try:
        start = int(body["start"]) if body.get("start") not in (None, "") else None
        end = int(body["end"]) if body.get("end") not in (None, "") else None
    except (TypeError, ValueError):
        raise ApiError(400, "頁碼範圍必須是數字", "bad_request")
    retypeset = bool(body.get("retypeset"))
    scope = "全書" if start is None and end is None else "第 %s～%s 頁" % (start or "首", end or "末")
    return runner.start(
        _book_auto_task, str(works_dir()), str(MODELS), work_id, force, provider_id, start, end, retypeset,
        kind="book_auto", title="⚡ %s一鍵完成：%s" % (scope, work_id),
    ).summary()


# ---- 設定與連線探測 --------------------------------------------------------------------

@app.get("/api/settings")
def api_get_settings():
    cfg = _cfg()
    public = {k: v for k, v in cfg.items() if not str(k).startswith("_")}
    return {
        "path": str(settings_path()),
        "settings": public,
        "keys": _key_status(cfg),
        "keyring": {"available": settings.keyring_available(), "service": settings.KEYRING_SERVICE},
    }


@app.post("/api/settings")
def api_save_settings(body: dict = Body(...)):
    data = body.get("settings")
    if not isinstance(data, dict):
        raise ApiError(400, "缺少 settings", "bad_request")
    try:
        cfg = settings.save(data, path=settings_path(), root=ROOT)
    except (ValueError, OSError) as err:
        raise ApiError(400, str(err), "bad_settings")
    public = {k: v for k, v in cfg.items() if not str(k).startswith("_")}
    return {
        "path": str(settings_path()),
        "settings": public,
        "keys": _key_status(cfg),
        "keyring": {"available": settings.keyring_available(), "service": settings.KEYRING_SERVICE},
    }


@app.post("/api/llm/probe")
def api_probe_vlm(body: dict = Body(...)):
    cfg = _cfg()
    start = time.time()
    try:
        prov = dict(vlm.find_provider(cfg, str(body.get("provider") or "").strip() or None))
        if body.get("base_url"):
            prov["base_url"] = str(body["base_url"]).strip()
        models = vlm.list_models(prov, root=ROOT)
    except vlm.VLMError as err:
        return {"ok": False, "message": str(err), "ms": int((time.time() - start) * 1000)}
    return {"ok": True, "models": models[:20], "count": len(models), "ms": int((time.time() - start) * 1000)}


@app.post("/api/llm/key")
def api_save_key(body: dict = Body(...)):
    pid = str(body.get("provider") or "").strip()
    secret = str(body.get("secret") or "").strip()
    target = str(body.get("target") or "auto").strip().lower()
    if not pid or not secret:
        raise ApiError(400, "缺少 provider 或金鑰", "bad_request")
    cfg = _cfg()
    try:
        prov = vlm.find_provider(cfg, pid)
    except vlm.VLMError as err:
        raise ApiError(400, str(err), "bad_provider")
    env_name = str(prov.get("key_env") or "").strip()
    acc = str(prov.get("key_id") or prov.get("id") or pid).strip()
    storage = ""
    if target != "dotenv" and settings.keyring_available():
        try:
            settings.keyring_set(acc, secret)
            if env_name:
                settings.delete_dotenv_key(ROOT, env_name)
            storage = "keyring"
        except Exception as err:
            if target == "keyring":
                raise ApiError(400, "寫入系統金鑰庫失敗：%s" % err, "keyring_failed")
    if not storage:
        if not env_name:
            raise ApiError(400, "這個 provider 不需要 API 金鑰", "no_key_env")
        try:
            settings.save_dotenv_key(ROOT, env_name, secret)
            storage = "dotenv"
        except (ValueError, OSError) as err:
            raise ApiError(400, "寫入 .env 失敗：%s" % err, "dotenv_failed")
    return {"ok": True, "storage": storage, "keys": _key_status(cfg)}


# ---- 靜態檔案 -------------------------------------------------------------------------

app.mount("/fekit", StaticFiles(directory=str(FEKIT)), name="fekit")
app.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")


_ASSET_RE = re.compile(r'((?:src|href)="/(static|fekit)/([^"?]+))"')


def _versioned_html():
    """在 /static、/fekit 的 js／css 網址後面加上檔案修改時間（?v=…），
    git pull 更新後瀏覽器一定會抓新版，不會沿用快取的舊 app.js。"""
    roots = {"static": WEB / "static", "fekit": FEKIT}

    def stamp(m):
        f = roots[m.group(2)] / m.group(3)
        try:
            return '%s?v=%d"' % (m.group(1), int(f.stat().st_mtime))
        except OSError:
            return m.group(0)

    return _ASSET_RE.sub(stamp, (WEB / "index.html").read_text(encoding="utf-8"))


@app.get("/")
def index():
    return fe.page(_versioned_html())     # fe.page 本身就帶 no-store
