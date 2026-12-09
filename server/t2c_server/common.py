"""t2c_server 共用橋接層：把原版 text2comics 的 server routers 接到 Comic Studio 統一底座。

- 共用 Comic Studio 的 config.json 與 Windows 認證管理員（studio.config）
- 共用 Comic Studio 的右側任務佇列（server.common.runner）
- 支援直接開啟 comic.json 專案資料夾（自動確保相容 project.yaml 與 source/ 章節同步）
"""
from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path

import yaml
from fekit import ApiError, JobRunner

from t2c import bible, comfy, compose, export, importer, layout, letter, llm, psd_export, styles, workspace
from t2c.adapt import AdaptError
from t2c.compile import CompileError
from t2c.project import ProjectError
from t2c.render import RenderError

from server import common as cs_common
from studio import config as studio_config
from studio import project as studio_project

ROOT = cs_common.ROOT
SAMPLE = ROOT / "examples" / "sample_comic"

# 共用 Comic Studio 同一個任務佇列，讓右側任務面板與頂部徽章完全統一
runner = cs_common.runner
model_runner = JobRunner(queue=True)

CORE_ERRORS = (
    workspace.WorkspaceError,
    ProjectError,
    CompileError,
    compose.ComposeError,
    bible.BibleError,
    letter.LetterError,
    RenderError,
    AdaptError,
    llm.LLMError,
    comfy.ComfyError,
    export.ExportError,
    psd_export.PsdExportError,
    layout.LayoutError,
    styles.StylesError,
    importer.ImporterError,
)


@contextmanager
def guard(code="bad_request"):
    try:
        yield
    except CORE_ERRORS as error:
        raise ApiError(400, str(error), code)


def config():
    """回傳 Comic Studio 統一設定，並注入系統金鑰庫的 API key 供 t2c.llm 使用。"""
    try:
        cfg = cs_common.cfg()
        for p in cfg.get("providers") or []:
            if isinstance(p, dict) and p.get("key_env"):
                secret = studio_config.get_secret(p["key_env"], ROOT, provider_id=p.get("id", ""))
                if secret:
                    p["api_key"] = secret
        return cfg
    except Exception as error:
        raise ApiError(400, "讀不到工具設定：%s" % error, "no_config")


def project_profile(proj, cfg=None):
    try:
        cfg = cfg if cfg is not None else config()
        return comfy.resolve_profile(cfg, project_config=proj.config)
    except Exception:
        return None


def _ensure_t2c_compat(folder: Path) -> Path:
    """若 folder 是 comic.json 專案但尚未建立 project.yaml，自動補齊相容檔案並同步 source/novel -> source/。"""
    p = Path(folder).resolve()
    if (p / "comic.json").is_file():
        meta = studio_project.read_meta(p)
        if not (p / "project.yaml").is_file():
            # 轉成 t2c 認識的 style id（jp_bw -> mono 等）
            style_map = {"jp_bw": "mono", "jp_color": "color", "us_color": "us_color"}
            raw_style = str(meta.get("style") or "mono")
            yml = {
                "title": meta.get("title") or p.name,
                "style": style_map.get(raw_style, raw_style),
                "reading": meta.get("reading") or "rtl",
            }
            if str(meta.get("comfy_profile") or "").strip():
                yml["comfy_profile"] = str(meta["comfy_profile"]).strip()
            (p / "project.yaml").write_text(yaml.safe_dump(yml, allow_unicode=True, sort_keys=False), encoding="utf-8")
        # 確保 bible/characters 與 bible/locations 存在
        (p / "bible" / "characters").mkdir(parents=True, exist_ok=True)
        (p / "bible" / "locations").mkdir(parents=True, exist_ok=True)
        # 若 source/novel/ 有章節而 source/ 還沒有，複製過去讓原版 t2c 直接讀到
        novel_dir = p / "source" / "novel"
        if novel_dir.is_dir():
            for f in novel_dir.iterdir():
                if f.is_file() and f.suffix.lower() in (".txt", ".md"):
                    dst = p / "source" / f.name
                    if not dst.exists():
                        shutil.copy2(f, dst)
        # 若 create/storyboard/ 等目錄已有檔案而根目錄 storyboard/ 沒有，也一併同步
        for sub in ("scenes", "plan", "script", "storyboard"):
            csub = p / "create" / sub
            if csub.is_dir():
                for f in csub.iterdir():
                    if f.is_file():
                        dst = p / sub / f.name
                        if not dst.exists():
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(f, dst)
    return p


def project(path):
    with guard("bad_project"):
        raw = str(path or "").strip()
        if not raw:
            raise ProjectError("尚未選擇專案")
        p = Path(raw)
        # 也允許傳入專案 ID（自動對應到 library/<id>）
        if not p.is_dir():
            cand = cs_common.library() / raw
            if cand.is_dir():
                p = cand
        p = _ensure_t2c_compat(p)
        return workspace.open_project(p)


def chapter(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ApiError(400, "章節編號要是整數", "bad_chapter")
    if not 1 <= n <= workspace.MAX_CHAPTER:
        raise ApiError(400, "章節編號要在 1–%d 之間" % workspace.MAX_CHAPTER, "bad_chapter")
    return n


def body_project(body):
    if not isinstance(body, dict):
        raise ApiError(400, "請求內容要是 JSON 物件", "bad_request")
    return project(body.get("project"))


def _find_model(spec_id, configured):
    """設定裡的路徑有檔就用，否則到模型資料夾（含 models.extra_dirs）找推薦清單裡的那一個。"""
    from studio import models_mgr
    if configured is not None and Path(configured).is_file():
        return Path(configured)
    found = models_mgr.find_installed(spec_id, cs_common.cfg(), ROOT)
    return Path(found) if found else None


def install_region_generator():
    """網點分區的遮罩產生器（人物／深度／皮膚頭髮衣服）：第一次需要時才載入模型；模型位置每次照目前設定找。"""
    from t2c import regions
    from t2c_extra import depth, face_detect, parts, segment

    if not segment.available():
        for kind in regions.KINDS:
            regions.set_generator(None, segment.missing_hint(), kind=kind)
        return

    def person(image):
        path = _find_model("anime_seg", segment.model_path(cs_common.cfg(), ROOT))
        if not path:
            raise segment.SegmentError("找不到人物遮罩模型（到「設定 → 模型」下載「動漫人物去背」）")
        return segment.get(path).mask(image)

    def depth_map(image):
        path = _find_model("depth_anything_v2_small", None)
        if not path:
            raise depth.DepthError("找不到深度模型（到「設定 → 模型」下載「深度估計 Depth Anything V2 Small」）")
        return depth.get(path).depth(image)

    def body_parts(image, person_mask):
        faces = []
        try:                                               # 有臉框模型就用臉的位置，分得準很多；沒有也能跑
            opts = face_detect.settings_of(cs_common.cfg(), ROOT)
            if face_detect.available() and opts["model"].is_file():
                key = str(opts["model"])
                if _FACE.get("key") != key:
                    _FACE["det"] = face_detect.FaceDetector(opts["model"], opts["threshold"], opts["iou"])
                    _FACE["key"] = key
                faces = [f["box"] for f in _FACE["det"].detect(image)]
        except Exception:                                  # noqa: BLE001  臉框只是輔助
            faces = []
        return parts.split(image, person_mask, faces)

    regions.set_generator(person, kind="person")
    regions.set_generator(depth_map, kind="depth")
    if parts.available():
        regions.set_generator(body_parts, kind="parts")
    else:
        regions.set_generator(None, "皮膚／頭髮／衣服分區需要 opencv-python-headless", kind="parts")


_FACE = {}
