"""比較 manga-ocr 原版（fp32）與 int8 量化版的速度與辨識結果。

用法：python tools/bench_ocr.py <作品ID> [--pages 10] [--works-dir works] [--models-dir models] [--download]
--download 會先下載 int8 版（約 117 MB，來自 onnx-community/manga-ocr-base-ONNX，Apache-2.0）。
只讀取原圖，不會改任何作品檔。
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from c2t import vision_local, workspace  # noqa: E402


def crops_for(image_path, boxes):
    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
    w, h = rgb.size
    out = []
    for y0, x0, y1, x1 in boxes:
        px0 = max(0, int(round((x0 - 8) * w / 1000.0)))
        py0 = max(0, int(round((y0 - 8) * h / 1000.0)))
        px1 = min(w, int(round((x1 + 8) * w / 1000.0)))
        py1 = min(h, int(round((y1 + 8) * h / 1000.0)))
        if px1 - px0 >= 8 and py1 - py0 >= 8:
            out.append(rgb.crop((px0, py0, px1, py1)))
    return out


def run(crops, mdir, variant):
    vision_local.ocr_manga_crop(crops[0], mdir, variant=variant)  # 暖機
    t0 = time.perf_counter()
    texts = [vision_local.ocr_manga_crop(c, mdir, variant=variant) for c in crops]
    return texts, time.perf_counter() - t0


def char_accuracy(ref, hyp):
    """以字元編輯距離算的相似度（1.0 = 完全相同）。"""
    if not ref and not hyp:
        return 1.0
    prev = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        cur = [i]
        for j, b in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a != b)))
        prev = cur
    return max(0.0, 1 - prev[-1] / max(len(ref), 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work_id")
    ap.add_argument("--pages", type=int, default=10)
    ap.add_argument("--works-dir", default=str(ROOT / "works"))
    ap.add_argument("--models-dir", default=str(ROOT / "models"))
    ap.add_argument("--download", action="store_true")
    args = ap.parse_args()
    mdir = Path(args.models_dir)

    import onnxruntime as ort
    print("ONNX Runtime %s：%s" % (ort.__version__, ort.get_available_providers()))
    if args.download:
        for key in vision_local.OCR_VARIANTS["int8"]:
            if not vision_local.ocr_variant_ready(mdir, "int8"):
                print("下載 %s …" % vision_local.MODELS[key]["filename"])
                vision_local.download_model(key, mdir)

    meta = workspace.read_work(args.works_dir, args.work_id)
    crops = []
    for p in (meta.get("pages") or [])[: args.pages]:
        img = workspace.page_image_path(args.works_dir, args.work_id, p["page"])
        det = vision_local.detect_comic_text(img, mdir, reading=meta.get("reading", "rtl"))
        crops.extend(crops_for(img, det["boxes"]))
    print("頁數 %d，對話框 %d 個" % (min(args.pages, len(meta.get("pages") or [])), len(crops)))
    if not crops:
        return

    base, t_base = run(crops, mdir, "fp32")
    print("fp32（原版）  %7.2f 秒  每框 %6.1f ms" % (t_base, t_base * 1000 / len(crops)))
    if not vision_local.ocr_variant_ready(mdir, "int8"):
        print("（沒有 int8 模型，加 --download 先下載）")
        return
    q, t_q = run(crops, mdir, "int8")
    same = sum(1 for a, b in zip(base, q) if a == b)
    acc = sum(char_accuracy(a, b) for a, b in zip(base, q)) / len(base)
    print("int8（量化）  %7.2f 秒  每框 %6.1f ms  加速 %4.2fx  與原版完全相同 %d/%d  字元相似度 %.1f%%" % (
        t_q, t_q * 1000 / len(crops), t_base / t_q if t_q else 0, same, len(base), acc * 100))
    for a, b in [(a, b) for a, b in zip(base, q) if a != b][:10]:
        print("  差異：%s ｜ %s" % (a, b))


if __name__ == "__main__":
    main()
