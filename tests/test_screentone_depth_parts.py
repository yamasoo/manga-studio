"""網點分區第 2、3 階段（背景遠近、人物的皮膚／頭髮／衣服）與「組版測試／單圖處理」頁的後端。"""
from __future__ import annotations

import base64
import json
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from modules.t2c import compose, finish, regions

from tests.test_screentone_regions import _gray, _ink_ratio, _page_project, _person_left


@pytest.fixture()
def proj(tmp_path):
    for kind in regions.KINDS:
        regions.set_generator(None, kind=kind)
    yield SimpleNamespace(root=tmp_path)
    for kind in regions.KINDS:
        regions.set_generator(None, kind=kind)


def _spec(**reg):
    base = {"enabled": True}
    base.update(reg)
    return finish.normalize_finish({"mode": "screentone", "line_strength": 0, "regions": base})


# ---------------------------------------------------------------------------------------- 設定

def test_needed_masks_and_validation():
    assert finish.needed_masks(finish.normalize_finish({"mode": "screentone"})) == []
    assert finish.needed_masks(_spec()) == ["person"]                         # 預設背景換角度、淡化
    assert finish.needed_masks(_spec(use_depth=True)) == ["person", "depth"]
    assert finish.needed_masks(_spec(use_depth=True, use_parts=True)) == ["person", "depth", "parts"]
    # 全部「沿用、不淡化」＝不需要遮罩
    same = {"tone": "same", "lighten": 0}
    assert finish.needed_masks(_spec(person=same, background=same)) == []
    assert finish.needed_masks(_spec(person=same, background=same, use_parts=True, hair={"tone": "solid"})) == ["person", "parts"]
    assert _spec(depth_split=2)["regions"]["depth_split"] == 0.95              # 超出範圍夾回
    with pytest.raises(ValueError):
        _spec(depth_split="far")
    with pytest.raises(ValueError):
        _spec(hair={"tone": "glitter"})


def test_solid_tone_inks_everything_but_highlights():
    img = Image.new("RGB", (60, 40), (128, 128, 128))
    ImageDraw.Draw(img).rectangle((0, 0, 9, 39), fill=(255, 255, 255))        # 左邊一條高光
    spec = _spec(person={"tone": "solid"}, background={"tone": "lines"})
    out = finish.apply_finish(img, spec, person=Image.new("L", img.size, 255))
    assert _ink_ratio(out, (20, 5, 55, 35)) == 1.0
    assert _ink_ratio(out, (1, 5, 8, 35)) == 0.0


# ---------------------------------------------------------------------------------------- 套用

def test_depth_far_background_gets_its_own_tone():
    size = (200, 120)
    img = _gray(size)
    person = _person_left(size)
    depth = Image.new("L", size, 255)
    ImageDraw.Draw(depth).rectangle((0, 0, size[0], 59), fill=0)              # 上半部很遠
    spec = _spec(use_depth=True, depth_split=0.4,
                 person={"tone": "same"}, background={"tone": "same"}, far={"tone": "lines"})
    out = finish.apply_finish(img, spec, person=person, depth=depth)
    assert _ink_ratio(out, (130, 10, 190, 50)) == 0.0                        # 遠景：不上網點
    assert _ink_ratio(out, (130, 70, 190, 110)) > 0.2                        # 近景背景：主網點
    assert _ink_ratio(out, (10, 10, 80, 50)) > 0.2                           # 人物永遠不算遠景
    # 沒給深度 → 遠景設定不作用
    out2 = finish.apply_finish(img, spec, person=person)
    assert _ink_ratio(out2, (130, 10, 190, 50)) > 0.2


def test_parts_labels_get_their_own_tone():
    size = (200, 120)
    img = _gray(size)
    person = _person_left(size)
    parts = Image.new("L", size, 0)
    d = ImageDraw.Draw(parts)
    d.rectangle((0, 0, 99, 39), fill=2)                                       # 頭髮
    d.rectangle((0, 40, 99, 79), fill=1)                                      # 皮膚
    d.rectangle((0, 80, 99, 119), fill=3)                                     # 衣服
    d.rectangle((100, 0, 199, 119), fill=2)                                   # 人物以外的標籤要被忽略
    spec = _spec(use_parts=True, person={"tone": "same"}, background={"tone": "lines"},
                 hair={"tone": "solid"}, skin={"tone": "lines"}, clothes={"tone": "same"})
    out = finish.apply_finish(img, spec, person=person, parts=parts)
    assert _ink_ratio(out, (10, 5, 80, 30)) == 1.0
    assert _ink_ratio(out, (10, 45, 80, 70)) == 0.0
    assert 0.2 < _ink_ratio(out, (10, 85, 80, 110)) < 1.0
    assert _ink_ratio(out, (130, 5, 190, 30)) == 0.0


# ---------------------------------------------------------------------------------------- 快取

