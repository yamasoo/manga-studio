"""網點分區（人物／背景）：設定驗證、分區上網點、遮罩快取、組版接線、ISNet 前後處理。"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from modules.t2c import compose, finish, layout, regions


def _person_left(size):
    """左半邊是人物的遮罩。"""
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rectangle((0, 0, size[0] // 2 - 1, size[1] - 1), fill=255)
    return m


def _gray(size, v=128):
    return Image.new("RGB", size, (v, v, v))


def _ink_ratio(img, box):
    crop = img.convert("L").crop(box)
    px = list(crop.getdata())
    return sum(1 for p in px if p < 128) / len(px)


# ---------------------------------------------------------------------------------------- 設定

def test_regions_default_off_and_validation():
    spec = finish.normalize_finish({"mode": "screentone"})
    assert spec["regions"]["enabled"] is False
    assert not finish.regions_active(spec)
    spec = finish.normalize_finish({"mode": "screentone", "regions": {"enabled": True,
                                    "person": {"tone": "same"}, "background": {"tone": "same", "lighten": 0}}})
    assert not finish.regions_active(spec)                       # 兩區都沿用＝不需要遮罩
    spec = finish.normalize_finish({"mode": "screentone", "regions": {"enabled": True,
                                    "background": {"tone": "lines"}}})
    assert finish.regions_active(spec) and spec["regions"]["person"]["tone"] == "same"
    assert not finish.regions_active(finish.normalize_finish({"mode": "palette", "regions": {"enabled": True}}))
    with pytest.raises(ValueError):
        finish.normalize_finish({"mode": "screentone", "regions": {"person": {"tone": "nope"}}})
    clamp = finish.normalize_finish({"regions": {"background": {"lighten": 5, "tone_cell": 99}}})
    assert clamp["regions"]["background"]["lighten"] == 0.9 and clamp["regions"]["background"]["tone_cell"] == 16.0


# ---------------------------------------------------------------------------------------- 分區上網點

def test_background_lines_only_person_toned():
    size = (200, 120)
    spec = {"mode": "screentone", "line_strength": 0,
            "regions": {"enabled": True, "person": {"tone": "same"}, "background": {"tone": "lines"}}}
    out = finish.apply_finish(_gray(size), spec, person=_person_left(size))
    assert _ink_ratio(out, (10, 10, 80, 110)) > 0.2                # 人物：中間灰變網點
    assert _ink_ratio(out, (120, 10, 190, 110)) == 0.0             # 背景：不上網點，留紙白
    # 沒給遮罩 → 整張同一組網點（和以前一樣）
    plain = finish.apply_finish(_gray(size), spec)
    assert _ink_ratio(plain, (120, 10, 190, 110)) > 0.2


def test_lighten_makes_background_sparser_and_blacks_kept():
    size = (240, 120)
    img = _gray(size, 120)
    ImageDraw.Draw(img).rectangle((200, 0, 239, 119), fill=(0, 0, 0))    # 背景裡一塊實黑
    spec = {"mode": "screentone", "line_strength": 0, "regions": {"enabled": True,
            "person": {"tone": "same"}, "background": {"tone": "same", "lighten": 0.6}}}
    out = finish.apply_finish(img, spec, person=_person_left(size))
    person_ink = _ink_ratio(out, (10, 10, 100, 110))
    bg_ink = _ink_ratio(out, (130, 10, 190, 110))
    assert 0 < bg_ink < person_ink * 0.7
    assert _ink_ratio(out, (205, 5, 235, 115)) == 1.0               # 實黑不受淡化影響


def test_custom_background_style_differs():
    size = (200, 100)
    spec = {"mode": "screentone", "line_strength": 0, "regions": {"enabled": True,
            "person": {"tone": "same"}, "background": {"tone": "custom", "tone_style": "hatch", "tone_angle": 0, "tone_cell": 6}}}
    out = finish.apply_finish(_gray(size), spec, person=_person_left(size)).convert("L")
    # 0° 排線：背景的線全部朝同一方向（整列或整欄不是墨色就是紙色）；人物那半邊的 45° 圓點兩個方向都不整齊
    def uniform_share(box):
        x0, y0, x1, y1 = box
        rows = [len(set(out.crop((x0, y, x1, y + 1)).getdata())) == 1 for y in range(y0, y1)]
        cols = [len(set(out.crop((x, y0, x + 1, y1)).getdata())) == 1 for x in range(x0, x1)]
        return max(sum(rows) / len(rows), sum(cols) / len(cols))
    assert uniform_share((110, 10, 190, 90)) > 0.8
    assert uniform_share((10, 10, 90, 90)) < 0.3


def test_soft_mask_is_hardened_and_grown():
    m = Image.new("L", (100, 50), 0)
    ImageDraw.Draw(m).rectangle((0, 0, 49, 49), fill=200)
    hard = finish._hard_mask(m, (100, 50))
    assert set(hard.getdata()) <= {0, 255}
    assert hard.getpixel((50, 25)) == 255                            # 往外擴一點，輪廓旁不會漏背景網點


# ---------------------------------------------------------------------------------------- 遮罩快取

@pytest.fixture()
def proj(tmp_path):
    for kind in regions.KINDS:
        regions.set_generator(None, kind=kind)
    yield SimpleNamespace(root=tmp_path)
    for kind in regions.KINDS:
        regions.set_generator(None, kind=kind)


def test_person_mask_cache_and_invalidation(proj, tmp_path):
    src = tmp_path / "renders" / "a.png"
    src.parent.mkdir(parents=True)
    _gray((64, 32)).save(src)
    calls = []

    def gen(img):
        calls.append(img.size)
        return _person_left(img.size)

    assert regions.person_mask(proj, src) is None                   # 沒有產生器、沒有快取
    regions.set_generator(gen)
    m1 = regions.person_mask(proj, src)
    m2 = regions.person_mask(proj, src)
    assert m1.size == (64, 32) and calls == [(64, 32)]              # 第二次讀快取
    path = regions.mask_path(proj, src)
    assert path.is_file() and path.parent == tmp_path / "build" / "regions"
    index = json.loads((path.parent / "index.json").read_text(encoding="utf-8"))
    assert index[path.name] == str(src.resolve())
    # 手動修過的遮罩會被採用
    Image.new("L", (64, 32), 255).save(path)
    assert regions.person_mask(proj, src).getpixel((60, 10)) == 255
    # 原圖重新生成 → 重新計算
    time.sleep(1.1)
    _gray((64, 32), 90).save(src)
    regions.person_mask(proj, src)
    assert len(calls) == 2
    assert regions.clear(proj) == 2


def test_generator_failure_returns_none_with_reason(proj, tmp_path):
    src = tmp_path / "x.png"
    _gray((10, 10)).save(src)

    def boom(img):
        raise RuntimeError("找不到人物遮罩模型")

    regions.set_generator(boom)
    assert regions.person_mask(proj, src) is None
    assert "找不到" in regions.generator_error()
    assert not regions.mask_path(proj, src).exists()


# ---------------------------------------------------------------------------------------- 組版接線

def _page_project(root: Path, finish_spec):
    (root / "renders" / "ch001").mkdir(parents=True)
    (root / "picks").mkdir(parents=True)
    _gray((800, 600), 128).save(root / "renders" / "ch001" / "p001_k1_s1.png")
    (root / "picks" / "ch001.json").write_text(json.dumps({"version": 1, "chapter": 1, "picks": {
        "p001_k1": {"image": "p001_k1_s1.png", "focus": [0.5, 0.5], "zoom": 1.0}}}), encoding="utf-8")
    page = {"page": 1, "template": "1", "panels": [{"slot": 1, "id": "p001_k1", "bubbles": []}]}
    pages_data = layout.load_pages()
    if "1" not in pages_data["templates"]:
        page["template"] = next(k for k, v in pages_data["templates"].items() if len(v["panels"]) == 1)
    proj = SimpleNamespace(root=root, config={"finish": finish_spec}, pages=lambda: pages_data)
    proj.out_dir = lambda *parts: root.joinpath(*parts)
    return proj, page, pages_data


def test_compose_page_uses_person_mask(proj, tmp_path):
    spec = {"mode": "screentone", "line_strength": 0,
            "regions": {"enabled": True, "person": {"tone": "same"}, "background": {"tone": "lines"}}}
    project, page, pages_data = _page_project(tmp_path, spec)
    picks = compose.load_picks(project, 1)
    # 沒有產生器 → 整格同一組網點＋警告
    canvas, warnings = compose.compose_page(project, 1, page, pages_data, picks)
    assert any("網點分區" in w for w in warnings)
    regions.set_generator(lambda img: _person_left(img.size))
    canvas, warnings = compose.compose_page(project, 1, page, pages_data, picks)
    assert not any("網點分區" in w for w in warnings)
    infos, _ = compose.page_panels(project, 1, page, pages_data, picks)
    x0, y0, x1, y1 = infos[0]["rect"]
    mid_y = (y0 + y1) // 2
    left = _ink_ratio(canvas, (x0 + 30, mid_y - 20, x0 + 80, mid_y + 20))
    right = _ink_ratio(canvas, (x1 - 80, mid_y - 20, x1 - 30, mid_y + 20))
    assert left > 0.2 and right == 0.0


# ---------------------------------------------------------------------------------------- ISNet 前後處理

def test_segmenter_pre_and_post_processing(tmp_path):
    onnx = pytest.importorskip("onnx")
    from onnx import TensorProto, helper
    from modules.t2c_extra import segment
    # 假模型：輸出＝輸入第一個通道（R/255），形狀 [1,1,1024,1024]，名稱和真的 isnetis 一樣是 img
    node = helper.make_node("Slice", ["img", "starts", "ends", "axes"], ["mask"])
    graph = helper.make_graph(
        [node], "fake",
        [helper.make_tensor_value_info("img", TensorProto.FLOAT, [1, 3, 1024, 1024])],
        [helper.make_tensor_value_info("mask", TensorProto.FLOAT, [1, 1, 1024, 1024])],
        [helper.make_tensor("starts", TensorProto.INT64, [1], [0]),
         helper.make_tensor("ends", TensorProto.INT64, [1], [1]),
         helper.make_tensor("axes", TensorProto.INT64, [1], [1])])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    path = tmp_path / "isnetis.onnx"
    onnx.save(model, str(path))
    img = Image.new("RGB", (300, 150), (0, 0, 0))
    ImageDraw.Draw(img).rectangle((0, 0, 149, 149), fill=(255, 0, 0))   # 左半邊紅＝「人物」
    m = segment.Segmenter(path).mask(img)
    assert m.size == (300, 150) and m.mode == "L"
    assert m.getpixel((40, 75)) > 240 and m.getpixel((260, 75)) < 15   # 補邊的位置有正確切掉、對齊原圖
    with pytest.raises(segment.SegmentError):
        segment.Segmenter(tmp_path / "missing.onnx")
