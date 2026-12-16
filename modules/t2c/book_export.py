"""整本／單卷輸出：把多章的頁面 PNG 依章序、頁序串成一個 PDF 或 CBZ。

- 只讀已經輸出的頁面 PNG（export.chapter_pages），不重新組版。
- 每一章都先過交付前 QA 閘門（export.qa_gate）：缺頁面 PNG 一律擋（override 也跳不過）；
  嵌字排版阻擋要 override=True 才照樣輸出。錯誤訊息會寫出是哪一章、哪一頁。
- PDF 沿用 export.build_pdf（右翻、不寫時間戳）；CBZ 用標準函式庫 zipfile，頁面檔名
  chNNN_pNNN.png（依章序、頁序，自然排序），外加 ComicInfo.xml。
- 輸出到 <專案>/out/：整本 book_<書名>.pdf／cbz；單卷 volume_NN.pdf／cbz。
"""
from __future__ import annotations

import re
import zipfile
from io import BytesIO
from pathlib import Path

from PIL import Image

from . import compose, export, outline, workspace
from .export import ExportError
from .project import ProjectError

FORMATS = ("pdf", "cbz")
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SPACES = re.compile(r"\s+")


def safe_name(text, fallback="book", limit=60):
    """檔名不能用的字元換成空白、收斂空白、去掉結尾的點；空的就用 fallback。"""
    name = _BAD_CHARS.sub(" ", str(text or ""))
    name = _SPACES.sub(" ", name).strip(" .")
    name = name[:limit].rstrip(" .")
    return name or fallback


def _config(project):
    config = getattr(project, "config", None)
    return config if isinstance(config, dict) else {}


def _title(project):
    return str(_config(project).get("title") or "").strip()


def _language(project):
    language = str(_config(project).get("language") or "zh-TW")
    return language if export.LANG_RE.match(language) else "zh-TW"


def resolve_volume_chapters(project, volume_no):
    """這一卷的章號（排序）：先看卷綱裡的章節分配；卷綱沒分配（或沒有卷綱）就看章綱的 volume 欄位。"""
    try:
        no = int(volume_no)
    except (TypeError, ValueError):
        raise ExportError("卷號要是正整數：%r" % (volume_no,))
    if no < 1:
        raise ExportError("卷號要是正整數：%r" % (volume_no,))
    volume = outline.load_volume(project, no) or {}
    allocated = sorted({int(c["no"]) for c in (volume.get("chapters") or [])})
    if allocated:
        return allocated
    return sorted(ch for ch, row in outline.list_chapter_outlines(project).items() if row.get("volume") == no)


def book_chapters(project):
    """整本要輸出哪些章：專案裡實際存在的章（source／plan／script／storyboard）。"""
    return sorted(int(n) for n in workspace.chapter_numbers(project))


def scope(project):
    """介面用：卷清單（每卷含解析後的章號）與專案裡的章。章綱指到不存在的卷也會列出來。"""
    outlines = outline.list_chapter_outlines(project)
    volumes = outline.list_volumes(project)
    known = {v["no"] for v in volumes} | {o["volume"] for o in outlines.values() if o.get("volume") is not None}
    rows = []
    for no in sorted(known):
        volume = next((v for v in volumes if v["no"] == no), {})
        rows.append({"no": no, "title": str(volume.get("title") or ""),
                     "chapters": resolve_volume_chapters(project, no)})
    return {"volumes": rows, "chapters": book_chapters(project)}


def _pick_chapters(project, chapters, scope_name, volume_no):
    if chapters is not None:
        try:
            picked = sorted({int(n) for n in chapters})
        except (TypeError, ValueError):
            raise ExportError("章節清單要是章號（整數）：%r" % (chapters,))
        if not picked:
            raise ExportError("沒有任何章節可以輸出")
        return picked
    if scope_name == "volume":
        if volume_no in (None, ""):
            raise ExportError("要指定卷號（volume）")
        picked = resolve_volume_chapters(project, volume_no)
        if not picked:
            raise ExportError("第 %d 卷沒有分配到章節" % int(volume_no))
        return picked
    if scope_name != "book":
        raise ExportError("範圍要是 book（整本）或 volume（單卷），目前是 %r" % (scope_name,))
    picked = book_chapters(project)
    if not picked:
        raise ExportError("專案裡沒有任何章節可以輸出")
    return picked


def _block_message(blockers, overridable):
    lines = ["交付前 QA 檢查未通過，已停止輸出："] + ["- " + text for text in blockers]
    if overridable:
        lines.append("確定要照樣輸出，請加 override（例如 ?override=1）。")
    else:
        lines.append("缺頁面 PNG 一定要先輸出頁面，不能用 override 跳過。")
    return "\n".join(lines)