def test_parts_mask_needs_person_and_roundtrips(proj, tmp_path):
    src = tmp_path / "a.png"
    _gray((40, 20)).save(src)
    seen = []

    def gen_parts(img, person):
        seen.append(person.size)
        lab = Image.new("L", img.size, 0)
        ImageDraw.Draw(lab).rectangle((0, 0, 19, 19), fill=2)
        return lab

    regions.set_generator(gen_parts, kind="parts")
    assert regions.get_mask(proj, src, "parts") is None                       # 沒有人物遮罩
    assert "人物" in regions.generator_error("parts")
    regions.set_generator(lambda img: _person_left(img.size), kind="person")
    labels = regions.get_mask(proj, src, "parts")
    assert seen == [(40, 20)] and labels.getpixel((5, 5)) == 2 and labels.getpixel((30, 5)) == 0
    with Image.open(regions.mask_path(proj, src, "parts")) as saved:
        assert saved.mode == "P"
    # 手動用色票顏色畫的 RGB 圖也認得
    fix = Image.new("RGB", (80, 40), regions.PART_PALETTE[3])
    regions.save_mask(proj, src, "parts", fix)
    assert regions.get_mask(proj, src, "parts").getpixel((5, 5)) == 3
    assert regions.forget(proj, src) == 2
    assert not regions.mask_path(proj, src, "person").exists()


def test_compose_page_with_depth_missing_warns_but_keeps_person(proj, tmp_path):
    spec = {"mode": "screentone", "line_strength": 0,
            "regions": {"enabled": True, "use_depth": True, "person": {"tone": "same"},
                        "background": {"tone": "lines"}, "far": {"tone": "solid"}}}
    project, page, pages_data = _page_project(tmp_path, spec)
    picks = compose.load_picks(project, 1)
    regions.set_generator(lambda img: _person_left(img.size), kind="person")
    canvas, warnings = compose.compose_page(project, 1, page, pages_data, picks)
    assert any("深度" in w for w in warnings) and not any("沒有人物" in w for w in warnings)
    infos, _ = compose.page_panels(project, 1, page, pages_data, picks)
    x0, y0, x1, y1 = infos[0]["rect"]
    mid = (y0 + y1) // 2
    assert _ink_ratio(canvas, (x1 - 80, mid - 20, x1 - 30, mid + 20)) == 0.0
    # 有深度：右半背景全部算遠景 → 塗墨
    regions.set_generator(lambda img: Image.new("L", img.size, 0), kind="depth")
    canvas, warnings = compose.compose_page(project, 1, page, pages_data, picks)
    assert not any("深度" in w for w in warnings)
    assert _ink_ratio(canvas, (x1 - 80, mid - 20, x1 - 30, mid + 20)) == 1.0


def test_crop_cover_labels_keeps_label_values():
    lab = Image.new("L", (90, 60), 0)
    ImageDraw.Draw(lab).rectangle((0, 0, 44, 59), fill=3)
    out = compose.crop_cover_labels(lab, (37, 53), (0.3, 0.5), 1.3)
    assert set(out.getdata()) <= {0, 3}


# ---------------------------------------------------------------------------------------- 模型前後處理

def test_depth_estimator_shapes_and_normalization(tmp_path):
    onnx = pytest.importorskip("onnx")
    pytest.importorskip("onnxruntime")
    from onnx import TensorProto, helper
    from modules.t2c_extra import depth
    # 假模型：輸出＝三個通道平均，形狀 [1, H, W]（真的模型也是 [1, H, W]）
    node = helper.make_node("ReduceMean", ["pixel_values"], ["predicted_depth"], axes=[1], keepdims=0)
    graph = helper.make_graph(
        [node], "fake",
        [helper.make_tensor_value_info("pixel_values", TensorProto.FLOAT, [1, 3, "h", "w"])],
        [helper.make_tensor_value_info("predicted_depth", TensorProto.FLOAT, [1, "h", "w"])])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    path = tmp_path / "model.onnx"
    onnx.save(model, str(path))
    assert depth._input_size(1000, 700) == (518, 364)
    assert all(v % 14 == 0 for v in depth._input_size(333, 1200))
    img = Image.new("RGB", (300, 200), (20, 20, 20))
    ImageDraw.Draw(img).rectangle((0, 100, 299, 199), fill=(240, 240, 240))
    out = depth.DepthEstimator(path).depth(img)
    assert out.mode == "L" and out.size == (300, 200)
    assert out.getpixel((150, 20)) < 20 and out.getpixel((150, 180)) > 235  # 正規化到 0..255
    with pytest.raises(depth.DepthError):
        depth.DepthEstimator(tmp_path / "missing.onnx")


