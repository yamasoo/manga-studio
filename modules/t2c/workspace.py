"""介面與命令列共用的專案操作（S7）：總覽、新建專案、讀寫原著／規劃／劇本／分鏡、每格的出圖狀態、加畫用的新 seed。

只用標準函式庫、PyYAML、Pillow（CLAUDE.md 第 3 節）；錯誤丟 WorkspaceError（給人看的繁體中文）。
人改的檔案只擋「讀不懂、編譯不了」的錯，其他檢查回傳成 issues 讓人決定（docs/05_介面設計.md 原則 5）。
"""
import json
import re
import shutil
from pathlib import Path

from . import annotate, bible, cast, check, compose, layout, letter, script as sc, styles
from .compile import CompileError, _seed, compile_chapter
from .project import FRONT, Project, ProjectError

CH_RE = re.compile(r"^ch(\d{3,})\.(?:json|md|txt)$")
MAX_CHAPTER = 9999

DEFAULT_PRESET = styles.DEFAULT_PRESET        # 新建專案的畫風預設集（mono＝日式黑白頁漫）
PROJECT_TEMPLATE = """# 漫畫專案設定。格式說明見 text2comics 的 docs/02_資料格式.md。
title: {title}
language: zh-TW
reading: rtl                 # 日式右翻：格子由右到左、由上到下
{style_block}
megapixels: 1.0              # 每格生圖約 1 MP
negative: nsfw, worst quality, bad anatomy, watermark, jpeg artifact, text, speech bubble, letters
sfx_mode: overlay            # overlay＝狀聲詞由嵌字疊上；moss＝交給 MOSS 畫
candidates: 3                # 每格產生幾張候選
seed_base: 0
"""
# 範例專案複製時一定帶的；sample_renders=True 時再加上出圖與人的選擇
SAMPLE_BASE = ("project.yaml", "bible", "source", "script", "storyboard")
SAMPLE_RENDERS = ("renders/ch001", "picks", "letters")


class WorkspaceError(Exception):
    """給人看的錯誤訊息。"""


def issue_dicts(issues):
    """script.Issue 清單 → [{"level", "where", "message"}]（介面顯示用）。"""
    return [{"level": i.level, "where": i.where, "message": i.message} for i in issues]


