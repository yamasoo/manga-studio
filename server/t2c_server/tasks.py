"""背景任務：LLM 三階段、出圖、輸出頁面、整章批次、視覺聖經的抽取與定裝圖。

每個任務函式的第一個參數是 fekit 的 Job；停止靠 job.stopping／job.checkpoint()。
任務的 result 帶 {"text", "refresh", "project", "chapter"}，頁面用來決定要不要重新載入（docs/05_介面設計.md 第 6 節）。
VRAM 排程（第 4 節）：呼叫本機 LLM 前請 ComfyUI 卸下模型；出圖前若本機 LLM 還在執行就暫停詢問。
"""
import shutil
from pathlib import Path

from fastapi import APIRouter, Body

from fekit import ApiError, JobError, JobStopped

from modules.t2c import adapt, bible, comfy, compose, edit, export, page_draft, gpu, layout, letter, llm, qa, render, reverse, silent_read, stale, vision, workspace
from modules.t2c.compile import CompileError
from modules.t2c.project import ProjectError

from .common import CORE_ERRORS, body_project, chapter, config, runner
from .common import project as open_project

router = APIRouter()

STAGE_LABEL = {"annotate": "切對話", "plan": "改編規劃", "script": "劇本", "storyboard": "分鏡", "scan": "掃描", "card": "成卡"}
STAGES = ("annotate", "plan", "script", "storyboard", "render", "pages")   # 批次依這個順序跑
LLM_STAGES = ("annotate", "plan", "script", "storyboard")
STAGE_KEY = {"annotate": "annotate", "plan": "adapt", "script": "script", "storyboard": "storyboard"}


# ---------------------------------------------------------------------------
# 共用
# ---------------------------------------------------------------------------
class Reporter:
    """核心的 on_event／on_delta → 任務面板（模型輸出一段一個區塊，回修與重試寫進日誌）。"""

    def __init__(self, job):
        self.job, self.seg, self.count, self.streaming = job, None, 0, False

    def close(self):
        if self.seg:
            self.job.end(self.seg)
            self.seg = None

    def delta(self, text):
        if self.seg:
            if not self.streaming:
                self.streaming = True
                self.job.set(phase="streaming")
            self.job.write(self.seg, text)

    def event(self, ev):
        job, kind = self.job, ev.get("kind")
        if kind == "call":
            self.close()
            self.count += 1
            self.seg = "m%d" % self.count
            label = "%s %s%s" % (STAGE_LABEL.get(ev.get("stage"), ev.get("stage")), ev.get("label", ""),
                                 "（第 %d 次回修）" % ev["attempt"] if ev.get("attempt") else "")
            job.begin(self.seg, label)
            self.streaming = False
            job.set(phase="waiting", note=label)
        elif kind == "fix":
            self.close()
            errs = ev.get("errors") or []
            job.say("驗證沒過（%d 個問題），回給模型修：" % len(errs), "warn")
            for e in errs[:8]:
                job.say("  - %s" % e, "warn")
            if len(errs) > 8:
                job.say("  …還有 %d 個" % (len(errs) - 8), "warn")
        elif kind == "retry":
            job.say("重試 %d：%s（等 %.0f 秒）" % (ev["attempt"], ev["error"], ev["wait"]), "warn")
        elif kind == "page":
            self.close()
            job.say("✓ %s 第 %d 頁通過" % (STAGE_LABEL.get(ev["stage"], ev["stage"]), ev["page"]))
        elif kind == "saved":
            self.close()
            job.say("已存檔：%s" % ev["path"])
        elif kind == "cached":
            job.say("○ %s 已掃描過（原文沒變），沿用" % ev["label"], "dim")
        elif kind == "scanned":
            self.close()
            job.say("✓ %s：%d 個角色、%d 個地點" % (ev["label"], ev["characters"], ev["locations"]))
        elif kind == "drafted":
            self.close()
            job.say("✓ %s → %s" % (ev["label"], ev["path"]))


def _fail(error):
    raise JobError(str(error))


def _stopped_or(job, error):
    """核心收到停止要求時丟的 Cancelled → JobStopped；其他錯誤 → JobError。"""
    if job.stopping:
        raise JobStopped()
    _fail(error)


def free_for_llm(job, cfg, stage_keys):
    """要用本機 LLM：先請 ComfyUI 卸下模型。"""
    local = [p for p in (gpu.stage_provider(cfg, k) for k in stage_keys) if p and gpu.is_local(p)]
    if not local:
        return
    if gpu.comfy_free((cfg.get("comfy") or {}).get("url") or "http://127.0.0.1:8188"):
        job.say("已請 ComfyUI 卸下模型，讓出 VRAM 給本機 LLM（%s）" % "、".join(p.get("name") or p["id"] for p in local))


def wait_llm_released(job, cfg):
    """出圖前：本機 LLM（含 Chat Studio／手動 BAT 拉起的 llama-server／basalt）還在執行就暫停詢問。"""
    running = gpu.running_local_llms(cfg)
    while running:
        names = "、".join(p.get("name") or p.get("id") for p in running)
        pids = [p["pid"] for p in running if isinstance(p.get("pid"), int) and p["pid"] > 0]
        opts = []
        if pids:
            opts.append(("kill", "關閉並繼續"))
        opts.extend([("retry", "已關閉，繼續"), ("anyway", "照樣出圖"), ("stop", "停止")])
        job.set(phase="waiting", note="等待釋放 VRAM")
        answer = job.ask("本機 LLM（%s）還在執行，可能佔著 VRAM；和 ComfyUI 同時用 GPU 會很慢甚至記憶體不足。\n"
                         "請先關掉 llama-server / Basalt（或點「關閉並繼續」由系統安全關閉）。" % names,
                         options=opts, allow_text=False)
        if answer == "stop":
            raise JobStopped()
        if answer == "anyway":
            job.say("本機 LLM 仍在執行，照樣出圖", "warn")
            return
        if answer == "kill" and pids:
            closed = [pid for pid in pids if gpu.kill_llm_pid(pid)]
            if closed:
                job.say("已關閉本機 LLM（PID：%s）釋放 VRAM" % ", ".join(str(x) for x in closed))
        running = gpu.running_local_llms(cfg)
        if running:
            job.say("還偵測得到 %s" % "、".join(p.get("name") or p.get("id") for p in running), "warn")


def _result(text, proj, n=None, refresh=()):
    return {"text": text, "project": str(proj.root), "chapter": n, "refresh": list(refresh)}


