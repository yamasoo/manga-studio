"""節點的參數定義（純 Python，不 import torch／ComfyUI）。

nodes.py 用它產生 INPUT_TYPES，workflow.py 用它把一組設定寫成 workflow 的 widgets_values，
所以兩邊的參數順序永遠一致。Manga Studio 的「匯出 ComfyUI workflow」也用這一份（複製到 MS 的 vendor/）。

設定的格式和 Manga Studio 的 finish 設定一樣（見 finish.py 的 default_finish）。
"""
PACK_NAME = "ComfyUI-Manga-Screentone"
CATEGORY = "image/manga screentone"

MODES = ["screentone", "palette", "off"]
TONE_STYLES = ["dots", "hatch", "crosshatch", "bayer", "flat", "sheet"]
REGION_TONES = ["same", "custom", "lines", "solid"]
REGION_NAMES = ["person", "background", "far", "skin", "hair", "clothes"]

# 模型：key 是相對於模型資料夾的路徑（節點的下拉選單顯示這個）
MODEL_FOLDER = "manga_screentone"           # folder_paths 的名稱（extra_model_paths.yaml 可以用）
MODELS = {
    "anime_seg/isnetis.onnx": {
        "kind": "person",
        "title": "SkyTNT anime-segmentation（ISNet）",
        "url": "https://huggingface.co/skytnt/anime-seg/resolve/main/isnetis.onnx",
        "page": "https://huggingface.co/skytnt/anime-seg",
        "license": "Apache-2.0",
        "size_mb": 176,
        "min_bytes": 150 * 1024 * 1024,
    },
    "depth_anything_v2_small/model.onnx": {
        "kind": "depth",
        "title": "Depth Anything V2 Small（ONNX）",
        "url": "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx",
        "page": "https://huggingface.co/onnx-community/depth-anything-v2-small",
        "license": "Apache-2.0（只有 Small；Base／Large 是 CC-BY-NC-4.0，不可商用）",
        "size_mb": 99,
        "min_bytes": 60 * 1024 * 1024,
    },
    "anime_face/face_detect_v1.4_s.onnx": {
        "kind": "face",
        "title": "deepghs anime_face_detection v1.4_s（YOLOv8）",
        "url": "https://huggingface.co/deepghs/anime_face_detection/resolve/main/face_detect_v1.4_s/model.onnx",
        "page": "https://huggingface.co/deepghs/anime_face_detection",
        "license": "MIT",
        "size_mb": 0,
        "min_bytes": 1024 * 1024,
    },
}


def models_of(kind):
    return [k for k, v in MODELS.items() if v["kind"] == kind]


def _f(default, lo, hi, step):
    return ("FLOAT", {"default": default, "min": lo, "max": hi, "step": step})


# (名稱, 型別, 選項)；COMBO 的型別是選項清單。順序＝workflow 的 widgets_values 順序
TONE_WIDGETS = [
    ("tone_style", TONE_STYLES, {"default": "dots"}),
    ("tone_cell", *_f(4.5, 2.0, 16.0, 0.5)),
    ("tone_angle", *_f(45.0, 0.0, 90.0, 5.0)),
]

SCREENTONE_WIDGETS = [
    ("mode", MODES, {"default": "screentone"}),
    *TONE_WIDGETS,
    ("black_cut", *_f(0.18, 0.0, 0.7, 0.02)),
    ("white_cut", *_f(0.86, 0.3, 1.0, 0.02)),
    ("contrast", *_f(1.0, 0.5, 2.5, 0.1)),
    ("sharpen", *_f(0.0, 0.0, 3.0, 0.2)),
    ("line_strength", *_f(1.0, 0.0, 3.0, 0.2)),
    ("line_crisp", "BOOLEAN", {"default": False}),
    ("ink_color", "STRING", {"default": "#141414"}),
    ("paper_color", "STRING", {"default": "#FFFFFF"}),
    ("colors", "STRING", {"default": "#141414, #555555, #B8B8B8, #FFFFFF"}),
    ("dither", *_f(0.05, 0.0, 0.25, 0.01)),
    ("blend", *_f(1.0, 0.0, 1.0, 0.05)),
    ("regions", "BOOLEAN", {"default": False}),
    ("use_depth", "BOOLEAN", {"default": False}),
    ("depth_split", *_f(0.35, 0.05, 0.95, 0.05)),
    ("use_parts", "BOOLEAN", {"default": False}),
    # 0.1.2 新增（放在最後，舊 workflow 的參數位置不變）：網點紙（四階，tone_style=sheet）專用
    ("sheet_light", *_f(0.18, 0.02, 0.9, 0.01)),
    ("sheet_dark", *_f(0.42, 0.02, 0.95, 0.01)),
    ("gradation", *_f(1.0, 0.0, 1.0, 0.05)),
    ("white_lines", *_f(0.4, 0.0, 1.0, 0.05)),
    ("pen_threshold", *_f(0.3, 0.05, 0.95, 0.05)),
]
SCREENTONE_MASKS = ["person_mask", "depth_mask", "skin_mask", "hair_mask", "clothes_mask"]
SCREENTONE_REGION_INPUTS = [name + "_tone" for name in REGION_NAMES]