def _chapter(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        raise WorkspaceError("章節編號要是整數，目前是 %r" % (n,))
    if not 1 <= n <= MAX_CHAPTER:
        raise WorkspaceError("章節編號要在 1–%d 之間，目前是 %d" % (MAX_CHAPTER, n))
    return n


def open_project(path):
    if not str(path or "").strip():
        raise WorkspaceError("請先選擇漫畫專案資料夾")
    try:
        return Project(path)
    except ProjectError as error:
        raise WorkspaceError(str(error))


# ---------------------------------------------------------------------------
# 新建專案
# ---------------------------------------------------------------------------
def _yaml_text(text):
    return json.dumps(str(text), ensure_ascii=False)       # JSON 字串同時是合法的 YAML


def _style_block(preset, style=""):
    """project.yaml 的畫風那一段。預設只用 style_preset；明寫 style 才多一行。"""
    lines = ["style_preset: %s          # 畫風預設集：mono（日式黑白頁漫）／color（彩色）／american（美式）" % preset]
    if style:
        lines += ["style: >-", "  " + style]
    else:
        lines.append('# style: "..."            # 選填：明寫就蓋掉預設集的 style')
    lines.append("# meta: [manga panel]   # 選填：明寫就蓋掉預設集的 meta（[] 就是不帶）")
    return "\n".join(lines)


def sample_has_renders(sample):
    """範例專案有沒有出圖（renders/ 不進版控，新 clone 的範例沒有；M1 修正 L-7）。"""
    folder = Path(sample) / "renders" / "ch001" if sample else None
    return bool(folder and folder.is_dir() and any(folder.glob("*.png")))


def create_project(path, title="", style="", preset=DEFAULT_PRESET, sample=None, sample_renders=False):
    """建立漫畫專案資料夾。資料夾要不存在或是空的。sample：要複製的範例專案資料夾（由呼叫端給，
    獨立工具是 examples/sample_comic；None＝建空專案）；sample_renders：連同範例的出圖、選圖、嵌字微調
    （沒有 GPU 也能把一章走完）。preset：畫風預設集（mono／color／american，見 t2c/data/styles.json）。
    回傳 Project。"""
    root = Path(str(path or "").strip()).expanduser()
    if not str(path or "").strip():
        raise WorkspaceError("請輸入新專案的資料夾路徑")
    if not root.is_absolute():
        raise WorkspaceError("請輸入完整路徑（例如 E:\\comics\\作品名），目前是「%s」" % path)
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise WorkspaceError("%s 已經存在而且不是空的資料夾；請換一個新資料夾" % root)
    preset = str(preset or DEFAULT_PRESET).strip()
    try:
        styles.preset(preset)
    except styles.StylesError as error:
        raise WorkspaceError(str(error))
    if sample:
        sample = Path(sample)
        if not (sample / "project.yaml").is_file():
            raise WorkspaceError("範例專案 %s 不完整（沒有 project.yaml）" % sample)
        if sample_renders and not sample_has_renders(sample):
            raise WorkspaceError("範例沒有出圖（renders/ 不進版控，新下載的工具沒有）：請不要勾「連同範例的出圖」，"
                                 "或先用 tools/panels.py 幫範例出圖")
        root.mkdir(parents=True, exist_ok=True)
        for part in SAMPLE_BASE + (SAMPLE_RENDERS if sample_renders else ()):
            src = sample / part
            if src.is_dir():
                shutil.copytree(src, root / part)
            elif src.is_file():
                shutil.copy2(src, root / part)
        if title.strip():
            cfg = root / "project.yaml"
            text = re.sub(r"^title:.*$", "title: %s" % _yaml_text(title.strip()), cfg.read_text(encoding="utf-8"), count=1, flags=re.M)
            cfg.write_text(text, encoding="utf-8")
    else:
        if not title.strip():
            raise WorkspaceError("請輸入作品名")
        root.mkdir(parents=True, exist_ok=True)
        for sub in ("bible/characters", "bible/locations", "source"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        style = " ".join(str(style or "").split())
        (root / "project.yaml").write_text(
            PROJECT_TEMPLATE.format(title=_yaml_text(title.strip()), style_block=_style_block(preset, style)),
            encoding="utf-8")
    return open_project(root)


# ---------------------------------------------------------------------------
# 總覽
# ---------------------------------------------------------------------------
def _numbers(folder):
    out = set()
    if folder.is_dir():
        for path in folder.iterdir():
            m = CH_RE.match(path.name)
            if m:
                out.add(int(m.group(1)))
    return out


def chapter_numbers(project):
    out = set()
    for folder in project.chapter_dirs():
        out |= _numbers(folder)
    return sorted(out)


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def panel_ids(storyboard):
    return [(int(pg["page"]), p.get("id") or "p%03d_k%d" % (int(pg["page"]), p["slot"]))
            for pg in storyboard.get("pages") or [] for p in sorted(pg.get("panels") or [], key=lambda x: x.get("slot", 0))]


def chapter_status(project, n):
    """一章各階段的狀況（檔案有沒有、幾頁幾格、出圖與選圖進度）。讀不懂的檔案記在 problems，不丟錯。"""
    n = _chapter(n)
    row = {"chapter": n, "title": "", "source_chars": None, "plan_pages": None, "script_pages": None,
           "storyboard_pages": None, "panels": 0, "rendered": 0, "picked": 0, "pages_out": 0, "letters": False, "problems": []}
    src = project.source_path(n)
    if src:
        try:
            row["source_chars"] = len(project.load_source(n))
        except (OSError, ProjectError) as error:
            row["problems"].append(str(error))
    plan_path = project.read_plan_path(n)
    script_path = project.read_script_path(n)
    storyboard_path = project.read_storyboard_path(n)
    plan = _read_json(plan_path) if plan_path.is_file() else None
    if plan_path.is_file() and not isinstance(plan, dict):
        row["problems"].append("plan/ch%03d.json 不是合法的 JSON" % n)
    if isinstance(plan, dict):
        row["plan_pages"] = len(plan.get("pages") or [])
        row["title"] = str(plan.get("title") or "")
    if script_path.is_file():
        meta, pages, _ = sc.parse_script(script_path.read_text(encoding="utf-8"))
        row["script_pages"] = len(pages)
        row["title"] = row["title"] or str(meta.get("title") or "")
    if storyboard_path.is_file():
        board = _read_json(storyboard_path)
        if not isinstance(board, dict):
            row["problems"].append("storyboard/ch%03d.json 不是合法的 JSON" % n)
        else:
            row["storyboard_pages"] = len(board.get("pages") or [])
            row["title"] = str(board.get("title") or "") or row["title"]
            ids = panel_ids(board)
            row["panels"] = len(ids)
            row["rendered"] = sum(1 for _, pid in ids if compose.candidates(project, n, pid))
            try:
                picks = compose.load_picks(project, n)
                row["picked"] = sum(1 for _, pid in ids if pid in picks)
            except compose.ComposeError as error:
                row["problems"].append(str(error))
    out = compose.pages_dir(project, n)
    row["pages_out"] = len(list(out.glob("p*.png"))) if out.is_dir() else 0
    row["letters"] = letter.letters_path(project, n).is_file()
    return row


def set_style_preset(project, name):
    """換一部作品的畫風預設集：改 project.yaml 的 style_preset，並拿掉明寫的 style／meta／look／sfx。

    明寫的欄位會蓋掉預設集（t2c/styles.py 的逐欄覆蓋），所以換預設集時一定要一起清掉，
    不然使用者會覺得「選了彩色卻沒變」。註解行（# style: …）不動。
    回傳 {"path", "preset", "dropped"}；名稱不認得丟 WorkspaceError（列出可用的）。
    """
    root = Path(getattr(project, "root", project)).resolve()
    path = root / "project.yaml"
    if not path.is_file():
        raise WorkspaceError("「%s」不是漫畫專案資料夾（找不到 project.yaml）" % root)
    preset = str(name or "").strip() or styles.default_name()
    try:
        styles.preset(preset)
    except styles.StylesError as error:
        raise WorkspaceError(str(error))
    lines = path.read_text(encoding="utf-8").splitlines()
    out, dropped, written = [], [], False
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(r"^style_preset\s*:", line):
            comment = line.split("#", 1)[1].strip() if "#" in line else ""
            out.append("style_preset: %s%s" % (preset, ("          # " + comment) if comment else ""))
            written = True
            i += 1
            continue
        matched = re.match(r"^(style|meta|look|sfx)\s*:", line)
        if matched:
            dropped.append(matched.group(1))
            i += 1
            while i < len(lines) and lines[i].strip() and lines[i][:1] in (" ", "\t"):
                i += 1                              # 區塊純量（>-）或清單的續行一起拿掉
            continue
        out.append(line)
        i += 1
    if not written:
        out.append("style_preset: %s" % preset)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)
    return {"path": str(path), "preset": preset, "dropped": dropped}


def set_finish(project, raw_finish):
    """寫入或移除 project.yaml 的 finish（組版後處理：網點／限定色表）；mode == 'off' 時移除。"""
    import yaml
    from . import finish as finish_mod

    root = Path(getattr(project, "root", project)).resolve()
    path = root / "project.yaml"
    if not path.is_file():
        raise WorkspaceError("「%s」不是漫畫專案資料夾（找不到 project.yaml）" % root)
    try:
        spec = finish_mod.normalize_finish(raw_finish)
    except ValueError as error:
        raise WorkspaceError(str(error)) from error
    lines = path.read_text(encoding="utf-8").splitlines()
    out, i = [], 0
    while i < len(lines):
        if re.match(r"^finish\s*:", lines[i]):
            i += 1
            while i < len(lines) and (not lines[i].strip() or lines[i][:1] in (" ", "\t")):
                if not lines[i].strip():
                    break
                i += 1
            continue
        out.append(lines[i])
        i += 1
    if spec["mode"] != "off":
        block = yaml.safe_dump({"finish": spec}, allow_unicode=True, sort_keys=False).rstrip()
        if out and out[-1].strip():
            out.append("")
        out.extend(block.splitlines())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)
    return {"path": str(path), "finish": spec}


def set_base_styles(project, names):
    """寫入或移除 project.yaml 的 base_styles（基本畫風，出圖提示詞放最前面）；空清單＝移除。"""
    from . import base_styles
    root = Path(getattr(project, "root", project)).resolve()
    path = root / "project.yaml"
    if not path.is_file():
        raise WorkspaceError("「%s」不是漫畫專案資料夾（找不到 project.yaml）" % root)
    try:
        picked = base_styles.normalize(names)
    except ValueError as error:
        raise WorkspaceError(str(error)) from error
    lines = path.read_text(encoding="utf-8").splitlines()
    out, i, at = [], 0, None
    while i < len(lines):
        if re.match(r"^base_styles\s*:", lines[i]):
            at = len(out)
            i += 1
            while i < len(lines) and lines[i].strip() and lines[i][:1] in (" ", "\t", "-"):
                i += 1                              # 區塊清單的續行一起拿掉
            continue
        out.append(lines[i])
        i += 1
    if picked:
        line = "base_styles: [%s]          # 基本畫風：出圖提示詞放最前面" % ", ".join(picked)
        if at is None:
            out.append(line)
        else:
            out.insert(at, line)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)
    return {"path": str(path), "base_styles": picked}


DEFAULT_PACING = {
    "bleed_min": 25,
    "bleed_max": 45,
    "break_frame_min": 1,
    "break_frame_max": 3,
}


