"""專案與章節：總覽、新建、環境檢查、原著／規劃／劇本／分鏡的讀寫、圖片、選圖。"""
import json
import threading
from collections import OrderedDict
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Body, Query
from fastapi.responses import FileResponse, Response
from PIL import Image

from fekit import ApiError

from modules.t2c import base_styles, comfy, compile as t2c_compile, compose, export, finish, gpu, importer, layout, llm, render, stale, styles, vision, workspace
from modules.c2t import final_pages as c2t_final

from .common import SAMPLE, body_project, chapter, config, guard, project_profile, runner
from .common import project as open_project

router = APIRouter()

IMAGE_DIRS = {"renders", "pages", "build", "translate"}
IMAGE_EXT = {".png", ".jpg", ".jpeg"}
_THUMBS = OrderedDict()
_THUMBS_MAX = 400
_LOCK = threading.Lock()


# ---- 專案 ------------------------------------------------------------------------

@router.get("/api/project")
def project_overview(project: str = ""):
    proj = _open(project)
    with guard():
        return workspace.overview(proj)


def _open(path):
    return open_project(path)


@router.post("/api/project/create")
def project_create(body: dict = Body(...)):
    """新建專案。style_preset 是畫風預設集（mono／color／american）；style 是舊的自訂畫風字串。"""
    params = {}
    if str(body.get("style_preset") or "").strip():
        params["preset"] = str(body["style_preset"]).strip()
    with guard("create_failed"):
        proj = workspace.create_project(body.get("path"), str(body.get("title") or ""), str(body.get("style") or ""),
                                        sample=SAMPLE if body.get("from_sample") else None,
                                        sample_renders=bool(body.get("sample_renders")), **params)
        return {"root": str(proj.root), "overview": workspace.overview(proj)}


@router.get("/api/styles")
def style_presets():
    """畫風預設集清單（畫風只有 t2c/data/styles.json 這一份來源）。"""
    with guard("no_styles"):
        return {"presets": [{"name": name, "label": styles.preset(name)["name"]} for name in styles.names()],
                "default": styles.default_name()}


@router.post("/api/project/style")
def project_style(body: dict = Body(...)):
    """換這部作品的畫風：改 project.yaml 的 style_preset，並拿掉明寫的 style／meta（會蓋掉預設集）。"""
    proj = body_project(body)
    with guard("style_failed"):
        result = workspace.set_style_preset(proj, body.get("preset"))
    proj = _open(str(proj.root))
    with guard():
        resolved = styles.resolve(proj.config)
        return {"path": result["path"], "preset": resolved["preset"], "dropped": result["dropped"],
                "resolved": {"name": resolved["name"], "style": resolved["style"], "meta": resolved["meta"]},
                "overview": workspace.overview(proj)}


@router.get("/api/base-styles")
def base_style_catalog():
    """基本畫風清單（分組；和 Novel Studio 同一份）。"""
    return base_styles.catalog()


@router.post("/api/project/base-styles")
def project_base_styles(body: dict = Body(...)):
    """設定這部作品的基本畫風（project.yaml 的 base_styles）。"""
    proj = body_project(body)
    with guard("style_failed"):
        result = workspace.set_base_styles(proj, body.get("names") or [])
    proj = _open(str(proj.root))
    with guard():
        return {"path": result["path"], "base_styles": result["base_styles"], "overview": workspace.overview(proj)}


@router.get("/api/finish/palettes")
def finish_palettes():
    """組版後處理色表預設檔清單（t2c/data/comic_palettes.json，依 mtime 自動重載）。"""
    with guard("no_palettes"):
        return {"palettes": finish.load_palettes(), "default": finish.default_finish()}


@router.post("/api/project/finish")
def project_finish(body: dict = Body(...)):
    """設定這部作品的組版後處理（程序化網點／限定色碼表），寫入 project.yaml。

    小說轉漫：用在組版階段。漫畫翻譯／嵌字：預設 off；有開時譯嵌輸出會先套在底圖（modules/t2c/translate_finish.py）。"""
    proj = body_project(body)
    with guard("finish_failed"):
        result = workspace.set_finish(proj, body.get("finish"))
    proj = _open(str(proj.root))
    with guard():
        return {"path": result["path"], "finish": result["finish"], "overview": workspace.overview(proj)}


@router.post("/api/project/pacing")
def project_pacing(body: dict = Body(...)):
    """設定這部作品的出血頁比例（%）、每章破格頁數範圍、內容分級與額外著裝狀態 JSON，寫入 project.yaml。"""
    proj = body_project(body)
    with guard("pacing_failed"):
        result = workspace.set_pacing(proj, body.get("pacing"))
        if "rating" in body:
            r = workspace.set_rating(proj, body.get("rating"))
            result["rating"] = r["rating"]
        if "outfit_states_file" in body:
            f = workspace.set_outfit_states_file(proj, body.get("outfit_states_file"))
            result["outfit_states_file"] = f["outfit_states_file"]
    proj = _open(str(proj.root))
    with guard():
        return {
            "path": result["path"],
            "pacing": result["pacing"],
            "rating": proj.config.get("rating", "all_ages"),
            "outfit_states_file": str(proj.config.get("outfit_states_file") or ""),
            "overview": workspace.overview(proj),
        }


@router.post("/api/project/loras")
def project_loras(body: dict = Body(...)):
    """設定這部作品的專屬 LoRA 與套用模式（append／replace），寫入 project.yaml。"""
    proj = body_project(body)
    with guard("loras_failed"):
        result = workspace.set_project_loras(proj, body.get("loras"), body.get("lora_mode", "append"))
    proj = _open(str(proj.root))
    with guard():
        return {"path": result["path"], "loras": result["loras"], "lora_mode": result["lora_mode"],
                "overview": workspace.overview(proj)}


@router.post("/api/project/lettering")
def project_lettering(body: dict = Body(...)):
    """設定這部作品的嵌字與字型預設，寫入 project.yaml。"""
    proj = body_project(body)
    with guard("lettering_failed"):
        result = workspace.set_lettering(proj, body.get("lettering"))
    proj = _open(str(proj.root))
    with guard():
        return {"path": result["path"], "lettering": result["lettering"], "overview": workspace.overview(proj)}


