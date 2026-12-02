"""將 OCR／翻譯後的頁面結果匯出為劇本 Markdown、雙語對照、純文字小說草稿、JSON 或翻譯版 CBZ。"""
import json
import zipfile
from io import BytesIO
from pathlib import Path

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


BOOK_FORMATS = {"cbz": "application/vnd.comicbook+zip", "zip": "application/zip", "pdf": "application/pdf",
                "psd": "application/zip"}   # psd＝每頁一個分層 .psd，打包成 ZIP
MISSING_MODES = ("original", "skip", "render")


def book_page_sources(page_entries, missing="original"):
    """決定整本匯出每頁用哪張圖。page_entries：[{"page", "rendered", "original", "base", "is_clean", "ocr"}]。

    有成品圖（rendered/）就用成品圖；沒有時依 missing：original＝放原圖、skip＝略過該頁、
    render＝當場用現有譯文嵌字（沒有譯文就放原圖）。回傳 [(page, kind, path_or_None, entry)]，
    kind 為 "rendered"／"original"／"render"。"""
    if missing not in MISSING_MODES:
        raise ValueError("未知的缺頁處理方式：%s" % missing)
    out = []
    for e in page_entries:
        rendered = e.get("rendered")
        if rendered and Path(rendered).is_file():
            out.append((int(e["page"]), "rendered", Path(rendered), e))
        elif missing == "skip":
            continue
        elif missing == "render" and _has_boxes(e.get("ocr") or {}):
            out.append((int(e["page"]), "render", None, e))
        else:
            out.append((int(e["page"]), "original", Path(e["original"]), e))
    return out


def _has_boxes(ocr_data):
    return any(
        isinstance(it.get("bbox"), (list, tuple)) and len(it["bbox"]) == 4 and not (it.get("layout") or {}).get("skip")
        for _pi, _ii, it in typeset.iter_items(ocr_data)
    )


def _page_bytes(kind, path, entry, reading):
    if kind == "render":
        return typeset.render_page_png_bytes(Path(entry["base"]), entry["ocr"], reading=reading,
                                             clean_base=bool(entry.get("is_clean"))), ".png"
    return Path(path).read_bytes(), Path(path).suffix.lower() or ".png"


def write_book(meta, sources, out_path, fmt="cbz", on_page=None, should_stop=None):
    """把 book_page_sources() 的結果寫成 .cbz／.zip／.pdf。回傳寫入頁數。"""
    if fmt not in BOOK_FORMATS:
        raise ValueError("不支援的格式：%s" % fmt)
    if not sources:
        raise ValueError("沒有可匯出的頁面")
    reading = meta.get("reading", "rtl")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".part")
    if tmp.exists():
        tmp.unlink()
    try:
        if fmt in ("cbz", "zip"):
            # 圖片本身已壓縮，不再壓一次（快很多、檔案幾乎一樣大）
            with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zf:
                for idx, (pno, kind, path, entry) in enumerate(sources, 1):
                    if should_stop and should_stop():
                        raise InterruptedError("已取消")
                    data, ext = _page_bytes(kind, path, entry, reading)
                    zf.writestr("p%03d%s" % (pno, ext), data)
                    if on_page:
                        on_page(idx, len(sources), pno)
        else:
            from PIL import Image
            for idx, (pno, kind, path, entry) in enumerate(sources, 1):
                if should_stop and should_stop():
                    raise InterruptedError("已取消")
                data, _ext = _page_bytes(kind, path, entry, reading)
                with Image.open(BytesIO(data)) as im:
                    rgb = im.convert("RGB")
                    # 一頁一頁附加進 PDF，整本不必同時放在記憶體裡
                    rgb.save(tmp, "PDF", resolution=150.0, quality=90, append=idx > 1)
                if on_page:
                    on_page(idx, len(sources), pno)
        tmp.replace(out_path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return len(sources)


def page_psd_bytes(meta, entry):
    """一頁的分層 PSD：原圖、無字底圖（有的話）、每個文字框各一層，最上面是嵌好字的合成結果。"""
    from PIL import Image

    from . import psd

    reading = meta.get("reading", "rtl")
    with Image.open(entry["original"]) as im:
        original = im.convert("RGBA")
    layers = [{"name": "原圖", "image": original, "left": 0, "top": 0, "visible": not entry.get("is_clean")}]
    if entry.get("is_clean"):
        with Image.open(entry["base"]) as im:
            clean = im.convert("RGBA")
        if clean.size != original.size:
            clean = clean.resize(original.size)
        layers.append({"name": "無字底圖", "image": clean, "left": 0, "top": 0})
    text_layers = []
    composite = typeset.render_page(Path(entry["base"]), entry.get("ocr") or {}, reading=reading,
                                    clean_base=bool(entry.get("is_clean")), layers=text_layers)
    if composite.size != original.size:
        composite = composite.resize(original.size)
    layers.extend(text_layers)
    buf = BytesIO()
    psd.write_psd(buf, composite, layers)
    return buf.getvalue()


def write_psd_zip(meta, entries, out_path, on_page=None, should_stop=None):
    """多頁分層 PSD 打包成一個 ZIP（每頁一個 pNNN.psd）。回傳頁數。"""
    if not entries:
        raise ValueError("沒有可匯出的頁面")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for idx, entry in enumerate(entries, 1):
                if should_stop and should_stop():
                    raise InterruptedError("已取消")
                zf.writestr("p%03d.psd" % int(entry["page"]), page_psd_bytes(meta, entry))
                if on_page:
                    on_page(idx, len(entries), int(entry["page"]))
        tmp.replace(out_path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return len(entries)