def test_parts_split_by_color():
    pytest.importorskip("cv2")
    from modules.t2c_extra import parts
    img = Image.new("RGB", (160, 240), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle((40, 20, 119, 69), fill=(40, 35, 50))                         # 黑髮
    d.rectangle((40, 70, 119, 129), fill=(250, 205, 175))                     # 臉／皮膚
    d.rectangle((40, 130, 119, 229), fill=(60, 90, 170))                      # 藍衣服
    person = Image.new("L", img.size, 0)
    ImageDraw.Draw(person).rectangle((40, 20, 119, 229), fill=255)
    lab = parts.split(img, person)
    assert lab.getpixel((80, 40)) == parts.HAIR
    assert lab.getpixel((80, 100)) == parts.SKIN
    assert lab.getpixel((80, 180)) == parts.CLOTHES
    assert lab.getpixel((10, 10)) == 0
    # 有臉框：用臉頰取膚色，臉上方找頭髮
    lab2 = parts.split(img, person, faces=[[40 / 160, 70 / 240, 120 / 160, 130 / 240]])
    assert lab2.getpixel((80, 40)) == parts.HAIR and lab2.getpixel((80, 100)) == parts.SKIN


# ---------------------------------------------------------------------------------------- 單圖處理頁

def _data_url(img, fmt="PNG"):
    buf = BytesIO()
    img.save(buf, format=fmt)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _decode(url):
    return Image.open(BytesIO(base64.b64decode(url.split(",", 1)[1])))


def test_finish_lab_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app as cs_app
    from server.t2c_server import finish_lab_api as lab
    import modules.t2c.regions as live_regions                                        # 伺服器那邊用的模組

    monkeypatch.setattr(lab, "LAB", tmp_path / "lab")
    monkeypatch.setattr(lab, "UPLOADS", tmp_path / "lab" / "uploads")
    monkeypatch.setattr(lab, "INDEX", tmp_path / "lab" / "index.json")
    saved = dict(live_regions._GENERATORS)
    live_regions.set_generator(lambda img: _person_left(img.size), kind="person")
    live_regions.set_generator(None, "沒有深度模型", kind="depth")
    try:
        client = TestClient(cs_app.app, base_url="http://127.0.0.1")
        headers = {"X-FE-Token": cs_app.fe.token}
        r = client.post("/api/finish_lab/upload", json={"name": "test.png", "data": _data_url(_gray((400, 300)))}, headers=headers)
        assert r.status_code == 200, r.text
        image_id = r.json()["image"]["id"]
        assert client.get("/api/finish_lab/images", headers=headers).json()["images"][0]["name"] == "test.png"
        assert client.get("/api/finish_lab/thumb?id=" + image_id, headers=headers).headers["content-type"] == "image/jpeg"

        fin = {"mode": "screentone", "line_strength": 0,
               "regions": {"enabled": True, "person": {"tone": "same"}, "background": {"tone": "lines"}}}
        body = {"id": image_id, "finish": fin, "width": 300, "aspect": "1:1"}
        r = client.post("/api/finish_lab/preview", json=dict(body, view="result"), headers=headers)
        assert r.status_code == 200, r.text
        out = _decode(r.json()["image"])
        assert out.size == (300, 300) and r.json()["warnings"] == []
        assert _ink_ratio(out, (10, 100, 80, 200)) > 0.2 and _ink_ratio(out, (230, 100, 290, 200)) == 0.0
        r = client.post("/api/finish_lab/preview", json=dict(body, view="depth"), headers=headers)
        assert r.json()["image"] == "" and "深度" in r.json()["warnings"][0]
        r = client.post("/api/finish_lab/preview", json=dict(body, view="person"), headers=headers)
        assert _decode(r.json()["image"]).size == (300, 300)
        assert client.post("/api/finish_lab/preview", json=dict(body, aspect="x"), headers=headers).status_code == 400

        r = client.get("/api/finish_lab/mask?id=%s&kind=person" % image_id, headers=headers)
        assert r.status_code == 200 and Image.open(BytesIO(r.content)).size == (400, 300)
        r = client.post("/api/finish_lab/mask", json={"id": image_id, "kind": "person",
                                                      "data": _data_url(Image.new("L", (200, 150), 0))}, headers=headers)
        assert r.status_code == 200, r.text
        r = client.post("/api/finish_lab/preview", json=dict(body, view="result"), headers=headers)
        assert _ink_ratio(_decode(r.json()["image"]), (10, 100, 80, 200)) == 0.0  # 修過的遮罩：沒有人物
        assert client.post("/api/finish_lab/masks/reset", json={"id": image_id}, headers=headers).json()["removed"] == 1
        assert client.delete("/api/finish_lab/image?id=" + image_id, headers=headers).status_code == 200
        assert client.get("/api/finish_lab/images", headers=headers).json()["images"] == []
        assert client.post("/api/finish_lab/upload", json={"data": "bm90IGFuIGltYWdl"}, headers=headers).status_code == 400
    finally:
        for kind, fn in saved.items():
            live_regions.set_generator(fn, kind=kind)


def test_finish_lab_workflow_export(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app as cs_app
    from server.t2c_server import finish_lab_api as lab
    monkeypatch.setattr(lab, "LAB", tmp_path / "lab")
    monkeypatch.setattr(lab, "UPLOADS", tmp_path / "lab" / "uploads")
    monkeypatch.setattr(lab, "INDEX", tmp_path / "lab" / "index.json")
    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": cs_app.fe.token}
    r = client.post("/api/finish_lab/workflow", json={"finish": {"mode": "screentone", "regions": {"enabled": True}}}, headers=headers)
    assert r.status_code == 200, r.text
    wf = r.json()["workflow"]
    assert wf["version"] == 0.4 and any(n["type"] == "MangaPersonMask" for n in wf["nodes"])