def _blocker_text(chapter, row):
    return "第 %d 章：%s" % (int(chapter), row["message"])


def _write(target, data):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)
    return target


def build_cbz(pages, target, meta=None):
    """pages：[(ZIP 內檔名, PNG 路徑)]（依閱讀順序）。回傳 Path。

    PNG 原檔不重新壓縮；時間戳固定（1980-01-01）所以同樣輸入產生同樣位元組；最後放 ComicInfo.xml。"""
    if not pages:
        raise ExportError("沒有任何頁面可以輸出")
    sizes, gray = [], True
    for number, (_, path) in enumerate(pages, 1):
        try:
            with Image.open(path) as img:
                sizes.append((number, img.size[0], img.size[1]))
                gray = gray and img.mode in ("L", "1", "LA")
        except OSError as error:
            raise ExportError("讀不了頁面圖 %s（%s）" % (Path(path).name, error))
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, path in pages:
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            try:
                raw = Path(path).read_bytes()
            except OSError as error:
                raise ExportError("讀不了頁面圖 %s（%s）" % (Path(path).name, error))
            archive.writestr(info, raw)
        info = zipfile.ZipInfo(export.CBZ_COMMENT_NAME)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        archive.writestr(info, export.comic_info(meta, sizes, gray).encode("utf-8"))
    return _write(target, buffer.getvalue())


def export_book(project, fmt, chapters=None, scope="book", volume_no=None, override=False):
    """整本（或單卷、或指定 chapters）→ 一個 PDF／CBZ。回傳 (Path, 警告清單)。

    QA 與 export.export_chapter 一致：範圍內任何一章缺頁面 PNG 一律擋（override 也跳不過）；
    嵌字排版阻擋要 override=True 才照樣輸出。錯誤訊息會寫出是哪一章、哪一頁。
    chapters 給了就照它（排序、去重）；否則 scope="volume" 走 resolve_volume_chapters，scope="book" 走全書章節。"""
    fmt = str(fmt or "").lower()
    if fmt not in FORMATS:
        raise ExportError("格式要是 %s，目前是 %r" % ("、".join(FORMATS), fmt))
    scope_name = str(scope or "book").strip().lower()
    picked = _pick_chapters(project, chapters, scope_name, volume_no)

    blockers, warnings = [], []
    for ch in picked:
        try:
            gate = export.qa_gate(project, ch)
        except (export.ExportError, ProjectError) as error:
            raise ExportError("第 %d 章：%s" % (ch, error))
        blockers.extend((ch, row) for row in gate["blockers"])
        warnings.extend("第 %d 章：%s" % (ch, row["message"])
                        for row in gate["warnings"] if row.get("stage") == "letter")
    missing = [row for _, row in blockers if row.get("code") == "missing_page"]
    if missing:
        raise ExportError(_block_message([_blocker_text(ch, row) for ch, row in blockers], False))
    if blockers and not override:
        raise ExportError(_block_message([_blocker_text(ch, row) for ch, row in blockers], True))

    pages = []                      # [(CBZ 內的檔名, PNG 路徑)]，依章序、頁序
    for ch in picked:
        try:
            rows, extra = export.chapter_pages(project, ch)
        except ProjectError as error:
            raise ExportError("第 %d 章：%s" % (ch, error))
        warnings.extend("第 %d 章：%s" % (ch, text) for text in extra)
        for number, path in rows:
            pages.append(("%s_p%03d.png" % (compose.chapter_name(ch), int(number)), Path(path)))
    if not pages:
        raise ExportError("沒有任何頁面可以輸出")

    work, language = _title(project), _language(project)
    meta = {"work": work, "language": language}
    if scope_name == "volume":
        volume_title = str((outline.load_volume(project, volume_no) or {}).get("title") or "").strip()
        label = "第 %d 卷" % int(volume_no) + (("　" + volume_title) if volume_title else "")
        meta["title"] = (work + "　" if work else "") + label
        meta["chapter"] = int(volume_no)
        stem = "volume_%02d" % int(volume_no)
    else:
        meta["title"] = work
        stem = ("book_" + safe_name(work)) if work else "book"
    target = project.root / "out" / (stem + "." + fmt)
    if fmt == "pdf":
        path = export.build_pdf([path for _, path in pages], target, meta,
                                quality=export.DEFAULT_QUALITY, spread=True)
    else:
        path = build_cbz(pages, target, meta)
    return path, warnings
