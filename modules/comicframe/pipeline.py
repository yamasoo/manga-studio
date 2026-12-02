"""把 ingest / detect / bubbles / order / storyboard 串成一條線。

這是接縫檔:server 只呼叫這兩個函式,模組之間怎麼接由這裡決定(docs/02_API合約.md 第 3 節)。
"""
from __future__ import annotations

from . import bubbles, detect, detect_model, geom, ingest, order, storyboard


def analyze_page(image, *, reading: str = "rtl", min_panel_ratio: float = 0.012,
                 max_panels: int = 12, bubble_opts: dict | None = None,
                 gutter: dict | None = None, frame: dict | None = None,
                 detector=None, model_conf: float = 0.5) -> list[dict]:
    """一張頁面圖 → 分鏡檔要的 panels 陣列(已排成閱讀順序、slot 從 1 開始)。

    image 是 ingest.load_image() 的 BGR ndarray。一格都切不出來時把整頁當成一格。
    """
    if getattr(image, "ndim", 0) != 3:
        raise detect.DetectError("頁面圖要是一張彩色的 ndarray,收到 %r" % (type(image),))
    height, width = int(image.shape[0]), int(image.shape[1])
    if width < 8 or height < 8:
        raise detect.DetectError("頁面太小(%dx%d),沒辦法切格" % (width, height))
    size = (width, height)
    page_area = float(width * height)

    opts = dict(bubble_opts or {})
    rects = []
    found_by_panel = None

    if detector is not None:
        # 主線:預訓練模型(frame / text)。它對無框出血頁的分隔力遠勝幾何 CV。
        panel_rects, page_bubbles = detect_model.panels_and_bubbles(
            detector, image, conf=model_conf, merge_text=bool(opts.get("enabled", True))
        )
        for rect in panel_rects:
            clipped = rect.clip(size)
            if clipped.area / page_area >= float(min_panel_ratio):
                rects.append(clipped)
        if rects:
            found_by_panel = _assign_bubbles(rects, page_bubbles)

    if not rects:
        # 後備:模型沒裝/沒抓到 → 長框線,再不行才是白邊切。
        for rect in detect.detect_page(image, gutter=gutter, frame=frame):
            clipped = rect.clip(size)
            if clipped.area / page_area >= float(min_panel_ratio):
                rects.append(clipped)
    if not rects:
        rects = [geom.Rect(0, 0, width, height)]
    if max_panels and len(rects) > int(max_panels):
        rects.sort(key=lambda rect: rect.area, reverse=True)
        rects = rects[: int(max_panels)]

    rects = order.reading_order(rects, reading)

    panels = []
    for slot, rect in enumerate(rects, 1):
        if found_by_panel is not None:
            found = found_by_panel.get(rect, [])
        else:
            found = bubbles.detect_bubbles(image, rect, **opts) if opts.get("enabled", True) else []
        found = order_bubbles(found, reading)
        panels.append(
            {
                "slot": slot,
                "box": rect.box(size),
                "px": rect.as_list(),
                "rim": True,
                "confidence": 0.0,
                "bubbles": [
                    {
                        "kind": item.kind,
                        "box": item.box.clip(size).box(size),
                        "anchor": [round(item.box.clip(size).cx / width, geom.NDIGITS),
                                   round(item.box.clip(size).cy / height, geom.NDIGITS)],
                        "text": "",
                    }
                    for item in found
                ],
            }
        )
    return panels


def _assign_bubbles(panels, page_bubbles) -> dict:
    """把整頁的對話框分派給「蓋住它最多的那一格」;完全沒蓋到的歸給最接近的一格。"""
    out = {rect: [] for rect in panels}
    for bubble in page_bubbles:
        best, best_score = None, 0.0
        for rect in panels:
            score = geom.overlap_ratio(bubble.box, rect)
            if score > best_score:
                best, best_score = rect, score
        if best is None:
            best = min(panels, key=lambda rect: abs(rect.cy - bubble.box.cy) + abs(rect.cx - bubble.box.cx))
        out[best].append(bubble)
    return out


def order_bubbles(found, reading: str = "rtl") -> list:
    """對話框也照閱讀順序排,這樣匯出後氣泡的說話順序才會對得上。"""
    items = list(found)
    if len(items) < 2:
        return items
    lookup = {item.box: item for item in items}
    return [lookup[rect] for rect in order.reading_order([item.box for item in items], reading)]


def build_chapter(pages, *, chapter: int, reading: str = "rtl", source: dict | None = None,
                  min_panel_ratio: float = 0.012, max_panels: int = 12,
                  bubble_opts: dict | None = None, gutter: dict | None = None,
                  frame: dict | None = None, detector=None, model_conf: float = 0.5,
                  job=None) -> dict:
    """一串 PageFile → 一整章的分鏡檔(已 normalize,可直接 storyboard.save)。

    job 有給就每頁呼叫 job.checkpoint() 並回報進度,長批次才停得下來。
    """
    board = storyboard.new_chapter(chapter, source=source, reading=reading)
    items = list(pages)
    for done, page_file in enumerate(items, 1):
        if job is not None:
            job.checkpoint()
            job.say("第 %d/%d 頁:%s" % (done, len(items), page_file.name))
        image = ingest.load_image(page_file.path)
        panels = analyze_page(
            image, reading=reading, min_panel_ratio=min_panel_ratio, max_panels=max_panels,
            bubble_opts=bubble_opts, gutter=gutter, frame=frame,
            detector=detector, model_conf=model_conf,
        )
        storyboard.add_page(
            board, page_file.index, page_file.name, (image.shape[1], image.shape[0]), panels
        )
    return storyboard.validate(board)