REGION_WIDGETS = [
    ("tone", REGION_TONES, {"default": "same"}),
    *TONE_WIDGETS,
    ("lighten", *_f(0.0, 0.0, 0.9, 0.05)),
]

PERSON_WIDGETS = [("model", models_of("person"), {}), ("auto_download", "BOOLEAN", {"default": True})]
DEPTH_WIDGETS = [("model", models_of("depth"), {}), ("auto_download", "BOOLEAN", {"default": True})]
PARTS_WIDGETS = [
    ("use_face_detect", "BOOLEAN", {"default": True}),
    ("face_model", models_of("face"), {}),
    ("auto_download", "BOOLEAN", {"default": True}),
]

REGION_TONE_TYPE = "MANGA_REGION_TONE"

# 畫風濾鏡（網點之前）與紙材／描邊（網點之後）；值對應 finish.style（見 stylize.py）
STYLE_FILTERS = ["none", "lineart", "cel", "pencil", "retro_print",
                 "watercolor", "ink_wash", "woodcut", "riso", "pixel", "dither", "stipple", "crosshatch", "pop_art"]
PAPERS = ["none", "newsprint", "washi", "watercolor", "aged", "canvas", "kraft"]
INKS = ["pink_blue", "red_teal", "orange_navy", "green_purple", "yellow_black"]


def _i(default, lo, hi):
    return ("INT", {"default": default, "min": lo, "max": hi, "step": 1})


STYLE_FILTER_WIDGETS = [
    ("filter", STYLE_FILTERS, {"default": "lineart"}),
    ("filter_strength", *_f(1.0, 0.0, 1.0, 0.05)),
    ("edge", *_f(0.5, 0.0, 1.0, 0.05)),
    ("line_width", *_i(1, 1, 4)),
    ("keep_shading", *_f(0.0, 0.0, 1.0, 0.05)),
    ("cel_colors", *_i(10, 3, 24)),
    ("smooth", *_i(2, 0, 6)),
    ("misregister", *_i(3, 0, 10)),
    # 0.1.2 新增（放在最後）
    ("cell", *_i(6, 2, 32)),
    ("threshold", *_f(0.5, 0.0, 1.0, 0.05)),
    ("ink", INKS, {"default": "pink_blue"}),
]
PAPER_WIDGETS = [
    ("paper", PAPERS, {"default": "newsprint"}),
    ("paper_strength", *_f(0.5, 0.0, 1.0, 0.05)),
    ("outline", "BOOLEAN", {"default": False}),
    ("edge", *_f(0.5, 0.0, 1.0, 0.05)),
    ("line_width", *_i(1, 1, 4)),
]
# 節點參數名 → finish.style 的欄位名
STYLE_KEYS = {"filter": "filter", "filter_strength": "strength", "edge": "edge", "line_width": "line_width",
              "keep_shading": "keep_shading", "cel_colors": "colors", "smooth": "smooth", "misregister": "misregister",
              "paper": "paper", "paper_strength": "paper_strength", "outline": "outline",
              "cell": "cell", "threshold": "threshold", "ink": "ink"}


def style_from_widgets(values):
    return {STYLE_KEYS[k]: v for k, v in values.items() if k in STYLE_KEYS}


def widgets_from_style(style, defs):
    vals = {k: style.get(STYLE_KEYS[k]) for k, _t, _o in defs if style.get(STYLE_KEYS[k]) is not None}
    return [_value(vals, name, kind, opts) for name, kind, opts in defs]


def style_parts(spec):
    """這組設定要不要「畫風濾鏡」節點、要不要「紙材／描邊」節點。"""
    st = spec.get("style") or {}
    return (st.get("filter", "none") != "none",
            bool(st.get("outline")) or (st.get("paper", "none") != "none" and float(st.get("paper_strength", 0)) > 0))


