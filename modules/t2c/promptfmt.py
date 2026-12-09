"""出圖提示詞的格式（P3，1.24.0）：同一格的內容依出圖 profile 寫成 MOSS-Image 或 Anima 吃的樣子。

- moss：compile_panel 產生的 JSON（summary＋items，bbox 是像素）。原樣送出。
- anima：「標籤＋自然語言」。開頭是品質與黑白漫畫標籤和人數標籤，接著 summary 的句子，
  每個角色一段「Left side of the image: 1girl, <外觀>, <服裝>.」（位置由比例框換算），再來是物件與狀聲詞。
  角色外觀一樣逐字取自視覺聖經（CLAUDE.md 規則 3）：用的是 compile_panel 記下的那幾段原文，不重寫。

用哪一種由 profile 的 prompt_format 決定（auto／moss／anima；auto＝跟著 kind）。只用標準函式庫。
"""

FORMATS = ("moss", "anima")
FORMAT_CHOICES = ("auto",) + FORMATS

# Anima 的預設（anima-prompt 技能）：品質＋安全標籤、黑白漫畫標籤；負向是品質低的分數標籤。
ANIMA_TAGS = "masterpiece, best quality, score_7, safe, monochrome, greyscale, manga, screentone"
ANIMA_NEGATIVE = "worst quality, low quality, score_1, score_2, score_3, artist name"

# 人數標籤（Danbooru）：1girl、2boys、1other…；沒有人＝no humans
COUNT_TAGS = {"girl": ("1girl", "%dgirls"), "boy": ("1boy", "%dboys"), "other": ("1other", "%dothers")}


def resolve(profile):
    """profile（comfy.resolve_profile 的結果，或 None）→ (格式, Anima 前綴標籤)。None／沒寫＝moss。"""
    profile = profile or {}
    choice = str(profile.get("prompt_format") or "auto").strip().lower()
    if choice not in FORMAT_CHOICES:
        choice = "auto"
    fmt = choice if choice != "auto" else str(profile.get("kind") or "moss")
    if fmt not in FORMATS:
        fmt = "moss"
    tags = str(profile.get("anima_tags") or "").strip() or ANIMA_TAGS
    return fmt, (tags if fmt == "anima" else "")


def default_negative(fmt):
    """profile 的 negative 留空時用的負向提示詞（moss 不送）。"""
    return ANIMA_NEGATIVE if fmt == "anima" else ""


def _clean(text):
    """一段原文去掉多餘空白與結尾句點（貼進「, 」串起來的那一句裡用）。"""
    text = " ".join(str(text or "").split())
    return text.rstrip(" .,;")


def _sentence(text):
    text = " ".join(str(text or "").split())
    if text and text[-1] not in ".!?\"":
        text += "."
    return text[:1].upper() + text[1:]


def position(box):
    """比例框 [x0, y0, x1, y1] → 「Left side of the image」這類位置（中心點；0.4／0.6 分三段，和 compile.side_of_frame 一樣）。"""
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    h = "left" if cx < 0.4 else "right" if cx > 0.6 else ""
    v = "top" if cy < 0.4 else "bottom" if cy > 0.6 else ""
    if h and v:
        return "%s %s of the image" % (v.capitalize(), h)
    if h:
        return "%s side of the image" % h.capitalize()
    if v:
        return "%s of the image" % v.capitalize()
    return "Center of the image"


def count_tags(subjects):
    """角色 → 人數標籤（2girls, 1boy；沒有人＝no humans）。"""
    counts = {"girl": 0, "boy": 0, "other": 0}
    for item in subjects:
        if item.get("kind") == "character":
            counts[item.get("gender") or "other"] = counts.get(item.get("gender") or "other", 0) + 1
    tags = []
    for key in ("girl", "boy", "other"):
        n = counts.get(key, 0)
        if n:
            one, many = COUNT_TAGS[key]
            tags.append(one if n == 1 else many % n)
    return tags or ["no humans"]


def _subject_line(item):
    where = position(item["box"])
    if item["kind"] == "character":
        line = "%s: %s" % (where, COUNT_TAGS[item.get("gender") or "other"][0])
        for i, text in enumerate(t for t in (_clean(t) for t in item.get("look") or []) if t):
            # 片語（long black hair）用逗號接；第二段以後是完整句子（She wears…）就斷句，原文一字不改
            line += (". " if i and text[:1].isupper() else ", ") + text
        line += "."
        if item.get("pose"):
            line += " " + _sentence(item["pose"])
        if item.get("expression"):
            line += " " + _sentence("Facial expression: " + item["expression"])
        return line
    if item["kind"] == "text":
        return '%s: the sound effect text "%s" in bold hand-drawn manga lettering.' % (where, item.get("text", ""))
    return "%s: %s." % (where, _clean(item.get("text")))


def anima(caption, subjects, tags=ANIMA_TAGS, base="", base_names=None):
    """Anima 的正向提示詞。caption：compile 的整格描述（summary.caption）；subjects：compile_panel 的 subjects。
    base：作品的基本畫風標籤（project.yaml 的 base_styles），放在最前面、前綴標籤之前；
    base_names：選到的基本畫風名稱，前綴標籤裡和它衝突的會拿掉（以基本畫風為優先）。"""
    from . import base_styles
    prefix = [t.strip() for t in str(tags or "").replace("\n", ",").split(",") if t.strip()]
    prefix = base_styles.drop_conflicts(prefix, base_names or [])
    head = [t.strip() for t in str(base or "").split(",") if t.strip()] + prefix
    head = [t.rstrip(".") for t in head] + count_tags(subjects)
    lines = [", ".join(head) + ".", " ".join(str(caption or "").split())]
    lines += [_subject_line(item) for item in subjects]
    return "\n".join(line for line in lines if line)


def append(prompt, add, fmt):
    """「追加」接在最後（anima 換一行；moss 由 compile 接到 summary.caption，不走這裡）。"""
    if not add:
        return prompt
    return "%s\n%s" % (prompt, _sentence(add)) if prompt else _sentence(add)
