"""把一組網點設定寫成 ComfyUI 的 workflow（UI 格式，version 0.4，和 ComfyUI 存檔的格式一樣）。

用在兩個地方：本節點包的 example_workflows/（tools/build_examples.py 產生），
以及 Manga Studio「組版測試／單圖處理」頁的「匯出 ComfyUI workflow」。
節點參數的順序來自 spec.py，和 nodes.py 共用。純 Python。
"""
import json

from . import spec


def _socket_inputs(names_types, links):
    return [{"name": n, "type": t, "link": links.get(n)} for n, t in names_types]


class _Graph:
    def __init__(self):
        self.nodes, self.links = [], []

    def node(self, ntype, pos, size, widgets=None, inputs=None, outputs=None, title=None, color=None):
        nid = len(self.nodes) + 1
        node = {
            "id": nid, "type": ntype, "pos": list(pos), "size": list(size), "flags": {},
            "order": nid - 1, "mode": 0,
            "inputs": inputs or [],
            "outputs": [{"name": n, "type": t, "links": [], "slot_index": i} for i, (n, t) in enumerate(outputs or [])],
            "properties": {"Node name for S&R": ntype},
            "widgets_values": widgets or [],
        }
        if ntype.startswith("Manga"):
            node["properties"]["cnr_id"] = spec.PACK_NAME.lower()
        if title:
            node["title"] = title
        if color:
            node["color"], node["bgcolor"] = color
        self.nodes.append(node)
        return node

    def link(self, src, slot, dst, input_name):
        lid = len(self.links) + 1
        ltype = src["outputs"][slot]["type"]
        self.links.append([lid, src["id"], slot, dst["id"], [i["name"] for i in dst["inputs"]].index(input_name), ltype])
        src["outputs"][slot]["links"].append(lid)
        for inp in dst["inputs"]:
            if inp["name"] == input_name:
                inp["link"] = lid
        return lid


NOTE = """# Manga Screentone 漫畫網點

1. 在 Load Image 換成你的圖。
2. 參數和 Manga Studio「組版後處理」一樣；分區（人物／背景／遠近／皮膚頭髮衣服）在 Manga Screentone 節點打開 regions、use_depth、use_parts，各區的網點用 Manga Region Tone 節點設定。
3. 模型第一次用時自動下載（auto_download），放在 custom_nodes/ComfyUI-Manga-Screentone/models/：
   - anime_seg/isnetis.onnx：%s（%s）
   - depth_anything_v2_small/model.onnx：%s（%s）
   - anime_face/face_detect_v1.4_s.onnx（選用，皮膚／頭髮／衣服分得更準）：%s（%s）
   ComfyUI 官方的 models/ 沒有這幾類資料夾，所以放在節點資料夾裡；也可以在 extra_model_paths.yaml 用 manga_screentone 指到別處。
   畫風濾鏡（Manga Style Filter）與紙材（Manga Paper Texture）不需要模型。
4. 網點大小是像素，請在最終輸出尺寸套用（先縮放、再上網點），不要上完網點再縮放，會產生摩爾紋。
""" % tuple(x for k in spec.MODELS for x in (spec.MODELS[k]["url"], spec.MODELS[k]["license"]))


STYLE_NAMES = {"dots": "圓點", "hatch": "排線", "crosshatch": "交叉排線", "bayer": "有序點", "flat": "連續灰",
               "sheet": "網點紙（四階）"}
REGION_LABELS = {"person": "人物", "background": "背景（近）", "far": "遠景", "skin": "皮膚", "hair": "頭髮", "clothes": "衣服"}


def _region_text(r):
    if r["tone"] == "lines":
        return "不上網點，只留線稿與實黑（tone=lines）"
    if r["tone"] == "solid":
        return "整區塗黑，只留高光（tone=solid）"
    base = "沿用主網點（tone=same）" if r["tone"] == "same" else "自己的網點：%s、%g px、%g°（tone=custom）" % (
        STYLE_NAMES.get(r["tone_style"], r["tone_style"]), r["tone_cell"], r["tone_angle"])
    return base + ("，淡化 %g" % r["lighten"] if r.get("lighten") else "")


FILTER_NAMES = {"lineart": "純線稿", "cel": "賽璐璐平塗", "pencil": "鉛筆素描", "retro_print": "復古印刷",
                "watercolor": "水彩", "ink_wash": "水墨", "woodcut": "木刻版畫", "riso": "孔版雙色印刷", "pixel": "像素風",
                "dither": "1-bit 點陣", "stipple": "點描", "crosshatch": "排線", "pop_art": "普普風"}
PAPER_NAMES = {"newsprint": "新聞紙", "washi": "和紙", "watercolor": "水彩紙", "aged": "泛黃舊紙", "canvas": "畫布", "kraft": "牛皮紙"}


