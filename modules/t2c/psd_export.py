"""小說轉漫（t2c）分層 PSD 匯出器：每格保留完整未裁切原圖＋可編輯分鏡遮罩＋獨立框線／嵌字圖層。

圖層結構（由下到上，對應 Photoshop / Clip Studio Paint / Krita）：
1. 背景（白底或黑底）
2. 分鏡原圖（群組，依 z / slot 排序，可自由調整順序）：
   - 疊格（z > 0）附帶獨立外白邊層
   - 每格：<panel_id>（完整未裁切縮放原圖 + 該格形狀的 Layer Mask，塗開遮罩即可做人物破格）
3. 分鏡框線（獨立透明黑線層，破格交界處可直接擦除框線）
4. 嵌字（群組，若該頁有對話框或狀聲詞）：
   - 格內狀聲詞
   - 格內對話框
   - 跨格狀聲詞（若有 break_frame SFX）
   - 跨格對話框（若有 break_frame 對話框）
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import zipfile

from PIL import Image, ImageChops, ImageDraw

from . import compose, layout, letter


class PsdExportError(Exception):
    """分層 PSD 匯出錯誤。"""


def _full_scaled_artwork(img: Image.Image, rect: list[int], focus, zoom: float) -> tuple[Image.Image, int, int]:
    """依 compose.crop_box 的縮放與焦點公式，回傳 (完整未裁切的縮放原圖, left_px, top_px)。"""
    w = int(rect[2] - rect[0])
    h = int(rect[3] - rect[1])
    src_w, src_h = img.size
    scale = max(w / src_w, h / src_h) * float(zoom)
    crop_w = min(w / scale, float(src_w))
    crop_h = min(h / scale, float(src_h))
    left_src = min(max(focus[0] * src_w - crop_w / 2.0, 0.0), max(0.0, src_w - crop_w))
    top_src = min(max(focus[1] * src_h - crop_h / 2.0, 0.0), max(0.0, src_h - crop_h))

    art_w = max(1, int(round(src_w * scale)))
    art_h = max(1, int(round(src_h * scale)))
    art_left = int(round(rect[0] - left_src * scale))
    art_top = int(round(rect[1] - top_src * scale))
    scaled = img.resize((art_w, art_h), Image.LANCZOS)
    return scaled, art_left, art_top


def _panel_mask_for_layer(art_size: tuple[int, int], art_left: int, art_top: int,
                          rect: list[int], poly) -> Image.Image:
    """產生與圖層同尺寸的 L 遮罩（格內 255、格外 0），座標相對於 (art_left, art_top)。"""
    aw, ah = art_size
    mask = Image.new("L", (aw, ah), 0)
    rx0, ry0, rx1, ry1 = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
    pw, ph = max(1, rx1 - rx0), max(1, ry1 - ry0)
    dx, dy = rx0 - art_left, ry0 - art_top
    if poly is None:
        draw = ImageDraw.Draw(mask)
        draw.rectangle((dx, dy, dx + pw - 1, dy + ph - 1), fill=255)
    else:
        local = [(x - rx0, y - ry0) for x, y in poly]
        pm = compose.polygon_mask((pw, ph), local)
        mask.paste(pm, (dx, dy))
    return mask


def _draw_frames_layer(size: tuple[int, int], ordered_infos: list[dict], frame: int,
                       frame_color: tuple[int, int, int]) -> Image.Image:
    """在透明 RGBA 圖層上只繪製所有分鏡框線。"""
    w, h = size
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if frame <= 0:
        return layer
    rgba = (frame_color[0], frame_color[1], frame_color[2], 255)
    draw = ImageDraw.Draw(layer)
    for info in ordered_infos:
        if info["panel"].get("border") is False:
            continue
        rect = info["rect"]
        bleed_edges = set(info.get("bleed") or [])
        pw, ph = rect[2] - rect[0], rect[3] - rect[1]
        if info.get("poly") is None:
            x0, y0, x1, y1 = rect[0], rect[1], rect[2] - 1, rect[3] - 1
            if not bleed_edges:
                draw.rectangle((x0, y0, x1, y1), outline=rgba, width=frame)
            else:
                if "top" not in bleed_edges:
                    draw.rectangle((x0, y0, x1, min(y1, y0 + frame - 1)), fill=rgba)
                if "bottom" not in bleed_edges:
                    draw.rectangle((x0, max(y0, y1 - frame + 1), x1, y1), fill=rgba)
                if "left" not in bleed_edges:
                    draw.rectangle((x0, y0, min(x1, x0 + frame - 1), y1), fill=rgba)
                if "right" not in bleed_edges:
                    draw.rectangle((max(x0, x1 - frame + 1), y0, x1, y1), fill=rgba)
        else:
            local = [(x - rect[0], y - rect[1]) for x, y in info["poly"]]
            outer = compose.polygon_mask((pw, ph), local)
            inner = compose.polygon_mask((pw, ph), layout.inset_polygon(local, [frame] * len(local)))
            ring = ImageChops.subtract(outer, inner)
            layer.paste(Image.new("RGBA", (pw, ph), rgba), (rect[0], rect[1]), ring)
    return layer


def _render_lettering_layers(size: tuple[int, int], plan: dict, settings) -> list[tuple[str, Image.Image]]:
    """將嵌字拆成最多 4 張透明 RGBA 圖層（格內狀聲詞、格內對話框、跨格狀聲詞、跨格對話框）。"""
    w, h = size
    in_sfx = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    in_bub = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    brk_sfx = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    brk_bub = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    has_in_sfx = has_in_bub = has_brk_sfx = has_brk_bub = False

    def _clip_oblique(layer_img: Image.Image, panel: dict, before: Image.Image, box: tuple[int, int, int, int]):
        local = [(x - box[0], y - box[1]) for x, y in panel["poly"]]
        outside = ImageChops.invert(compose.polygon_mask(before.size, local))
        layer_img.paste(before, box[:2], outside)

    for panel in plan.get("panels") or []:
        rect = panel["rect"]
        poly = panel.get("poly")
        box = tuple(int(round(v)) for v in rect) if poly else None

        panel_in_sfx = [s for s in panel.get("sfx") or [] if not s.get("break_frame")]
        if panel_in_sfx:
            has_in_sfx = True
            before = in_sfx.crop(box) if box else None
            for s in panel_in_sfx:
                letter.render_sfx(in_sfx, rect, s, settings)
            if before is not None:
                _clip_oblique(in_sfx, panel, before, box)

        panel_in_bub = [b for b in panel.get("bubbles") or [] if not b.get("break_frame")]
        if panel_in_bub:
            has_in_bub = True
            before = in_bub.crop(box) if box else None
            for b in panel_in_bub:
                letter.render_bubble(in_bub, rect, b, settings, "%s#%d" % (panel["id"], b["index"]))
            if before is not None:
                _clip_oblique(in_bub, panel, before, box)

        for s in panel.get("sfx") or []:
            if s.get("break_frame"):
                has_brk_sfx = True
                letter.render_sfx(brk_sfx, rect, s, settings)
        for b in panel.get("bubbles") or []:
            if b.get("break_frame"):
                has_brk_bub = True
                letter.render_bubble(brk_bub, rect, b, settings, "%s#%d" % (panel["id"], b["index"]))

    layers: list[tuple[str, Image.Image]] = []
    if has_in_sfx:
        layers.append(("SFX", in_sfx))
    if has_in_bub:
        layers.append(("Bubbles", in_bub))
    if has_brk_sfx:
        layers.append(("BreakFrame_SFX", brk_sfx))
    if has_brk_bub:
        layers.append(("BreakFrame_Bubbles", brk_bub))
    return layers


def _crop_rgba_to_bbox(img: Image.Image) -> tuple[Image.Image, int, int] | None:
    """只存透明圖層實際有像素的範圍，大幅減小 PSD 體積。"""
    bbox = img.getbbox()
    if bbox is None:
        return None
    return img.crop(bbox), bbox[0], bbox[1]


def build_page_psd_bytes(project, chapter: int, page: dict, pages_data: dict,
                         picks: dict, letters: dict, settings, gray=None, finish=None,
                         raw: bool = True) -> tuple[bytes, list[str]]:
    """建立單頁分層 PSD，回傳 (PSD bytes, warnings)。

    raw=True（預設）：保留未套灰階、網點與效果線的純淨原圖，方便進 CSP / Photoshop 去背做人物破格與二次精修。
    raw=False：套用專案的組版後處理（灰階／網點／效果線）。
    """
    try:
        from psd_tools import PSDImage
    except ImportError as exc:
        raise PsdExportError("缺少 psd-tools 套件，無法匯出分層 PSD：%s" % exc)

    from . import finish as finish_mod

    infos, warnings = compose.page_panels(project, chapter, page, pages_data, picks)
    cfg = pages_data["page"]
    width, height = layout.page_size(cfg)
    if raw:
        fin = finish_mod.default_finish()
        use_finish = False
        use_gray = False
    else:
        fin = compose.auto_finish(project) if finish is None else finish_mod.normalize_finish(finish)
        use_finish = fin["mode"] in ("screentone", "palette") and float(fin.get("blend", 1.0)) > 0.0
        use_gray = False if use_finish else (compose.auto_gray(project) if gray is None else bool(gray))
    dark_bg = str(page.get("bg") or "").strip().lower() == "black"
    bg_rgb = (0, 0, 0) if dark_bg else (255, 255, 255)
    frame_rgb = (255, 255, 255) if dark_bg else (0, 0, 0)
    frame = int(cfg.get("frame_px", 0))

    psd = PSDImage.new(mode="RGB", size=(width, height), depth=8)
    # 1. 背景層
    psd.create_pixel_layer(image=Image.new("RGB", (width, height), bg_rgb), name="Background", top=0, left=0)

    # 2. 分鏡原圖群組（每格保留完整未裁切縮放原圖 + 可編輯分鏡遮罩）
    panels_group = psd.create_group(name="Panels")
    ordered_infos = sorted(infos, key=lambda inf: (int(inf.get("z") or 0), inf["slot"]))
    for info in ordered_infos:
        rect, source, where = info["rect"], info["source"], info["where"]
        pw, ph = rect[2] - rect[0], rect[3] - rect[1]
        z_layer = int(info.get("z") or 0)
        if z_layer > 0 and info.get("poly") is None:
            halo = max(frame * 2, 10)
            hx0, hy0 = max(0, rect[0] - halo), max(0, rect[1] - halo)
            hx1, hy1 = min(width, rect[2] + halo), min(height, rect[3] + halo)
            panels_group.create_pixel_layer(
                image=Image.new("RGB", (max(1, hx1 - hx0), max(1, hy1 - hy0)), bg_rgb),
                name="%s_halo" % info["id"],
                top=hy0,
                left=hx0,
            )

        if source is None:
            art_img = Image.new("RGB", (pw, ph), (compose.PLACEHOLDER,) * 3)
            art_left, art_top = int(rect[0]), int(rect[1])
        else:
            try:
                with Image.open(source) as raw_img:
                    raw_img.load()
                    base_img = raw_img.convert("L").convert("RGB") if use_gray else raw_img.convert("RGB")
                    art_img, art_left, art_top = _full_scaled_artwork(base_img, rect, info["focus"], info["zoom"])
                    if not raw and use_finish:
                        art_img = finish_mod.apply_finish(art_img, fin).convert("RGB")
                    if not raw and info["panel"].get("effect"):
                        from . import effects as effects_mod
                        try:
                            art_img = effects_mod.apply_effect(art_img, info["panel"].get("effect"), seed=info["id"]).convert("RGB")
                        except ValueError as err:
                            warnings.append("%s：效果線設定無效已略過（%s）" % (where, err))
            except OSError as error:
                raise PsdExportError("%s：讀不了圖 %s（%s）" % (where, source.name, error))

        layer = panels_group.create_pixel_layer(
            image=art_img,
            name=info["id"],
            top=art_top,
            left=art_left,
        )
        mask_img = _panel_mask_for_layer(art_img.size, art_left, art_top, rect, info.get("poly"))
        layer.create_mask(mask_img)

    # 3. 獨立分鏡框線層
    frames_rgba = _draw_frames_layer((width, height), ordered_infos, frame, frame_rgb)
    cropped_frames = _crop_rgba_to_bbox(frames_rgba)
    if cropped_frames is not None:
        f_img, f_left, f_top = cropped_frames
        psd.create_pixel_layer(image=f_img, name="Frames", top=f_top, left=f_left)

    # 4. 獨立嵌字群組（格內／跨格狀聲詞與對話框）
    try:
        plan = letter.plan_page(project, chapter, page, pages_data, picks, letters, settings)
        warnings.extend(plan.get("warnings") or [])
        let_layers = _render_lettering_layers((width, height), plan, settings)
        if let_layers:
            let_group = psd.create_group(name="Lettering")
            for lname, limg in let_layers:
                cropped = _crop_rgba_to_bbox(limg)
                if cropped is not None:
                    c_img, c_left, c_top = cropped
                    let_group.create_pixel_layer(image=c_img, name=lname, top=c_top, left=c_left)
    except letter.LetterError as err:
        warnings.append("嵌字層略過：%s" % err)

    buf = BytesIO()
    psd.save(buf)
    return buf.getvalue(), warnings


def export_psd(project, chapter: int, page: int | None = None, out: Path | None = None,
               raw: bool = True, on_page=None) -> tuple[Path, list[str]]:
    """匯出單頁分層 PSD（chNNN_pNNN.psd）或整章分層 PSD 壓縮包（chNNN_psd.zip）。"""
    storyboard = project.load_storyboard(chapter)
    pages_data = project.pages() if hasattr(project, "pages") else layout.load_pages()
    picks = compose.load_picks(project, chapter)
    letters = letter.load_letters(project, chapter)
    settings = letter.Settings.from_config(project.config.get("lettering") if isinstance(project.config, dict) else None)

    all_pages = sorted(storyboard.get("pages") or [], key=lambda p: int(p["page"]))
    if not all_pages:
        raise PsdExportError("第 %d 章的分鏡沒有任何頁" % int(chapter))

    ch_name = compose.chapter_name(chapter)
    if page is not None:
        target_page = compose.find_page(storyboard, page)
        if on_page:
            on_page(0, 1, int(page), "start")
        data, warnings = build_page_psd_bytes(project, chapter, target_page, pages_data, picks, letters, settings, raw=raw)
        target = Path(out) if out is not None else (project.root / "out" / ("%s_p%03d.psd" % (ch_name, int(page))))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        if on_page:
            on_page(1, 1, int(page), "done")
        return target, warnings

    warnings: list[str] = []
    total = len(all_pages)
    zbuf = BytesIO()
    with zipfile.ZipFile(zbuf, "w") as archive:
        for idx, pg in enumerate(all_pages, 1):
            pno = int(pg["page"])
            if on_page:
                on_page(idx - 1, total, pno, "start")
            data, w = build_page_psd_bytes(project, chapter, pg, pages_data, picks, letters, settings, raw=raw)
            warnings.extend(w)
            info = zipfile.ZipInfo("p%03d.psd" % pno)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
            if on_page:
                on_page(idx, total, pno, "done")
    target = Path(out) if out is not None else (project.root / "out" / ("%s_psd.zip" % ch_name))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(zbuf.getvalue())
    tmp.replace(target)
    return target, warnings
