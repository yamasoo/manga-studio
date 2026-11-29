"""角色圖鑑分組品質評估：拿作品裡已經填好的說話者當答案，比較不同特徵與分組方式。

用法（主程式的 Python 即可，不需要 PyTorch）：
    python tools/cast_eval.py works/<作品> [--pages 1-30] [--topk 8]

做法：每組用「組內最常對到的說話者」命名（等於最理想的人工命名，所以數字偏樂觀），
再自動填說話者、跟原本的說話者比對。只在記憶體裡算，不會寫任何檔案。
"""
import argparse
import copy
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from c2t import cast, typeset  # noqa: E402

SKIP_KINDS = ("mask", "sfx", "sign", "narration")


def load_docs(root, pages):
    docs = {}
    for pno in pages:
        p = Path(root) / "ocr" / ("p%03d.json" % pno)
        if p.is_file():
            docs[pno] = json.loads(p.read_text(encoding="utf-8"))
    return docs


def lines(doc):
    return [it for _pi, _ii, it in typeset.iter_items(doc) if it.get("kind") not in SKIP_KINDS]


def face_truth(docs, data):
    """每張臉的答案：把臉的 key 當名字填進去，看它被配到哪些已知說話者的台詞。"""
    votes = {}
    for pno, doc in docs.items():
        det = data["pages"].get(str(pno))
        if not det:
            continue
        n = len(det.get("characters") or [])
        ident = {"%d:%d" % (pno, ci): ("%d:%d" % (pno, ci), 1.0, False) for ci in range(n)}
        d2 = copy.deepcopy(doc)
        truth = [it.get("speaker") or "" for it in lines(doc)]
        for it in lines(d2):
            it["speaker"] = ""
        cast.apply_to_page(d2, det, pno, ident, overwrite=True)
        for it, ans in zip(lines(d2), truth):
            if it.get("speaker") and ans:
                votes.setdefault(it["speaker"], Counter())[ans] += 1
    return {k: c.most_common(1)[0][0] for k, c in votes.items()}


def evaluate(root, data, docs, keys, mat, labels, thr, topk):
    truth = face_truth(docs, data)
    groups = cast.build_groups(keys, mat, labels, {}, thr)
    big = sorted(groups, key=lambda g: -len(g["keys"]))
    purity_hit = purity_all = 0
    user = {}
    for gi, g in enumerate(big):
        ans = [truth[k] for k in g["keys"] if k in truth]
        if ans:
            top, cnt = Counter(ans).most_common(1)[0]
            purity_hit += cnt
            purity_all += len(ans)
            if gi < topk:
                for k in g["keys"]:
                    user[k] = top
    groups = cast.build_groups(keys, mat, labels, user, thr)
    names = cast.assign_names(keys, mat, groups, thr)
    total = known = filled = correct = review = 0
    for pno, doc in docs.items():
        det = data["pages"].get(str(pno))
        truth_lines = [it.get("speaker") or "" for it in lines(doc)]
        total += len(truth_lines)
        known += sum(1 for t in truth_lines if t)
        if not det:
            continue
        d2 = copy.deepcopy(doc)
        for it in lines(d2):
            it["speaker"] = ""
            it.pop("speaker_review", None)
        cast.apply_to_page(d2, det, pno, names, overwrite=True)
        for it, ans in zip(lines(d2), truth_lines):
            if not it.get("speaker"):
                continue
            filled += 1
            review += bool(it.get("speaker_review"))
            if ans:
                correct += it["speaker"] == ans
    sizes = sorted((len(g["keys"]) for g in groups), reverse=True)
    majority = Counter(t for d in docs.values() for t in (it.get("speaker") for it in lines(d)) if t)
    return {
        "groups": len(groups), "largest": sizes[0] if sizes else 0, "top8": sizes[:8],
        "purity": purity_hit / purity_all if purity_all else 0,
        "coverage": filled / total if total else 0,
        "accuracy": correct / known if known else 0,
        "review": review / filled if filled else 0,
        "baseline": (majority.most_common(1)[0][1] / known) if known and majority else 0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work_root")
    ap.add_argument("--pages", default="")
    ap.add_argument("--topk", type=int, default=8)
    args = ap.parse_args()
    root = Path(args.work_root)
    data = cast.load_detections(root)
    pages = sorted(int(p) for p in data["pages"])
    if args.pages:
        lo, hi = [int(v) for v in args.pages.split("-")]
        pages = [p for p in pages if lo <= p <= hi]
        data = {"pages": {str(p): data["pages"][str(p)] for p in pages}}
    docs = load_docs(root, pages)
    rows = []
    for kind in ("full", "head", "both"):
        keys, mat = cast.load_embeddings(root, data, kind)
        if not keys or (kind != "full" and not (cast.magi_dir(root) / ("head_p%03d.npy" % pages[0])).is_file()):
            continue
        cl = cast.cannot_link(keys, data)
        for method, cannot in (("leader", None), ("average", None), ("average+同頁", cl)):
            for st in ("strict", "normal", "loose"):
                thr = cast.STRICTNESS[st] if method == "leader" else cast.threshold_for(mat, st)
                labels = cast.cluster(mat, thr, cannot, "leader" if method == "leader" else "average")
                r = evaluate(root, data, docs, keys, mat, labels, thr, args.topk)
                rows.append((kind, method, st, round(thr, 3), r))
    if not rows:
        print("沒有可評估的偵測結果")
        return
    print("全部猜最多的人（基準線）正確率：%.0f%%" % (rows[0][4]["baseline"] * 100))
    print("| 特徵 | 分組方式 | 嚴格度 | 門檻 | 組數 | 最大組 | 純度 | 覆蓋率 | 正確率 | 待確認 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for kind, method, st, thr, r in rows:
        print("| %s | %s | %s | %.3f | %d | %d | %.0f%% | %.0f%% | %.0f%% | %.0f%% |" % (
            kind, method, st, thr, r["groups"], r["largest"], r["purity"] * 100,
            r["coverage"] * 100, r["accuracy"] * 100, r["review"] * 100))


if __name__ == "__main__":
    main()