# 滑鼠移到參數上時顯示的說明（ComfyUI 的 tooltip）。中文在前、英文在後
TOOLTIPS = {
    "mode": "screentone＝黑白網點；palette＝壓成限定色碼（彩色，用 colors）；off＝不處理。"
            " / screentone = B&W tone, palette = limited colors (uses 'colors'), off = bypass.",
    "tone_style": "網點樣式：dots 圓點（日漫最常見）、hatch 排線、crosshatch 交叉排線、bayer 有序點、flat 連續灰、"
                  "sheet 網點紙（四階：紙白／淺網／深網／實黑的平塗區，像手貼的網點紙；漸層處改用漸層網）。"
                  " / Tone pattern. sheet = four flat tone levels like cut screentone sheets, with gradation tone on smooth ramps.",
    "sheet_light": "網點紙（sheet）：淺網的網點覆蓋率（0.02–0.9）。 / sheet: dot coverage of the light tone.",
    "sheet_dark": "網點紙（sheet）：深網的網點覆蓋率（0.02–0.95）。 / sheet: dot coverage of the dark tone.",
    "gradation": "網點紙（sheet）：原圖是平滑漸層的地方，網點跟著明暗連續變化（漸層網）；0＝只用四階平塗。"
                 " / sheet: gradation tone where the original fades smoothly; 0 = flat levels only.",
    "white_lines": "網點紙（sheet）：實黑裡的主要摺痕、接縫挖成細白線（0＝不挖，越大挖越多）。"
                   " / sheet: cut the main folds and seams inside solid black as thin white lines.",
    "pen_threshold": "網點紙（sheet）＋接了 pen_lines：比這個強的線才畫上去（越小線越多）。"
                     " / sheet with pen_lines: lines stronger than this are drawn on top.",
    "pen_lines": "（選用）外部線稿，白線黑底，例如 Manga Lineart。只有網點紙（sheet）會用。"
                 " / Optional line map (white lines on black), used by tone_style=sheet.",
    "cell": "像素風、點陣、點描、排線、木刻刀痕、普普圓點、孔版顆粒的大小（2–32 px）。 / Cell / dot / line spacing size.",
    "threshold": "木刻版畫：黑的比例（0–1），依整張圖的明暗分布算。 / woodcut: amount of black.",
    "ink": "孔版印刷（riso）的兩色油墨。 / riso: two-ink combination.",
    "tone_cell": "網點格子大小（像素）。越小越細緻；在最終尺寸看，常用 3–5。 / Cell size in pixels at final size (3–5 typical).",
    "tone_angle": "網點角度。日漫慣用 45；兩區重疊時角度錯開（如 45 與 75）可避免摩爾紋。 / Screen angle.",
    "black_cut": "比這更暗的地方直接塗實黑（0–0.7）。調高＝黑色區塊變多。 / Darker than this becomes solid black.",
    "white_cut": "比這更亮的地方直接留白（0.3–1）。調低＝留白變多、畫面更乾淨。 / Brighter than this becomes paper white.",
    "contrast": "先拉對比再上網點。1＝原樣；彩圖轉黑白建議 1.2–1.5。 / Contrast boost before toning.",
    "sharpen": "先銳化再上網點。0＝關；彩圖建議 1.0–1.8。 / Pre-sharpen.",
    "line_strength": "保護細墨線不被網點吃掉。0＝關、1＝預設、1.5–2.5 線更黑。 / Line-art protection strength.",
    "line_crisp": "墨線做硬邊壓黑，線條更俐落（可能有鋸齒）。 / Hard-threshold detected line art.",
    "ink_color": "墨色（網點與實黑的顏色），Hex。 / Ink color.",
    "paper_color": "紙色（留白的顏色），Hex。米色紙可用 #F7F1E3。 / Paper color.",
    "colors": "palette 模式的色碼清單，逗號分隔。 / Palette colors for palette mode, comma separated.",
    "dither": "palette 模式的抖動量（0–0.25），越大色塊交界越柔。 / Dither amount for palette mode.",
    "blend": "和原圖混合的強度。1＝完全套用。 / Blend with the original (1 = full effect).",
    "regions": "分區上網點：要接 person_mask，並用 Manga Region Tone 設定 person_tone／background_tone。"
               " / Tone person and background separately (needs person_mask).",
    "use_depth": "背景再分遠近：要接 depth_mask 和 far_tone。 / Split background by depth (needs depth_mask, far_tone).",
    "depth_split": "深度低於這個值的背景算遠景（0＝最遠、1＝最近）。調高＝更多背景變遠景。 / Depth threshold for 'far'.",
    "use_parts": "人物再分皮膚／頭髮／衣服：要接三張遮罩和 skin_tone／hair_tone／clothes_tone。 / Split person into skin/hair/clothes.",
    "tone": "same＝沿用主節點的網點；custom＝用下面的樣式／格子／角度；lines＝不上網點只留線稿與實黑；solid＝整區塗黑只留高光（黑髮常用）。"
            " / same, custom, lines (no tone), solid (ink).",
    "lighten": "淡化（0–0.9）：中間調往白推，網點變稀。背景常用 0.2–0.4、皮膚 0.5。 / Lighten mid-tones (sparser dots).",
    "model": "模型檔（放在本節點資料夾的 models/ 底下，見 README）。 / Model file under this pack's models/ folder.",
    "auto_download": "找不到模型時自動從 Hugging Face 下載到 models/。 / Download the model on first use.",
    "use_face_detect": "用臉框偵測找臉頰膚色與頭髮位置，準很多（需要 onnxruntime）。 / Use face detection for better results.",
    "face_model": "臉框偵測模型（選用）。 / Face detection model (optional).",
    "filter": "lineart＝純線稿；cel＝賽璐璐平塗；pencil＝鉛筆素描；retro_print＝復古印刷；watercolor＝水彩；ink_wash＝水墨；"
              "woodcut＝木刻版畫；riso＝孔版雙色印刷；pixel＝像素風；dither＝1-bit 點陣；stipple＝點描；crosshatch＝排線；"
              "pop_art＝普普風大圓點。接在 Manga Screentone 之前。 / Style filter, used before Manga Screentone.",
    "filter_strength": "濾鏡結果和原圖混合的比例（0–1）。 / Mix with the original.",
    "edge": "線條靈敏度（0–1），越大抓到越多細線。 / Line sensitivity.",
    "line_width": "線寬（1–4 像素）。 / Line width.",
    "keep_shading": "純線稿保留原本明暗的比例：0＝純黑白線稿；0.3–0.5 再接網點＝「線稿＋淡網點」。 / lineart: how much shading to keep.",
    "cel_colors": "賽璐璐平塗的顏色數（3–24）。 / cel: number of flat colors.",
    "smooth": "賽璐璐平塗的平滑程度（0–6），越大色塊越乾淨、細節越少。 / cel: smoothing.",
    "misregister": "復古印刷的色版錯位（像素）。 / retro_print: plate offset in pixels.",
    "paper": "紙材：newsprint 新聞紙、washi 和紙、watercolor 水彩紙、aged 泛黃舊紙、canvas 畫布、kraft 牛皮紙。接在 Manga Screentone 之後。 / Paper texture, after toning.",
    "paper_strength": "紙材強度（0–1）。 / Paper strength.",
    "outline": "再描一次墨線（線條從 line_source 抓；沒接就從輸入圖抓）。 / Add ink outlines (taken from line_source if connected).",
}


