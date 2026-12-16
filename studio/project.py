"""統一漫畫專案管理（comic.json v1 規範）。

對標 Novel Studio 的檔案安全與目錄哲學：
- 所有專案固定結構：comic.json / source/{novel,pages} / bible/{characters,locations,drafts}
  / translate/{ocr,mask,clean,cast,rendered} / frames/{detected,overlays}
  / create/{script,storyboard,build,renders,composed} / .studio/{backup,jobs}
- 所有寫檔一律原子寫入（write_atomic），覆蓋重要檔案前自動備份至 .studio/backup/（各檔保留最新 30 份）。
- source/ 永遠唯讀不被核心模組覆寫。
"""
from __future__ import annotations

import json
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

FORMAT_VERSION = 1
BACKUP_KEEP = 30
_ID_RE = re.compile(r"[^a-z0-9_-]+")
_VALID_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

SUBDIRS = (
    "source/novel",
    "source/pages",
    "bible/characters",
    "bible/locations",
    "bible/drafts",
    "translate/ocr",
    "translate/mask",
    "translate/clean",
    "translate/cast",
    "translate/rendered",
    "frames/detected",
    "frames/overlays",
    "create/script",
    "create/storyboard",
    "create/build",
    "create/renders",
    "create/composed",
    ".studio/backup",
    ".studio/jobs",
)


class ProjectError(Exception):
    pass


def slugify(title: str, fallback_prefix: str = "comic") -> str:
    raw = _ID_RE.sub("-", str(title or "").strip().lower()).strip("_-")
    if not raw:
        return "%s-%d" % (fallback_prefix, int(time.time()))
    return raw[:48]


def unique_id(library: Path, title: str) -> str:
    base = slugify(title)
    cand = base
    n = 2
    while (Path(library) / cand).exists():
        tail = "-%d" % n
        cand = base[: 48 - len(tail)] + tail
        n += 1
    return cand


def safe_path(root: Path, *parts: str) -> Path:
    base = Path(root).resolve()
    target = base.joinpath(*parts).resolve()
    if target != base and base not in target.parents:
        raise ProjectError("路徑超出專案目錄：%s" % ("/".join(parts),))
    return target


def write_atomic(path: Path, content: str | bytes) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp.%d" % int(time.time() * 1000))
    if isinstance(content, bytes):
        tmp.write_bytes(content)
    else:
        tmp.write_text(content, encoding="utf-8")
    tmp.replace(p)
    return p


