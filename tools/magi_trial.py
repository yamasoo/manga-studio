"""Magi v2 說話者辨識試跑：對一段頁面跑 Magi，把它判斷的說話者對到我們的 OCR 文字框，輸出比對報告。

預設只寫報告（magi_trial_<作品ID>.json ＋ 終端機摘要），不改任何 OCR 檔；加 --apply 才會把
說話者填進「目前說話者是空的」文字框。

需要 PyTorch＋transformers，而且會執行 Hugging Face 上 ragavsachdeva/magiv2 附帶的程式碼
（trust_remote_code）。請在獨立環境執行，不要裝進 manga-studio 的 .venv：

    python -m venv .venv-magi
    .venv-magi\\Scripts\\pip install torch --index-url https://download.pytorch.org/whl/cu124   （無 NVIDIA 顯卡改用 /whl/cpu）
    .venv-magi\\Scripts\\pip install transformers pillow numpy einops timm shapely pulp scipy
    .venv-magi\\Scripts\\python tools\\magi_trial.py <作品ID> --pages 1-20 --bank 角色圖鑑資料夾

角色圖鑑資料夾：每個角色一個子資料夾，資料夾名就是角色名，裡面放 1–5 張該角色的臉或半身截圖，例如
    角色圖鑑\\小春\\1.png、角色圖鑑\\阿明\\a.jpg
沒有圖鑑也能跑，但說話者幾乎都會是「不確定」。

Magi 授權：模型作者只允許個人、研究、非商業用途使用。
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from c2t import speaker_match, typeset, workspace  # noqa: E402

IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def parse_pages(spec, all_pages):
    if not spec:
        return list(all_pages)
    wanted = set()
    for part in spec.replace("，", ",").split(","):
        part = part.strip()
        if "-" in part:
            a, _, b = part.partition("-")
            wanted.update(range(int(a), int(b) + 1))
        elif part:
            wanted.add(int(part))
    return [p for p in all_pages if p in wanted]


def load_gray_rgb(path):
    with Image.open(path) as im:
        return np.array(im.convert("L").convert("RGB"))


def load_bank(bank_dir):
    images, names = [], []
    if not bank_dir:
        return {"images": images, "names": names}
    for sub in sorted(Path(bank_dir).iterdir()):
        if not sub.is_dir():
            continue
        for f in sorted(sub.iterdir()):
            if f.suffix.lower() in IMG_EXT:
                images.append(load_gray_rgb(f))
                names.append(sub.name)
    return {"images": images, "names": names}


def pick(d, *keys):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def magi_speakers_for_page(res):
    """從 Magi 單頁結果取出 (文字框 xyxy 清單, 每個文字框的說話者名稱)。"""
    texts = pick(res, "texts", "text_bboxes") or []
    names = pick(res, "character_names") or []
    assoc = pick(res, "text_character_associations") or []
    speakers = [None] * len(texts)
    for pair in assoc:
        try:
            ti, ci = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 0 <= ti < len(speakers) and 0 <= ci < len(names):
            name = str(names[ci])
            speakers[ti] = None if name.lower() in ("unsure", "other", "") else name
    boxes = [tuple(float(v) for v in b[:4]) for b in texts]
    return boxes, speakers


def main():
    ap = argparse.ArgumentParser(description="Magi v2 說話者辨識試跑")
    ap.add_argument("work_id")
    ap.add_argument("--pages", default="1-20", help="頁碼範圍，例如 1-20,25；留空＝全書")
    ap.add_argument("--bank", default="", help="角色圖鑑資料夾（每個角色一個子資料夾）")
    ap.add_argument("--works-dir", default=str(ROOT / "works"))
    ap.add_argument("--out", default="")
    ap.add_argument("--cpu", action="store_true", help="強制用 CPU（很慢）")
    ap.add_argument("--apply", action="store_true", help="把結果寫進說話者為空的文字框")
    args = ap.parse_args()

    import torch
    from transformers import AutoModel

    meta = workspace.read_work(args.works_dir, args.work_id)
    targets = parse_pages(args.pages, [int(p["page"]) for p in meta.get("pages") or []])
    if not targets:
        raise SystemExit("沒有符合的頁面")
    bank = load_bank(args.bank)
    print("頁數 %d，角色圖鑑 %d 張（%d 個角色）" % (len(targets), len(bank["images"]), len(set(bank["names"]))))

    device = "cuda" if torch.cuda.is_available() and not args.cpu else "cpu"
    t0 = time.perf_counter()
    model = AutoModel.from_pretrained("ragavsachdeva/magiv2", trust_remote_code=True).to(device).eval()
    print("模型載入 %.1f 秒（%s）" % (time.perf_counter() - t0, device))

    paths = [workspace.page_image_path(args.works_dir, args.work_id, p) for p in targets]
    pages_np = [load_gray_rgb(p) for p in paths]
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    t1 = time.perf_counter()
    with torch.no_grad():
        results = model.do_chapter_wide_prediction(pages_np, bank, use_tqdm=True, do_ocr=False)
    infer_s = time.perf_counter() - t1
    peak = torch.cuda.max_memory_allocated() / 1048576 if device == "cuda" else 0

    report, total, matched, named = [], 0, 0, 0
    for pno, img, res in zip(targets, pages_np, results):
        doc = workspace.read_page_ocr(args.works_dir, args.work_id, pno)
        items = [it for _pi, _ii, it in typeset.iter_items(doc)]
        boxes, speakers = magi_speakers_for_page(res)
        h, w = img.shape[:2]
        got = speaker_match.match_speakers(items, (w, h), boxes, speakers)
        rows = []
        changed = False
        for it, g in zip(items, got):
            if it.get("kind") == "mask":
                continue
            total += 1
            matched += 1 if g["score"] > 0 else 0
            named += 1 if g["speaker"] else 0
            rows.append({
                "original": it.get("original", ""), "translation": it.get("translation", ""),
                "current": it.get("speaker", ""), "magi": g["speaker"], "score": g["score"],
            })
            if args.apply and g["speaker"] and not it.get("speaker"):
                it["speaker"] = g["speaker"]
                changed = True
        if changed:
            workspace.save_page_ocr(args.works_dir, args.work_id, pno, doc)
        report.append({"page": pno, "magi_text_boxes": len(boxes), "items": rows})

    summary = {
        "pages": len(targets), "device": device, "inference_seconds": round(infer_s, 1),
        "seconds_per_page": round(infer_s / len(targets), 2), "peak_vram_mb": round(peak),
        "our_text_items": total, "matched_to_magi_box": matched, "with_speaker_name": named,
        "applied": bool(args.apply),
    }
    out = Path(args.out or ("magi_trial_%s.json" % args.work_id))
    out.write_text(json.dumps({"summary": summary, "pages": report}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("報告：%s" % out.resolve())


if __name__ == "__main__":
    main()