def normalize_pacing(raw):
    """正規化專案的出血比例（%）與每章破格頁數範圍設定。"""
    src = raw if isinstance(raw, dict) else {}
    def _int(key, lo, hi):
        val = src.get(key, DEFAULT_PACING[key])
        try:
            n = int(val)
        except (TypeError, ValueError):
            raise WorkspaceError("pacing.%s 要是整數，目前是 %r" % (key, val))
        if not (lo <= n <= hi):
            raise WorkspaceError("pacing.%s 要在 %d–%d 之間，目前是 %d" % (key, lo, hi, n))
        return n
    bmin = _int("bleed_min", 0, 100)
    bmax = _int("bleed_max", 0, 100)
    if bmin > bmax:
        bmin, bmax = bmax, bmin
    bfmin = _int("break_frame_min", 0, 20)
    bfmax = _int("break_frame_max", 0, 20)
    if bfmin > bfmax:
        bfmin, bfmax = bfmax, bfmin
    return {
        "bleed_min": bmin,
        "bleed_max": bmax,
        "break_frame_min": bfmin,
        "break_frame_max": bfmax,
    }


RATINGS = ("all_ages", "ecchi", "nsfw")
DEFAULT_RATING = "all_ages"


def normalize_rating(raw):
    """正規化作品內容分級：all_ages（全年齡）／ecchi（微露）／nsfw（成人向）。"""
    s = str(raw or "").strip().lower()
    if not s:
        return DEFAULT_RATING
    if s not in RATINGS:
        raise WorkspaceError("rating 只能是 %s，目前是 %r" % ("、".join(RATINGS), raw))
    return s


def set_rating(project, raw_rating):
    """寫入 project.yaml 的 rating（作品內容分級）。"""
    rating = normalize_rating(raw_rating)
    path = _replace_yaml_keys(project, ("rating",), {"rating": rating})
    return {"path": str(path), "rating": rating}


def set_outfit_states_file(project, raw_path):
    """寫入或移除 project.yaml 的 outfit_states_file（額外自訂著裝狀態 JSON 路徑）。"""
    text = str(raw_path or "").strip()
    if text:
        path = _replace_yaml_keys(project, ("outfit_states_file",), {"outfit_states_file": text})
    else:
        path = _replace_yaml_keys(project, ("outfit_states_file",), None)
    return {"path": str(path), "outfit_states_file": text}


def set_pacing(project, raw_pacing):
    """寫入 project.yaml 的 pacing（出血比例％與每章破格頁數範圍）。"""
    spec = normalize_pacing(raw_pacing)
    path = _replace_yaml_keys(project, ("pacing",), {"pacing": spec})
    return {"path": str(path), "pacing": spec}


def _replace_yaml_keys(project, drop_keys, append_data=None):
    """移除 project.yaml 指定的頂層鍵區塊並附加新的 YAML 區塊（保留其他註解與順序）。"""
    import yaml

    root = Path(getattr(project, "root", project)).resolve()
    path = root / "project.yaml"
    if not path.is_file():
        raise WorkspaceError("「%s」不是漫畫專案資料夾（找不到 project.yaml）" % root)
    key_pat = re.compile(r"^(?:%s)\s*:" % "|".join(re.escape(k) for k in drop_keys))
    lines = path.read_text(encoding="utf-8").splitlines()
    out, i = [], 0
    while i < len(lines):
        if key_pat.match(lines[i]):
            i += 1
            while i < len(lines) and (not lines[i].strip() or lines[i][:1] in (" ", "\t", "-")):
                if not lines[i].strip():
                    break
                i += 1
            continue
        out.append(lines[i])
        i += 1
    if append_data:
        block = yaml.safe_dump(append_data, allow_unicode=True, sort_keys=False).rstrip()
        if out and out[-1].strip():
            out.append("")
        out.extend(block.splitlines())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)
    return path


def set_project_loras(project, raw_loras, lora_mode="append"):
    """寫入或移除 project.yaml 的 loras 與 lora_mode（append／replace）。"""
    mode = str(lora_mode or "append").strip().lower()
    if mode not in ("append", "replace"):
        raise WorkspaceError("lora_mode 只能是 append 或 replace：%r" % lora_mode)
    cleaned = []
    if raw_loras:
        if not isinstance(raw_loras, list):
            raise WorkspaceError("loras 要是一串物件（[{name, strength, on}]）")
        for i, item in enumerate(raw_loras, 1):
            if not isinstance(item, dict):
                raise WorkspaceError("loras 第 %d 項要是物件" % i)
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            try:
                strength = float(item.get("strength", 1.0))
            except (TypeError, ValueError):
                raise WorkspaceError("loras 第 %d 項的 strength 要是數字" % i)
            cleaned.append({"name": name, "strength": round(strength, 3), "on": bool(item.get("on", True))})
    extra = {}
    if cleaned:
        extra["loras"] = cleaned
    if cleaned or mode == "replace":
        extra["lora_mode"] = mode
    path = _replace_yaml_keys(project, ("loras", "lora_mode"), extra or None)
    return {"path": str(path), "loras": cleaned, "lora_mode": mode}


_LETTERING_FONT_KEYS = ("dialogue_font", "shout_font", "narration_font", "sfx_font")


def set_lettering(project, raw_lettering):
    """寫入或移除 project.yaml 的 lettering（直排、字級、四種字型）。"""
    if raw_lettering is None:
        raw_lettering = {}
    if not isinstance(raw_lettering, dict):
        raise WorkspaceError("lettering 要是物件")
    out = {}
    if "vertical" in raw_lettering:
        out["vertical"] = bool(raw_lettering["vertical"])
    for key in ("dialogue_pt", "narration_pt"):
        if key in raw_lettering and raw_lettering[key] not in (None, ""):
            try:
                val = float(raw_lettering[key])
            except (TypeError, ValueError):
                raise WorkspaceError("lettering.%s 要是數字" % key)
            if not (4.0 <= val <= 30.0):
                raise WorkspaceError("lettering.%s 需在 4–30 之間" % key)
            out[key] = round(val, 2)
    for key in _LETTERING_FONT_KEYS:
        val = str(raw_lettering.get(key) or "").strip()
        if val:
            out[key] = val
    path = _replace_yaml_keys(project, ("lettering",), {"lettering": out} if out else None)
    return {"path": str(path), "lettering": out}


def delete_renders(project, n, names):
    """刪除一章未選中的候選圖（拒絕刪除 picks 中選用的圖與路徑穿越檔名）。"""
    n = _chapter(n)
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list) or not names:
        raise WorkspaceError("請指定要刪除的檔名")
    rdir = compose.renders_dir(project, n).resolve()
    picks = compose.load_picks(project, n)
    picked_files = {entry.get("image") for entry in picks.values() if isinstance(entry, dict) and entry.get("image")}
    deleted = []
    for raw in names:
        name = str(raw or "").strip()
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            raise WorkspaceError("不合法的候選圖檔名：%r" % raw)
        if name in picked_files:
            raise WorkspaceError("「%s」是目前已選用的圖，不能刪除；請先改選別張" % name)
        target = (rdir / name).resolve()
        if target.parent != rdir:
            raise WorkspaceError("不合法的候選圖路徑：%r" % raw)
        if target.is_file():
            target.unlink()
            deleted.append(name)
    return {"chapter": n, "deleted": deleted}