# ---------------------------------------------------------------------------
# 文字端（S5）
# ---------------------------------------------------------------------------
def run_adapt(job, proj, n, stage, cfg, want_pages=None, title="", only_pages=None, force=False, reporter=None):
    """跑一個 LLM 階段。回傳摘要文字。"""
    rep = reporter or Reporter(job)
    ad = adapt.Adapter(proj, prov_for=lambda key: llm.find_provider(cfg, stage=key), should_stop=lambda: job.stopping,
                       on_event=rep.event, on_delta=rep.delta)
    prov = llm.find_provider(cfg, stage=STAGE_KEY[stage])
    job.say("%s：模型 %s（%s）" % (STAGE_LABEL[stage], prov.get("name") or prov["id"], prov.get("model") or "預設"))
    try:
        if stage == "annotate":
            _, report = ad.run_annotate(n, title, force)
            text = ("切對話：段落 %d／%d（%d%%）、對話逐字 %d／%d、引號台詞 %d／%d"
                    % (report["paragraphs_used"], report["paragraphs"],
                       round(100.0 * report["paragraphs_used"] / (report["paragraphs"] or 1)),
                       report["dialogue_found"], report["dialogue_lines"],
                       report["source_quotes_kept"], report["source_quotes"]))
        elif stage == "plan":
            plan = ad.run_plan(n, want_pages, title, force)
            text = "規劃《%s》%d 頁；聖經缺少的人物：%s" % (plan["title"], len(plan["pages"]), "、".join(plan["unlisted_characters"]) or "無")
        elif stage == "script":
            _, report = ad.run_script(n, only_pages, force)
            text = "劇本：台詞 %d 句，%d 句能在原著找到；原著引號內台詞 %d 句，%d 句進了劇本" % (
                report["dialogue_lines"], report["dialogue_found"], report["source_quotes"], report["source_quotes_kept"])
        else:
            board = ad.run_storyboard(n, only_pages, force)
            text = "分鏡 %d 頁，已通過編譯檢查" % len(board["pages"])
    except llm.Cancelled:
        rep.close()
        job.checkpoint()
        raise JobStopped()
    except (adapt.AdaptError, llm.LLMError, ProjectError, CompileError) as error:
        rep.close()
        _fail(error)
    rep.close()
    for w in ad.warnings[:20]:
        job.say("提醒：%s" % w, "warn")
    if len(ad.warnings) > 20:
        job.say("…還有 %d 則提醒" % (len(ad.warnings) - 20), "warn")
    u = ad.usage
    job.say("呼叫 %d 次，約 %d 個輸入／%d 個輸出 token" % (u["calls"], u["prompt_tokens"], u["completion_tokens"]), "dim")
    return text


def _stage_lock_name(stage):
    return "scenes" if stage == "annotate" else stage


def adapt_task(job, root, n, stage, want_pages=None, title="", page=None, force=False):
    proj = open_project(root)
    from modules.t2c import deps
    if deps.is_locked(proj, n, _stage_lock_name(stage)):
        raise JobError("第 %d 章的「%s」已鎖定；請先在章節頁解除鎖定" % (n, _stage_lock_name(stage)))
    cfg = config_or_fail()
    free_for_llm(job, cfg, [STAGE_KEY[stage]])
    text = run_adapt(job, proj, n, stage, cfg, want_pages, title, [page] if page else None, force)
    return _result(text, proj, n, [stage])


def config_or_fail():
    try:
        return config()
    except ApiError as error:
        raise JobError(error.message)


