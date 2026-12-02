"""分鏡檔(自有格式,version 1)的建立、正規化與存取。規格見 docs/02_API合約.md 第 2 節。

    {
      "version": 1,
      "chapter": 1,
      "title": "",
      "reading": "rtl",
      "source": {"name": "comic.zip", "kind": "zip", "page_count": 12},
      "pages": [
        {"page": 1, "file": "pages/p001.png", "size": [1500, 2100],
         "panels": [
           {"id": "p001_k1", "slot": 1, "box": [0.02, 0.01, 0.98, 0.32],
            "px": [30, 21, 1440, 651], "rim": true, "confidence": 0.0,
            "bubbles": [{"kind": "speech", "box": [...], "anchor": [0.5, 0.2], "text": ""}]}
         ]}
      ]
    }

box 一律是頁面正規化 0–1、原點左上。slot 是閱讀順序(1 開始),id 由 page/slot 決定。
匯出 text2comics 時才轉成「面板內正規化」——那件事在 export_t2c.py。
"""
from __future__ import annotations

import json
from pathlib import Path

from . import geom
from .errors import StoryboardError

VERSION = 1
READINGS = ("rtl", "ltr")
BUBBLE_KINDS = ("speech", "thought", "shout", "whisper", "narration", "sfx", "unknown")
PANEL_KEYS = ("id", "slot", "box", "px", "rim", "confidence", "bubbles")
BUBBLE_KEYS = ("kind", "box", "anchor", "text")
PAGE_KEYS = ("page", "file", "size", "panels")
CHAPTER_KEYS = ("version", "chapter", "title", "reading", "source", "pages")
MAX_PANELS = 64


def panel_id(page: int, slot: int) -> str:
    """p001_k1 —— 頁碼補三位、格號不補。匯出後 text2comics 也用同一組 id。"""
    return "p%03d_k%d" % (int(page), int(slot))


def new_chapter(chapter: int, source: dict | None = None, reading: str = "rtl", title: str = "") -> dict:
    """開一本新的分鏡檔。source 是 {name, kind, page_count},只用來說明來源。"""
    if reading not in READINGS:
        raise StoryboardError("reading 只能是 %s,收到 %r" % ("/".join(READINGS), reading))
    return {
        "version": VERSION,
        "chapter": int(chapter),
        "title": str(title or ""),
        "reading": reading,
        "source": dict(source or {}),
        "pages": [],
    }


def add_page(board: dict, page: int, file: str, size, panels) -> dict:
    """把一頁的偵測結果塞進分鏡檔;回傳同一個 dict(方便鏈式呼叫)。"""
    board.setdefault("pages", []).append(
        {"page": int(page), "file": str(file), "size": [int(size[0]), int(size[1])], "panels": list(panels or [])}
    )
    return board


def normalize(board: dict) -> dict:
    """排序、補 id、夾住座標、丟掉空值、固定鍵的順序。存檔前一定要過這一關。"""
    if not isinstance(board, dict):
        raise StoryboardError("分鏡檔的最外層要是 JSON 物件")
    reading = board.get("reading") or "rtl"
    if reading not in READINGS:
        raise StoryboardError("reading 只能是 %s,收到 %r" % ("/".join(READINGS), reading))
    try:
        chapter = int(board.get("chapter", 1))
    except (TypeError, ValueError):
        raise StoryboardError("chapter 要是整數:%r" % (board.get("chapter"),))

    pages = []
    seen_pages = set()
    for raw_page in board.get("pages") or []:
        if not isinstance(raw_page, dict):
            raise StoryboardError("每一頁都要是 JSON 物件")
        try:
            number = int(raw_page.get("page"))
        except (TypeError, ValueError):
            raise StoryboardError("頁碼要是整數:%r" % (raw_page.get("page"),))
        if number < 1 or number in seen_pages:
            raise StoryboardError("頁碼 %r 重複或小於 1" % (number,))
        seen_pages.add(number)
        size = raw_page.get("size") or [0, 0]
        try:
            width, height = int(size[0]), int(size[1])
        except (TypeError, ValueError, IndexError):
            raise StoryboardError("第 %d 頁的 size 要是 [寬, 高]:%r" % (number, size))

        panels = []
        raw_panels = raw_page.get("panels") or []
        if len(raw_panels) > MAX_PANELS:
            raise StoryboardError("第 %d 頁有 %d 格,超過上限 %d" % (number, len(raw_panels), MAX_PANELS))
        for slot, raw_panel in enumerate(raw_panels, 1):
            panels.append(_panel(raw_panel, number, slot, (width, height)))

        pages.append(
            {
                "page": number,
                "file": str(raw_page.get("file") or "pages/p%03d.png" % number),
                "size": [width, height],
                "panels": panels,
            }
        )
    pages.sort(key=lambda item: item["page"])

    return {
        "version": VERSION,
        "chapter": chapter,
        "title": str(board.get("title") or ""),
        "reading": reading,
        "source": dict(board.get("source") or {}),
        "pages": pages,
    }


