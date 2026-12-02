"""程序化漫畫效果線（集中線 Focus Lines ＋ 速度線 Speedlines）。

借鏡 aibrushmanga 的傳統漫畫沾水筆／G 筆收尖線條概念，以純標準函式庫＋Pillow 實作：
- ``focus``：放射狀集中線（外粗內細收尖，避開中心留白區，適合驚訝、特寫、高張力格）
- ``speed``：平行速度線（沿指定角度畫出外粗內細的衝刺／墜落線，中央留白保護主體）
- 同一格使用固定 seed（由格 id 雜湊），確保完全可重現、且採 2× 超取樣反鋸齒。
- 在組版縮放到最終頁面像素尺寸之後、疊上對話框前套用（不破壞原圖、不重跑 ComfyUI）。
"""
import hashlib
import math
import random

from PIL import Image, ImageDraw

from . import finish

EFFECT_KINDS = ("none", "focus", "speed")


def default_effect():
    return {
        "kind": "none",
        "center": [0.5, 0.5],
        "clear": 0.32,
        "density": 1.0,
        "weight": 1.0,
        "angle": 0.0,
        "color": "#141414",
    }


def _clamp(val, lo, hi, fallback):
    if val in (None, "") or isinstance(val, bool):
        return fallback
    try:
        num = float(val)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(num):
        return fallback
    return max(lo, min(hi, num))


def normalize_effect(raw):
    """接受字串（'focus'／'speed'）或 dict，回傳正規化設定；無效或空值回傳 kind='none'。"""
    base = default_effect()
    if not raw:
        return base
    if isinstance(raw, str):
        kind = raw.strip().lower()
        if kind not in EFFECT_KINDS:
            raise ValueError("effect.kind 只能是 %s（收到 %r）" % ("、".join(EFFECT_KINDS), raw))
        base["kind"] = kind
        return base
    if not isinstance(raw, dict):
        raise ValueError("effect 要是字串或物件")
    kind = str(raw.get("kind") or "none").strip().lower()
    if kind not in EFFECT_KINDS:
        raise ValueError("effect.kind 只能是 %s（收到 %r）" % ("、".join(EFFECT_KINDS), raw.get("kind")))
    center = raw.get("center")
    if isinstance(center, (list, tuple)) and len(center) == 2:
        cx = _clamp(center[0], 0.0, 1.0, 0.5)
        cy = _clamp(center[1], 0.0, 1.0, 0.5)
    else:
        cx, cy = 0.5, 0.5
    return {
        "kind": kind,
        "center": [round(cx, 3), round(cy, 3)],
        "clear": _clamp(raw.get("clear"), 0.08, 0.75, base["clear"]),
        "density": _clamp(raw.get("density"), 0.25, 2.5, base["density"]),
        "weight": _clamp(raw.get("weight"), 0.4, 2.5, base["weight"]),
        "angle": _clamp(raw.get("angle"), -180.0, 180.0, base["angle"]),
        "color": finish.parse_hex_color(raw.get("color"), base["color"]),
    }


def _rng(seed):
    if isinstance(seed, int):
        val = seed
    else:
        val = int.from_bytes(hashlib.sha256(str(seed or "panel").encode("utf-8")).digest()[:8], "big")
    return random.Random(val)