# ---- 整本匯入切章（N2 的核心，介面入口在 N7） ----------------------------------------

def _import_paths(body):
    raw = body.get("paths") if isinstance(body.get("paths"), list) else [body.get("path")]
    paths = [Path(str(p)) for p in raw if str(p or "").strip()]
    if not paths:
        raise ApiError(400, "請先選要匯入的檔案（.txt／.md／.docx）", "bad_path")
    return paths


_IMPORT_OPTIONS = ("mode", "lang", "numbering", "start", "preface_as_chapter", "preface_title", "convert", "conflict")


def _import_opts(body):
    return {key: body[key] for key in _IMPORT_OPTIONS if key in body and body[key] not in (None, "")}


@router.post("/api/import/plan")
def import_plan(body: dict = Body(...)):
    """整本匯入：先切章預覽，不寫任何檔案。"""
    with guard("import_failed"):
        return importer.preview(_import_paths(body), _import_opts(body))


@router.post("/api/import/commit")
def import_commit(body: dict = Body(...)):
    """整本匯入：寫進專案的 source/chNNN.txt（conflict＝skip／overwrite，覆寫前會備份）。"""
    proj = body_project(body)
    with guard("import_failed"):
        result = importer.commit(proj, _import_paths(body), _import_opts(body))
    result["overview"] = workspace.overview(_open(str(proj.root)))
    return result


@router.get("/api/env")
def env(project: str = "", profile: str = ""):
    """環境檢查：ComfyUI、各 provider 的金鑰與本機伺服器、出圖預設、字型。

    presets／default_preset 跟著「這一章的 profile」（project.yaml 的 comfy_profile →
    config.json 的 default_profile）；沒有 comfy.profiles 的舊設定才用頂層的 presets。
    專案路徑壞掉時當成沒開專案（設定頁與環境檢查不該因此打不開）。
    """
    cfg = config()
    comfy_cfg = cfg.get("comfy") or {}
    stats = gpu.comfy_stats(comfy_cfg.get("url") or "http://127.0.0.1:8188")
    stages = {}
    for stage in ("adapt", "script", "storyboard", "bible"):
        prov = gpu.stage_provider(cfg, stage)
        stages[stage] = prov.get("id") if prov else ""
    qa_prov, _why = vision.provider(cfg)            # 看圖校對：只認明確指定的（V6b）
    stages["qa"] = qa_prov.get("id") if qa_prov else ""
    providers = []
    for prov in cfg.get("providers") or []:
        if not isinstance(prov, dict):
            continue
        local = gpu.is_local(prov)
        providers.append({"id": prov.get("id"), "name": prov.get("name") or prov.get("id"), "model": prov.get("model") or "",
                          "local": local, "needs_key": bool(prov.get("key_env")) and not local,
                          "has_key": bool(llm.api_key(prov)) if prov.get("key_env") else True,
                          "key_env": prov.get("key_env") or "",
                          "running": gpu.llm_running(prov, 1.0) if local else None})
    prof = _chapter_profile(cfg, _maybe_project(project))
    if str(profile or "").strip():                 # 介面換 profile 時，presets 也要跟著換
        try:
            prof = comfy.resolve_profile(cfg, name=profile)
        except comfy.ComfyError as error:
            raise ApiError(400, str(error), "bad_profile")
    table, default = _presets(cfg, prof)
    comfy_block = {"url": comfy_cfg.get("url", ""), "ok": stats is not None, "vram": gpu.vram_summary(stats),
                   "profiles": _profile_info(cfg), "default_profile": _default_profile(cfg),
                   "profile": (prof or {}).get("name", ""), "kind": (prof or {}).get("kind", ""),
                   "unet": ((prof or {}).get("models") or {}).get("unet", "")}
    return {"config_path": cfg.get("_path", ""), "comfy": comfy_block,
            "providers": providers, "stages": stages, "presets": table, "default_preset": default}


def _maybe_project(path):
    """沒開專案、或路徑壞掉就回 None（當成使用 config.json 的 default_profile）。"""
    if not str(path or "").strip():
        return None
    try:
        return open_project(path)
    except ApiError:
        return None


def _chapter_profile(cfg, proj):
    """這一章要用哪一組 profile；設定壞掉回 None（呼叫端退回舊的頂層 presets）。"""
    try:
        return comfy.resolve_profile(cfg, project_config=(proj.config if proj is not None else None))
    except comfy.ComfyError:
        return None


def _profile_info(cfg):
    """出圖 profile 清單（含 kind 與 unet 檔名）：[{"name","kind","unet"}]。

    沒有 comfy.profiles 的舊設定也回一組 moss，介面不用分兩種情況。
    """
    try:
        names = list(comfy.profile_table(cfg)) or [comfy.LEGACY_PROFILE]
    except comfy.ComfyError:
        return []
    rows = []
    for name in names:
        try:
            prof = comfy.resolve_profile(cfg, name=name)
        except comfy.ComfyError:
            rows.append({"name": name, "kind": "", "unet": ""})
            continue
        rows.append({"name": name, "kind": prof["kind"], "unet": (prof.get("models") or {}).get("unet", "")})
    return rows


def _presets(cfg, profile=None):
    """出圖預設的清單與預設名稱（來自 profile，N4）；設定壞掉時退回舊的頂層 presets，讓介面還開得起來。"""
    try:
        prof = profile if profile is not None else comfy.resolve_profile(cfg)
        table = list(prof["presets"])
        return table, prof["default_preset"] or (table[0] if table else "")
    except comfy.ComfyError:
        comfy_cfg = cfg.get("comfy") or {}
        table = [k for k in (comfy_cfg.get("presets") or {}) if not k.startswith("_")]
        return table, comfy_cfg.get("default_preset") or (table[0] if table else "")


def _profile_names(cfg):
    try:
        return list(comfy.profile_table(cfg))
    except comfy.ComfyError:
        return []


