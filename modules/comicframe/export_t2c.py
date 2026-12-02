"""匯出成 text2comics 讀得進去的 storyboard 格式。介面凍結,實作由 io-core 填。

它的格式重點(已查證):
  · 每頁要靠 pages.json 的某個 template 決定格子幾何,storyboard JSON 本身沒有格子座標;
    slot 是該 template 的 panels 陣列索引(右→左閱讀序)。
  · bubble 的 anchor 是「面板內正規化」,不是頁面正規化 —— 這裡要換算。
  · panel 只認 slot/id/shot/angle/location/scene/characters/objects/sfx/bubbles/seeds/border/effect/prompt。

pages.json 的 templates 本身已經是右→左閱讀序(例如 3e = 右上、右下、左側整條),
所以 load_templates 保留檔案順序,不重排 —— 重排會讓 slot 對不上它自己生成圖片的格子。
"""
from __future__ import annotations

import json
from pathlib import Path

from . import geom, storyboard
from .errors import ExportError, StoryboardError

TEMPLATES_PATH = Path(__file__).resolve().parent / "data" / "pages.json"

# text2comics 接受的鍵(docs/02_API合約.md 第 5 節);多一個鍵它的 check.py 就會警告。
ALLOWED_PANEL_KEYS = (
    "slot",
    "id",
    "shot",
    "angle",
    "location",
    "scene",
    "characters",
    "objects",
    "sfx",
    "bubbles",
    "seeds",
    "border",
    "effect",
    "prompt",
)
ALLOWED_BUBBLE_KEYS = ("kind", "speaker", "text", "anchor", "offscreen")
DEFAULT_ANCHOR = [0.5, 0.15]


def load_templates() -> dict:
    """讀 comicframe/data/pages.json 的 templates。

    回傳 {template 名: {name, mood, turn, panels: [[x0,y0,x1,y1], ...]}},panels 已照右→左閱讀序排好。
    鍵是 pages.json 的 templates 鍵(2h / 3a / 4d …),也就是 storyboard 裡 template 欄位要填的值。
    """
    try:
        raw = json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))
    except OSError as error:
        raise ExportError("讀不到版面模板 %s:%s" % (TEMPLATES_PATH.name, error))
    except json.JSONDecodeError as error:
        raise ExportError("%s 不是合法的 JSON:%s" % (TEMPLATES_PATH.name, error))
    templates = raw.get("templates") if isinstance(raw, dict) else None
    if not isinstance(templates, dict) or not templates:
        raise ExportError("%s 裡沒有 templates" % TEMPLATES_PATH.name)

    catalog = {}
    for name, item in templates.items():
        if not isinstance(item, dict):
            raise ExportError("模板 %s 不是 JSON 物件" % name)
        panels = []
        for index, box in enumerate(item.get("panels") or [], 1):
            if not isinstance(box, (list, tuple)) or len(box) != 4:
                raise ExportError("模板 %s 的第 %d 格不是 [x0, y0, x1, y1]:%r" % (name, index, box))
            panels.append([float(value) for value in box])
        if not panels:
            raise ExportError("模板 %s 沒有任何一格" % name)
        catalog[str(name)] = {
            "name": str(item.get("name") or name),
            "mood": str(item.get("mood") or "any"),
            "turn": str(item.get("turn") or "after"),
            "panels": panels,
        }
    return catalog


def closest_template(boxes, templates: dict | None = None) -> tuple[str, float]:
    """挑格子數相同、幾何最接近的 template;回傳 (template 名, 誤差)。

    誤差定義為 `1 - 平均每格 IOU`:第 i 個 box 對 template 的第 i 格(兩邊都是頁面正規化、
    都已是右→左閱讀序),逐格算交集÷聯集再取平均。0 表示幾何完全吻合,越大越不像。
    同分時取 pages.json 裡先出現的那個,所以結果固定。

    找不到格子數相同的 template 時丟 ExportError(訊息要說這頁有幾格、有哪些 template 可用)。
    """
    catalog = templates if templates is not None else load_templates()
    if not isinstance(catalog, dict) or not catalog:
        raise ExportError("版面模板是空的,沒辦法挑 template")
    wanted = [_as_box(item, "第 %d 格的 box" % index) for index, item in enumerate(boxes or [], 1)]
    count = len(wanted)
    if count == 0:
        raise ExportError("這一頁有 0 格,沒有 template 可用(可用的是 %s)" % _summary(catalog))
    candidates = [(name, item.get("panels") or []) for name, item in catalog.items() if len(item.get("panels") or []) == count]
    if not candidates:
        # text2comics 的版面模板最多 7 格,真實漫畫一頁卻可能有 8 格以上。
        # 這時退而求其次:挑「格子數 <= 這一頁格數」裡最多的那個 template,
        # 多出來的格子在 to_text2comics 會被截掉並回報警告,而不是讓整個匯出失敗。
        smaller = [(name, item.get("panels") or []) for name, item in catalog.items()
                   if 0 < len(item.get("panels") or []) < count]
        if not smaller:
            raise ExportError(
                "這一頁有 %d 格,可是 pages.json 裡沒有格子數相同或不超過它的 template(可用的是 %s)"
                % (count, _summary(catalog))
            )
        best = max(len(item[1]) for item in smaller)
        candidates = [item for item in smaller if len(item[1]) == best]
    best_name = ""
    best_error = 0.0
    for name, panels in candidates:
        error = round(1.0 - sum(_iou(a, b) for a, b in zip(wanted, panels)) / float(count), 4)
        if not best_name or error < best_error:
            best_name, best_error = name, error
    return str(best_name), best_error