def overview(project):
    from . import finish as finish_mod
    cfg = project.config
    drafts = {k: sorted(bible.list_drafts(project, k)) for k in ("character", "location")}
    try:
        fin = finish_mod.normalize_finish(cfg.get("finish"))
    except ValueError:
        fin = finish_mod.default_finish()
    config_out = {k: cfg.get(k) for k in ("title", "style", "style_preset", "candidates", "megapixels", "sfx_mode", "reading", "comfy_profile")}
    config_out["finish"] = fin
    try:
        from . import base_styles
        config_out["base_styles"] = base_styles.normalize(cfg.get("base_styles"))
    except ValueError:
        config_out["base_styles"] = []
    config_out["pacing"] = normalize_pacing(cfg.get("pacing"))
    config_out["rating"] = normalize_rating(cfg.get("rating"))
    config_out["outfit_states_file"] = str(cfg.get("outfit_states_file") or "").strip()
    config_out["loras"] = list(cfg.get("loras") or []) if isinstance(cfg.get("loras"), list) else []
    config_out["lora_mode"] = str(cfg.get("lora_mode") or "append").strip().lower()
    config_out["lettering"] = dict(cfg.get("lettering") or {}) if isinstance(cfg.get("lettering"), dict) else {}
    return {
        "root": str(project.root),
        "title": str(cfg.get("title") or project.root.name),
        "config": config_out,
        "chapters": [chapter_status(project, n) for n in chapter_numbers(project)],
        "bible": {"characters": [{"id": cid, "name": c.get("name", cid)} for cid, c in project.characters.items()],
                  "locations": [{"id": lid, "name": c.get("name", lid)} for lid, c in project.locations.items()],
                  "drafts": drafts},
    }


# ---------------------------------------------------------------------------
# 原著
# ---------------------------------------------------------------------------
def read_source(project, n):
    n = _chapter(n)
    path = project.source_path(n)
    if path is None:
        return {"path": str(project.source_write_path(n)), "text": "", "exists": False}
    return {"path": str(path), "text": path.read_text(encoding="utf-8").replace("\r\n", "\n").lstrip("\ufeff"), "exists": True}


def save_source(project, n, text):
    """寫 source/chNNN.txt（原本是 .md 就寫回 .md）。"""
    n = _chapter(n)
    text = str(text or "").replace("\r\n", "\n")
    if not text.strip():
        raise WorkspaceError("原著是空的")
    path = project.source_write_path(n)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return path


def import_source_file(project, n, file_path):
    """從本機的 .txt／.md 匯入原著（UTF-8；有 BOM 也可以）。"""
    src = Path(str(file_path or "").strip())
    if src.suffix.lower() not in (".txt", ".md"):
        raise WorkspaceError("只能匯入 .txt 或 .md：%s" % src)
    try:
        raw = src.read_bytes()
    except OSError as error:
        raise WorkspaceError("讀不到 %s（%s）" % (src, error))
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise WorkspaceError("%s 不是 UTF-8 編碼；請先另存成 UTF-8" % src.name)
    return save_source(project, n, text)


def source_body(text):
    """去掉開頭 frontmatter 之後的原著（和 Project.load_source 同規則），用來算字數。"""
    text = str(text or "").lstrip("\ufeff")
    m = FRONT.match(text)
    return (text[m.end():] if m else text).strip()


# ---------------------------------------------------------------------------
# 切對話
# ---------------------------------------------------------------------------
def save_scenes(project, n, scene_doc):
    """人改過的切對話：validate 有錯就擋（不寫檔）；通過後原子寫入 canonical 的 scenes/chNNN.json，
    並重算忠實度報告（build/adapt/chNNN_scenes_fidelity.md）。回傳 (路徑, issues)。"""
    n = _chapter(n)
    if isinstance(scene_doc, str):
        try:
            scene_doc = json.loads(scene_doc)
        except ValueError as error:
            raise WorkspaceError("切對話不是合法的 JSON：%s" % error)
    if not isinstance(scene_doc, dict):
        raise WorkspaceError("切對話要是 {\"scenes\": [ … ]} 物件")
    try:
        source = project.load_source(n)
    except (OSError, ProjectError) as error:
        raise WorkspaceError(str(error))
    paragraphs = annotate.split_paragraphs(source)
    if not paragraphs:
        raise WorkspaceError("原著是空的，沒有段落可以驗證切對話")
    try:
        issues = annotate.validate(scene_doc, project, paragraphs)
    except (TypeError, KeyError, AttributeError, ValueError) as error:
        raise WorkspaceError("切對話格式不正確：%s" % error)
    errs = sc.errors(issues)
    if errs:
        raise WorkspaceError("切對話有 %d 個問題，沒有存檔：\n%s" % (len(errs), "\n".join("  - %s" % e for e in errs)))
    doc = dict(scene_doc)
    doc["version"] = annotate.SCHEMA_VERSION
    doc["chapter"] = n
    if not isinstance(doc.get("source"), dict):
        src_path = project.source_path(n)
        doc["source"] = {"file": src_path.name if src_path else "", "paragraphs": len(paragraphs)}
    path = project.scenes_path(n)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)
    report = annotate.fidelity(doc, source)
    md = project.out_dir("build", "adapt") / ("ch%03d_scenes_fidelity.md" % n)
    tmp_md = md.with_name(md.name + ".tmp")
    tmp_md.write_text(annotate.fidelity_markdown(report, doc.get("title") or ""), encoding="utf-8", newline="\n")
    tmp_md.replace(md)
    return path, issue_dicts(issues)


# ---------------------------------------------------------------------------
# 改編規劃
# ---------------------------------------------------------------------------
def read_plan(project, n):
    n = _chapter(n)
    path = project.read_plan_path(n)
    if not path.is_file():
        return {"path": str(path), "plan": None, "issues": []}
    data = _read_json(path)
    if not isinstance(data, dict):
        return {"path": str(path), "plan": None, "raw": path.read_text(encoding="utf-8"),
                "issues": [{"level": "error", "where": "", "message": "plan/ch%03d.json 不是合法的 JSON" % n}]}
    return {"path": str(path), "plan": data,
            "issues": issue_dicts(check.check_plan(project, data, project.pages(), source=_source_or_none(project, n)))}


def _source_or_none(project, n):
    try:
        return project.load_source(n) or None
    except (OSError, ProjectError):
        return None


def save_plan(project, n, plan):
    """人改過的規劃：check_plan 有錯就擋（劇本階段要靠它）。回傳 (路徑, issues)。"""
    n = _chapter(n)
    if isinstance(plan, str):
        try:
            plan = json.loads(plan)
        except ValueError as error:
            raise WorkspaceError("規劃不是合法的 JSON：%s" % error)
    issues = check.check_plan(project, plan, project.pages(), source=_source_or_none(project, n))
    errs = sc.errors(issues)
    if errs:
        raise WorkspaceError("規劃有 %d 個問題，沒有存檔：\n%s" % (len(errs), "\n".join("  - %s" % e for e in errs)))
    plan = dict(plan, version=1, chapter=n)
    path = project.plan_path(n)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path, issue_dicts(issues)


