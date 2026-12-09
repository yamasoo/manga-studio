"""網點分區用的遮罩。只用標準函式庫與 Pillow（t2c 核心規則）。

三種遮罩，都對「生成的原圖」算一次，存在 build/regions/<雜湊>.<種類>.png：

    person  L 模式，255＝人物（第 1 階段，SkyTNT anime-segmentation）
    depth   L 模式，255＝最近、0＝最遠（第 2 階段，Depth Anything V2 Small；每張圖各自正規化）
    parts   P 模式色票圖，0＝非人物、1＝皮膚、2＝頭髮、3＝衣服（第 3 階段，人物範圍內依顏色分群）

之後重新組版只讀檔，不會每次重跑模型；原圖重新生成（大小或修改時間變了）就自動重算。
遮罩檔可以拿去修圖軟體手動修正，存回同一個檔名就會被採用（parts 請用色票裡的四個顏色）。

真正跑模型的是 t2c_extra（需要 onnxruntime、numpy），由伺服器啟動時 set_generator() 注入。
沒注入、或模型沒下載時，有快取就用快取，沒有就回傳 None（組版退回較少的分區，並給警告）。
"""
import hashlib
import json
import threading
from pathlib import Path

from PIL import Image

REGIONS_DIR = ("build", "regions")
KINDS = ("person", "depth", "parts")
PART_LABELS = {0: "非人物", 1: "皮膚", 2: "頭髮", 3: "衣服"}
# parts 的色票：黑、膚色、棕、藍（手動修正時用這四色）
PART_PALETTE = [(0, 0, 0), (255, 196, 160), (120, 70, 30), (60, 110, 220)]

_GENERATORS = {k: None for k in KINDS}
_ERRORS = {k: "" for k in KINDS}
_LOCK = threading.Lock()


def set_generator(fn, error="", kind="person"):
    """person／depth：fn(PIL RGB) → PIL L（與原圖同大小）。
    parts：fn(PIL RGB, person L) → PIL L 或 P（值 0..3）。
    fn=None 表示無法產生，error 是原因（顯示在組版警告裡）。"""
    if kind not in KINDS:
        raise ValueError("不認得的遮罩種類：%s" % kind)
    _GENERATORS[kind] = fn
    _ERRORS[kind] = error or ""


def generator_error(kind="person"):
    """最近一次拿不到這種遮罩的原因。"""
    if _ERRORS.get(kind):
        return _ERRORS[kind]
    return "遮罩產生器沒有回傳結果" if _GENERATORS.get(kind) else "%s 遮罩功能沒有啟用" % kind


def _key(source):
    source = Path(source)
    st = source.stat()
    raw = "%s|%d|%d" % (str(source.resolve()).lower(), st.st_size, int(st.st_mtime))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def mask_path(project, source, kind="person"):
    return Path(project.root).joinpath(*REGIONS_DIR) / ("%s.%s.png" % (_key(source), kind))


def _meta_path(project):
    return Path(project.root).joinpath(*REGIONS_DIR) / "index.json"


def _remember(project, source, path):
    """index.json：遮罩檔 ↔ 原圖，方便人工找到要修的那張。"""
    meta = _meta_path(project)
    try:
        data = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {}
    except (OSError, ValueError):
        data = {}
    data[path.name] = str(Path(source).resolve())
    meta.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def parts_image(labels):
    """值 0..3 的 L 圖 → 帶色票的 P 圖（存檔與預覽用）。"""
    p = labels.convert("L").point(lambda v: min(int(v), 3)).convert("P")
    flat = []
    for rgb in PART_PALETTE:
        flat.extend(rgb)
    flat.extend([0, 0, 0] * (256 - len(PART_PALETTE)))
    p.putpalette(flat)
    return p