def _style_text(s):
    st = s.get("style") or {}
    use_filter, use_paper = spec.style_parts(s)
    lines = []
    if use_filter:
        f = st["filter"]
        extra = {"lineart": "，保留明暗 %g（keep_shading）" % st.get("keep_shading", 0),
                 "cel": "，%d 色、平滑 %d（cel_colors／smooth）" % (st.get("colors", 10), st.get("smooth", 2)),
                 "retro_print": "，錯位 %d px（misregister）" % st.get("misregister", 3),
                 "riso": "，油墨 %s、錯位 %d px（ink／misregister）" % (st.get("ink", "pink_blue"), st.get("misregister", 3)),
                 "woodcut": "，黑的比例 %g（threshold）" % st.get("threshold", 0.5)}.get(f, "")
        if f in ("pixel", "dither", "stipple", "crosshatch", "pop_art", "woodcut", "riso"):
            extra += "，格子／點 %d px（cell）" % st.get("cell", 6)
        lines.append("- 畫風濾鏡（Manga Style Filter，網點之前）：%s%s" % (FILTER_NAMES.get(f, f), extra))
    if use_paper:
        bits = []
        if st.get("outline"):
            bits.append("最後描墨線（outline）")
        if st.get("paper", "none") != "none":
            bits.append("%s，強度 %g（paper／paper_strength）" % (PAPER_NAMES.get(st["paper"], st["paper"]), st.get("paper_strength", 0.5)))
        lines.append("- 紙材／描線（Manga Paper Texture，網點之後）：" + "、".join(bits))
    return lines


def describe(finish_spec):
    """把一組設定寫成白話說明（放進 workflow 的 Note）。"""
    text = _describe_tone(finish_spec)
    extra = _style_text(finish_spec)
    if not extra:
        return text
    head, sep, tail = text.partition("\n\n## 想調整")
    return head + "\n" + "\n".join(extra) + (sep + tail if sep else "")


def _describe_tone(finish_spec):
    s = finish_spec
    mode = s.get("mode", "screentone")
    if mode == "off":
        return "## 這組設定\n- Manga Screentone 的 mode=off：不上網點也不減色。"
    if mode == "palette":
        colors = s.get("colors") or []
        colors = ", ".join(colors) if isinstance(colors, list) else str(colors)
        return "\n".join([
            "## 這組設定：限定色碼（mode=palette）",
            "- 顏色（colors）：%s" % colors,
            "- 抖動（dither）%g、套用強度（blend）%g" % (s.get("dither", 0.05), s.get("blend", 1.0)),
            "- palette 模式只看 colors／dither／blend，網點和分區參數不作用。",
            "",
            "## 想調整",
            "- 換配色：改 colors（逗號分隔的 Hex）。",
            "- 色塊交界太硬：dither 調到 0.04–0.08；想要更平塗：調到 0–0.02。",
            "- 想留一點原圖色彩：blend 0.7–0.9。",
        ])
    lines = [
        "## 這組設定：黑白網點（mode=screentone）",
        "- 主網點：%s、%g px、%g°（tone_style／tone_cell／tone_angle）" % (
            STYLE_NAMES.get(s.get("tone_style"), s.get("tone_style")), s.get("tone_cell", 4.5), s.get("tone_angle", 45)),
        "- 比 %g 暗的塗實黑（black_cut），比 %g 亮的留白（white_cut）" % (s.get("black_cut", 0.18), s.get("white_cut", 0.86)),
        "- 墨色 %s、紙色 %s" % (s.get("ink_color", "#141414"), s.get("paper_color", "#FFFFFF")),
    ]
    if s.get("tone_style") == "sheet":
        lines.append("- 網點紙：淺網 %g、深網 %g（sheet_light／sheet_dark），漸層網 %g（gradation），實黑白線 %g（white_lines）" % (
            s.get("sheet_light", 0.18), s.get("sheet_dark", 0.42), s.get("gradation", 1.0), s.get("white_lines", 0.4)))
    reg = s.get("regions") or {}
    names = spec.used_regions(s)
    if names:
        lines.append("- 分區（regions=true）：每一區的設定在對應的 Manga Region Tone 節點")
        if reg.get("use_depth"):
            lines.append("  - 深度低於 %g 的背景算遠景（depth_split）" % reg.get("depth_split", 0.35))
        for n in names:
            lines.append("  - %s：%s" % (REGION_LABELS[n], _region_text(reg[n])))
    lines += [
        "",
        "## 想調整",
        "- 網點太粗／太細：tone_cell（常用 3–5，看最終尺寸）。",
        "- 整體太黑：black_cut 調低、white_cut 調低（留白變多）；太灰：反過來。",
        "- 某一區太濃：那一區的 Region Tone 把 lighten 調高（0.2–0.6）。",
        "- 不要某一區的網點：那一區的 tone 改 lines；要塗黑（例如黑髮）：改 solid。",
        "- 滑鼠移到任何參數上會顯示說明。",
    ]
    return "\n".join(lines)


