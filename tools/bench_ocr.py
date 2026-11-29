"""比較 manga-ocr 三種跑法的速度與結果：逐框（舊）、整批、整批＋KV cache。

用法：python tools/bench_ocr.py <作品ID> [--pages 10] [--works-dir works] [--models-dir models]
只讀取 works/<id>/pages/ 的原圖，不會寫入任何檔案。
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


def timed(fn):
    t0 = time.perf_counter()
    res = fn()
    return res, time.perf_counter() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work_id")
    ap.add_argument("--pages", type=int, default=10)
    ap.add_argument("--works-dir", default=str(ROOT / "works"))
    ap.add_argument("--models-dir", default=str(ROOT / "models"))
    args = ap.parse_args()
    mdir = Path(args.models_dir)

    meta = workspace.read_work(args.works_dir, args.work_id)
    pages = (meta.get("pages") or [])[: args.pages]
    all_crops = []
    for p in pages:
        img = workspace.page_image_path(args.works_dir, args.work_id, p["page"])
        det = vision_local.detect_comic_text(img, mdir, reading=meta.get("reading", "rtl"))
        all_crops.extend(crops_for(img, det["boxes"]))
    print("頁數 %d，對話框 %d 個" % (len(pages), len(all_crops)))
    if not all_crops:
        return

    vision_local.ocr_manga_crops(all_crops[:2], mdir, use_kv=False)  # 暖機：載入模型
    base, t_old = timed(lambda: [vision_local.ocr_manga_crops([c], mdir, use_kv=False)[0] for c in all_crops])
    batch, t_batch = timed(lambda: vision_local.ocr_manga_crops(all_crops, mdir, use_kv=False))
    rows = [("逐框（舊）", t_old, base), ("整批", t_batch, batch)]
    if vision_local._kv_decoder_session(mdir) is not None:
        vision_local.ocr_manga_crops(all_crops[:2], mdir, use_kv=True)
        kv, t_kv = timed(lambda: vision_local.ocr_manga_crops(all_crops, mdir, use_kv=True))
        rows.append(("整批＋KV cache", t_kv, kv))
    else:
        print("（沒有 models/%s，略過 KV cache 測試）" % vision_local.MODELS["manga_ocr_dec_kv"]["filename"])

    for name, t, texts in rows:
        same = sum(1 for a, b in zip(base, texts) if a == b)
        print("%-14s %7.2f 秒  每框 %6.1f ms  加速 %4.2fx  與舊版相同 %d/%d" % (
            name, t, t * 1000 / len(all_crops), t_old / t if t else 0, same, len(base)))
    diffs = [(a, b) for a, b in zip(base, rows[-1][2]) if a != b][:5]
    for a, b in diffs:
        print("  差異：%s ｜ %s" % (a, b))


if __name__ == "__main__":
    main()