def write_json_atomic(path: Path, data: Any) -> Path:
    return write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def backup(project_root: Path, target_path: Path, keep: int = BACKUP_KEEP) -> Path | None:
    """覆蓋既有檔案前備份至 .studio/backup/<relpath>__<timestamp>，同檔保留最新 keep 份。"""
    root = Path(project_root).resolve()
    src = Path(target_path).resolve()
    if not src.is_file():
        return None
    try:
        rel = src.relative_to(root)
    except ValueError:
        rel = Path(src.name)
    safe_key = str(rel).replace("\\", "__").replace("/", "__")
    bdir = root / ".studio" / "backup"
    bdir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dst = bdir / ("%s__%s" % (safe_key, ts))
    shutil.copy2(src, dst)
    # 清理舊備份，保留最新 keep 份
    siblings = sorted(bdir.glob("%s__*" % safe_key))
    for old in siblings[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass
    return dst


def ensure_layout(root: Path) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for rel in SUBDIRS:
        (root / rel).mkdir(parents=True, exist_ok=True)
    return root


def project_dir(library: Path, pid: str) -> Path:
    clean = str(pid or "").strip()
    if not clean or not _VALID_ID_RE.match(clean):
        raise ProjectError("不合法的專案 ID：%r" % (pid,))
    d = safe_path(library, clean)
    if not (d / "comic.json").is_file():
        raise ProjectError("找不到專案：%s" % clean)
    return d


def _t2c_preset(style: str) -> str:
    """comic.json 的舊畫風 id -> t2c 預設集名稱（jp_bw→mono、jp_color→color、us_color→american）。"""
    from modules.t2c import styles
    return styles.preset_from_legacy(style) or styles.default_name()


def _yaml_scalar(value) -> str:
    return json.dumps(str(value or ""), ensure_ascii=False)


def write_t2c_settings(root: Path, meta: dict) -> Path:
    """建立 t2c 的 project.yaml（只有畫風預設集與基本欄位，之後由 t2c 設定端點維護）。"""
    lines = [
        "title: %s" % _yaml_scalar(meta.get("title")),
        "style_preset: %s" % _t2c_preset(meta.get("style")),
        "reading: %s" % ("ltr" if str(meta.get("reading")).lower() == "ltr" else "rtl"),
    ]
    if str(meta.get("comfy_profile") or "").strip():
        lines.append("comfy_profile: %s" % _yaml_scalar(meta.get("comfy_profile")))
    return write_atomic(Path(root) / "project.yaml", "\n".join(lines) + "\n")


def create_project(
    library: Path,
    title: str,
    *,
    kind: str = "",
    reading: str = "rtl",
    source_lang: str = "日文",
    target_lang: str = "繁體中文（台灣用語）",
    style: str = "jp_bw",
    comfy_profile: str = "",
    pid: str = "",
) -> dict:
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ProjectError("請輸入作品名稱")
    lib = Path(library)
    lib.mkdir(parents=True, exist_ok=True)
    final_id = pid.strip() if pid and _VALID_ID_RE.match(pid.strip()) else unique_id(lib, clean_title)
    root = lib / final_id
    if (root / "comic.json").exists():
        raise ProjectError("專案已存在：%s" % final_id)
    ensure_layout(root)
    clean_kind = str(kind or "").strip().lower()
    if clean_kind not in ("novel", "comic", "mixed"):
        clean_kind = ""
    meta = {
        "format_version": FORMAT_VERSION,
        "id": final_id,
        "title": clean_title,
        "kind": clean_kind,
        "reading": "ltr" if str(reading).lower() == "ltr" else "rtl",
        "source_lang": str(source_lang or "日文"),
        "target_lang": str(target_lang or "繁體中文（台灣用語）"),
        "style": str(style or "jp_bw"),
        "comfy_profile": str(comfy_profile or ""),
        "created_at": int(time.time()),
        "updated_at": int(time.time()),
        "pages": [],
    }
    write_json_atomic(root / "comic.json", meta)
    if not (root / "project.yaml").is_file():
        write_t2c_settings(root, meta)
    return project_summary(root)


def read_meta(root: Path) -> dict:
    meta_path = Path(root) / "comic.json"
    if not meta_path.is_file():
        raise ProjectError("找不到 comic.json：%s" % root)
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise ProjectError("讀取 comic.json 失敗：%s" % err)


def update_meta(root: Path, patch: dict) -> dict:
    meta_path = Path(root) / "comic.json"
    meta = read_meta(root)
    backup(root, meta_path)
    for k in ("title", "kind", "reading", "source_lang", "target_lang", "style", "comfy_profile", "pages", "layout"):
        if k in patch:
            meta[k] = patch[k]
    meta["updated_at"] = int(time.time())
    write_json_atomic(meta_path, meta)
    if "style" in patch:
        _sync_style_preset(root, meta)
    return project_summary(root)


def _sync_style_preset(root: Path, meta: dict) -> None:
    """統一設定改了 comic.json 的畫風時，同步 t2c 的 project.yaml；舊書沒有 project.yaml 就補一份。"""
    path = Path(root) / "project.yaml"
    if not path.is_file():
        write_t2c_settings(root, meta)
        return
    from types import SimpleNamespace
    from modules.t2c import workspace as t2c_workspace
    t2c_workspace.set_style_preset(SimpleNamespace(root=Path(root).resolve()), _t2c_preset(meta.get("style")))


def find_cover(root: Path) -> Path | None:
    """依序尋找最適合作為作品櫃封面的第一張圖。"""
    root = Path(root)
    for folder, pat in (
        (root / "translate" / "rendered", "p*.png"),
        (root / "source" / "pages", "p*.png"),
        (root / "create" / "composed", "*.png"),
        (root / "create" / "composed" / "ch001", "*.png"),
        (root / "pages" / "ch001", "*.png"),
        (root / "renders" / "ch001", "*.png"),
        (root / "create" / "renders" / "ch001", "*.png"),
    ):
        if folder.is_dir():
            hits = sorted(folder.glob(pat))
            if hits:
                return hits[0]
    return None


def _count_files(folder: Path, pattern: str) -> int:
    return len(list(folder.glob(pattern))) if folder.is_dir() else 0


def _count_unique_stems(folders: tuple[Path, ...], patterns: tuple[str, ...]) -> int:
    """跨多個對等目錄統計去重後的檔名（stem），兼容新版 create/* 與原版 t2c 根目錄結構。"""
    stems: set[str] = set()
    for folder in folders:
        if not folder.is_dir():
            continue
        for pat in patterns:
            for p in folder.glob(pat):
                if p.is_file():
                    stems.add(p.stem.lower())
    return len(stems)


def _count_unique_rel(folders: tuple[Path, ...], pattern: str) -> int:
    """跨多個對等目錄遞迴統計去重後的相對路徑（支援平鋪 *.png 與 chNNN/pNNN.png 子目錄）。"""
    rels: set[str] = set()
    for folder in folders:
        if not folder.is_dir():
            continue
        for p in folder.rglob(pattern):
            if p.is_file():
                rels.add(p.relative_to(folder).as_posix().lower())
    return len(rels)


def _norm_key(value: str) -> str:
    return str(value or "").strip().replace("\\", "/").rstrip("/").lower()


def ns_dir_of(meta: dict) -> str:
    """這個專案對應的 Novel Studio 書資料夾名（沒有就回空字串）。

    comic.json 的 source：
    - {"kind": "novel_studio", "dir": <書資料夾名>, "path": <完整路徑>}（從 NS 匯入）
    - {"kind": "t2vn", "ns_dir": <書資料夾名>, ...}（從 T2VN 舊漫畫專案搬來）
    """
    src = meta.get("source") if isinstance(meta, dict) else None
    if not isinstance(src, dict):
        return ""
    if src.get("kind") == "novel_studio":
        return str(src.get("dir") or Path(str(src.get("path") or "")).name or "")
    return str(src.get("ns_dir") or "")


def find_by_ns(library: Path, key: str) -> list[dict]:
    """用 Novel Studio 書資料夾名或完整路徑找作品櫃裡對應的專案（給 t2x-suite 深連結用）。"""
    want = _norm_key(key)
    if not want:
        return []
    want_name = want.rsplit("/", 1)[-1]
    hits = []
    for item in list_projects(library):
        src = item.get("source") or {}
        names = {_norm_key(item.get("ns_dir") or "")}
        if isinstance(src, dict):
            names.add(_norm_key(src.get("path") or ""))
        names.discard("")
        if want in names or want_name in {n.rsplit("/", 1)[-1] for n in names}:
            hits.append(item)
    return hits


def project_summary(root: Path) -> dict:
    root = Path(root)
    meta = read_meta(root)
    src_pages = _count_files(root / "source" / "pages", "p*.png")
    src_novels = _count_unique_stems((root / "source" / "novel", root / "source"), ("ch*.txt", "ch*.md"))

    ocr_done = _count_files(root / "translate" / "ocr", "p*.json")
    clean_done = _count_files(root / "translate" / "clean", "p*.png")
    rendered_done = _count_files(root / "translate" / "rendered", "p*.png")

    frames_done = _count_files(root / "frames" / "detected", "ch*.json")
    overlays_done = _count_files(root / "frames" / "overlays", "*.png")

    scripts_done = _count_unique_stems((root / "create" / "script", root / "script"), ("ch*.md",))
    storyboards_done = _count_unique_stems((root / "create" / "storyboard", root / "storyboard"), ("ch*.json",))
    composed_done = _count_unique_rel((root / "create" / "composed", root / "pages"), "*.png")
    chars_count = _count_files(root / "bible" / "characters", "*.md")
    locs_count = _count_files(root / "bible" / "locations", "*.md")

    # 推斷專案類型：novel（小說轉漫）/ comic（漫畫譯嵌與分鏡）/ mixed（複合）
    raw_kind = str(meta.get("kind") or "").strip().lower()
    if raw_kind in ("novel", "comic", "mixed"):
        proj_kind = raw_kind
    elif (src_novels > 0 or scripts_done > 0 or storyboards_done > 0) and src_pages == 0:
        proj_kind = "novel"
    elif src_pages > 0 and src_novels == 0:
        proj_kind = "comic"
    else:
        proj_kind = "mixed"

    pid = meta.get("id", root.name)
    cover_file = find_cover(root)

    # 建議下一步（仿 novel-studio 單一明確行動）
    if proj_kind == "novel":
        if src_novels == 0 and storyboards_done == 0:
            next_action = {"label": "匯入原著小說", "route": "#/project/%s" % pid}
        else:
            next_action = {"label": "進入小說轉漫（%d 章）" % max(src_novels, storyboards_done), "route": "#/create/%s" % pid}
    elif proj_kind == "comic":
        if src_pages == 0:
            next_action = {"label": "匯入原始漫畫頁", "route": "#/project/%s" % pid}
        elif rendered_done < src_pages:
            next_action = {"label": "翻譯與嵌字 (%d/%d)" % (rendered_done, src_pages), "route": "#/translate/%s" % pid}
        else:
            next_action = {"label": "分鏡偵測", "route": "#/frames/%s" % pid}
    else:
        next_action = {"label": "檢視專案總覽", "route": "#/project/%s" % pid}

    return {
        "format_version": meta.get("format_version", FORMAT_VERSION),
        "id": pid,
        "title": meta.get("title", root.name),
        "kind": proj_kind,
        "has_cover": cover_file is not None,
        "cover_url": ("/api/projects/%s/cover" % pid) if cover_file is not None else "",
        "path": str(root),
        "reading": meta.get("reading", "rtl"),
        "source_lang": meta.get("source_lang", "日文"),
        "target_lang": meta.get("target_lang", "繁體中文（台灣用語）"),
        "style": meta.get("style", "jp_bw"),
        "comfy_profile": meta.get("comfy_profile", ""),
        "source": meta.get("source") if isinstance(meta.get("source"), dict) else {},
        "ns_dir": ns_dir_of(meta),
        "created_at": meta.get("created_at", 0),
        "updated_at": meta.get("updated_at", 0),
        "stats": {
            "source_pages": src_pages,
            "source_novels": src_novels,
            "bible_characters": chars_count,
            "bible_locations": locs_count,
            "translate_ocr": ocr_done,
            "translate_clean": clean_done,
            "translate_rendered": rendered_done,
            "frames_detected": frames_done,
            "frames_overlays": overlays_done,
            "create_scripts": scripts_done,
            "create_storyboards": storyboards_done,
            "create_composed": composed_done,
        },
        "next_action": next_action,
    }


def list_projects(library: Path) -> list[dict]:
    lib = Path(library)
    if not lib.is_dir():
        return []
    items: list[dict] = []
    for folder in sorted(lib.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        if not (folder / "comic.json").is_file():
            continue
        try:
            items.append(project_summary(folder))
        except ProjectError:
            continue
    items.sort(key=lambda x: (-int(x.get("updated_at") or 0), x.get("id", "")))
    return items


def delete_project(library: Path, pid: str) -> None:
    folder = project_dir(library, pid)
    shutil.rmtree(folder)