def with_tooltip(name, opts):
    out = dict(opts)
    if name in TOOLTIPS:
        out["tooltip"] = TOOLTIPS[name]
    return out


def finish_from_widgets(values, region_tones=None):
    """節點參數 → finish 設定（交給 finish.normalize_finish 驗證）。region_tones：{區名: MangaRegionTone 的輸出}。"""
    out = {k: values[k] for k, _t, _o in SCREENTONE_WIDGETS if k in values and k not in ("regions", "use_depth", "depth_split", "use_parts")}
    regions = {
        "enabled": bool(values.get("regions")),
        "use_depth": bool(values.get("use_depth")),
        "depth_split": values.get("depth_split", 0.35),
        "use_parts": bool(values.get("use_parts")),
    }
    for name, tone in (region_tones or {}).items():
        if tone is not None:
            regions[name] = dict(tone)
    out["regions"] = regions
    return out


def widgets_from_finish(spec):
    """finish 設定（Manga Studio 的格式）→ MangaScreentone 的 widgets_values。"""
    reg = spec.get("regions") or {}
    colors = spec.get("colors", "")
    vals = dict(spec)
    vals["colors"] = ", ".join(colors) if isinstance(colors, list) else str(colors or "")
    vals["regions"] = bool(reg.get("enabled"))
    vals["use_depth"] = bool(reg.get("use_depth"))
    vals["depth_split"] = reg.get("depth_split", 0.35)
    vals["use_parts"] = bool(reg.get("use_parts"))
    return [_value(vals, name, kind, opts) for name, kind, opts in SCREENTONE_WIDGETS]


def widgets_from_region(region):
    return [_value(region, name, kind, opts) for name, kind, opts in REGION_WIDGETS]


def _value(values, name, kind, opts):
    v = values.get(name, opts.get("default"))
    if kind == "FLOAT":
        return float(v)
    if kind == "INT":
        return int(v)
    if kind == "BOOLEAN":
        return bool(v)
    if kind == "STRING":
        return str(v)
    return v if v in kind else opts.get("default", kind[0])


def used_regions(spec):
    reg = spec.get("regions") or {}
    if not reg.get("enabled"):
        return []
    names = ["person", "background"]
    if reg.get("use_depth"):
        names.append("far")
    if reg.get("use_parts"):
        names += ["skin", "hair", "clothes"]
    return names