def build(finish_spec, image="example.png", title="Manga Screentone", note=True, save_prefix="manga_screentone",
          guide=None):
    """finish_spec：Manga Studio 格式的設定（dict）。回傳 workflow dict。
    guide：放在「這組設定」說明前面的文字（例如範例的名稱與用途）；說明本身由 describe() 產生。"""
    g = _Graph()
    regions = spec.used_regions(finish_spec) if finish_spec.get("mode", "screentone") == "screentone" else []
    reg = finish_spec.get("regions") or {}
    load = g.node("LoadImage", (40, 120), (320, 360), widgets=[image, "image"],
                  outputs=[("IMAGE", "IMAGE"), ("MASK", "MASK")])

    tone_inputs = [(n, spec.REGION_TONE_TYPE) for n in spec.SCREENTONE_REGION_INPUTS]
    mask_inputs = [(n, "MASK") for n in spec.SCREENTONE_MASKS]
    tone = g.node("MangaScreentone", (1060, 120), (360, 620),
                  widgets=spec.widgets_from_finish(finish_spec),
                  inputs=_socket_inputs([("image", "IMAGE")] + mask_inputs + tone_inputs, {}),
                  outputs=[("IMAGE", "IMAGE")], title=title)
    use_filter, use_paper = spec.style_parts(finish_spec)
    style = finish_spec.get("style") or {}
    if use_filter:
        filt = g.node("MangaStyleFilter", (1060, 780), (360, 250),
                      widgets=spec.widgets_from_style(style, spec.STYLE_FILTER_WIDGETS),
                      inputs=_socket_inputs([("image", "IMAGE")], {}), outputs=[("IMAGE", "IMAGE")],
                      title="畫風濾鏡 / Style filter")
        g.link(load, 0, filt, "image")
        g.link(filt, 0, tone, "image")
    else:
        g.link(load, 0, tone, "image")

    y = 120
    if regions:
        person = g.node("MangaPersonMask", (420, y), (300, 82), widgets=[spec.models_of("person")[0], True],
                        inputs=_socket_inputs([("image", "IMAGE")], {}), outputs=[("MASK", "MASK")])
        g.link(load, 0, person, "image")
        g.link(person, 0, tone, "person_mask")
        y += 130
        if reg.get("use_depth"):
            depth = g.node("MangaDepthMask", (420, y), (300, 82), widgets=[spec.models_of("depth")[0], True],
                           inputs=_socket_inputs([("image", "IMAGE")], {}), outputs=[("MASK", "MASK")])
            g.link(load, 0, depth, "image")
            g.link(depth, 0, tone, "depth_mask")
            y += 130
        if reg.get("use_parts"):
            parts = g.node("MangaBodyParts", (420, y), (300, 130),
                           widgets=[True, spec.models_of("face")[0], True],
                           inputs=_socket_inputs([("image", "IMAGE"), ("person_mask", "MASK")], {}),
                           outputs=[("skin_mask", "MASK"), ("hair_mask", "MASK"), ("clothes_mask", "MASK"), ("preview", "IMAGE")])
            g.link(load, 0, parts, "image")
            g.link(person, 0, parts, "person_mask")
            for i, name in enumerate(("skin_mask", "hair_mask", "clothes_mask")):
                g.link(parts, i, tone, name)
            prev = g.node("PreviewImage", (420, y + 170), (300, 260), inputs=_socket_inputs([("images", "IMAGE")], {}),
                          title="皮膚／頭髮／衣服 預覽")
            g.link(parts, 3, prev, "images")
            y += 470
        ry = 120
        for name in regions:
            rnode = g.node("MangaRegionTone", (760, ry), (270, 154),
                           widgets=spec.widgets_from_region(reg.get(name) or {}),
                           outputs=[("tone", spec.REGION_TONE_TYPE)],
                           title="分區網點：%s（%s_tone）" % (REGION_LABELS[name], name))
            g.link(rnode, 0, tone, name + "_tone")
            ry += 190

    save = g.node("SaveImage", (1460, 120), (420, 460), widgets=[save_prefix],
                  inputs=_socket_inputs([("images", "IMAGE")], {}))
    if use_paper:
        paper = g.node("MangaPaperTexture", (1460, 640), (360, 200),
                       widgets=spec.widgets_from_style(style, spec.PAPER_WIDGETS),
                       inputs=_socket_inputs([("image", "IMAGE"), ("line_source", "IMAGE")], {}),
                       outputs=[("IMAGE", "IMAGE")], title="紙材／描線 / Paper")
        g.link(tone, 0, paper, "image")
        g.link(load, 0, paper, "line_source")
        g.link(paper, 0, save, "images")
    else:
        g.link(tone, 0, save, "images")
    if note:
        text = ((guide.strip() + "\n\n") if guide else "") + describe(finish_spec)
        g.node("Note", (40, 540), (420, 520), widgets=[text], title="這組設定怎麼調", color=("#223", "#335"))
        g.node("Note", (40, 1100), (420, 420), widgets=[NOTE], title="說明 / Read me", color=("#432", "#653"))

    return {
        "last_node_id": len(g.nodes),
        "last_link_id": len(g.links),
        "nodes": g.nodes,
        "links": g.links,
        "groups": [],
        "config": {},
        "extra": {"ds": {"scale": 0.8, "offset": [0, 0]}, "manga_screentone": {"finish": finish_spec}},
        "version": 0.4,
    }


def dumps(workflow):
    return json.dumps(workflow, ensure_ascii=False, indent=2)