@router.post("/api/task/adapt")
def start_adapt(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    stage = body.get("stage")
    if stage not in LLM_STAGES:
        raise ApiError(400, "stage 要是 %s 其中之一" % "、".join(LLM_STAGES), "bad_stage")
    pages = int(body["pages"]) if body.get("pages") else None
    page = int(body["page"]) if body.get("page") else None
    title = "第 %d 章：%s%s" % (n, STAGE_LABEL[stage], "（第 %d 頁）" % page if page else "")
    return runner.start(adapt_task, str(proj.root), n, stage, pages, str(body.get("title") or ""), page, bool(body.get("force")),
                        kind="adapt", title=title).summary()


# ---------------------------------------------------------------------------
# 反推設定（N5／步驟 4）：整本掃描 → 成卡草稿，斷點續跑
# ---------------------------------------------------------------------------
def reverse_task(job, root, upto=None, min_chapters=None, budget=None, force=False):
    proj = open_project(root)
    cfg = config_or_fail()
    free_for_llm(job, cfg, ["bible"])
    rep = Reporter(job)

    def on_event(ev):
        kind = ev.get("kind")
        if kind == "plan":
            job.say("① 計畫：%d 章、%d 批%s" % (ev.get("chapters") or 0, ev.get("batches") or 0,
                                         "（已完成 %d 章，這次跳過）" % ev["skipped"] if ev.get("skipped") else ""))
            job.set(progress=(0, max(1, ev.get("batches") or 1)))
        elif kind == "batch":
            job.set(phase="streaming", progress=(ev.get("index", 0) - 1, max(1, ev.get("total") or 1)),
                    note="掃描 %s" % (ev.get("label") or ""))
            job.say("② 第 %d／%d 批：%s" % (ev.get("index") or 0, ev.get("total") or 0, ev.get("label") or ""))
        elif kind == "saved" and ev.get("chapters"):
            job.say("　存檔：%s" % ev.get("path"), "dim")
        elif kind == "drafts":
            rare = ev.get("rare") or []
            job.say("③ 草稿 %d 張%s" % (ev.get("total") or 0, "；出現章數太少沒成卡：%s" % "、".join(rare) if rare else ""))
        elif kind == "stopped":
            job.say("已停止（這次掃描 %d 章）" % (ev.get("scanned") or 0), "warn")
        else:
            rep.event(ev)                    # call／delta／fix 由 Reporter 顯示
        job.checkpoint()

    rev = reverse.Reverser(proj, prov_for=lambda key: llm.find_provider(cfg, stage=key),
                           should_stop=lambda: job.stopping, on_event=on_event, budget=budget or 32768,
                           force=force, min_chapters=min_chapters)
    try:
        result = rev.run(upto)
    except llm.Cancelled:
        rep.close()
        job.checkpoint()
        raise JobStopped()
    except (reverse.ReverseError, bible.BibleError, llm.LLMError, ProjectError) as error:
        rep.close()
        _fail(error)
    rep.close()
    u = rev.usage
    text = "反推：掃描 %d 章、跳過 %d 章、草稿 %d 張%s" % (
        result["scanned"], result["skipped"], len(result["drafts"]),
        "；沒成卡：%s" % "、".join(result["rare"]) if result.get("rare") else "")
    job.say("呼叫 %d 次，約 %d 個輸入／%d 個輸出 token" % (u["calls"], u["prompt_tokens"], u["completion_tokens"]), "dim")
    return {"text": text, "project": str(proj.root), "refresh": ["bible"], "reverse": result}


@router.post("/api/task/reverse")
def start_reverse(body: dict = Body(...)):
    proj = body_project(body)
    upto = int(body["upto"]) if body.get("upto") else None
    min_chapters = int(body["min_chapters"]) if body.get("min_chapters") else None
    budget = int(body["budget"]) if body.get("budget") else None
    return runner.start(reverse_task, str(proj.root), upto, min_chapters, budget, bool(body.get("force")),
                        kind="bible", title="反推設定：掃描原著＋成卡草稿").summary()


@router.get("/api/bible/reverse")
def reverse_state(project: str = ""):
    """反推的進度（build/reverse/state.json）與目前累積到的章數、草稿數。"""
    proj = open_project(project)
    folder = proj.root / "build" / "reverse"
    state, accumulated = {}, {}
    try:
        import json as _json
        if (folder / "state.json").is_file():
            state = _json.loads((folder / "state.json").read_text(encoding="utf-8"))
        if (folder / "accumulated.json").is_file():
            accumulated = _json.loads((folder / "accumulated.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state, accumulated = {}, {}
    drafts = bible.list_drafts(proj)
    return {"state": state, "chapters": list(accumulated.get("chapters") or []),
            "batches": sorted(p.name for p in (folder / "batches").glob("*.json")) if (folder / "batches").is_dir() else [],
            "drafts": sorted(drafts), "folder": str(folder)}


# ---------------------------------------------------------------------------
# 出圖
# ---------------------------------------------------------------------------
def run_render(job, proj, n, cfg, jobs, preset=None, force=False, profile=None):
    """送 ComfyUI；每格一個 item、整體進度。回傳 (新出的張數, 略過的張數)。"""
    seeds_of = {j["id"]: (j["run_seeds"] if "run_seeds" in j else j["seeds"]) for j in jobs}
    for j in jobs:
        job.item(j["id"], label="%s（%d 張）" % (j["id"], len(seeds_of[j["id"]])), state="pending")
    counts = {"render": 0, "skip": 0}
    left = {pid: len(s) for pid, s in seeds_of.items()}

    def on_event(ev):
        kind = ev["kind"]
        if kind == "start":
            job.item(ev["id"], state="running")
            job.set(phase="streaming", note="%s seed %d（%d×%d）" % (ev["id"], ev["seed"], *ev["size"]))
            return
        counts[kind] = counts.get(kind, 0) + 1
        left[ev["id"]] -= 1
        job.set(progress=(ev["done"], ev["total"]))
        if kind == "skip":
            job.say("略過（已存在）%s" % ev["file"], "dim")
        else:
            job.say("✓ %s" % ev["file"])
        if left[ev["id"]] <= 0:
            job.item(ev["id"], state="done")

    total = sum(len(s) for s in seeds_of.values())
    job.set(progress=(0, total))
    try:
        render.render_jobs(proj, n, jobs, cfg, preset_name=preset, force=force, should_stop=lambda: job.stopping, on_event=on_event,
                           profile_name=profile)
    except render.Cancelled:
        raise JobStopped()
    except CORE_ERRORS as error:
        _stopped_or(job, error)
    for j in jobs:
        if not seeds_of[j["id"]]:
            job.item(j["id"], state="skipped")
    return counts["render"], counts["skip"]


def _backup_candidates(proj, n, jobs, preset, default_preset, profile, default_profile):
    """覆蓋前把會被蓋掉的候選圖複製到 build/render/backup/<章>/（build/ 不進版控；同名就覆蓋舊備份）。

    只備份這次真的要畫的 seed 所對應的檔名，其他預設／profile 的候選不動。回傳備份張數。
    """
    source_dir = compose.renders_dir(proj, n)
    if not source_dir.is_dir():
        return 0
    target_dir = proj.out_dir("build", "render", "backup", compose.chapter_name(n))
    saved = 0
    for job in jobs:
        for seed in (job["run_seeds"] if "run_seeds" in job else job["seeds"]):
            name = comfy.render_name(job["id"], seed, preset, default_preset, profile, default_profile)
            source = source_dir / name
            if source.is_file():
                shutil.copy2(source, target_dir / name)
                saved += 1
    return saved


def render_task(job, root, n, page=None, panel=None, more=0, seed=None, preset=None, force=None, profile=None, stale_only=False,
                candidates=None):
    """出圖。force=None 表示呼叫端沒指定：一般出圖維持原本的「已存在的候選不覆蓋」，
    只重畫過期格時預設覆蓋同一批 seed（卡片改了，這批圖就是要換成新的；picks 指到的檔名不變）。
    candidates：每格補到幾張候選（蓋過 project.yaml 的 candidates）；加畫（more）與指定 seed 時不用。"""
    proj = open_project(root)
    cfg = config_or_fail()
    overwrite = bool(force)
    try:
        prof = render.resolve_profile(cfg, proj, profile)
        default_profile = comfy.default_profile_name(cfg)
        use_candidates = candidates if (candidates and not more and seed is None) else None
        jobs = render.chapter_jobs(proj, n, page=page, panel=panel, candidates=use_candidates)
        if stale_only:                   # 只留過期的格（t2c/stale.py）
            wanted = {row["id"] for row in stale.chapter(proj, n, profile=prof)}
            jobs = [j for j in jobs if j["id"] in wanted]
        chosen, _, default = render.resolve_preset(cfg, preset, prof)
        explicit_add = bool(more) or seed is not None      # 呼叫端明確要加畫／指定 seed：照他的意思
        if more:                         # 加畫 N 張：新 seed、新檔名，舊的候選留著
            render.plan_more(proj, n, jobs, int(more), chosen, default, prof["name"], default_profile)
        elif seed is not None:
            for j in jobs:
                j["run_seeds"] = [int(seed)]
            overwrite = True
        if stale_only and force is None and not explicit_add:
            overwrite = True             # 只說 stale：用同一批 seed 覆蓋（舊圖先備份）
    except CORE_ERRORS as error:
        _fail(error)
    if stale_only and not jobs:
        job.say("沒有過期的格，不用重畫")
        return _result("沒有過期的格，不用重畫", proj, n, ["panels"])
    if stale_only and overwrite:
        saved = _backup_candidates(proj, n, jobs, chosen, default, prof["name"], default_profile)
        if saved:
            job.say("舊候選先備份：build/render/backup/%s/（%d 張）" % (compose.chapter_name(n), saved), "dim")
    job.say("出圖 profile：%s（%s）；出圖預設：%s" % (prof["name"], prof["kind"], chosen or "（workflow 預設）"))
    wait_llm_released(job, cfg)
    done, skipped = run_render(job, proj, n, cfg, jobs, chosen, overwrite, prof["name"])
    if stale_only and overwrite:
        return _result("重畫 %d 格（%d 張，舊候選備份在 build/render/backup/%s/）"
                       % (len(jobs), done, compose.chapter_name(n)), proj, n, ["panels"])
    return _result("新出 %d 張，略過 %d 張（已存在）" % (done, skipped), proj, n, ["panels"])


@router.post("/api/task/render")
def start_render(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    page = int(body["page"]) if body.get("page") else None
    panel = str(body.get("panel") or "") or None
    more = max(0, min(int(body.get("more") or 0), 8))
    seed = int(body["seed"]) if body.get("seed") not in (None, "") else None
    stale_only = bool(body.get("stale"))
    force = None if body.get("force") is None else bool(body.get("force"))   # 沒指定就讓 render_task 自己決定
    candidates = render_candidates(body.get("candidates"))
    what = panel or ("第 %d 頁" % page if page else "整章")
    title = "第 %d 章出圖：%s%s%s" % (n, what, "（只重畫過期的格）" if stale_only else "",
                                     "（加畫 %d 張）" % more if more else "（重畫 seed %d）" % seed if seed is not None
                                     else "（每格 %d 張）" % candidates if candidates else "")
    return runner.start(render_task, str(proj.root), n, page, panel, more, seed, body.get("preset") or None, force,
                        str(body.get("profile") or "") or None, stale_only, candidates, kind="render", title=title).summary()


def _resolve_edit_source(proj, n, panel_id, src_path, source_mode):
    """若 source_mode == 'cropped' 且該格有裁切設定，回傳裁切後的 RGB Image；否則回傳 None。"""
    if source_mode != "cropped" or not panel_id:
        return None
    from PIL import Image as PILImage
    try:
        picks = compose.load_picks(proj.root, n) or {}
        entry = picks.get(panel_id) or {}
        if not entry:
            return None
        focus = entry.get("focus") or [0.5, 0.5]
        zoom = float(entry.get("zoom", 1.0))
        fit_bg = entry.get("fit_bg", "white")
        # 取得該格目標尺寸；找不到時沿用原圖比例
        size = None
        try:
            board = workspace.load_storyboard(proj.root, n)
            pages = compose.layout_pages(board)
            for pg in pages:
                for pinfo in pg.get("panels") or []:
                    if pinfo.get("id") == panel_id and pinfo.get("size"):
                        size = pinfo["size"]
                        break
        except Exception:
            size = None
        with PILImage.open(src_path) as im:
            rgb = im.convert("RGB")
            if not size:
                size = rgb.size
            return compose.crop_cover(rgb, size, focus=focus, zoom=zoom, fit_bg=fit_bg)
    except Exception:
        return None


EDIT_WORKFLOW_MODES = {
    "moss_img2img": "modules/t2c/data/moss_img2img.api.json",
    "anima_img2img": "modules/t2c/data/anima_img2img.api.json",
}


def edit_task(job, root, n, image, request, marks, seed=None, denoise=None, panel="", source_mode="original",
              workflow_mode="edit"):
    """背景執行局部修圖或整張重繪／改畫風。"""
    proj = open_project(root)
    cfg = config_or_fail()
    folder = proj.out_dir("renders", compose.chapter_name(n))
    base_name, _was_edit = edit.root_of(proj.root, image)
    source_img = _resolve_edit_source(proj, n, panel, folder / base_name, source_mode)
    wf_override = EDIT_WORKFLOW_MODES.get(str(workflow_mode or "").strip())
    try:
        result = edit.run(cfg, proj.root, folder, image, request, marks, seed=seed,
                          should_stop=lambda: job.stopping, log=job.say,
                          denoise=denoise, source_img=source_img, workflow_path=wf_override)
    except edit.EditError as error:
        _stopped_or(job, error)
    for warning in result["warnings"]:
        job.say(warning, "dim")
    if result["note"]:
        job.say(result["note"], "dim")
    out = _result("修圖完成：%s（來源 %s）" % (result["name"], result["base"]), proj, n, ["panels"])
    out["edit"] = result
    return out


@router.post("/api/task/edit")
def start_edit(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    image = str(body.get("image") or "")
    panel = str(body.get("panel") or "").strip()
    source_mode = str(body.get("source_mode") or "original").strip()
    workflow_mode = str(body.get("workflow_mode") or "edit").strip()
    seed = int(body["seed"]) if body.get("seed") not in (None, "") else None
    req_text = str(body.get("prompt_override") or body.get("request") or "").strip()
    denoise = body.get("denoise")
    d_val = None
    if denoise not in (None, ""):
        try:
            d_val = max(0.15, min(0.95, float(denoise)))
        except (TypeError, ValueError):
            d_val = None
    marks = body.get("marks") or []
    return runner.start(edit_task, str(proj.root), n, image, req_text, marks, seed, d_val, panel, source_mode, workflow_mode,
                        kind="edit", title="第 %d 章修圖／重繪：%s" % (n, image)).summary()


@router.post("/api/edit/describe")
def edit_describe(body: dict = Body(...)):
    """反推圖片提示詞：支援本機 WD14 ONNX（0 VRAM，共用 extra_dirs）、WD14 + 文字 LLM 潤飾、或 Vision LLM。"""
    import base64
    from io import BytesIO
    from PIL import Image as PILImage
    from modules.t2c import llm as t2c_llm
    from modules.t2c import tagger as t2c_tagger
    from modules.t2c import vision as t2c_vision

    proj, n = body_project(body), chapter(body.get("chapter"))
    image = str(body.get("image") or "").strip()
    panel = str(body.get("panel") or "").strip()
    source_mode = str(body.get("source_mode") or "original").strip()
    engine = str(body.get("engine") or "wd14").strip().lower()
    adjust = str(body.get("request") or "").strip()
    if not image or Path(image).name != image:
        raise ApiError(400, "不合法的圖檔名稱", "bad_image")
    src = proj.root / "renders" / compose.chapter_name(n) / image
    if not src.is_file():
        raise ApiError(404, "找不到圖檔：%s" % image, "not_found")
    cfg = config_or_fail()

    try:
        cropped = _resolve_edit_source(proj, n, panel, src, source_mode)
        if cropped is not None:
            im = cropped
        else:
            with PILImage.open(src) as opened:
                im = opened.convert("RGB")
    except Exception as error:
        raise ApiError(400, "讀取圖片失敗：%s" % error, "image_failed")

    if engine in ("wd14", "wd14_llm"):
        strip_noise = bool(body.get("strip_noise", True))
        try:
            wd = t2c_tagger.run_wd14(im, cfg, strip_noise=strip_noise)
        except t2c_tagger.TaggerError as error:
            raise ApiError(400, str(error), "wd14_failed")
        raw_tags = str(wd.get("prompt") or "").strip()
        if engine == "wd14":
            merged = raw_tags
            if adjust and adjust not in raw_tags:
                merged = ("%s, %s" % (raw_tags, adjust)).strip(", ")
            return {
                "ok": True,
                "engine": "wd14",
                "model": wd.get("model"),
                "rating": wd.get("rating"),
                "dropped_noise": wd.get("dropped_noise") or [],
                "prompt": merged,
            }
        # wd14_llm：只用純文字 LLM 整合 WD14 tags 與修改需求（免 VLM / mmproj）
        try:
            prov = t2c_llm.find_provider(cfg, stage="storyboard")
        except t2c_llm.LLMError:
            try:
                prov = t2c_llm.find_provider(cfg)
            except t2c_llm.LLMError as error:
                raise ApiError(400, str(error), "no_llm")
        try:
            ask = (
                "Refine these anime/manga Danbooru tags into a clean, concise English image-generation prompt. "
                "Keep accurate visual details and drop noise/watermarks. Tags: %s" % raw_tags
            )
            if adjust:
                ask += "\nMerge in this requested edit or style change: %s" % adjust
            ask += '\nRespond with JSON only: {"prompt": "..."}.'
            messages = [
                {"role": "system", "content": 'You refine image tags into a prompt. Respond with JSON only: {"prompt": "..."}.'},
                {"role": "user", "content": ask},
            ]
            data, raw_reply = t2c_llm.chat_json(prov, messages)
            prompt_out = ""
            if isinstance(data, dict):
                prompt_out = str(data.get("prompt") or data.get("text") or "").strip()
            if not prompt_out and raw_reply:
                prompt_out = str(raw_reply).strip()
            if not prompt_out:
                prompt_out = raw_tags
            return {
                "ok": True,
                "engine": "wd14_llm",
                "model": wd.get("model"),
                "rating": wd.get("rating"),
                "prompt": prompt_out,
            }
        except Exception as error:
            raise ApiError(400, "文字 LLM 潤飾失敗：%s（原始 tags：%s）" % (error, raw_tags[:120]), "llm_failed")

    prov, reason = t2c_vision.provider(cfg)
    if prov is None:
        raise ApiError(400, reason or "尚未設定看圖模型（stage_providers.qa，請至設定頁填寫）", "no_vision_llm")
    try:
        im.thumbnail((768, 768))
        buf = BytesIO()
        im.save(buf, format="JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        prompt_ask = (
            "Describe this image concisely in English as an image-generation prompt "
            "(subject, pose, expression, clothing, framing, background, lighting). "
            'Respond with JSON only: {"prompt": "..."}.'
        )
        if adjust:
            prompt_ask += "\nThen merge in the following requested modification or style change: %s" % adjust
        messages = [
            {
                "role": "system",
                "content": 'You are a prompt engineer for anime/manga image editing. Respond with JSON only: {"prompt": "..."}.',
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_ask},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,%s" % b64}},
                ],
            },
        ]
        data, raw_reply = t2c_llm.chat_json(prov, messages)
        prompt_out = ""
        if isinstance(data, dict):
            prompt_out = str(data.get("prompt") or data.get("text") or "").strip()
        if not prompt_out and raw_reply:
            prompt_out = str(raw_reply).strip()
        return {"ok": True, "engine": "vision", "prompt": prompt_out}
    except Exception as error:
        raise ApiError(400, "Vision LLM 分析失敗：%s" % error, "vision_failed")


@router.get("/api/edit/info")
def edit_info(project: str = "", chapter_no: int = 1, image: str = ""):
    """修圖前的檢查：修圖 workflow 設好了沒、這張圖是不是修圖版（要不要提醒從原始版修）。"""
    proj = open_project(project) if project else None
    cfg = config_or_fail()
    info = {"ready": True, "problem": "", "warnings": []}
    try:
        path, _params, _url = edit.edit_settings(cfg)
        missing, warnings = edit.check_workflow(comfy.load_workflow(path))
        info["warnings"] = warnings
        if missing:
            info.update(ready=False, problem="修圖 workflow 缺少 %s" % "、".join("{{%s}}" % m for m in missing))
    except (edit.EditError, comfy.ComfyError) as error:
        info.update(ready=False, problem=str(error))
    if proj is not None and image:
        base, was_edit = edit.root_of(proj.root, image)
        info.update(base=base, is_edit=was_edit)
    return info


def page_draft_task(job, root, n, page, profile=None):
    """整頁快速試稿（實驗）：一次推論預覽整頁節奏；結果在 build/draft/chNNN/，不進候選、不參與選圖。"""
    proj = open_project(root)
    cfg = config_or_fail()
    try:
        path = page_draft.render(proj, compose.chapter_name(n), proj.load_storyboard(n), page, cfg, profile=profile,
                                 should_stop=lambda: job.stopping)
    except (page_draft.DraftError, ProjectError) as error:
        _stopped_or(job, error)
    rel = path.relative_to(proj.root).as_posix()
    out = _result("整頁試稿完成：%s" % path.name, proj, n)
    out["draft"] = rel
    return out


@router.post("/api/task/page_draft")
def start_page_draft(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    try:
        page = int(body.get("page"))
    except (TypeError, ValueError):
        raise ApiError(400, "要指定頁碼（page）", "bad_request")
    return runner.start(page_draft_task, str(proj.root), n, page, str(body.get("profile") or "") or None,
                        kind="page_draft", title="第 %d 章第 %d 頁整頁試稿" % (n, page)).summary()


@router.get("/api/chapter/page_draft")
def page_draft_preview(project: str = "", chapter_no: int = 1, page: int = 1):
    """整頁試稿的 Layout JSON 預覽（不出圖）：看每格怎麼換算到整頁、預檢有沒有錯。"""
    proj = open_project(project)
    try:
        built = page_draft.build(proj, proj.load_storyboard(chapter(chapter_no)), page)
    except (page_draft.DraftError, ProjectError) as error:
        raise ApiError(400, str(error), "bad_draft")
    return {"width": built["width"], "height": built["height"], "panels": built["panels"], "validation": built["validation"], "doc": built["doc"]}


RENDER_MAX_CANDIDATES = 12


def render_candidates(raw):
    """出圖頁的「候選張數」：空值＝照 project.yaml；否則 1–12 的整數（和 t2vn 的上限相同）。"""
    if raw in (None, ""):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ApiError(400, "候選張數要是 1 到 %d 的整數：%r" % (RENDER_MAX_CANDIDATES, raw), "bad_candidates")
    if isinstance(raw, bool) or not 1 <= value <= RENDER_MAX_CANDIDATES or str(value) != str(raw).strip():
        raise ApiError(400, "候選張數要是 1 到 %d 的整數：%r" % (RENDER_MAX_CANDIDATES, raw), "bad_candidates")
    return value


# ---------------------------------------------------------------------------
# 輸出頁面
# ---------------------------------------------------------------------------
def run_pages(job, proj, n, cfg, page=None):
    """組版＋嵌字 → pages/chNNN/pNNN.png。回傳 (頁數, 警告)。"""
    try:
        storyboard = proj.load_storyboard(n)
        numbers = [int(p["page"]) for p in storyboard.get("pages") or [] if page is None or int(p["page"]) == int(page)]
        if not numbers:
            raise workspace.WorkspaceError("分鏡裡沒有第 %s 頁" % page)
        merged_lettering = dict(cfg.get("lettering") or {})
        if isinstance(proj.config.get("lettering"), dict):
            merged_lettering.update(proj.config["lettering"])
        lettering = letter.Settings.from_config(merged_lettering)
        for note in lettering.notes:
            job.say(note, "dim")
        picks = compose.load_picks(proj, n)
        letters = letter.load_letters(proj, n)
        pages_data = proj.pages()
    except CORE_ERRORS as error:
        _fail(error)
    warnings = []
    job.set(progress=(0, len(numbers)))
    for i, no in enumerate(numbers, 1):
        job.checkpoint()
        job.set(note="第 %d 頁" % no)
        try:
            written, warns = compose.compose_chapter(proj, n, storyboard, pages_data, only_page=no, picks=picks,
                                                     lettering=lettering, letters=letters)
        except CORE_ERRORS as error:
            _fail(error)
        for w in warns:
            job.say("提醒：%s" % w, "warn")
        warnings += warns
        for _, path in written:
            job.say("第 %d 頁 → %s" % (no, path))
        job.set(progress=(i, len(numbers)))
    note = export.explore_note(proj, n, numbers)       # P4：探索用的格照樣輸出，只提醒（D30）
    if note:
        job.say("提醒：%s" % note, "warn")
        warnings.append(note)
    return len(numbers), warnings


def pages_task(job, root, n, page=None):
    proj = open_project(root)
    cfg = config_or_fail()
    count, warnings = run_pages(job, proj, n, cfg, page)
    return _result("輸出 %d 頁%s" % (count, "（%d 則提醒）" % len(warnings) if warnings else ""), proj, n, ["pages"])


@router.post("/api/task/pages")
def start_pages(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    page = int(body["page"]) if body.get("page") else None
    return runner.start(pages_task, str(proj.root), n, page, kind="pages",
                        title="第 %d 章輸出頁面%s" % (n, "（第 %d 頁）" % page if page else "")).summary()


def export_psd_task(job, root, n, page=None):
    from urllib.parse import quote
    from modules.t2c import psd_export

    proj = open_project(root)
    job.set(progress=(0, 1), note="準備分層 PSD…")

    def on_page(done, total, pno, phase):
        job.checkpoint()
        if phase == "start":
            job.set(progress=(done, total), note="第 %d 頁（%d/%d）組裝分層 PSD…" % (pno, done + 1, total))
        else:
            job.say("第 %d 頁分層 PSD 完成（%d/%d）" % (pno, done, total))
            job.set(progress=(done, total))

    try:
        path, warnings = psd_export.export_psd(proj, n, page=page, raw=True, on_page=on_page)
    except CORE_ERRORS as error:
        _fail(error)
    for w in warnings:
        job.say("提醒：%s" % w, "warn")
    size_mb = round(path.stat().st_size / (1024 * 1024), 2)
    job.say("已輸出：%s（%.2f MB）" % (path.name, size_mb))
    dl_url = "/api/chapter/export-file?project=%s&file=%s" % (quote(str(proj.root), safe=""), quote(path.name, safe=""))
    return {"file": path.name, "size_mb": size_mb, "download_url": dl_url, "warnings": warnings}


@router.post("/api/task/export-psd")
def start_export_psd(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    page = int(body["page"]) if body.get("page") else None
    return runner.start(export_psd_task, str(proj.root), n, page, kind="export_psd",
                        title="第 %d 章匯出分層 PSD%s" % (n, "（第 %d 頁）" % page if page else "")).summary()


# ---------------------------------------------------------------------------
# 整章批次
# ---------------------------------------------------------------------------
BATCH_LABEL = {"annotate": "切對話", "plan": "改編規劃", "script": "劇本", "storyboard": "分鏡", "render": "出圖", "pages": "輸出頁面"}


def batch_task(job, root, n, stages, force=False, preset=None, want_pages=None, profile=None):
    """規劃 → 劇本 → 分鏡（LLM）→ 釋放 VRAM → 出圖 → 輸出頁面。已有的檔案跳過（force 時重做 LLM 階段；出圖永遠只補沒畫過的）。"""
    proj = open_project(root)
    cfg = config_or_fail()
    for stage in stages:
        job.item(stage, label=BATCH_LABEL[stage], state="pending")
    job.set(progress=(0, len(stages)))
    llm_todo = [s for s in stages if s in LLM_STAGES]
    paths = {"annotate": proj.scenes_path(n), "plan": proj.plan_path(n), "script": proj.script_path(n),
             "storyboard": proj.storyboard_path(n)}
    need_llm = [s for s in llm_todo if force or not paths[s].is_file()]
    if need_llm:
        free_for_llm(job, cfg, [STAGE_KEY[s] for s in need_llm])
    if llm_todo and "plan" in stages and proj.source_path(n) is None and not paths["plan"].is_file():
        raise JobError("第 %d 章還沒有原著（source/ch%03d.txt）" % (n, n))
    rep = Reporter(job)
    summary = []
    for index, stage in enumerate(stages, 1):
        job.checkpoint()
        job.item(stage, state="running")
        if stage in LLM_STAGES:
            if paths[stage].is_file() and not force:
                job.say("%s已存在，略過（要重做請勾「重做已有的」）" % BATCH_LABEL[stage], "dim")
                job.item(stage, state="skipped", note="已存在")
            else:
                from modules.t2c import deps as deps_mod
                if deps_mod.is_locked(proj, n, _stage_lock_name(stage)):
                    raise JobError("第 %d 章的「%s」已鎖定；請先在章節頁解除鎖定" % (n, _stage_lock_name(stage)))
                text = run_adapt(job, proj, n, stage, cfg, want_pages if stage == "plan" else None, "", None, force, rep)
                summary.append(text)
                job.item(stage, state="done")
        elif stage == "render":
            try:
                prof = render.resolve_profile(cfg, proj, profile)
                default_profile = comfy.default_profile_name(cfg)
                jobs = render.chapter_jobs(proj, n)
                chosen, _, default = render.resolve_preset(cfg, preset, prof)
            except CORE_ERRORS as error:
                _fail(error)
            folder = compose.renders_dir(proj, n)
            if all((folder / comfy.render_name(j["id"], s, chosen, default, prof["name"], default_profile)).exists()
                   for j in jobs for s in j["seeds"]):
                job.say("每一格的候選圖都已經有了，略過出圖", "dim")
                job.item(stage, state="skipped", note="都已出圖")
            else:
                wait_llm_released(job, cfg)
                done, skipped = run_render(job, proj, n, cfg, jobs, chosen, False, prof["name"])
                summary.append("出圖：新出 %d 張，略過 %d 張" % (done, skipped))
                job.item(stage, state="done")
        elif stage == "pages":
            count, warnings = run_pages(job, proj, n, cfg)
            summary.append("輸出 %d 頁" % count)
            job.item(stage, state="done", note="%d 則提醒" % len(warnings) if warnings else "")
        job.set(progress=(index, len(stages)), note="")
    return _result("；".join(summary) or "全部階段都已經完成，沒有要做的", proj, n, list(stages))


@router.post("/api/task/batch")
def start_batch(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    stages = [s for s in STAGES if s in (body.get("stages") or STAGES)]
    if not stages:
        raise ApiError(400, "至少要選一個階段", "bad_stage")
    pages = int(body["pages"]) if body.get("pages") else None
    return runner.start(batch_task, str(proj.root), n, stages, bool(body.get("force")), body.get("preset") or None, pages,
                        str(body.get("profile") or "") or None,
                        kind="batch", title="第 %d 章整章批次：%s" % (n, "→".join(BATCH_LABEL[s] for s in stages))).summary()


# ---------------------------------------------------------------------------
# 視覺聖經（S6）
# ---------------------------------------------------------------------------
def bible_extract_task(job, root, min_chapters=2, only=None, force=False, notes=None):
    proj = open_project(root)
    cfg = config_or_fail()
    free_for_llm(job, cfg, ["bible"])
    rep = Reporter(job)
    builder = bible.Builder(proj, prov_for=lambda key: llm.find_provider(cfg, stage=key), should_stop=lambda: job.stopping,
                            on_event=rep.event, on_delta=rep.delta)
    try:
        eff_notes = list(notes or [])
        ns_notes_dir = proj.root / "bible" / "ns_notes"
        if not eff_notes and ns_notes_dir.is_dir():
            eff_notes = [str(ns_notes_dir)]
            job.say("自動帶入 Novel Studio 參考設定：bible/ns_notes/", "dim")
        sources = bible.load_sources([], proj)
        job.say("① 掃描 %d 章" % len(sources))
        entities = builder.scan(sources, force=force, notes_inputs=eff_notes)
        rep.close()
        job.say("角色 %d、地點 %d；只被提到沒出場：%s" % (len(entities["characters"]), len(entities["locations"]),
                                                "、".join(entities.get("mentioned_only") or []) or "無"))
        job.say("② 成卡")
        report = builder.draft(only=only or None, min_chapters=min_chapters, notes=bible.load_notes(eff_notes), force=force)
    except llm.Cancelled:
        rep.close()
        raise JobStopped()
    except (bible.BibleError, llm.LLMError, ProjectError) as error:
        rep.close()
        _fail(error)
    rep.close()
    if report["known"]:
        job.say("已有定案卡片，略過：%s" % "、".join(report["known"]), "dim")
    if report["has_draft"]:
        job.say("已有草稿，略過（要重做請勾「覆蓋已有的草稿」）：%s" % "、".join(report["has_draft"]), "dim")
    if report["rare"]:
        job.say("出現不到 %d 章，略過：%s" % (min_chapters, "、".join(report["rare"])), "dim")
    return _result("草稿 %d 份，請到視覺聖經頁確認" % len(report["drafted"]), proj, None, ["bible"])


@router.post("/api/task/bible_extract")
def start_bible_extract(body: dict = Body(...)):
    proj = body_project(body)
    only = [str(x).strip() for x in body.get("only") or [] if str(x).strip()]
    notes = [str(x).strip() for x in body.get("notes") or [] if str(x).strip()]
    return runner.start(bible_extract_task, str(proj.root), max(1, int(body.get("min_chapters") or 2)), only,
                        bool(body.get("force")), notes, kind="bible", title="視覺聖經：掃描原著＋成卡").summary()


def bible_sheet_task(job, root, ids=None, views=("full",), candidates=None, preset=None, force=False, more=0, profile=None):
    proj = open_project(root)
    cfg = config_or_fail()
    try:
        prof = render.resolve_profile(cfg, proj, profile)
        default_profile = comfy.default_profile_name(cfg)
        jobs, manifest = bible.sheet_jobs(proj, ids=ids or None, views=tuple(views), candidates=candidates)
        chosen, _, default = bible.resolve_preset(cfg, preset, prof)
        if more:
            folder = bible.renders_dir(proj)
            want_profile = render.file_profile(prof["name"], default_profile)
            for j in jobs:
                have = set()
                for path in folder.glob(j["id"] + "_s*.png") if folder.is_dir() else []:
                    m = bible.RENDER_RE.match(path.name)
                    if m and m.group("job") == j["id"] and (m.group("preset") or "") == (chosen if chosen != default else "") \
                            and (m.group("profile") or "") == want_profile:
                        have.add(int(m.group("seed")))
                j["seeds"] = workspace.next_seeds(j, int(more), have, proj.config.get("seed_base", 0))
    except CORE_ERRORS as error:
        _fail(error)
    if not jobs:
        raise JobError("沒有定案的角色或地點可以出定裝圖（草稿要先確認入庫）")
    wait_llm_released(job, cfg)
    total = sum(len(j["seeds"]) for j in jobs)
    job.set(progress=(0, total))
    for j in jobs:
        job.item(j["id"], label=j["id"], state="pending")

    def on_event(ev):
        job.set(progress=(ev["done"], ev["total"]))
        pid = ev["file"].rsplit("_s", 1)[0]
        job.item(pid, state="done")
        job.say(("略過（已存在）%s" if ev["kind"] == "skip" else "✓ %s") % ev["file"], "dim" if ev["kind"] == "skip" else "info")

    try:
        written = bible.render_sheets(proj, jobs, manifest, cfg, preset_name=preset, force=force, profile_name=prof["name"],
                                      should_stop=lambda: job.stopping, on_event=on_event)
    except llm.Cancelled:
        raise JobStopped()
    except CORE_ERRORS as error:
        _stopped_or(job, error)
    return _result("定裝圖：新出 %d 張" % len(written), proj, None, ["bible"])


@router.post("/api/task/bible_sheet")
def start_bible_sheet(body: dict = Body(...)):
    proj = body_project(body)
    ids = [str(x) for x in body.get("ids") or [] if str(x).strip()]
    views = [v for v in (body.get("views") or ["full"]) if v in bible.VIEWS] or ["full"]
    candidates = int(body["candidates"]) if body.get("candidates") else None
    more = max(0, min(int(body.get("more") or 0), 8))
    title = "定裝圖：%s%s" % ("、".join(ids) if ids else "全部", "（加畫 %d 張）" % more if more else "")
    return runner.start(bible_sheet_task, str(proj.root), ids, views, candidates, body.get("preset") or None,
                        bool(body.get("force")), more, str(body.get("profile") or "") or None, kind="bible", title=title).summary()


# ---------------------------------------------------------------------------
# 自動校對（V6，選用）：臉框偵測
# ---------------------------------------------------------------------------
def _face_tools(cfg):
    """選用依賴：沒裝就回 (None, 原因)。"""
    from t2c_extra import face_detect
    from .common import ROOT
    if not face_detect.available():
        return None, face_detect.missing_hint()
    opts = face_detect.settings_of(cfg, ROOT)
    if not opts["model"].is_file():
        return None, "找不到臉框偵測模型：%s（到「設定 → 模型」下載）" % opts["model"]
    return opts, ""


def qa_faces_task(job, root, n, picks_only=False, force=False):
    from t2c_extra import face_detect
    proj = open_project(root)
    cfg = config_or_fail()
    opts, why = _face_tools(cfg)
    if opts is None:
        raise JobError(why)
    try:
        detector = face_detect.FaceDetector(opts["model"], opts["threshold"], opts["iou"])
        result = qa.detect_chapter(
            proj, n, detector, picks_only=picks_only, force=force, checkpoint=job.checkpoint,
            progress=lambda i, total, name: job.set(progress=(i, total), note=name))
    except (face_detect.FaceDetectError, qa.QaError) as error:
        raise JobError(str(error))
    except CORE_ERRORS as error:
        _fail(error)
    return _result("偵測 %d 張、略過 %d 張；找到 %d 個臉框（嵌字會優先避開）"
                   % (result["done"], result["skipped"], result["faces"]), proj, n, ["letter", "panels"])


@router.get("/api/qa/status")
def qa_status(project: str, chapter: int):
    """出圖／嵌字頁用：臉框偵測能不能用、這一章偵測了幾張。"""
    from .common import project as open_one
    proj = open_one(project)
    try:
        cfg = config()
    except ApiError:
        cfg = {}
    opts, why = _face_tools(cfg)
    try:
        data = qa.load(proj, chapter)
    except qa.QaError as error:
        raise ApiError(400, str(error), "bad_qa")
    images = qa.chapter_images(proj, chapter)
    done = sum(1 for p in images if qa.faces_for(data, p) is not None)
    prov, vwhy = vision.provider(cfg)
    reviewed = [qa.review_for(data, p) for p in images]
    return {"faces": {"ready": opts is not None, "reason": why, "done": done, "total": len(images),
                      "model": data.get("faces_model", "")},
            "review": {"vision": prov is not None, "reason": vwhy,
                       "provider": (prov or {}).get("name") or (prov or {}).get("id") or "",
                       "local": bool(prov and gpu.is_local(prov)), "total": len(images),
                       "color_done": sum(1 for r in reviewed if r and "color" in r),
                       "vision_done": sum(1 for r in reviewed if r and "people" in r),
                       "model": data.get("review_model", "")}}


@router.post("/api/task/qa_faces")
def start_qa_faces(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    return runner.start(qa_faces_task, str(proj.root), n, bool(body.get("picks_only")), bool(body.get("force")),
                        kind="qa_faces", title="第 %d 章偵測臉框" % n).summary()



# ---------------------------------------------------------------------------
# 自動校對（V6b）：看圖校對＋候選排序
# ---------------------------------------------------------------------------
def qa_review_task(job, root, n, picks_only=False, force=False, color_only=False):
    proj = open_project(root)
    cfg = config_or_fail()
    prov, why = (None, "只做彩色檢查") if color_only else vision.provider(cfg)
    if prov is None:
        job.say("沒有看圖模型：%s" % why, "warn")
    elif gpu.is_local(prov):                         # 本機看圖模型：先請 ComfyUI 讓出 VRAM（出圖批次之後跑）
        if gpu.comfy_free((cfg.get("comfy") or {}).get("url") or "http://127.0.0.1:8188"):
            job.say("已請 ComfyUI 卸下模型，讓出 VRAM 給看圖模型（%s）" % (prov.get("name") or prov.get("id")))
    try:
        result = vision.review_chapter(
            proj, n, prov=prov, cfg=cfg, picks_only=picks_only, force=force, checkpoint=job.checkpoint,
            should_stop=lambda: job.stopping,
            progress=lambda i, total, name: job.set(progress=(i, total), note=name))
    except llm.Cancelled as error:
        _stopped_or(job, error)
    except (vision.VisionError, qa.QaError) as error:
        raise JobError(str(error))
    except CORE_ERRORS as error:
        _fail(error)
    for line in result["errors"]:
        job.say("看圖模型失敗：%s" % line, "warn")
    what = "看圖＋彩色" if result["vision"] else "彩色"
    text = "%s校對 %d 張、略過 %d 張（校對過）；%d 張有問題" % (what, result["done"], result["skipped"], result["issues"])
    if result["failed"]:
        text += "；%d 張看圖模型沒回答（下次會重試）" % result["failed"]
    return _result(text, proj, n, ["panels"])


@router.post("/api/task/qa_review")
def start_qa_review(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    color_only = bool(body.get("color_only"))
    return runner.start(qa_review_task, str(proj.root), n, bool(body.get("picks_only")), bool(body.get("force")), color_only,
                        kind="qa_review", title="第 %d 章%s校對" % (n, "彩色" if color_only else "看圖")).summary()


# ---------------------------------------------------------------------------
# 無字讀懂度：整頁去掉台詞，看圖模型看不看得懂
# ---------------------------------------------------------------------------
@router.get("/api/silent-read")
def silent_read_status(project: str, chapter: int):
    """頁面分頁用：看圖模型能不能用、每頁的檢查結果（stale＝檢查後分鏡或圖改過）。"""
    from .common import project as open_one
    proj = open_one(project)
    try:
        prov, why = vision.provider(config())
    except ApiError:
        prov, why = None, "讀不到設定"
    try:
        pages = silent_read.status(proj, chapter)
    except CORE_ERRORS as error:
        raise ApiError(400, str(error), "bad_storyboard")
    return {"ready": prov is not None, "reason": why, "pages": pages}


def silent_read_task(job, root, n, page=None, force=False):
    proj = open_project(root)
    cfg = config_or_fail()
    prov, why = vision.provider(cfg)
    if prov is None:
        raise JobError(why)
    if gpu.is_local(prov) and gpu.comfy_free((cfg.get("comfy") or {}).get("url") or "http://127.0.0.1:8188"):
        job.say("已請 ComfyUI 卸下模型，讓出 VRAM 給看圖模型（%s）" % (prov.get("name") or prov.get("id")))
    try:
        result = silent_read.read_chapter(
            proj, n, prov, page=page, force=force, cfg=cfg, checkpoint=job.checkpoint, should_stop=lambda: job.stopping,
            progress=lambda i, total, name: job.set(progress=(i, total), note=name))
    except llm.Cancelled as error:
        _stopped_or(job, error)
    except silent_read.SilentReadError as error:
        raise JobError(str(error))
    except CORE_ERRORS as error:
        _fail(error)
    for line in result["errors"]:
        job.say("檢查失敗：%s" % line, "warn")
    if result["missing"]:
        job.say("第 %s 頁還有格子沒出圖，先跳過" % "、".join(str(x) for x in result["missing"]), "warn")
    if not result["done"] and not result["skipped"]:
        raise JobError("沒有檢查到任何一頁：%s" % (result["errors"][0] if result["errors"] else "還有格子沒出圖"))
    weak = sorted(k for k, v in result["verdicts"].items() if v != "clear")
    text = "無字讀懂度：檢查 %d 頁、略過 %d 頁（沒變過）" % (result["done"], result["skipped"])
    text += "；第 %s 頁光看畫面不夠清楚" % "、".join(str(x) for x in weak) if weak else ""
    if result["errors"]:
        text += "；%d 頁失敗" % len(result["errors"])
    return _result(text, proj, n, ["pages"])


@router.post("/api/task/silent-read")
def start_silent_read(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    page = int(body["page"]) if body.get("page") else None
    return runner.start(silent_read_task, str(proj.root), n, page, bool(body.get("force")), kind="silent_read",
                        title="第 %d 章無字讀懂度%s" % (n, "（第 %d 頁）" % page if page else "")).summary()