def _default_profile(cfg):
    try:
        return comfy.default_profile_name(cfg)
    except comfy.ComfyError:
        return ""


def _project_profile(cfg, proj):
    """這一章要用哪一組 profile（project.yaml 的 comfy_profile → config.json 的 default_profile）。"""
    try:
        return comfy.resolve_profile(cfg, project_config=proj.config)
    except comfy.ComfyError as error:
        raise ApiError(400, str(error), "bad_profile")


# ---- 圖片 ------------------------------------------------------------------------

def _image_path(proj, rel):
    rel = str(rel or "").replace("\\", "/").strip("/")
    parts = rel.split("/")
    if not rel or parts[0] not in IMAGE_DIRS or ".." in parts:
        raise ApiError(400, "只能讀專案的 renders/、pages/、build/、translate/ 裡的圖", "bad_path")
    path = (proj.root / rel).resolve()
    if proj.root not in path.parents or path.suffix.lower() not in IMAGE_EXT:
        raise ApiError(400, "只能讀專案裡的 PNG／JPEG", "bad_path")
    if not path.is_file():
        raise ApiError(404, "找不到圖：%s" % rel, "not_found")
    return path


@router.get("/api/image")
def image(project: str = "", path: str = "", w: int = 0):
    """專案裡的圖；w > 0 時回傳寬 w 的 JPEG 縮圖（記憶體快取，原圖改了就重做）。"""
    proj = _open(project)
    src = _image_path(proj, path)
    if w <= 0:
        return FileResponse(src, headers={"Cache-Control": "no-cache"})
    w = max(64, min(int(w), 1600))
    key = (str(src), src.stat().st_mtime_ns, w)
    with _LOCK:
        data = _THUMBS.get(key)
        if data is not None:
            _THUMBS.move_to_end(key)
    if data is None:
        try:
            with Image.open(src) as img:
                img.draft("RGB", (w, w * 4))
                img = img.convert("RGB")
                img.thumbnail((w, w * 4), Image.LANCZOS)
                buffer = BytesIO()
                img.save(buffer, format="JPEG", quality=85)
                data = buffer.getvalue()
        except OSError as error:
            raise ApiError(400, "讀不了圖 %s（%s）" % (src.name, error), "bad_image")
        with _LOCK:
            _THUMBS[key] = data
            while len(_THUMBS) > _THUMBS_MAX:
                _THUMBS.popitem(last=False)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# ---- 原著 ------------------------------------------------------------------------

@router.get("/api/chapter/source")
def source_get(project: str = "", chapter_no: int = Query(1, alias="chapter")):
    proj, n = _open(project), chapter(chapter_no)
    with guard():
        data = workspace.read_source(proj, n)
    data["chars"] = len(workspace.source_body(data["text"]))
    data["tokens"] = llm.estimate_tokens(workspace.source_body(data["text"]))
    return data