def _panel(raw, page: int, slot: int, size) -> dict:
    if not isinstance(raw, dict):
        raise StoryboardError("第 %d 頁第 %d 格要是 JSON 物件" % (page, slot))
    try:
        box = geom.check_box(raw.get("box"))
    except ValueError as error:
        raise StoryboardError("第 %d 頁第 %d 格的 box 不合法:%s" % (page, slot, error))
    px = raw.get("px")
    if isinstance(px, (list, tuple)) and len(px) == 4:
        px = [int(round(float(v))) for v in px]
    else:
        rect = geom.box_to_px(box, size)
        px = rect.as_list()
    return {
        "id": panel_id(page, slot),
        "slot": slot,
        "box": box,
        "px": px,
        "rim": bool(raw.get("rim", True)),
        "confidence": round(float(raw.get("confidence") or 0.0), 3),
        "bubbles": _bubbles(raw.get("bubbles") or [], page, slot),
    }


def _bubbles(raw_list, page: int, slot: int) -> list:
    out = []
    for index, raw in enumerate(raw_list, 1):
        if not isinstance(raw, dict):
            raise StoryboardError("第 %d 頁第 %d 格第 %d 個對話框要是 JSON 物件" % (page, slot, index))
        try:
            box = geom.check_box(raw.get("box"))
        except ValueError as error:
            raise StoryboardError("第 %d 頁第 %d 格第 %d 個對話框的 box 不合法:%s" % (page, slot, index, error))
        anchor = raw.get("anchor")
        if not (isinstance(anchor, (list, tuple)) and len(anchor) == 2):
            anchor = [(box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0]
        kind = str(raw.get("kind") or "speech")
        if kind not in BUBBLE_KINDS:
            kind = "unknown"
        out.append(
            {
                "kind": kind,
                "box": box,
                "anchor": [round(float(anchor[0]), geom.NDIGITS), round(float(anchor[1]), geom.NDIGITS)],
                "text": str(raw.get("text") or ""),
            }
        )
    return out


def validate(board: dict) -> dict:
    """normalize 之後再檢查一遍「能不能用」:至少一頁、每頁至少一格。"""
    clean = normalize(board)
    if not clean["pages"]:
        raise StoryboardError("分鏡檔裡沒有頁面")
    for page in clean["pages"]:
        if not page["panels"]:
            raise StoryboardError("第 %d 頁沒有任何一格" % page["page"])
    return clean


def save(board: dict, path) -> Path:
    """寫檔:UTF-8、2 空白縮排、中文不轉義、結尾換行、先寫 .tmp 再換。"""
    target = Path(path)
    clean = normalize(board)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(clean, ensure_ascii=False, indent=2) + "\n"
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(target)
    return target


def load(path) -> dict:
    """讀檔並 normalize。壞掉的 JSON 會變成 StoryboardError,不是 json 的原始例外。"""
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise StoryboardError("%s 不是合法的 JSON:%s" % (source.name, error))
    except OSError as error:
        raise StoryboardError("讀不到 %s:%s" % (source.name, error))
    return normalize(raw)


def count_panels(board: dict) -> int:
    return sum(len(page.get("panels") or []) for page in board.get("pages") or [])


def count_bubbles(board: dict) -> int:
    return sum(len(panel.get("bubbles") or []) for page in board.get("pages") or [] for panel in page.get("panels") or [])