def parts_labels(img):
    """讀進來的 parts 圖 → 值 0..3 的 L 圖。手動用色票顏色修過的 RGB 圖也認得（取最接近的色票色）。"""
    if img.mode == "P":                                    # 色票索引就是標籤
        return Image.frombytes("L", img.size, img.tobytes()).point(lambda v: min(v, 3))
    if img.mode == "L":
        return img.point(lambda v: min(int(v), 3))
    pal = Image.new("P", (1, 1))
    flat = []
    for rgb in PART_PALETTE:
        flat.extend(rgb)
    flat.extend(list(PART_PALETTE[-1]) * (256 - len(PART_PALETTE)))
    pal.putpalette(flat)
    q = img.convert("RGB").quantize(palette=pal, dither=Image.Dither.NONE)
    return Image.frombytes("L", q.size, q.tobytes()).point(lambda v: min(v, 3))


def _load(path, kind):
    with Image.open(path) as img:
        img.load()
        return parts_labels(img) if kind == "parts" else img.convert("L")


def _save(project, source, kind, mask):
    path = mask_path(project, source, kind)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    (parts_image(mask) if kind == "parts" else mask.convert("L")).save(tmp, format="PNG")
    tmp.replace(path)
    try:
        _remember(project, source, path)
    except OSError:
        pass


def get_mask(project, source, kind="person", generate=True):
    """原圖的某種遮罩（與原圖同大小；parts 是值 0..3 的 L 圖）；拿不到回傳 None。"""
    if source is None or kind not in KINDS:
        return None
    source = Path(source)
    try:
        path = mask_path(project, source, kind)
    except OSError:
        return None
    if path.is_file():
        try:
            return _load(path, kind)
        except OSError:
            pass                                          # 壞檔 → 重算
    fn = _GENERATORS[kind]
    if not generate or fn is None:
        return None
    person = None
    if kind == "parts":                                   # 分皮膚／頭髮／衣服要先有人物範圍
        person = get_mask(project, source, "person", generate=generate)
        if person is None:
            _ERRORS["parts"] = "需要先有人物遮罩：" + generator_error("person")
            return None
    with _LOCK:                                           # 模型同一時間只跑一張（記憶體與速度都比較穩）
        if path.is_file():
            return _load(path, kind)
        with Image.open(source) as img:
            img.load()
            rgb = img.convert("RGB")
        try:
            mask = fn(rgb, person) if kind == "parts" else fn(rgb)
        except Exception as err:                          # noqa: BLE001  模型沒下載、載入失敗…都只影響這一格
            _ERRORS[kind] = str(err)
            return None
        if mask is None:
            return None
        _ERRORS[kind] = ""
        mask = mask.convert("L") if mask.mode != "P" else parts_labels(mask)
        if mask.size != rgb.size:
            mask = mask.resize(rgb.size, Image.NEAREST if kind == "parts" else Image.BILINEAR)
        _save(project, source, kind, mask)
        return mask


def person_mask(project, source, generate=True):
    return get_mask(project, source, "person", generate)


def clear(project, kinds=KINDS):
    """刪掉這部作品快取的遮罩（例如換了模型）。回傳刪掉幾個。"""
    folder = Path(project.root).joinpath(*REGIONS_DIR)
    n = 0
    if folder.is_dir():
        for kind in kinds:
            for p in folder.glob("*.%s.png" % kind):
                try:
                    p.unlink()
                    n += 1
                except OSError:
                    pass
        if set(kinds) == set(KINDS):
            try:
                _meta_path(project).unlink()
            except OSError:
                pass
    return n


def save_mask(project, source, kind, image):
    """手動修好的遮罩存回快取（person／depth：灰階；parts：色票圖或用色票顏色畫的 RGB 圖）。"""
    if kind not in KINDS:
        raise ValueError("不認得的遮罩種類：%s" % kind)
    with Image.open(source) as src:
        size = src.size
    mask = parts_labels(image) if kind == "parts" else image.convert("L")
    if mask.size != size:
        mask = mask.resize(size, Image.NEAREST if kind == "parts" else Image.BILINEAR)
    _save(project, Path(source), kind, mask)
    return mask


def forget(project, source, kinds=KINDS):
    """刪掉某一張原圖的遮罩快取（下次需要時重算）。回傳刪掉幾個。"""
    n = 0
    for kind in kinds:
        try:
            path = mask_path(project, Path(source), kind)
        except OSError:
            continue
        if path.is_file():
            path.unlink()
            n += 1
    return n