# ---------------------------------------------------------------------------
# 劇本
# ---------------------------------------------------------------------------
def script_issues(project, n, text):
    """劇本的檢查（人改的版本，strict=False）：解析問題＋每頁的格數與台詞。"""
    meta, pages, issues = sc.parse_script(text)
    pages_data = project.pages()
    for page in pages:
        tpl = pages_data["templates"].get(str(page.template))
        if page.template and tpl is None:
            issues.append(sc.Issue("error", "第 %s 頁" % page.page, "沒有這個格子模板「%s」" % page.template))
        issues += sc.check_page(project, page, panel_count=len(tpl["panels"]) if tpl else None, strict=False)
    numbers = [p.page for p in pages]
    if numbers != list(range(1, len(numbers) + 1)):
        issues.append(sc.Issue("error", "", "頁碼要從 1 連號，目前是 %s" % numbers))
    return meta, pages, issues


def read_script(project, n):
    n = _chapter(n)
    path = project.read_script_path(n)
    fid = project.root / "build" / "adapt" / ("ch%03d_fidelity.md" % n)
    out = {"path": str(path), "text": "", "exists": path.is_file(), "pages": [], "issues": [],
           "fidelity": fid.read_text(encoding="utf-8") if fid.is_file() else ""}
    if path.is_file():
        out["text"] = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        _, pages, issues = script_issues(project, n, out["text"])
        out["pages"] = [{"page": p.page, "template": p.template, "panels": len(p.panels)} for p in pages]
        out["issues"] = issue_dicts(issues)
    return out


def save_script(project, n, text):
    """人改的劇本：照存，回傳檢查結果（分鏡階段才會被擋）。"""
    n = _chapter(n)
    text = str(text or "").replace("\r\n", "\n")
    if not text.strip():
        raise WorkspaceError("劇本是空的")
    _, pages, issues = script_issues(project, n, text)
    if not pages:
        raise WorkspaceError("看不到任何「## 第 N 頁」標題，沒有存檔（格式見 docs/02_資料格式.md 第 4 節）")
    path = project.script_path(n)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return path, issue_dicts(issues)


# ---------------------------------------------------------------------------
# 分鏡
# ---------------------------------------------------------------------------
PANEL_ORDER = ("slot", "id", "shot", "angle", "location", "scene", "characters", "objects", "sfx", "bubbles", "seeds")


def normalize_storyboard(doc, n):
    """介面送來的分鏡 → 檔案格式：補 version、chapter、格 id，欄位順序固定、去掉空的選填欄位。"""
    if not isinstance(doc, dict) or not isinstance(doc.get("pages"), list):
        raise WorkspaceError("分鏡要是 {\"pages\": [ … ]}")
    pages = []
    for page in doc["pages"]:
        if not isinstance(page, dict) or not isinstance(page.get("panels"), list):
            raise WorkspaceError("分鏡的每一頁要有 page、template、panels")
        panels = []
        for panel in sorted(page["panels"], key=lambda p: int(p.get("slot") or 0) if isinstance(p, dict) else 0):
            if not isinstance(panel, dict):
                raise WorkspaceError("第 %s 頁：每一格要是物件" % page.get("page"))
            clean = dict(panel)
            if not clean.get("id"):
                clean["id"] = "p%03d_k%d" % (int(page.get("page") or 0), int(clean.get("slot") or 0))
            for key in ("objects", "sfx", "seeds"):
                if key in clean and not clean[key]:
                    del clean[key]
            if not clean.get("location"):
                clean.pop("location", None)
            panels.append({k: clean[k] for k in PANEL_ORDER if k in clean} | {k: v for k, v in clean.items() if k not in PANEL_ORDER})
        entry = {"page": page.get("page"), "template": page.get("template")}
        if page.get("bg"):
            entry["bg"] = page["bg"]
        entry["panels"] = panels
        pages.append(entry)
    _no_duplicates(pages)
    out = {"version": 1, "chapter": int(n), "title": str(doc.get("title") or "")}
    if doc.get("lang"):
        out["lang"] = str(doc["lang"]).strip()
    out["pages"] = pages
    return out


def _no_duplicates(pages):
    """M1 修正 L-2：重複的頁碼或格 id 會讓兩格共用同一個檔名與 seed（同一張圖），編譯卻不會發現。"""
    seen_pages, seen_ids = {}, {}
    for page in pages:
        no = page.get("page")
        if no in seen_pages:
            raise WorkspaceError("第 %s 頁出現兩次，沒有存檔；頁碼不能重複" % no)
        seen_pages[no] = True
        for panel in page["panels"]:
            pid = panel.get("id")
            if pid in seen_ids:
                raise WorkspaceError("格 id「%s」重複（第 %s 頁第 %s 格和第 %s 頁），沒有存檔；重複的格會共用同一張圖。把其中一個的 id 刪掉讓程式重編"
                                     % (pid, no, panel.get("slot"), seen_ids[pid]))
            seen_ids[pid] = no


def storyboard_issues(project, n, board, pages_data=None):
    """編譯以外的檢查（外觀字、每行字數、和劇本是否一致）。全部當提醒回傳。"""
    pages_data = pages_data or project.pages()
    issues = []
    script_pages = {}
    if project.script_path(n).is_file():
        _, sp, _ = sc.parse_script(project.script_path(n).read_text(encoding="utf-8"))
        script_pages = {p.page: p for p in sp}
    for page in board.get("pages") or []:
        issues += check.check_page_panels(project, page.get("page"), page.get("template"), page.get("panels"), pages_data)
        if page.get("page") in script_pages:
            issues += check.check_against_script(project, page["page"], page.get("panels") or [], script_pages[page["page"]])
    issues += check.check_pacing(board, pages_data)
    return issues


def read_storyboard(project, n):
    n = _chapter(n)
    path = project.read_storyboard_path(n)
    out = {"path": str(path), "storyboard": None, "issues": [], "compile_error": ""}
    if not path.is_file():
        return out
    try:
        board = project.load_storyboard(n)
    except ProjectError as error:
        out["compile_error"] = str(error)
        return out
    out["storyboard"] = board
    try:
        compile_chapter(project, board)
    except CompileError as error:
        out["compile_error"] = str(error)
    out["issues"] = issue_dicts(storyboard_issues(project, n, board))
    return out