def _draw_focus(draw, w, h, spec, rng):
    """放射狀集中線：從畫面外緣朝焦點 (cx, cy) 收尖，留白半徑依 clear 與畫面長邊計算。"""
    cx = spec["center"][0] * w
    cy = spec["center"][1] * h
    diag = math.hypot(w, h)
    # 留白橢圓半徑（略隨格寬高比例調整，避免細長格切不到或留白過大）
    rx = max(12.0, w * spec["clear"] * 0.65)
    ry = max(12.0, h * spec["clear"] * 0.65)
    outer_r = diag * 0.95
    count = max(24, int(round(120 * spec["density"])))
    base_half = max(1.2, (diag / 420.0) * spec["weight"])

    for i in range(count):
        theta = (2.0 * math.pi * i / count) + rng.uniform(-0.4, 0.4) * (2.0 * math.pi / count)
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        # 內端收尖位置：在留白橢圓外緣加上自然參差起伏
        inner_scale = rng.uniform(0.82, 1.38)
        ix = cx + cos_t * rx * inner_scale
        iy = cy + sin_t * ry * inner_scale
        ox = cx + cos_t * outer_r
        oy = cy + sin_t * outer_r
        # 垂直法向量，控制 G 筆外粗內細三角形底寬
        px, py = -sin_t, cos_t
        hw = base_half * rng.uniform(0.55, 1.65)
        draw.polygon([(ix, iy), (ox + px * hw, oy + py * hw), (ox - px * hw, oy - py * hw)], fill=255)


def _draw_speed(draw, w, h, spec, rng):
    """平行速度線：沿 angle 方向畫出兩端外粗內細的速度線，中央依 clear 保留主體。"""
    cx, cy = w * 0.5, h * 0.5
    rad = math.radians(spec["angle"])
    ux, uy = math.cos(rad), math.sin(rad)       # 速度方向單位向量
    vx, vy = -uy, ux                             # 垂直於速度的分布方向
    perp_half = abs(vx) * (w * 0.5) + abs(vy) * (h * 0.5)
    along_half = abs(ux) * (w * 0.5) + abs(uy) * (h * 0.5)
    clear_band = perp_half * spec["clear"] * 0.75
    count = max(20, int(round(90 * spec["density"])))
    base_half = max(1.2, (math.hypot(w, h) / 420.0) * spec["weight"])

    for _ in range(count):
        # 偏重畫面上下／兩側邊緣，中央留白保護角色主體
        side = -1.0 if rng.random() < 0.5 else 1.0
        dist = clear_band + (perp_half - clear_band) * (rng.random() ** 0.7)
        offset = side * dist
        # 沿速度方向從畫面外進來、收尖在隨機深入點
        edge_side = -1.0 if rng.random() < 0.5 else 1.0
        start_along = edge_side * (along_half * 1.15)
        end_along = edge_side * rng.uniform(-along_half * 0.15, along_half * 0.55)
        ox = cx + vx * offset + ux * start_along
        oy = cy + vy * offset + uy * start_along
        ix = cx + vx * offset + ux * end_along
        iy = cy + vy * offset + uy * end_along
        hw = base_half * rng.uniform(0.6, 1.8)
        draw.polygon([(ix, iy), (ox + vx * hw, oy + vy * hw), (ox - vx * hw, oy - vy * hw)], fill=255)


def apply_effect(image, raw_effect, seed="panel"):
    """將集中線或速度線疊加到單格影像上；``kind == 'none'`` 時原樣回傳。"""
    spec = normalize_effect(raw_effect)
    if spec["kind"] == "none":
        return image
    orig_mode = image.mode
    w, h = image.size
    ss = 2
    mask_big = Image.new("L", (w * ss, h * ss), 0)
    draw = ImageDraw.Draw(mask_big)
    rng = _rng(seed)
    if spec["kind"] == "focus":
        _draw_focus(draw, w * ss, h * ss, spec, rng)
    else:
        _draw_speed(draw, w * ss, h * ss, spec, rng)
    mask = mask_big.resize((w, h), Image.Resampling.BOX)

    if orig_mode == "L":
        r, g, b = finish.hex_to_rgb(spec["color"])
        gray_val = int(round(0.299 * r + 0.587 * g + 0.114 * b))
        ink_img = Image.new("L", (w, h), gray_val)
        return Image.composite(ink_img, image, mask)
    rgb = image.convert("RGB")
    ink_img = Image.new("RGB", (w, h), finish.hex_to_rgb(spec["color"]))
    out = Image.composite(ink_img, rgb, mask)
    return out.convert("RGBA") if orig_mode == "RGBA" else out