def to_text2comics(board: dict, *, warnings: list | None = None) -> dict:
    """自有格式分鏡檔 → text2comics 的 storyboard(ch001.json 那一份)。

    scene 一律給英文的一句佔位說明(那是生成圖片用的提示,這支工具沒有內容資訊);
    其餘欄位只放合法值。bubble 的 anchor 要換成面板內正規化並夾在 0–1。
    """
    if not isinstance(board, dict):
        raise ExportError("分鏡檔的最外層要是 JSON 物件")
    try:
        clean = storyboard.normalize(board)
    except StoryboardError as error:
        raise ExportError("分鏡檔內容不合格式:%s" % error)
    catalog = load_templates()

    pages = []
    for page in clean.get("pages") or []:
        number = int(page.get("page") or 0)
        panels = page.get("panels") or []
        template, _ = closest_template([panel.get("box") for panel in panels], catalog)
        slots = min(len(panels), len(catalog[template]["panels"]))
        if slots < len(panels) and warnings is not None:
            warnings.append(
                "第 %d 頁偵測到 %d 格,text2comics 的版面模板最多 %d 格,已保留前 %d 格。"
                % (number, len(panels), slots, slots)
            )
        pages.append(
            {
                "page": number,
                "template": template,
                "panels": [
                    _panel_out(panel, slot, number) for slot, panel in enumerate(panels[:slots], 1)
                ],
            }
        )
    return {
        "chapter": int(clean.get("chapter") or 1),
        "title": str(clean.get("title") or ""),
        "reading": str(clean.get("reading") or "rtl"),
        "pages": pages,
    }


# ---------------------------------------------------------------- 內部工具


def _panel_out(panel: dict, slot: int, page: int) -> dict:
    box = panel.get("box") or [0.0, 0.0, 1.0, 1.0]
    return {
        "slot": slot,
        "id": str(panel.get("id") or storyboard.panel_id(page, slot)),
        "scene": "Detected page %d, panel %d." % (page, slot),
        "characters": [],
        "objects": [],
        "sfx": [],
        "seeds": [],
        "bubbles": [_bubble_out(bubble, box) for bubble in panel.get("bubbles") or []],
    }


def _bubble_out(bubble: dict, panel_box) -> dict:
    anchor = bubble.get("anchor")
    if not (isinstance(anchor, (list, tuple)) and len(anchor) == 2):
        raw = bubble.get("box") or [0.0, 0.0, 1.0, 1.0]
        anchor = [(float(raw[0]) + float(raw[2])) / 2.0, (float(raw[1]) + float(raw[3])) / 2.0]
    kind = str(bubble.get("kind") or "speech")
    if kind not in storyboard.BUBBLE_KINDS:
        kind = "unknown"
    return {
        "kind": kind,
        "text": str(bubble.get("text") or ""),
        "anchor": [_inside(anchor[0], panel_box[0], panel_box[2]), _inside(anchor[1], panel_box[1], panel_box[3])],
        "offscreen": False,
    }


def _inside(value, start, end) -> float:
    """頁面正規化座標 → 面板內正規化,夾在 0–1。"""
    low, high = float(start), float(end)
    span = high - low
    if span <= 0:
        return 0.5
    scaled = (float(value) - low) / span
    return round(min(1.0, max(0.0, scaled)), geom.NDIGITS)


def _as_box(box, label: str) -> list[float]:
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        raise ExportError("%s 要是 [x0, y0, x1, y1]:%r" % (label, box))
    try:
        return [float(value) for value in box]
    except (TypeError, ValueError):
        raise ExportError("%s 裡面只能放數字:%r" % (label, box))


def _iou(a, b) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    width = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    height = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = width * height
    union = (max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)) + (max(0.0, bx1 - bx0) * max(0.0, by1 - by0)) - inter
    return inter / union if union > 0 else 0.0


def _summary(catalog: dict) -> str:
    by_count = {}
    for name, item in catalog.items():
        by_count.setdefault(len(item.get("panels") or []), []).append(name)
    return "、".join("%d 格(%s)" % (count, "/".join(names)) for count, names in sorted(by_count.items()))