def save_storyboard(project, n, doc):
    """人改的分鏡：先過 compile_chapter（不過就擋，訊息寫出哪一頁哪一格），其他檢查回傳成提醒。回傳 (路徑, 分鏡, issues)。"""
    n = _chapter(n)
    board = normalize_storyboard(doc, n)
    try:
        compile_chapter(project, board)
    except CompileError as error:
        raise WorkspaceError("分鏡無法編譯，沒有存檔：%s" % error)
    issues = storyboard_issues(project, n, board)
    # 探索用（D9／D30）：缺卡不算錯誤，但要講清楚哪幾格、怎麼解。龍套標 extra，名字寫錯就改 id（D11 只給建議）。
    for job in compile_chapter(project, board):
        where = "第 %s 頁第 %s 格" % (job["page"], job["slot"])
        for row in job.get("unresolved") or []:
            hint = ("；你是不是要對應到「%s」？" % "」或「".join(row["suggest"])) if row.get("suggest") else ""
            issues.append(sc.Issue("warn", where,
                                "探索用：角色「%s」還沒有卡片，這一格的外觀是猜的（可以先選圖、進頁面，補上卡片後會列成過期）。龍套請標 \"extra\": true；名字寫錯就改 id 或補別名%s" % (row["id"], hint)))
    path = project.storyboard_path(n)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(board, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path, board, issue_dicts(issues)


# ---------------------------------------------------------------------------
# 角色解析的三個一鍵動作（微5／D9、D10）：只動這一章的分鏡
# ---------------------------------------------------------------------------
def _chapter_panels(board):
    for page in board.get("pages") or []:
        for panel in page.get("panels") or []:
            yield page, panel


def chapters_with_id(project, skip, cid):
    """其他章也用了同一個 id 的章號（D10 的提示；不改它們）。"""
    out = []
    seen = set()
    paths = []
    for folder in project.storyboard_dirs():
        paths += sorted(folder.glob("ch*.json")) if folder.is_dir() else []
    for path in paths:
        if path in seen:
            continue
        seen.add(path)
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        no = int(doc.get("chapter") or re.sub(r"\D", "", path.stem) or 0)
        if not no or no == skip:
            continue
        if any(str(entry.get("id") or "") == cid for _page, panel in _chapter_panels(doc)
               for entry in panel.get("characters") or []):
            out.append(no)
    return out


def _character_edit(project, n, mutate):
    """讀這一章的分鏡 → mutate(board) → 走 save_storyboard（同一套驗證與存檔）。"""
    n = _chapter(n)
    try:
        board = project.load_storyboard(n)
    except ProjectError as error:
        raise WorkspaceError(str(error))
    extra = mutate(board) or {}
    path, saved, issues = save_storyboard(project, n, board)
    out = {"path": str(path), "chapter": n, "storyboard": saved, "issues": issues}
    out.update(extra)
    return out


def remap_character(project, n, old, new, remember_alias=False):
    """「對應到既有卡片」：這一章寫成 old 的角色 id 改成 new 那張卡（D10 只動這一章）。
    remember_alias=True 時順便把人按的這個寫法記進卡片的別名（D11）。"""
    old, new = str(old or "").strip(), str(new or "").strip()
    if not old or not new:
        raise WorkspaceError("對應要有「原本的寫法」與「卡片」兩個值")
    cid, how = cast.resolve(project, new)
    if cid is None:
        raise WorkspaceError("「%s」不是任何卡片的 id、姓名或別名；先建卡片，或把這個拼法補進別名" % new)
    if cid == old:
        raise WorkspaceError("「%s」本來就對得上這張卡，不用改" % old)

    def mutate(board):
        changed = []
        for page, panel in _chapter_panels(board):
            hit = False
            for entry in panel.get("characters") or []:
                if str(entry.get("id") or "") != old:
                    continue
                entry["id"] = cid
                entry.pop("extra", None)                  # 有卡了，臨時角色的旗標就沒有意義
                hit = True
            for bubble in panel.get("bubbles") or []:     # 說話的人寫的是卡片 id，一起改（不然編譯不過）
                if str(bubble.get("speaker") or "") == old:
                    bubble["speaker"] = cid
                    hit = True
            if hit:
                changed.append({"page": page.get("page"), "slot": panel.get("slot")})
        if not changed:
            raise WorkspaceError("這一章的分鏡沒有用到「%s」；別章請先切到那一章" % old)
        return {"changed": changed}

    out = _character_edit(project, n, mutate)
    out["card"], out["how"], out["aliases"] = cid, how, []
    if remember_alias:
        path, aliases = bible.add_alias(project, cid, old)
        project.characters[cid]["aliases"] = aliases        # 這一個請求內就生效
        out["aliases"], out["card_path"] = [old], str(path)
    out["other_chapters"] = chapters_with_id(project, n, old)
    return out


def mark_extra(project, n, cid):
    """「標為臨時角色」：這一章把這個 id 標成 extra: true（D9），這一格不再是探索用（D30：之前用缺卡畫的圖會列成過期）。龍套不佔聖經的位置。"""
    cid = str(cid or "").strip()
    if not cid:
        raise WorkspaceError("要指定角色 id")
    if cast.resolve(project, cid)[0] is not None:
        raise WorkspaceError("「%s」已經有卡片，不需要標成臨時角色" % cid)

    def mutate(board):
        changed = []
        for page, panel in _chapter_panels(board):
            for entry in panel.get("characters") or []:
                if str(entry.get("id") or "") == cid:
                    entry["extra"] = True
                    changed.append({"page": page.get("page"), "slot": panel.get("slot")})
        if not changed:
            raise WorkspaceError("這一章的分鏡沒有用到「%s」" % cid)
        return {"changed": changed}

    out = _character_edit(project, n, mutate)
    out["other_chapters"] = chapters_with_id(project, n, cid)
    return out


def drop_character(project, n, cid):
    """「從這一格移除」：這一章把這個角色從 characters 拿掉，他說的對話框改成旁白（D9 的第三個動作）。"""
    cid = str(cid or "").strip()
    if not cid:
        raise WorkspaceError("要指定角色 id")

    def mutate(board):
        changed, narration = [], []
        for page, panel in _chapter_panels(board):
            chars = panel.get("characters") or []
            keep = [entry for entry in chars if str(entry.get("id") or "") != cid]
            if len(keep) != len(chars):
                panel["characters"] = keep
                changed.append({"page": page.get("page"), "slot": panel.get("slot")})
            for bubble in panel.get("bubbles") or []:
                if str(bubble.get("speaker") or "") != cid:
                    continue
                bubble["kind"] = "narration"
                bubble.pop("speaker", None)
                bubble.pop("offscreen", None)
                narration.append({"page": page.get("page"), "slot": panel.get("slot")})
        if not changed and not narration:
            raise WorkspaceError("這一章的分鏡沒有用到「%s」" % cid)
        return {"changed": changed, "narration": narration}

    out = _character_edit(project, n, mutate)
    out["other_chapters"] = chapters_with_id(project, n, cid)
    return out


def compile_one(project, n, panel_id, doc=None):
    """編譯一格（doc 是還沒存的分鏡；None 就讀檔）。回傳 compile 的工作（含 prompt、width、height、seeds）。"""
    n = _chapter(n)
    board = normalize_storyboard(doc, n) if doc is not None else project.load_storyboard(n)
    page_no = next((pg for pg, pid in panel_ids(board) if pid == panel_id), None)
    if page_no is None:
        raise WorkspaceError("分鏡裡沒有格「%s」" % panel_id)
    try:
        jobs = compile_chapter(project, board, only_page=page_no)
    except CompileError as error:
        raise WorkspaceError(str(error))
    return next(j for j in jobs if j["id"] == panel_id)


# ---------------------------------------------------------------------------
# 出圖與選圖
# ---------------------------------------------------------------------------
EDIT_SUFFIX = re.compile(r"^edit\d+$")
SUFFIX_RE = re.compile(r"_s(\d+)(?:_([A-Za-z0-9-]+))?(?:__([A-Za-z0-9-]+))?\.png$")


def candidate_info(name):
    """候選圖的檔名 → {file, seed, preset, profile}（見 comfy.render_name）。"""
    m = SUFFIX_RE.search(name)
    profile = (m.group(3) or "") if m else ""
    edited = bool(EDIT_SUFFIX.match(profile))          # 局部修圖的結果 <原檔名>__editNN.png（modules/t2c/edit.py），不是 profile 後綴
    return {"file": name, "seed": int(m.group(1)) if m else None,
            "preset": (m.group(2) or "") if m else "", "profile": "" if edited else profile, "edit": edited}


def panels_status(project, n):
    """每一格：候選圖、目前的選圖、生圖尺寸、格子尺寸（組版後）。分鏡要能編譯。"""
    n = _chapter(n)
    try:
        board = project.load_storyboard(n)
        jobs = compile_chapter(project, board)
    except (ProjectError, CompileError) as error:
        raise WorkspaceError(str(error))
    try:
        picks = compose.load_picks(project, n)
    except compose.ComposeError as error:
        raise WorkspaceError(str(error))
    by_id = {}
    for page in board.get("pages") or []:
        for panel in page.get("panels") or []:
            by_id[panel.get("id") or "p%03d_k%d" % (page["page"], panel["slot"])] = panel
    rows = []
    for job in jobs:
        rect = job["rect_px"]
        panel = by_id.get(job["id"], {})
        rows.append({
            "id": job["id"], "page": job["page"], "slot": job["slot"],
            "gen_size": [job["width"], job["height"]], "cell_size": [rect[2] - rect[0], rect[3] - rect[1]],
            "seeds": job["seeds"], "scene": panel.get("scene", ""),
            "characters": [c.get("id") for c in panel.get("characters") or []],
            "lines": [b.get("text", "") for b in panel.get("bubbles") or []],
            "candidates": [candidate_info(name) for name in compose.candidates(project, n, job["id"])],
            "pick": picks.get(job["id"]),
        })
    return {"panels": rows, "pages": sorted({r["page"] for r in rows})}


def pick_explore(project, n, board, panel_id):
    """選圖時這一格「沒有卡片」的角色（P4，D30）：現在還是探索用的，加上這一格出圖時指紋檔記的探索用角色
    （圖是那時候畫的；之後補了卡片但還沒重畫，選舊圖一樣算）。分鏡編不過就只看指紋檔。"""
    from . import stale
    names = set((stale.stored(project, n).get(panel_id) or {}).get("explore") or [])
    page_no = next((pg for pg, pid in panel_ids(board) if pid == panel_id), None)
    try:
        jobs = compile_chapter(project, board, only_page=page_no)
    except CompileError:
        jobs = []
    for job in jobs:
        if job["id"] == panel_id:
            names |= set(job.get("explore") or [])
    return sorted(names)


def refresh_pick_explore(project, n, jobs, written):
    """重畫蓋掉了選中的那張（同 seed 覆蓋）：那張圖是照現在的卡片畫的，選圖紀錄的 explore 跟著更新（P4）。
    written 是這次寫出的檔名。picks 讀不了就不動（組版那邊會報）。回傳更新了幾格。"""
    written = set(written or ())
    try:
        picks = compose.load_picks(project, n)
    except compose.ComposeError:
        return 0
    changed = 0
    for job in jobs:
        entry = picks.get(job["id"])
        if not entry or entry["image"] not in written:
            continue
        now = sorted(job.get("explore") or [])
        if (entry.get("explore") or []) == now:
            continue
        entry = dict(entry, explore=now)
        if not now:
            entry.pop("explore")
        picks[job["id"]] = entry
        changed += 1
    if changed:
        compose.save_picks(project, n, picks)
    return changed


def set_pick(project, n, panel_id, image=None, focus=None, zoom=None, fit_bg=None, clear=False):
    """改一格的選圖、焦點、放大、留白背景（立刻寫 picks/）。換圖時焦點、放大回到預設。回傳這一格的新紀錄（clear 時是 None）。
    探索用的格也可以選（P4，D30 取代 D2 的「不進 picks」）：換圖時記下這時候沒有卡片的角色（explore）；
    只改焦點、放大時保留原本的紀錄。"""
    n = _chapter(n)
    try:
        board = project.load_storyboard(n)
        picks = compose.load_picks(project, n)
    except (ProjectError, compose.ComposeError) as error:
        raise WorkspaceError(str(error))
    if panel_id not in {pid for _, pid in panel_ids(board)}:
        raise WorkspaceError("分鏡裡沒有格「%s」" % panel_id)
    if clear:
        picks.pop(panel_id, None)
        compose.save_picks(project, n, picks)
        return None
    entry = dict(picks.get(panel_id) or {})
    if image:
        if image != entry.get("image"):
            entry = {"image": image, "explore": pick_explore(project, n, board, panel_id)}
    elif not entry:
        entry = {"image": compose.default_candidate(project, n, panel_id) or "",
                 "explore": pick_explore(project, n, board, panel_id)}
    if focus is not None:
        entry["focus"] = focus
    if zoom is not None:
        entry["zoom"] = zoom
    if fit_bg is not None:
        if fit_bg in ("", "white"):
            entry.pop("fit_bg", None)
        else:
            entry["fit_bg"] = fit_bg
    try:
        entry = compose.check_pick(panel_id, entry)
    except compose.ComposeError as error:
        raise WorkspaceError(str(error))
    if not (compose.renders_dir(project, n) / entry["image"]).is_file():
        raise WorkspaceError("「%s」選的圖不存在：renders/%s/%s" % (panel_id, compose.chapter_name(n), entry["image"]))
    picks[panel_id] = entry
    compose.save_picks(project, n, picks)
    return entry


def next_seeds(job, count, existing, seed_base=0):
    """「加畫」：依序看這一格的 seeds（手動指定的、再來是候選編號 0、1、2… 由格 id 算出的），
    跳過已經畫過的（existing），取 count 個。同一格永遠得到同一串，見 docs/05_介面設計.md 第 3 節。"""
    out, seen = [], set(existing)
    for seed in job.get("seeds") or []:
        if len(out) >= count:
            return out
        if seed not in seen:
            out.append(seed)
            seen.add(seed)
    index = 0
    while len(out) < count and index < 10000:
        seed = _seed(job["id"], index, seed_base)
        if seed not in seen:
            out.append(seed)
            seen.add(seed)
        index += 1
    return out


# ---------------------------------------------------------------------------
# 分鏡版型庫（1.19.0）：內建模板＋專案自訂模板。自訂的存在專案資料夾的版型檔，
# 用 project.yaml 的 layout（mode: merge）疊在內建的上面——分鏡頁的模板下拉就會出現（標「專案」）。
# ---------------------------------------------------------------------------
CUSTOM_LAYOUT_FILE = "layouts/custom.json"
TEMPLATE_FIELDS = ("name", "mood", "turn", "panels", "shapes")


def _template_row(key, tpl, source, builtin_keys):
    row = {"key": key, "source": source, "overrides_builtin": source == "project" and key in builtin_keys}
    for field in TEMPLATE_FIELDS:
        if field in tpl:
            row[field] = tpl[field]
    row.setdefault("name", key)
    return row


def template_usage(project, keys=None):
    """哪幾章哪幾頁用了這些模板：{key: ["第 1 章第 3 頁", …]}。分鏡檔讀不到的章略過。"""
    wanted = set(keys) if keys is not None else None
    used = {}
    for n in chapter_numbers(project):
        board = _read_json(project.root / "storyboard" / ("ch%03d.json" % n))
        for page in (board or {}).get("pages") or []:
            key = str((page or {}).get("template") or "")
            if key and (wanted is None or key in wanted):
                used.setdefault(key, []).append("第 %d 章第 %s 頁" % (n, page.get("page")))
    return used


def layout_library(project):
    """分鏡版型頁的資料：頁面比例、每個模板（內建／專案、有沒有蓋掉內建的）、專案版型檔的設定、各模板用在哪裡。"""
    builtin = layout.load_pages()
    info = {}
    try:
        merged = layout.load_project_pages(project, info)
    except layout.LayoutError as error:
        raise WorkspaceError(str(error))
    from_project = set(info.get("templates") or [])
    builtin_keys = set(builtin["templates"])
    rows = [_template_row(k, t, "project" if k in from_project else "builtin", builtin_keys)
            for k, t in merged["templates"].items()]
    page = merged["page"]
    return {
        "page": {k: page[k] for k in ("width_mm", "height_mm") if k in page},
        "templates": rows,
        "layout": info,
        "custom_file": CUSTOM_LAYOUT_FILE,
        "usage": template_usage(project),
    }


def _custom_target(project):
    """自訂模板要寫進哪個檔：project.yaml 已經指定 layout 就用那個檔，否則用 layouts/custom.json。
    回傳 (路徑, 要不要在 project.yaml 加 layout)。版型檔要在專案資料夾裡面。"""
    try:
        path, mode, name = layout.layout_spec(project)
    except layout.LayoutError as error:
        raise WorkspaceError(str(error))
    root = Path(project.root).resolve()
    if path is None:
        return root / CUSTOM_LAYOUT_FILE, True
    resolved = Path(path).resolve()
    if root not in resolved.parents:
        raise WorkspaceError("project.yaml 的 layout.file 指到專案資料夾外面（%s）；自訂模板只寫進專案資料夾裡的版型檔" % path)
    return resolved, False


def _write_layout_file(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)


def check_custom_templates(project, text):
    """只檢查不存檔：回傳 {templates: [列], notes: [提醒], conflicts: {builtin: [...], project: [...]}}。"""
    try:
        templates, notes = layout.parse_templates_text(text)
        builtin = layout.load_pages()
        info = {}
        layout.load_project_pages(project, info)
    except layout.LayoutError as error:
        raise WorkspaceError(str(error))
    builtin_keys = set(builtin["templates"])
    project_keys = set(info.get("templates") or [])
    for key, tpl in templates.items():
        notes += layout.template_warnings(key, tpl)
    used = template_usage(project, templates.keys())
    for key in sorted(used):
        if key in project_keys or key in builtin_keys:
            notes.append("模板「%s」已經用在 %s；存檔後這幾頁會改用新的格子" % (key, "、".join(used[key][:5])
                                                                         + ("…" if len(used[key]) > 5 else "")))
    return {
        "templates": [_template_row(k, t, "project", builtin_keys) for k, t in templates.items()],
        "notes": notes,
        "conflicts": {"builtin": sorted(k for k in templates if k in builtin_keys),
                      "project": sorted(k for k in templates if k in project_keys)},
    }


def save_custom_templates(project, text, overwrite_builtin=False):
    """把自訂模板存進專案的版型檔（同名的專案模板直接更新）。和內建模板同名時，要 overwrite_builtin 才會蓋掉。
    第一次存檔會建立 layouts/custom.json，並在 project.yaml 加 layout: {file, mode: merge}。"""
    result = check_custom_templates(project, text)
    if result["conflicts"]["builtin"] and not overwrite_builtin:
        raise WorkspaceError("模板代號「%s」和內建模板同名；改個代號，或勾選「蓋掉同名的內建模板」再存"
                             % "、".join(result["conflicts"]["builtin"]))
    templates, _ = layout.parse_templates_text(text)
    path, add_spec = _custom_target(project)
    doc = _read_json(path) if path.is_file() else None
    if not isinstance(doc, dict):
        doc = {"_說明": "這個專案自訂的分鏡版型（「分鏡版型」頁存的）。格式同 t2c/data/pages.json；"
                       "project.yaml 的 layout 用 merge 疊在內建模板上。", "templates": {}}
    doc.setdefault("templates", {})
    added = [k for k in templates if k not in doc["templates"]]
    updated = [k for k in templates if k in doc["templates"]]
    doc["templates"].update(templates)
    try:
        layout.merge_pages(layout.load_pages(), layout.validate_pages(doc, str(path)), str(path))   # 合併後還要是合法版型
    except layout.LayoutError as error:
        raise WorkspaceError(str(error))
    _write_layout_file(path, doc)
    if add_spec:
        rel = path.relative_to(Path(project.root).resolve()).as_posix()
        _replace_yaml_keys(project, ("layout",), {"layout": {"file": rel, "mode": "merge"}})
    return {"file": str(path), "added": added, "updated": updated, "notes": result["notes"]}


def delete_custom_templates(project, keys):
    """從專案版型檔刪掉自訂模板。還有分鏡在用的不刪（列出哪一章哪一頁）。
    刪到一個都不剩、而且是 layouts/custom.json 時，連同檔案與 project.yaml 的 layout 一起拿掉。"""
    keys = [str(k) for k in (keys or []) if str(k).strip()]
    if not keys:
        raise WorkspaceError("要給 keys（要刪的模板代號）")
    path, add_spec = _custom_target(project)
    doc = _read_json(path) if path.is_file() else None
    have = (doc or {}).get("templates") or {}
    missing = [k for k in keys if k not in have]
    if add_spec or missing:
        raise WorkspaceError("這些不是這個專案的自訂模板，不能刪：%s" % "、".join(missing or keys))
    used = template_usage(project, keys)
    if used:
        raise WorkspaceError("還有分鏡在用，先到分鏡頁換掉再刪：%s" % "；".join(
            "%s（%s）" % (k, "、".join(v[:5]) + ("…" if len(v) > 5 else "")) for k, v in sorted(used.items())))
    for key in keys:
        del have[key]
    removed_file = False
    if not have:
        root = Path(project.root).resolve()
        if path == (root / CUSTOM_LAYOUT_FILE).resolve():
            path.unlink()
            _replace_yaml_keys(project, ("layout",), None)
            removed_file = True
        else:
            raise WorkspaceError("版型檔 %s 至少要留一個模板（這個檔是 project.yaml 自己指定的，不會自動拿掉）" % path)
    else:
        _write_layout_file(path, doc)
    return {"file": str(path), "deleted": keys, "removed_file": removed_file}
