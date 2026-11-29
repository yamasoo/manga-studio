"""將 OCR／翻譯後的頁面結果匯出為劇本 Markdown、雙語對照、純文字小說草稿、JSON 或翻譯版 CBZ。"""
import json
import zipfile
from io import BytesIO

from . import typeset

KIND_LABEL = {
    "speech": "對話",
    "thought": "內心",
    "narration": "旁白",
    "sfx": "狀聲詞",
    "sign": "告示",
}


def _line_text(item, bilingual=False):
    tr = str(item.get("translation") or "").strip()
    orig = str(item.get("original") or "").strip()
    if bilingual and orig and tr and orig != tr:
        return "%s　｜　%s" % (tr, orig)
    return tr or orig


def to_script_markdown(meta, pages, *, bilingual=False):
    """產出相容 text2comics / t2vn 風格的劇本 Markdown。"""
    title = str(meta.get("title") or meta.get("id") or "未命名漫畫")
    lines = [
        "# %s" % title,
        "",
        "> 來源語言：%s ｜ 目標語言：%s ｜ 閱讀方向：%s ｜ 共 %d 頁" % (
            meta.get("source_lang", "日文"),
            meta.get("target_lang", "繁體中文（台灣用語）"),
            "右翻" if meta.get("reading", "rtl") != "ltr" else "左翻",
            len(pages),
        ),
        "",
    ]
    for page in pages:
        pno = int(page.get("page") or 0)
        lines.append("## 第 %d 頁" % pno)
        if page.get("scene"):
            lines.append("")
            lines.append("> 場景：%s" % page["scene"])
        lines.append("")
        panels = page.get("panels") or []
        if not panels:
            lines.append("（尚未辨識或本頁無分格）")
            lines.append("")
            continue
        for panel in panels:
            slot = panel.get("slot") or 1
            scene = str(panel.get("scene") or "").strip()
            lines.append("**第 %s 格**%s" % (slot, ("｜" + scene) if scene else ""))
            for item in panel.get("items") or []:
                kind = str(item.get("kind") or "speech")
                if kind == "mask":
                    continue
                speaker = str(item.get("speaker") or "").strip()
                text = _line_text(item, bilingual=bilingual)
                if not text:
                    continue
                if kind == "narration":
                    lines.append("- 旁白：%s" % text)
                elif kind == "sfx":
                    lines.append("- 狀聲詞：%s" % text)
                elif kind == "sign":
                    lines.append("- 告示：%s" % text)
                elif kind == "thought":
                    who = speaker or "角色"
                    lines.append("- %s（內心）：%s" % (who, text))
                else:
                    who = speaker or "角色"
                    lines.append("- %s：%s" % (who, text))
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def to_novel_text(meta, pages):
    """產出可直接讀入小說／視覺小說工具的純文字改編草稿。"""
    title = str(meta.get("title") or meta.get("id") or "未命名漫畫")
    out = [title, ""]
    for page in pages:
        for panel in page.get("panels") or []:
            scene = str(panel.get("scene") or "").strip()
            if scene:
                out.append(scene)
            for item in panel.get("items") or []:
                kind = str(item.get("kind") or "speech")
                if kind == "mask":
                    continue
                speaker = str(item.get("speaker") or "").strip()
                text = _line_text(item, bilingual=False)
                if not text:
                    continue
                if kind == "speech":
                    out.append("%s：「%s」" % (speaker, text) if speaker else "「%s」" % text)
                elif kind == "thought":
                    out.append("%s（心想）：『%s』" % (speaker, text) if speaker else "『%s』" % text)
                elif kind == "narration":
                    out.append(text)
                elif kind == "sign":
                    out.append("【%s】" % text)
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_json_text(meta, pages):
    return json.dumps({"work": meta, "pages": pages}, ensure_ascii=False, indent=2) + "\n"


def to_cbz_bytes(meta, page_pairs):
    """將整本漫畫逐頁嵌字並打包成 .cbz（ZIP）；page_pairs 為 [(page_no, image_path, ocr_data[, is_clean]), ...]。"""
    reading = meta.get("reading", "rtl")
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for entry in page_pairs:
            pno, img_path, ocr_data = entry[0], entry[1], entry[2]
            is_clean = bool(entry[3]) if len(entry) > 3 else False
            has_boxes = any(
                isinstance(it.get("bbox"), (list, tuple)) and len(it["bbox"]) == 4 and not (it.get("layout") or {}).get("skip")
                for _pi, _ii, it in typeset.iter_items(ocr_data)
            )
            if has_boxes:
                data = typeset.render_page_png_bytes(img_path, ocr_data, reading=reading, clean_base=is_clean)
            else:
                data = img_path.read_bytes()
            zf.writestr("p%03d.png" % int(pno), data)
    return buf.getvalue()


def _item_label(idx, item):
    text = str(item.get("translation") or item.get("original") or "").replace("\n", " ").strip()
    kind = str(item.get("kind") or "speech")
    if kind == "mask":
        return "#%d 白色遮罩" % idx
    return "#%d %s" % (idx, text[:16] or kind)


def page_psd_bytes(meta, orig_path, ocr_data, *, clean_path=None):
    """單頁分層 PSD：原圖（有無字底圖時預設隱藏）→ 無字底圖 → 每個文字框各一層。

    文字層是點陣圖（在 Photoshop 裡可以移動、調整、遮罩，但不是可編輯文字）。
    """
    import numpy as np

    from . import psd

    reading = meta.get("reading", "rtl")
    orig = psd.open_rgb(orig_path)
    has_clean = bool(clean_path) and clean_path.is_file()
    base_path = clean_path if has_clean else orig_path
    base = psd.open_rgb(base_path) if has_clean else orig
    if base.size != orig.size:
        base = base.resize(orig.size)

    layers = [psd.image_to_layer(orig, "原圖", visible=not has_clean)]
    if has_clean:
        layers.append(psd.image_to_layer(base, "無字底圖"))
    idx = 0
    for _pi, _ii, item in typeset.iter_items(ocr_data):
        bbox = item.get("bbox")
        if not (isinstance(bbox, (list, tuple)) and len(bbox) == 4) or (item.get("layout") or {}).get("skip"):
            continue
        idx += 1
        single = {"page": ocr_data.get("page", 1), "panels": [{"slot": 1, "items": [item]}]}
        rendered = typeset.render_page(base_path, single, reading=reading, clean_base=has_clean)
        got = psd.layer_from_diff(base, rendered, np)
        if got is None:
            continue
        rgba, (top, left, _b, _r) = got
        layers.append({"name": _item_label(idx, item), "rgba": rgba, "top": top, "left": left, "visible": True})
    composite = typeset.render_page(base_path, ocr_data, reading=reading, clean_base=has_clean)
    return psd.write_psd(orig.size, layers, composite)


def to_psd_zip_bytes(meta, page_entries):
    """多頁 PSD 打包成 ZIP；page_entries 為 [(page_no, orig_path, ocr_data, clean_path), ...]。"""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for pno, orig_path, ocr_data, clean_path in page_entries:
            zf.writestr("p%03d.psd" % int(pno), page_psd_bytes(meta, orig_path, ocr_data, clean_path=clean_path))
    return buf.getvalue()
