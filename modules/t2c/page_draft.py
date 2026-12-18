"""整頁快速試稿（實驗性、選配）：把一頁的所有格編成「一份」整頁 MOSS Layout JSON，只花一次 ComfyUI 推論
預覽整頁的格數節奏、視線動線與黑白灰分佈。**不取代**逐格高解析出圖（那條才是成品主線）。

做法：用 compile_chapter 編出這一頁每一格的 job，每格先放一個「格子底」object（整格描述），格內的角色與物件
把格內 bbox（以該格生圖畫布為準、原點在中心）換算成整頁畫布的 bbox。試稿只用來看構圖，結果存在
build/draft/chNNN/pNNN_draft_s<seed>.png，不進 renders/、不參與選圖與組版。
"""
import json

from . import comfy, compile as t2c_compile, layout

DRAFT_MEGAPIXELS = 1.2


class DraftError(Exception):
    """給人看的錯誤訊息。"""


def _to_page_bbox(bbox, job, page_cfg, width, height):
    """格內 bbox（yxyx、像素、原點在中心、以 job 的生圖畫布為準）→ 整頁畫布的 bbox。"""
    pw, ph = layout.page_size(page_cfg)
    px0, py0, px1, py1 = job["rect_px"]
    y0, x0, y1, x1 = bbox
    jw, jh = job["width"], job["height"]

    def to_page(x, y):
        fx, fy = (x + jw / 2.0) / jw, (y + jh / 2.0) / jh          # 在這一格內的比例
        gx = (px0 + fx * (px1 - px0)) / pw                         # 在整頁上的比例
        gy = (py0 + fy * (py1 - py0)) / ph
        return gx * width - width / 2.0, gy * height - height / 2.0

    ax, ay = to_page(x0, y0)
    bx, by = to_page(x1, y1)
    return [int(round(ay)), int(round(ax)), int(round(by)), int(round(bx))]


def build(project, storyboard, page_no, megapixels=DRAFT_MEGAPIXELS):
    """回傳 {"width", "height", "doc", "prompt", "panels", "validation"}。"""
    try:
        jobs = t2c_compile.compile_chapter(project, storyboard, only_page=page_no)
    except t2c_compile.CompileError as error:
        raise DraftError(str(error))
    if not jobs:
        raise DraftError("分鏡裡沒有第 %s 頁" % page_no)
    pages_data = project.pages()
    page_cfg = pages_data["page"]
    pw, ph = layout.page_size(page_cfg)
    width, height = layout.gen_size(pw / float(ph), megapixels)
    items, order = [], []
    for job in sorted(jobs, key=lambda j: j["slot"]):
        rect = job["rect_px"]
        frame_box = [(rect[0]) / pw, (rect[1]) / ph, (rect[2]) / pw, (rect[3]) / ph]
        caption = " ".join(job["layout"]["summary"]["caption"].split())
        items.append({"label": "object", "caption": "Panel %d. %s" % (job["slot"], caption),
                      "bbox": layout.to_moss_bbox(frame_box, width, height)})
        for item in job["layout"]["items"]:
            if item.get("label") == "text" or "Background of the whole panel" in item.get("caption", ""):
                continue                                          # 試稿不畫字；背景已在格子底的描述裡
            moved = dict(item, bbox=_to_page_bbox(item["bbox"], job, page_cfg, width, height))
            items.append(moved)
        order.append(job["id"])
    first = jobs[0]["layout"]["summary"]
    doc = {"summary": {"meta": list(first.get("meta") or []) + ["full manga page"],
                       "caption": "A full manga page with %d panels separated by white gutters, read right to left and top to bottom. "
                                  "Each panel keeps its own subject and framing. Rough composition draft." % len(jobs)},
           "items": items, "bbox_coord_space": layout.MOSS_COORD_SPACE, "bbox_format": layout.MOSS_BBOX_FORMAT}
    validation = t2c_compile.validate_moss_doc(doc, width, height)
    return {"width": width, "height": height, "doc": doc, "prompt": json.dumps(doc, ensure_ascii=False),
            "panels": order, "validation": validation}


def draft_name(chapter_name, page_no, seed):
    return "p%03d_draft_s%d.png" % (int(page_no), int(seed))


def render(project, chapter_name, storyboard, page_no, cfg, seed=None, profile=None, should_stop=lambda: False):
    """整頁試稿出圖，回傳存檔路徑。只支援 MOSS 格式的 profile（其他格式讀不懂 Layout JSON）。"""
    built = build(project, storyboard, page_no)
    errors = t2c_compile.moss_errors(built["validation"])
    if errors:
        raise DraftError("整頁 Layout JSON 預檢沒過：%s" % "；".join("%s：%s" % (e["path"], e["message"]) for e in errors[:4]))
    try:
        prof = comfy.resolve_profile(cfg, name=profile, project_config=project.config)
        if prof.get("format") != "moss":
            raise DraftError("整頁試稿要用 MOSS-Image 的 profile（目前是 %s）" % prof["kind"])
        chosen, preset, _default = comfy.resolve_preset(prof, None)
        seed = int(seed) if seed is not None else t2c_compile._seed("p%03d_draft" % int(page_no), 0, 0)
        wf = comfy.load_workflow(prof["workflow"])
        negative = prof.get("negative") or ""
        prepared, out_id = comfy.prepare(wf, built["prompt"], negative, seed, built["width"], built["height"], models=prof.get("models"),
                                         prefix="text2comics/draft", preset=preset, loras=prof.get("loras"), profile_name=prof["name"],
                                         params=prof.get("params"))
        data = comfy.run(prof["base_url"], prepared, out_id, should_stop=should_stop)
    except comfy.ComfyError as error:
        raise DraftError(str(error))
    folder = project.out_dir("build", "draft", chapter_name)
    path = folder / draft_name(chapter_name, page_no, seed)
    path.write_bytes(data)
    return path
