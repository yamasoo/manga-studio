"""Magi v2 說話者辨識（實驗功能，CPU）：偵測角色、判斷每個對話框是誰說的、全書角色分群。

Magi v2（ragavsachdeva/magiv2）需要 torch／transformers，主程式的 ONNX 環境不裝這些，
所以模型在另一個 Python 環境以子程序執行（c2t/magi_worker.py），本模組只負責：
- 模型檔下載與狀態（models/magiv2/，或沿用 Hugging Face 快取裡已有的同版本快照）
- 找出可用的 Python（設定 magi.python → models/magi-venv → 目前的 Python）並檢查套件
- 啟動工作者、收結果、寫 works/<id>/magi/pNNN.json＋pNNN.npy（角色嵌入）
- 全書角色分群（同頁 Magi 認定同一人必同群；同頁不同人不可同群）
- 把 Magi 的文字框對回 OCR 台詞，提供說話者建議與一鍵套用
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = "ragavsachdeva/magiv2"
REVISION = "fbc890fec52977142e8ee00bfe26e9458b65517c"
FILES = [
    ("config.json", 1),
    ("configuration_magiv2.py", 1),
    ("modelling_magiv2.py", 1),
    ("processing_magiv2.py", 1),
    ("utils.py", 1),
    ("pytorch_model.bin", 1968),
]
WEIGHTS = "pytorch_model.bin"
WEIGHTS_MIN_BYTES = 1500 * 1024 * 1024
DIRNAME = "magiv2"
VENV_DIRNAME = "magi-venv"
# 實測可用的版本；torch 用官方 CPU 版本的套件來源
REQUIREMENTS = ["transformers==4.57.6", "timm==1.0.31", "einops", "shapely", "pulp", "scipy", "numpy", "pillow"]
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
RUNTIME_MODULES = ("torch", "transformers", "timm", "einops", "shapely", "pulp", "scipy", "numpy", "PIL")
DEFAULT_SIMILARITY = 0.72  # 角色嵌入（L2 正規化後）餘弦相似度門檻，約等於 Magi 原本的 eta=0.75
SPEAKING_KINDS = ("speech", "thought")
WORKER = Path(__file__).resolve().with_name("magi_worker.py")

_RUNTIME_CACHE = {}


class MagiError(Exception):
    pass


# ---- 模型檔 -----------------------------------------------------------------------------

def file_url(name):
    return "https://huggingface.co/%s/resolve/%s/%s" % (REPO, REVISION, name)


def local_model_dir(models_dir):
    return Path(models_dir) / DIRNAME


def _complete(d):
    d = Path(d)
    if not d.is_dir():
        return False
    for name, _mb in FILES:
        p = d / name
        if not p.is_file():
            return False
    return (d / WEIGHTS).stat().st_size >= WEIGHTS_MIN_BYTES


def _hf_cache_dirs():
    out = []
    if os.environ.get("HF_HUB_CACHE"):
        out.append(Path(os.environ["HF_HUB_CACHE"]))
    if os.environ.get("HF_HOME"):
        out.append(Path(os.environ["HF_HOME"]) / "hub")
    out.append(Path.home() / ".cache" / "huggingface" / "hub")
    return out


def hf_cache_snapshot():
    """Hugging Face 快取裡同版本的 Magi v2 快照（之前用 from_pretrained 下載過就會有）。"""
    for base in _hf_cache_dirs():
        snap = base / ("models--" + REPO.replace("/", "--")) / "snapshots" / REVISION
        if _complete(snap):
            return snap
    return None


def find_model_dir(models_dir):
    d = local_model_dir(models_dir)
    if _complete(d):
        return d, "models"
    snap = hf_cache_snapshot()
    if snap:
        return snap, "hf_cache"
    return None, ""


def download_model(models_dir, *, on_progress=None, should_stop=None, say=None):
    """把固定版本的 Magi v2 檔案下載到 models/magiv2/（已存在且大小合理的檔案略過）。"""
    from . import vision_local

    d = local_model_dir(models_dir)
    for name, mb in FILES:
        dst = d / name
        if dst.is_file() and (name != WEIGHTS or dst.stat().st_size >= WEIGHTS_MIN_BYTES):
            if say:
                say("已存在 %s，略過" % name)
            continue
        if say:
            say("下載 %s（約 %d MB）…" % (name, mb))

        def _prog(done, total, _name=name):
            if on_progress:
                on_progress(_name, done, total)

        try:
            vision_local.download_url(file_url(name), dst, on_progress=_prog, should_stop=should_stop)
        except vision_local.VisionLocalError as err:
            raise MagiError(str(err))
    if not _complete(d):
        raise MagiError("Magi v2 模型檔不完整，請重新下載")
    return d


# ---- Python 環境 ------------------------------------------------------------------------

def venv_dir(models_dir):
    return Path(models_dir) / VENV_DIRNAME


def venv_python(models_dir):
    d = venv_dir(models_dir)
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def candidate_pythons(cfg, models_dir):
    """依序：設定頁填的 magi.python → models/magi-venv → 執行本工具的 Python。"""
    out = []
    custom = str(((cfg or {}).get("magi") or {}).get("python") or "").strip()
    if custom:
        out.append(("config", Path(custom)))
    vp = venv_python(models_dir)
    if vp.is_file():
        out.append(("venv", vp))
    out.append(("current", Path(sys.executable)))
    return out


def check_runtime(python, *, refresh=False, timeout=180):
    """在指定 Python 裡 import Magi 需要的套件，回報版本（結果依路徑＋修改時間快取）。"""
    python = Path(python)
    if not python.is_file():
        return {"ok": False, "python": str(python), "message": "找不到這個 Python 執行檔"}
    key = (str(python), python.stat().st_mtime)
    if not refresh and key in _RUNTIME_CACHE:
        return _RUNTIME_CACHE[key]
    code = (
        "import importlib, json\n"
        "out = {}\n"
        "for m in %r:\n"
        "    try:\n"
        "        mod = importlib.import_module(m)\n"
        "        out[m] = getattr(mod, '__version__', 'ok')\n"
        "    except Exception as e:\n"
        "        out[m] = None\n"
        "print(json.dumps(out))\n"
    ) % (RUNTIME_MODULES,)
    try:
        proc = subprocess.run([str(python), "-c", code], capture_output=True, text=True, timeout=timeout,
                              creationflags=_no_window())
        line = (proc.stdout or "").strip().splitlines()[-1:] or ["{}"]
        versions = json.loads(line[0])
    except (subprocess.SubprocessError, OSError, ValueError) as err:
        res = {"ok": False, "python": str(python), "message": "無法執行：%s" % err}
        _RUNTIME_CACHE[key] = res
        return res
    missing = [m for m in RUNTIME_MODULES if not versions.get(m)]
    res = {
        "ok": not missing,
        "python": str(python),
        "versions": {k: v for k, v in versions.items() if v},
        "missing": missing,
        "message": "" if not missing else "缺少套件：%s" % "、".join("pillow" if m == "PIL" else m for m in missing),
    }
    _RUNTIME_CACHE[key] = res
    return res


def resolve_python(cfg, models_dir, *, refresh=False):
    """回傳第一個裝齊套件的 Python 的檢查結果；都不行就回傳第一個候選的結果。"""
    first = None
    for source, py in candidate_pythons(cfg, models_dir):
        res = dict(check_runtime(py, refresh=refresh), source=source)
        if res["ok"]:
            return res
        if first is None:
            first = res
        if source == "config":
            return res  # 使用者指定了就照用，不要偷偷換別的
    return first


def status(cfg, models_dir, *, refresh=False):
    mdir, source = find_model_dir(models_dir)
    rt = resolve_python(cfg, models_dir, refresh=refresh)
    return {
        "model_ready": mdir is not None,
        "model_dir": str(mdir) if mdir else str(local_model_dir(models_dir)),
        "model_source": source,
        "expected_mb": sum(mb for _n, mb in FILES),
        "runtime": rt,
        "venv_dir": str(venv_dir(models_dir)),
        "venv_exists": venv_python(models_dir).is_file(),
        "ready": mdir is not None and bool(rt and rt.get("ok")),
        "similarity": DEFAULT_SIMILARITY,
    }


def _no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def setup_commands(models_dir):
    """建立 models/magi-venv 並安裝 CPU 版 torch 與 Magi 需要的套件。"""
    vp = str(venv_python(models_dir))
    cmds = []
    if not venv_python(models_dir).is_file():
        cmds.append([sys.executable, "-m", "venv", str(venv_dir(models_dir))])
    cmds.append([vp, "-m", "pip", "install", "--upgrade", "pip"])
    cmds.append([vp, "-m", "pip", "install", "torch", "--index-url", TORCH_INDEX])
    cmds.append([vp, "-m", "pip", "install", *REQUIREMENTS])
    return cmds


def run_command(cmd, *, on_line=None, should_stop=None):
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", creationflags=_no_window())
    try:
        for line in proc.stdout:
            if should_stop and should_stop():
                proc.terminate()
                raise MagiError("已取消")
            if on_line:
                on_line(line.rstrip())
        code = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
    if code != 0:
        raise MagiError("指令失敗（代碼 %s）：%s" % (code, " ".join(cmd[1:4])))


# ---- 執行工作者 -------------------------------------------------------------------------

def run_worker(python, model_dir, pages, *, threads=0, log_path=None, job_path=None,
               on_event=None, should_stop=None):
    """pages = [{"page": n, "image": path}]；每收到一個事件就呼叫 on_event(dict)。"""
    if not pages:
        return
    if not job_path:
        raise MagiError("run_worker 需要 job_path")
    job_path = Path(job_path)
    job_path.parent.mkdir(parents=True, exist_ok=True)
    job_path.write_text(json.dumps({"model_dir": str(model_dir), "threads": int(threads or 0),
                                    "pages": [{"page": int(p["page"]), "image": str(p["image"])} for p in pages]},
                                   ensure_ascii=False), encoding="utf-8")
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONIOENCODING="utf-8",
               PYTHONUNBUFFERED="1")
    log_fh = open(log_path, "w", encoding="utf-8") if log_path else subprocess.DEVNULL
    try:
        proc = subprocess.Popen([str(python), str(WORKER), str(job_path)], stdout=subprocess.PIPE,
                                stderr=log_fh, text=True, encoding="utf-8", errors="replace", env=env,
                                creationflags=_no_window())
        error = None
        try:
            for line in proc.stdout:
                if should_stop and should_stop():
                    proc.terminate()
                    raise MagiError("已取消")
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("event") == "error":
                    error = ev.get("message") or "未知錯誤"
                elif on_event:
                    on_event(ev)
            code = proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
    finally:
        if log_path:
            log_fh.close()
    if error:
        raise MagiError("Magi 執行失敗：%s" % error)
    if code != 0:
        raise MagiError("Magi 子程序異常結束（代碼 %s），詳見 %s" % (code, log_path or "stderr"))


# ---- 結果存檔 ---------------------------------------------------------------------------

def magi_dir(work_root):
    return Path(work_root) / "magi"


def page_json_path(work_root, page_no):
    return magi_dir(work_root) / ("p%03d.json" % int(page_no))


def page_npy_path(work_root, page_no):
    return magi_dir(work_root) / ("p%03d.npy" % int(page_no))


def save_page(work_root, page_no, result, seconds=None):
    import numpy as np

    data = {k: v for k, v in result.items() if k != "embeddings"}
    data["page"] = int(page_no)
    if seconds is not None:
        data["seconds"] = seconds
    emb = np.asarray(result.get("embeddings") or [], dtype=np.float32).reshape(-1, 768) \
        if result.get("embeddings") else np.zeros((0, 768), dtype=np.float32)
    d = magi_dir(work_root)
    d.mkdir(parents=True, exist_ok=True)
    np.save(page_npy_path(work_root, page_no), emb)
    tmp = page_json_path(work_root, page_no).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(page_json_path(work_root, page_no))


def load_page(work_root, page_no):
    p = page_json_path(work_root, page_no)
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def load_all(work_root):
    """回傳 [(page_no, data, embeddings)]，依頁碼排序。"""
    import numpy as np

    out = []
    d = magi_dir(work_root)
    if not d.is_dir():
        return out
    for p in sorted(d.glob("p[0-9][0-9][0-9].json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        npy = p.with_suffix(".npy")
        emb = np.load(npy) if npy.is_file() else np.zeros((0, 768), dtype=np.float32)
        if emb.shape[0] != len(data.get("characters") or []):
            emb = np.zeros((0, 768), dtype=np.float32)
        out.append((int(data.get("page") or int(p.stem[1:])), data, emb))
    return out


# ---- 全書角色分群 -----------------------------------------------------------------------

def cluster_characters(pages, similarity=DEFAULT_SIMILARITY):
    """pages = [(page_no, data, embeddings)]。回傳 {(page_no, char_idx): group_id}（0 起算、依角色出現次數排序）。

    先用 Magi 每頁的 page_clusters 把同頁同一人併成一個節點，再做平均連結的凝聚式分群：
    兩群的平均嵌入（正規化）相似度 ≥ similarity 才合併，且同一頁出現在兩群裡的就不合併
    （同頁不同人必然是不同角色）。
    """
    import numpy as np

    nodes = []  # (page_no, [char_idx...], 平均嵌入)
    for pno, data, emb in pages:
        labels = data.get("page_clusters") or list(range(len(data.get("characters") or [])))
        if emb.shape[0] != len(labels):
            continue
        by_label = {}
        for ci, lab in enumerate(labels):
            by_label.setdefault(int(lab), []).append(ci)
        for members in by_label.values():
            nodes.append((pno, members, emb[members].sum(axis=0)))
    if not nodes:
        return {}
    page_ids = sorted({n[0] for n in nodes})
    pidx = {p: i for i, p in enumerate(page_ids)}
    n = len(nodes)
    sums = np.stack([nd[2] for nd in nodes]).astype(np.float64)
    counts = np.array([len(nd[1]) for nd in nodes], dtype=np.float64)
    pages_of = np.zeros((n, len(page_ids)), dtype=bool)
    for i, nd in enumerate(nodes):
        pages_of[i, pidx[nd[0]]] = True
    members = [[(nd[0], ci) for ci in nd[1]] for nd in nodes]
    alive = np.ones(n, dtype=bool)

    def _cent(i):
        v = sums[i] / max(counts[i], 1.0)
        return v / (np.linalg.norm(v) or 1.0)

    cents = np.stack([_cent(i) for i in range(n)])
    sim = cents @ cents.T
    conflict = (pages_of.astype(np.int32) @ pages_of.T.astype(np.int32)) > 0
    sim[conflict] = -np.inf
    np.fill_diagonal(sim, -np.inf)
    while True:
        flat = int(np.argmax(sim))
        i, j = divmod(flat, n)
        if not np.isfinite(sim[i, j]) or sim[i, j] < similarity:
            break
        # j 併入 i
        sums[i] += sums[j]
        counts[i] += counts[j]
        pages_of[i] |= pages_of[j]
        members[i].extend(members[j])
        members[j] = []
        alive[j] = False
        sim[j, :] = -np.inf
        sim[:, j] = -np.inf
        cents[i] = _cent(i)
        row = cents @ cents[i]
        clash = (pages_of.astype(np.int32) @ pages_of[i].astype(np.int32)) > 0
        row[clash | ~alive] = -np.inf
        row[i] = -np.inf
        sim[i, :] = row
        sim[:, i] = row
    groups = [members[i] for i in range(n) if alive[i] and members[i]]
    groups.sort(key=lambda g: (-len(g), min(g)))
    out = {}
    for gid, g in enumerate(groups):
        for key in g:
            out[key] = gid
    return out


def save_groups(work_root, groups, similarity):
    rows = [[p, c, g] for (p, c), g in sorted(groups.items())]
    path = magi_dir(work_root) / "characters.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"similarity": similarity, "assign": rows, "updated": int(time.time())},
                               ensure_ascii=False), encoding="utf-8")


def load_groups(work_root):
    path = magi_dir(work_root) / "characters.json"
    if not path.is_file():
        return {}, None
    data = json.loads(path.read_text(encoding="utf-8"))
    return {(int(p), int(c)): int(g) for p, c, g in data.get("assign") or []}, data.get("similarity")


def regroup(work_root, similarity=DEFAULT_SIMILARITY):
    groups = cluster_characters(load_all(work_root), similarity)
    save_groups(work_root, groups, similarity)
    return groups


# ---- 對回 OCR 台詞 ----------------------------------------------------------------------

def _overlap(a, b):
    """兩個 [ymin, xmin, ymax, xmax] 框的交集 / 較小框面積。"""
    iy = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    ix = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = iy * ix
    small = min(max(1, (a[2] - a[0]) * (a[3] - a[1])), max(1, (b[2] - b[0]) * (b[3] - b[1])))
    return inter / float(small)


def link_items(ocr_doc, magi_page, min_overlap=0.5):
    """回傳 [(panel_idx, item_idx, item, text_idx, char_idx 或 None)]：只列出對得到 Magi 文字框的台詞。"""
    texts = (magi_page or {}).get("texts") or []
    speaker_of = {int(t): int(c) for t, c in (magi_page or {}).get("text_character") or []}
    out = []
    for pi, panel in enumerate((ocr_doc or {}).get("panels") or []):
        if not isinstance(panel, dict):
            continue
        for ii, item in enumerate(panel.get("items") or []):
            if not isinstance(item, dict) or str(item.get("kind") or "speech") not in SPEAKING_KINDS:
                continue
            ob = item.get("bbox")
            if not (isinstance(ob, (list, tuple)) and len(ob) == 4):
                continue
            best, best_ov = None, min_overlap
            for ti, tb in enumerate(texts):
                ov = _overlap(ob, tb)
                if ov >= best_ov:
                    best, best_ov = ti, ov
            if best is not None:
                out.append((pi, ii, item, best, speaker_of.get(best)))
    return out


def summarize(pages_data, ocr_docs, groups):
    """全書角色表：每群的台詞數、出現頁、代表圖（最大的角色框）、建議名字（該群已填說話者的多數）。

    pages_data = {page_no: magi data}；ocr_docs = {page_no: ocr doc}。
    """
    info = {}
    for (pno, ci), gid in groups.items():
        g = info.setdefault(gid, {"id": gid, "appearances": 0, "pages": set(), "lines": 0, "named": {},
                                  "unnamed": 0, "best": None, "best_area": -1})
        g["appearances"] += 1
        g["pages"].add(pno)
        chars = (pages_data.get(pno) or {}).get("characters") or []
        box = chars[ci] if ci < len(chars) else None
        if box:
            area = (box[2] - box[0]) * (box[3] - box[1])
            if area > g["best_area"]:
                g["best_area"], g["best"] = area, {"page": pno, "box": box}
    linked_total, unlinked_total = 0, 0
    for pno, doc in ocr_docs.items():
        mp = pages_data.get(pno)
        if not mp:
            continue
        for _pi, _ii, item, _ti, ci in link_items(doc, mp):
            gid = groups.get((pno, ci)) if ci is not None else None
            if gid is None:
                unlinked_total += 1
                continue
            linked_total += 1
            g = info[gid]
            g["lines"] += 1
            name = str(item.get("speaker") or "").strip()
            if name:
                g["named"][name] = g["named"].get(name, 0) + 1
            else:
                g["unnamed"] += 1
    rows = []
    for gid in sorted(info):
        g = info[gid]
        named = sorted(g["named"].items(), key=lambda kv: (-kv[1], kv[0]))
        suggest = named[0][0] if named and named[0][1] * 2 >= sum(v for _k, v in named) else ""
        rows.append({
            "id": gid,
            "label": "角色%d" % (gid + 1),
            "appearances": g["appearances"],
            "pages": sorted(g["pages"]),
            "lines": g["lines"],
            "unnamed": g["unnamed"],
            "names": dict(named),
            "suggest": suggest,
            "thumb": g["best"],
        })
    rows.sort(key=lambda r: (-r["lines"], -r["appearances"], r["id"]))
    return {"characters": rows, "linked_lines": linked_total, "unlinked_lines": unlinked_total}


def apply_names(ocr_doc, magi_page, groups, page_no, names, *, overwrite=False):
    """依群組名字填說話者；回傳改了幾句。names = {group_id: 名字}。"""
    changed = 0
    for _pi, _ii, item, _ti, ci in link_items(ocr_doc, magi_page):
        if ci is None:
            continue
        gid = groups.get((int(page_no), ci))
        name = str(names.get(gid) or "").strip() if gid is not None else ""
        if not name:
            continue
        cur = str(item.get("speaker") or "").strip()
        if cur == name or (cur and not overwrite):
            continue
        item["speaker"] = name
        changed += 1
    return changed