@router.post("/api/chapter/source")
def source_save(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("save_failed"):
        if body.get("path"):
            path = workspace.import_source_file(proj, n, body["path"])
        else:
            path = workspace.save_source(proj, n, body.get("text"))
    return {"path": str(path)}


# ---- 切對話（N3／步驟 3）--------------------------------------------------------

@router.get("/api/chapter/scenes")
def scenes_get(project: str = "", chapter_no: int = Query(1, alias="chapter")):
    """scenes/chNNN.json 與忠實度報告（build/adapt/chNNN_scenes_fidelity.md）。沒有就是 scenes: null。"""
    proj, n = _open(project), chapter(chapter_no)
    with guard():
        doc = proj.load_scenes(n)
        path = proj.scenes_path(n)
    report = proj.root / "build" / "adapt" / ("ch%03d_scenes_fidelity.md" % n)
    text = report.read_text(encoding="utf-8") if report.is_file() else ""
    return {"path": str(path), "scenes": doc, "fidelity": text, "exists": doc is not None}


@router.post("/api/chapter/scenes")
def scenes_save(body: dict = Body(...)):
    """人改過的切對話：validate 有錯就擋；寫回 canonical 的 scenes/chNNN.json 並重算忠實度報告。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("save_failed"):
        path, issues = workspace.save_scenes(proj, n, body.get("scenes"))
        doc = proj.load_scenes(n)
    return {"path": str(path), "scenes": doc, "issues": issues}


# ---- 規劃 ------------------------------------------------------------------------

@router.get("/api/chapter/plan")
def plan_get(project: str = "", chapter_no: int = Query(1, alias="chapter")):
    proj, n = _open(project), chapter(chapter_no)
    with guard():
        data = workspace.read_plan(proj, n)
    data["templates"] = {k: {"name": t.get("name", k), "panels": len(t["panels"])} for k, t in proj.pages()["templates"].items()}
    return data


@router.post("/api/chapter/plan")
def plan_save(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("save_failed"):
        path, issues = workspace.save_plan(proj, n, body.get("plan"))
    return {"path": str(path), "issues": issues}


# ---- 劇本 ------------------------------------------------------------------------

@router.get("/api/chapter/script")
def script_get(project: str = "", chapter_no: int = Query(1, alias="chapter")):
    proj, n = _open(project), chapter(chapter_no)
    with guard():
        return workspace.read_script(proj, n)


@router.post("/api/chapter/script")
def script_save(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("save_failed"):
        path, issues = workspace.save_script(proj, n, body.get("text"))
    return {"path": str(path), "issues": issues}


def storyboard_to_script_md(chapter_no: int, board: dict) -> str:
    """純程式從 storyboard JSON 反推符合 script.py 規範的漫畫劇本 Markdown（免 LLM）。"""
    shot_zh = {
        "extreme_wide": "大遠景",
        "wide": "遠景",
        "full": "全身",
        "medium": "中景",
        "close": "近景",
        "extreme_close": "特寫",
    }
    angle_zh = {
        "eye": "平視",
        "high": "俯視",
        "low": "仰視",
        "bird": "鳥瞰",
        "dutch": "斜角",
        "over_shoulder": "過肩",
    }
    lines: list[str] = []
    pages = (board or {}).get("pages") or []
    for pg in pages:
        pno = pg.get("page") or 1
        tpl = str(pg.get("template") or "").strip()
        head = f"## 第 {pno} 頁" + (f"（模板 {tpl}）" if tpl else "")
        if lines:
            lines.append("")
        lines.append(head)
        for panel in (pg.get("panels") or []):
            slot = panel.get("slot") or 1
            shot_raw = str(panel.get("shot") or "medium").strip()
            angle_raw = str(panel.get("angle") or "eye").strip()
            words = [shot_zh.get(shot_raw, "中景")]
            if angle_raw in angle_zh:
                words.append(angle_zh[angle_raw])
            desc = str(panel.get("note") or panel.get("scene") or "畫面").replace("\n", " ").strip()
            lines.append("")
            lines.append(f"**{slot} 格**｜{'、'.join(words)}｜{desc}")
            for b in (panel.get("bubbles") or []):
                kind = str(b.get("kind") or "speech").strip()
                speaker = str(b.get("speaker") or "").strip() or "角色"
                txt = str(b.get("text") or "").replace("\n", " ").strip()
                if not txt:
                    continue
                if kind == "narration":
                    lines.append(f"- 旁白：{txt}")
                elif kind == "thought":
                    lines.append(f"- {speaker}（心聲）：{txt}")
                elif kind == "shout":
                    lines.append(f"- {speaker}（喊）：{txt}")
                elif kind == "whisper":
                    lines.append(f"- {speaker}（小聲）：{txt}")
                else:
                    lines.append(f"- {speaker}：{txt}")
            for s in (panel.get("sfx") or []):
                stxt = str(s.get("text") or "").strip()
                if stxt:
                    lines.append(f"- 狀聲詞：{stxt}")
    return "\n".join(lines).strip() + "\n"


@router.post("/api/chapter/script/from-storyboard")
def script_from_storyboard(body: dict = Body(...)):
    """從現有分鏡 JSON 純程式反推劇本底稿（不呼叫 LLM）。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("script_reverse_failed"):
        sb_data = workspace.read_storyboard(proj, n)
        board = sb_data.get("storyboard") if isinstance(sb_data, dict) else None
        if not board or not (board.get("pages") or []):
            raise ApiError(400, "這一章還沒有分鏡，無法反推劇本", "no_storyboard")
        md_text = storyboard_to_script_md(n, board)
        path, issues = workspace.save_script(proj, n, md_text)
    return {"ok": True, "path": str(path), "pages": len(board.get("pages") or []), "issues": issues}


# ---- 分鏡版型庫（1.19.0）--------------------------------------------------------

@router.get("/api/layouts")
def layouts(project: str = ""):
    """「分鏡版型」頁：內建＋專案自訂的模板、頁面比例、各模板用在哪幾頁。"""
    proj = _open(project)
    with guard():
        return workspace.layout_library(proj)


@router.post("/api/layouts/check")
def layouts_check(body: dict = Body(...)):
    """只檢查不存檔：貼上或匯入的 JSON → 模板列（給預覽）、提醒、和誰同名。"""
    proj = body_project(body)
    with guard("bad_layout"):
        return workspace.check_custom_templates(proj, body.get("text"))


@router.post("/api/layouts/save")
def layouts_save(body: dict = Body(...)):
    """存進專案的版型檔（第一次會建立 layouts/custom.json 並在 project.yaml 加 layout）。"""
    proj = body_project(body)
    with guard("save_failed"):
        out = workspace.save_custom_templates(proj, body.get("text"), overwrite_builtin=bool(body.get("overwrite_builtin")))
        out["library"] = workspace.layout_library(proj)
        return out


@router.post("/api/layouts/delete")
def layouts_delete(body: dict = Body(...)):
    """刪掉專案自訂模板（還有分鏡在用的不刪）。"""
    proj = body_project(body)
    with guard("delete_failed"):
        out = workspace.delete_custom_templates(proj, body.get("keys"))
        out["library"] = workspace.layout_library(proj)
        return out


# ---- 分鏡 ------------------------------------------------------------------------

def _project_candidates(proj):
    """project.yaml 的 candidates（每格候選張數）：沒寫或寫壞＝1，超過上限夾到 1–12。"""
    from .tasks import RENDER_MAX_CANDIDATES
    try:
        value = int(proj.config.get("candidates") or 1)
    except (TypeError, ValueError):
        value = 1
    return max(1, min(value, RENDER_MAX_CANDIDATES))


def _vocab(proj):
    """分鏡編輯器要的選單：角色（含服裝）、地點、模板、鏡頭、角度、對話框種類。"""
    from modules.t2c import look as t2c_look
    from modules.t2c.compile import ANGLE, BUBBLE_KINDS, SHOT
    pages_data = proj.pages()
    info = proj.layout_info()
    from_project = set(info.get("templates") or [])
    outfit_states = t2c_look.load_outfit_states(proj.config.get("outfit_states_file"), proj.root)
    return {
        "characters": [{"id": cid, "name": c.get("name", cid), "outfits": list((c.get("outfits") or {"default": ""}).keys())}
                       for cid, c in proj.characters.items()],
        "outfit_states": [{"id": k, "label": v.get("label", k), "outfit_mode": v.get("outfit_mode", "keep")}
                          for k, v in outfit_states.items()],
        "locations": [{"id": lid, "name": c.get("name", lid)} for lid, c in proj.locations.items()],
        "templates": {k: {"name": t.get("name", k), "panels": t["panels"], "shapes": t.get("shapes"),
                          "bleed": t.get("bleed"), "layers": t.get("layers"),
                          "mood": t.get("mood", ""),
                          "turn": t.get("turn", ""), "source": "project" if k in from_project else "builtin"}
                      for k, t in pages_data["templates"].items()},
        "layout": info,
        "page": {k: pages_data["page"][k] for k in ("width_mm", "height_mm")},
        "shots": list(SHOT), "angles": list(ANGLE),
        "bubble_kinds": ["speech", "thought", "shout", "whisper", "radio", "narration"] if BUBBLE_KINDS else [],
    }


@router.get("/api/chapter/storyboard")
def storyboard_get(project: str = "", chapter_no: int = Query(1, alias="chapter")):
    proj, n = _open(project), chapter(chapter_no)
    with guard():
        data = workspace.read_storyboard(proj, n)
    data["vocab"] = _vocab(proj)
    return data


@router.post("/api/chapter/storyboard")
def storyboard_save(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("save_failed"):
        path, board, issues = workspace.save_storyboard(proj, n, body.get("storyboard"))
    return {"path": str(path), "storyboard": board, "issues": issues}


def _detect_text_lang(text: str) -> str:
    import re as _re

    s = str(text or "")
    if _re.search(r"[\u3040-\u309f\u30a0-\u30ff]", s):
        return "ja"
    if _re.search(r"[\u4e00-\u9fff]", s):
        return "zh-TW"
    return "en"


def _collect_board_langs(board: dict) -> list[str]:
    found: set[str] = set()
    cur = str((board or {}).get("lang") or "").strip()
    if cur:
        found.add(cur)
    for pg in (board or {}).get("pages") or []:
        for panel in (pg.get("panels") or []):
            for b in (panel.get("bubbles") or []):
                i18n = b.get("i18n")
                if isinstance(i18n, dict):
                    found.update(str(k) for k in i18n.keys() if k)
            for s in (panel.get("sfx") or []):
                i18n = s.get("i18n")
                if isinstance(i18n, dict):
                    found.update(str(k) for k in i18n.keys() if k)
    return sorted(found)


@router.post("/api/chapter/storyboard/switch-lang")
def storyboard_switch_lang(body: dict = Body(...)):
    """在已保留的 i18n 語言之間即時切換分鏡台詞（不呼叫 LLM）。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    target = str(body.get("lang") or "").strip()
    if not target:
        raise ApiError(400, "請指定目標語言", "bad_lang")
    with guard("switch_lang_failed"):
        sb_data = workspace.read_storyboard(proj, n)
        board = sb_data.get("storyboard") if isinstance(sb_data, dict) else None
        if not board:
            raise ApiError(400, "這一章還沒有分鏡", "no_storyboard")
        switched = 0
        for pg in (board.get("pages") or []):
            for panel in (pg.get("panels") or []):
                for key in ("bubbles", "sfx"):
                    for item in (panel.get(key) or []):
                        i18n = item.get("i18n")
                        if isinstance(i18n, dict) and target in i18n and str(i18n[target]).strip():
                            item["text"] = str(i18n[target])
                            switched += 1
        board["lang"] = target
        workspace.save_storyboard(proj, n, board)
    return {"ok": True, "lang": target, "switched": switched, "langs": _collect_board_langs(board)}


_TRANSLATE_LANG_NAMES = {
    "zh-TW": "繁體中文（台灣慣用漫畫對白語氣）",
    "ja": "自然日文漫畫對白",
    "en": "natural English comic dialogue",
}


def _storyboard_translate_task(job, root, n, target, include_sfx, force):
    """背景批次翻譯分鏡台詞，回報每批進度並保留原文於 i18n 欄位。"""
    from fekit import JobError, JobStopped
    from modules.t2c import llm as t2c_llm

    proj = _open(root)
    sb_data = workspace.read_storyboard(proj, n)
    board = sb_data.get("storyboard") if isinstance(sb_data, dict) else None
    if not board:
        raise JobError("這一章還沒有分鏡")

    cfg = config()
    prov = t2c_llm.find_provider(cfg, stage="storyboard")

    targets: list[tuple[dict, str]] = []
    total_items = 0
    keys = ("bubbles", "sfx") if include_sfx else ("bubbles",)
    for pg in (board.get("pages") or []):
        for panel in (pg.get("panels") or []):
            for key in keys:
                for item in (panel.get(key) or []):
                    txt = str(item.get("text") or "").strip()
                    if not txt:
                        continue
                    total_items += 1
                    i18n = item.get("i18n")
                    if not isinstance(i18n, dict):
                        i18n = {}
                        item["i18n"] = i18n
                    # 先備份原文，確保切換回原語言不會遺失
                    if not i18n:
                        orig_lang = str(board.get("lang") or "").strip() or _detect_text_lang(txt)
                        i18n[orig_lang] = txt
                    if force or target not in i18n or not str(i18n.get(target) or "").strip():
                        src_text = next((str(v) for k, v in i18n.items() if k != target and str(v).strip()), txt)
                        targets.append((item, src_text))

    translated = 0
    batch_size = 25
    total_batches = (len(targets) + batch_size - 1) // batch_size if targets else 0
    job.say(f"準備翻譯 {len(targets)} / {total_items} 句 → {target}（使用分鏡階段 LLM：{prov.get('name') or prov.get('id') or '預設'}）")
    job.set(phase="running", progress=(0, max(1, total_batches)))

    for b_idx in range(total_batches):
        job.checkpoint()
        if job.stopping:
            raise JobStopped()
        start = b_idx * batch_size
        batch = targets[start : start + batch_size]
        job.set(phase="running", progress=(b_idx, total_batches), note=f"翻譯批次 {b_idx + 1}/{total_batches}（{len(batch)} 句）")
        payload = [{"i": idx, "text": src} for idx, (_it, src) in enumerate(batch)]
        sys_msg = (
            "你是專業漫畫翻譯。請將輸入 JSON 陣列中的每一句翻譯成"
            f"{_TRANSLATE_LANG_NAMES[target]}，保持口語自然、簡潔適合氣泡排版，保留標點與換行語氣。"
            "只回傳 JSON 物件：{\"items\": [{\"i\": 0, \"text\": \"翻譯結果\"}, ...]}。"
        )
        data, _reply = t2c_llm.chat_json(
            prov,
            [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            should_stop=lambda: job.stopping,
        )
        batch_ok = 0
        out_items = data.get("items") if isinstance(data, dict) else None
        if isinstance(out_items, list):
            by_idx = {int(x["i"]): str(x["text"]).strip() for x in out_items if isinstance(x, dict) and "i" in x and "text" in x}
            for idx, (item, _src) in enumerate(batch):
                if idx in by_idx and by_idx[idx]:
                    item["i18n"][target] = by_idx[idx]
                    item["text"] = by_idx[idx]
                    translated += 1
                    batch_ok += 1
        job.say(f"✓ 批次 {b_idx + 1}/{total_batches} 完成（{batch_ok}/{len(batch)} 句）")
        job.set(progress=(b_idx + 1, total_batches))

    # 將已存在的翻譯一併套用到當前 text
    for pg in (board.get("pages") or []):
        for panel in (pg.get("panels") or []):
            for key in keys:
                for item in (panel.get(key) or []):
                    i18n = item.get("i18n")
                    if isinstance(i18n, dict) and target in i18n and str(i18n[target]).strip():
                        item["text"] = str(i18n[target])

    board["lang"] = target
    workspace.save_storyboard(proj, n, board)
    return {
        "text": f"翻譯完成：{translated} / {total_items} 句（目前語言：{target}）",
        "refresh": ["storyboard"],
        "project": str(proj.root),
        "chapter": n,
        "lang": target,
        "langs": _collect_board_langs(board),
        "translated": translated,
        "total": total_items,
    }


@router.post("/api/chapter/storyboard/translate")
def storyboard_translate(body: dict = Body(...)):
    """啟動背景任務批次翻譯分鏡台詞，右側任務面板可即時檢視進度。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    target = str(body.get("target_lang") or "zh-TW").strip()
    include_sfx = bool(body.get("include_sfx", False))
    force = bool(body.get("force", False))
    if target not in _TRANSLATE_LANG_NAMES:
        raise ApiError(400, "不支援的目標語言：%s" % target, "bad_lang")
    return runner.start(
        _storyboard_translate_task,
        str(proj.root),
        n,
        target,
        include_sfx,
        force,
        kind="storyboard_translate",
        title=f"第 {n} 章分鏡翻譯（{target}）",
    ).summary()


@router.post("/api/chapter/character/remap")
def character_remap(body: dict = Body(...)):
    """「對應到既有卡片」：只動這一章（D10）；remember_alias 時順便記進卡片的別名（D11）。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("bad_character"):
        return workspace.remap_character(proj, n, body.get("from"), body.get("to"),
                                         remember_alias=body.get("remember_alias") is True)


@router.post("/api/chapter/character/extra")
def character_extra(body: dict = Body(...)):
    """「標為臨時角色」：分鏡寫 extra: true（D9），這一格就能出圖與選圖，不佔聖經的位置。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("bad_character"):
        return workspace.mark_extra(proj, n, body.get("from"))


@router.post("/api/chapter/character/drop")
def character_drop(body: dict = Body(...)):
    """「從這一格移除」：拿掉 characters[]，他說的對話框改成旁白。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("bad_character"):
        return workspace.drop_character(proj, n, body.get("from"))


@router.post("/api/chapter/prompt")
def panel_prompt(body: dict = Body(...)):
    """編譯一格（可以是還沒存的分鏡），回傳送給 MOSS 的 layout 與生圖尺寸。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("compile_failed"):
        job = workspace.compile_one(proj, n, str(body.get("panel") or ""), body.get("storyboard"))
    return {"id": job["id"], "width": job["width"], "height": job["height"], "layout": job["layout"],
            "negative": job["negative"], "seeds": job["seeds"], "rect_px": job["rect_px"]}


# ---- 出圖與選圖 --------------------------------------------------------------------

@router.get("/api/chapter/panels")
def panels(project: str = "", chapter_no: int = Query(1, alias="chapter"), profile: str = ""):
    """出圖分頁的資料。profile 指定時，presets／default_preset 換成那一組的（介面臨時換 profile 用），
    project_profile 仍然是這一章的預設（project.yaml 的 comfy_profile → config.json 的 default_profile）。

    每一格多兩個欄位（步驟 2）：explore 是這一格用到、但還沒有卡片的角色 id；stale 是這一格在過期清單裡。
    探索用的格照樣可以選圖（P4，D30）；選圖紀錄 pick 的 explore 是選圖時還沒有卡片的角色。
    stale_reasons：過期的理由（給格子上的提示用，P4 的「角色○○補上卡片了」也在這裡）。"""
    proj, n = _open(project), chapter(chapter_no)
    with guard():
        data = workspace.panels_status(proj, n)
        jobs = render.chapter_jobs(proj, n)
        stale_rows = {row["id"]: row for row in stale.chapter(proj, n, jobs=jobs, profile=project_profile(proj))}
        stale_ids = set(stale_rows)
    explore = {job["id"]: list(job.get("explore") or []) for job in jobs}
    unresolved = {job["id"]: list(job.get("unresolved") or []) for job in jobs}
    edited = {job["id"]: sorted(job.get("prompt_edit") or {}) for job in jobs}
    checks = {job["id"]: _precheck(job) for job in jobs}
    data["panels"] = [dict(row, explore=explore.get(row["id"], []),
                           unresolved=unresolved.get(row["id"], []), stale=row["id"] in stale_ids,
                           stale_reasons=[r["message"] for r in stale_rows[row["id"]]["reasons"]] if row["id"] in stale_ids else [],
                           prompt_edit=edited.get(row["id"], []),       # 1.23.0：這一格手動改了哪幾項提示詞
                           precheck=checks.get(row["id"], {"errors": 0, "warns": 0}))
                      for row in data["panels"]]
    cfg = config()
    vision.attach_scores(proj, n, data, cfg)               # V6b：每個候選帶 qa（沒校對過是 null）
    chapter_profile = _project_profile(cfg, proj)
    viewed = chapter_profile
    if str(profile or "").strip():
        try:
            viewed = comfy.resolve_profile(cfg, name=profile)
        except comfy.ComfyError as error:
            raise ApiError(400, str(error), "bad_profile")
    data["presets"], data["default_preset"] = _presets(cfg, viewed)
    data["profiles"] = _profile_names(cfg) or [viewed["name"]]
    data["candidates"] = _project_candidates(proj)          # 出圖頁「候選張數」欄位的提示值（project.yaml）
    data["default_profile"] = _default_profile(cfg)
    data["project_profile"] = chapter_profile["name"]
    data["profile"] = viewed["name"]
    data["kind"] = viewed["kind"]
    data["profile_info"] = _profile_info(cfg)
    data["renders"] = "renders/%s" % compose.chapter_name(n)
    return data


# ---- 這一格的提示詞（1.23.0）：出圖分頁看得到、改得了送給 ComfyUI 的正向／負向提示詞 ----------------

def _viewed_profile(cfg, proj, profile):
    if str(profile or "").strip():
        try:
            return comfy.resolve_profile(cfg, name=profile)
        except comfy.ComfyError as error:
            raise ApiError(400, str(error), "bad_profile")
    return _project_profile(cfg, proj)


def _precheck(job):
    """出圖前預檢的件數（給卡片上的徽章）：MOSS Layout JSON 的 error／warn ＋ 編譯期警告（黑白溢色詞等）。"""
    issues = job.get("validation") or []
    return {"errors": len([i for i in issues if i["level"] == "error"]),
            "warns": len([i for i in issues if i["level"] == "warn"]) + len(job.get("warnings") or [])}


def _prompt_payload(proj, n, panel_id, profile=""):
    with guard():
        jobs = render.chapter_jobs(proj, n, panel=panel_id)
    job = jobs[0]
    viewed = _viewed_profile(config(), proj, profile)
    t2c_compile.apply_format(job, viewed)              # P3：顯示的就是這個 profile 實際會收到的格式
    edit = dict(job.get("prompt_edit") or {})
    warnings = []
    if edit.get("replace") and job["format"] == "moss":
        try:
            json.loads(edit["replace"])
        except ValueError:
            warnings.append("MOSS-Image 吃的是 JSON（summary、items）；整段取代的內容不是 JSON，模型可能讀不懂角色框")
    if edit.get("replace"):
        warnings.append("整段取代後，這一格不會跟著視覺聖經、分鏡的修改而變；要恢復自動產生，清掉「整段取代」")
    return {
        "panel": job["id"], "page": job["page"], "slot": job["slot"],
        "profile": viewed["name"], "kind": viewed["kind"], "format": job["format"],
        "positive": job["prompt"], "negative": t2c_compile.final_negative(job, viewed),
        "auto_positive": job["auto_prompt"], "auto_negative": t2c_compile.final_negative(dict(job, prompt_edit={}), viewed),
        "edit": {key: edit.get(key, "") for key in t2c_compile.PROMPT_EDIT_KEYS},
        "width": job["width"], "height": job["height"], "seeds": job["seeds"], "warnings": warnings + list(job.get("warnings") or []),
        # 送出前預檢（error 會擋下出圖，warn 只提醒）；只有 MOSS 格式才是 Layout JSON
        "validation": t2c_compile.validate_moss_doc(job["prompt"], job["width"], job["height"]) if job["format"] == "moss" else [],
    }


@router.get("/api/chapter/panel_prompt")
def panel_prompt(project: str = "", chapter_no: int = Query(1, alias="chapter"), panel: str = "", profile: str = ""):
    """這一格實際會送出的正向／負向提示詞（依 profile），以及自動產生的版本與手動改的內容。"""
    proj, n = _open(project), chapter(chapter_no)
    if not str(panel or "").strip():
        raise ApiError(400, "要指定格（panel）", "bad_request")
    return _prompt_payload(proj, n, str(panel).strip(), profile)


@router.post("/api/chapter/panel_prompt")
def panel_prompt_save(body: dict = Body(...)):
    """存這一格的提示詞修改（寫進分鏡那一格的 prompt 欄位；全部清空就拿掉欄位）。存完回傳新的提示詞。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    panel_id = str(body.get("panel") or "").strip()
    edit = body.get("edit")
    if not panel_id:
        raise ApiError(400, "要指定格（panel）", "bad_request")
    if not isinstance(edit, dict):
        raise ApiError(400, "edit 要是物件（add、negative_add、replace、negative_replace）", "bad_request")
    try:
        clean = t2c_compile.prompt_edit({"prompt": edit})
    except KeyError as error:
        raise ApiError(400, error.args[0], "bad_prompt")
    with guard("save_failed"):
        board = proj.load_storyboard(n)
        target = None
        for page in board.get("pages") or []:
            for item in page.get("panels") or []:
                pid = item.get("id") or "p%03d_k%s" % (int(page.get("page") or 0), item.get("slot"))
                if pid == panel_id:
                    target = item
        if target is None:
            raise ApiError(404, "分鏡裡沒有格「%s」" % panel_id, "no_panel")
        if clean:
            target["prompt"] = clean
        else:
            target.pop("prompt", None)
        workspace.save_storyboard(proj, n, board)
    return _prompt_payload(proj, n, panel_id, str(body.get("profile") or ""))


@router.post("/api/chapter/pick")
def pick(body: dict = Body(...)):
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("pick_failed"):
        entry = workspace.set_pick(proj, n, str(body.get("panel") or ""), image=body.get("image"), focus=body.get("focus"),
                                   zoom=body.get("zoom"), fit_bg=body.get("fit_bg"), clear=bool(body.get("clear")))
    return {"pick": entry}


@router.post("/api/chapter/renders/delete")
def delete_renders(body: dict = Body(...)):
    """刪除一章未選中的候選圖。"""
    proj, n = body_project(body), chapter(body.get("chapter"))
    with guard("delete_failed"):
        return workspace.delete_renders(proj, n, body.get("names"))


@router.get("/api/chapter/crop.jpg")
def crop_preview(project: str = "", chapter_no: int = Query(1, alias="chapter"), panel: str = "", image: str = "", fx: float = 0.5, fy: float = 0.5,
                 zoom: float = 1.0, fit_bg: str = "white", w: int = 480):
    """一格裁切後的樣子（調焦點、放大、留白背景時預覽；不寫檔）。"""
    proj, n = _open(project), chapter(chapter_no)
    with guard("crop_failed"):
        job = workspace.compile_one(proj, n, panel)
        entry = compose.check_pick(panel, {"image": image, "focus": [fx, fy], "zoom": zoom, "fit_bg": fit_bg})
    src = _image_path(proj, "renders/%s/%s" % (compose.chapter_name(n), entry["image"]))
    rect = job["rect_px"]
    cell = (rect[2] - rect[0], rect[3] - rect[1])
    w = max(64, min(int(w), 1200))
    size = (w, max(1, round(w * cell[1] / cell[0])))
    with Image.open(src) as img:
        tile = compose.crop_cover(img.convert("L"), size, entry["focus"], entry["zoom"], fit_bg=entry.get("fit_bg", "white"))
    buffer = BytesIO()
    tile.save(buffer, format="JPEG", quality=85)
    return Response(buffer.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/api/chapter/pages")
def pages(project: str = "", chapter_no: int = Query(1, alias="chapter")):
    """頁面分頁：每頁的模板、格數、已輸出的 PNG。
    explore（P4）：這一頁用的是沒有卡片的角色的格 [{"id", "slot", "explore", "picked"}]（分鏡編不過就是空的）。
    沒有 T2C 分鏡但有「漫畫翻譯與嵌字」的定稿成品頁時走成品直通（mode="final"，第 1 章＝整本）。"""
    proj, n = _open(project), chapter(chapter_no)
    if c2t_final.mode_for(proj, n):
        rows = [{"page": r["page"], "template": None, "panels": 0, "explore": [],
                 "png": r["png"], "mtime": r["mtime"]} for r in c2t_final.pages(proj.root)]
        return {"mode": "final", "pages": rows, "size": c2t_final.page_size(proj.root),
                "layout": None, "export": _export_status(proj, n)}
    with guard():
        board = proj.load_storyboard(n)
    try:
        explore_rows = stale.explore_panels(proj, n)
    except t2c_compile.CompileError:
        explore_rows = []
    out_dir = compose.pages_dir(proj, n)
    rows = []
    for page in board.get("pages") or []:
        png = out_dir / ("p%03d.png" % int(page["page"]))
        mine = [{k: row[k] for k in ("id", "slot", "explore", "picked")} for row in explore_rows if row["page"] == int(page["page"])]
        rows.append({"page": int(page["page"]), "template": page.get("template"), "panels": len(page.get("panels") or []),
                     "explore": mine,
                     "png": "pages/%s/%s" % (compose.chapter_name(n), png.name) if png.is_file() else "",
                     "mtime": png.stat().st_mtime if png.is_file() else 0})
    size = layout.page_size(proj.pages()["page"])
    return {"pages": rows, "size": list(size), "layout": proj.layout_info(), "export": _export_status(proj, n)}


def _export_status(proj, n):
    """能不能下載 PDF／CBZ：走交付前 QA 閘門（頁面 PNG、嵌字溢出／壓臉／裁切／閱讀順序）。
    定稿成品直通時改走成品頁的檢查（缺成品頁才擋）。"""
    if c2t_final.mode_for(proj, n):
        gate = c2t_final.qa(proj.root)
        return {"ready": bool(gate["ready"]), "message": "定稿成品頁還沒有齊，請到「漫畫翻譯與嵌字」重新嵌字。", "warnings": [], "blockers": gate["blockers"]}
    try:
        gate = export.qa_gate(proj, n)
    except export.ExportError as error:
        return {"ready": False, "message": str(error), "warnings": [], "blockers": []}
    return {"ready": bool(gate["ready"]), "message": "", "warnings": gate["warnings"], "blockers": gate["blockers"]}


@router.get("/api/chapter/export")
def export_download(project: str = "", chapter_no: int = Query(1, alias="chapter"), format: str = "pdf", page: int = 0,
                    quality: int = 0, lossless: bool = False, single: bool = False, override: bool = False):
    """下載整章（或 page 這一頁）的 PDF／CBZ（右翻）。同時存一份在專案的 out/。

    交付前 QA 未通過時會拒絕；override=true 可跳過嵌字排版阻擋（缺頁 PNG 仍一律擋）。"""
    proj, n = _open(project), chapter(chapter_no)
    with guard("export_failed"):
        quality = None if lossless else (quality or export.DEFAULT_QUALITY)
        if c2t_final.mode_for(proj, n):
            path, _ = c2t_final.export_book(proj.root, format, page=page or None, single=single,
                                            override=bool(override), quality=quality)
        else:
            path, _ = export.export_chapter(proj, n, format, page=page or None, spread=not single,
                                            quality=quality, override=bool(override))
    media = {
        ".pdf": "application/pdf",
        ".cbz": "application/vnd.comicbook+zip",
        ".zip": "application/zip",
        ".psd": "image/vnd.adobe.photoshop",
    }.get(path.suffix, "application/octet-stream")
    return FileResponse(path, media_type=media, filename=path.name, headers={"Cache-Control": "no-store"})


@router.get("/api/chapter/export-file")
def export_download_existing(project: str = "", file: str = ""):
    """下載已由背景任務產出在 <專案>/out/ 裡的輸出檔（例如分層 PSD 或 PSD ZIP）。"""
    proj = _open(project)
    name = Path(str(file or "")).name
    if not name or name != file or name.startswith(".") or "\\" in file or "/" in file:   # 反斜線在 POSIX 不算分隔字元，要明擋
        raise ApiError(400, "檔名無效", "bad_file")
    path = proj.root / "out" / name
    if not path.is_file():
        raise ApiError(404, "找不到輸出檔：%s" % name, "not_found")
    media = {
        ".pdf": "application/pdf",
        ".cbz": "application/vnd.comicbook+zip",
        ".zip": "application/zip",
        ".psd": "image/vnd.adobe.photoshop",
    }.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media, filename=path.name, headers={"Cache-Control": "no-store"})
