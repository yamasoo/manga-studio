"""模型中心（F7）：推薦模型清單、斷點續傳下載、刪除、掃描自訂模型。只用標準函式庫。

做法照 Novel Studio 的 studio/llama_hub.py（決策 D26）：
- 推薦清單 CATALOG：每個模型一到數個檔案，各有 relpath（相對模型資料夾）、url、min_bytes（小於它視為壞檔）。
- 下載先寫到「檔名.part」，下次用 HTTP Range 從斷點接著抓；抓完、大小對了才換名成正式檔名。
- 停止下載＝保留 .part，下次續傳；刪除會連 .part 一起刪。

模型資料夾由 config.json 的 models.dir 決定（相對路徑以工具資料夾為準，預設 models/），
models.extra_dirs 是只掃描、不下載的其他資料夾（例如 Novel Studio、t2vn 的 models）。
本模組只管檔案（下載、刪除、找檔）；載入與執行模型是 t2c_extra 的事，選用依賴不進核心。
"""
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_DIR = "models"
USER_AGENT = "text2comics-modelhub/1.0"
CHUNK = 256 * 1024
SCAN_EXTS = (".onnx", ".gguf", ".safetensors")
SCAN_DEPTH = 3
SCAN_LIMIT = 500

KIND_LABELS = {"face": "臉框偵測（嵌字避開臉）"}

_HF = "https://huggingface.co/deepghs/anime_face_detection/resolve/main/%s/model.onnx"

# 推薦清單。face 類的 variant／threshold 是 t2c_extra.face_detect 會用的值（模型卡上 F1 最佳門檻）。
# v1.4_s 的 relpath 沿用 V6a 起的 anime_face/model.onnx：已經下載過的人、t2vn 的 models/ 都是這個位置。
CATALOG = [
    {
        "id": "anime_face_v1_4_s",
        "kind": "face",
        "name": "動漫臉框偵測 v1.4 s（推薦）",
        "tag": "準確度較高・F1 0.95",
        "gpu_tier": "純 CPU 執行，不佔顯示記憶體",
        "vram": "不佔（CPU，約 0.2 GB 記憶體）",
        "size_mb": 44.6,
        "variant": "face_detect_v1.4_s",
        "threshold": 0.307,
        "source": "deepghs/anime_face_detection（MIT）",
        "files": [{"role": "onnx", "relpath": "anime_face/model.onnx", "url": _HF % "face_detect_v1.4_s",
                   "min_bytes": 40 * 1024 * 1024}],
    },
    {
        "id": "anime_face_v1_4_n",
        "kind": "face",
        "name": "動漫臉框偵測 v1.4 n（輕量）",
        "tag": "檔案小、速度快・F1 0.94",
        "gpu_tier": "純 CPU 執行，不佔顯示記憶體",
        "vram": "不佔（CPU，約 0.1 GB 記憶體）",
        "size_mb": 12.1,
        "variant": "face_detect_v1.4_n",
        "threshold": 0.278,
        "source": "deepghs/anime_face_detection（MIT）",
        "files": [{"role": "onnx", "relpath": "anime_face/face_detect_v1.4_n/model.onnx", "url": _HF % "face_detect_v1.4_n",
                   "min_bytes": 10 * 1024 * 1024}],
    },
]

_ID_RE = re.compile(r"^[a-z0-9_-]+$")


class ModelHubError(Exception):
    pass


class DownloadStopped(ModelHubError):
    """使用者按了停止：.part 留著，下次續傳。"""


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def _block(cfg):
    block = (cfg or {}).get("models")
    return block if isinstance(block, dict) else {}


def models_dir(cfg, root):
    """模型資料夾：models.dir（相對路徑以 root＝工具資料夾為準），沒寫就是 root/models。"""
    raw = str(_block(cfg).get("dir") or "").strip() or DEFAULT_DIR
    path = Path(os.path.expandvars(os.path.expanduser(raw)))
    return path if path.is_absolute() else Path(root) / path


def extra_dirs(cfg, root):
    """只掃描的資料夾（去掉空白、重複，以及和模型資料夾相同的）。"""
    main = _norm(models_dir(cfg, root))
    out, seen = [], {main}
    for raw in _block(cfg).get("extra_dirs") or []:
        text = str(raw or "").strip()
        if not text:
            continue
        path = Path(os.path.expandvars(os.path.expanduser(text)))
        path = path if path.is_absolute() else Path(root) / path
        key = _norm(path)
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


def validate(block):
    """settings._validate 用：models 區塊的形狀。"""
    if not isinstance(block, dict):
        raise ValueError("models 必須是物件（dir、extra_dirs）")
    if "dir" in block and not isinstance(block["dir"], str):
        raise ValueError("models.dir 要是字串（資料夾路徑）")
    extra = block.get("extra_dirs")
    if extra is not None and (not isinstance(extra, list) or not all(isinstance(x, str) for x in extra)):
        raise ValueError("models.extra_dirs 要是一串資料夾路徑")


def _norm(path):
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(path))


def find(model_id):
    for info in CATALOG:
        if info["id"] == str(model_id or "").strip():
            return info
    raise ModelHubError("沒有這個模型：%s" % model_id)


def by_variant(variant):
    """face 類：variant（face_detect_v1.4_s）→ 推薦清單的那一筆；沒有回 None。"""
    for info in CATALOG:
        if info.get("variant") == variant:
            return info
    return None


def file_path(info, mdir, role=None):
    """推薦模型的檔案位置（role 沒給就是第一個檔）。"""
    files = info["files"]
    item = next((f for f in files if f["role"] == role), files[0]) if role else files[0]
    return Path(mdir) / item["relpath"]


# ---------------------------------------------------------------------------
# 狀態與掃描
# ---------------------------------------------------------------------------
def _size(path):
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _mb(n):
    return round(n / 1048576.0, 1) if n else 0


def status(cfg, root, active=None):
    """推薦清單的下載狀態＋自訂模型。active：{kind: 正在用的檔案路徑}（標出「使用中」）。"""
    mdir = models_dir(cfg, root)
    active = {k: _norm(v) for k, v in (active or {}).items() if v}
    items, known = [], set()
    for info in CATALOG:
        total = part = 0
        ready = True
        paths = {}
        for f in info["files"]:
            path = mdir / f["relpath"]
            known.add(_norm(path))
            paths[f["role"]] = str(path)
            size, psize = _size(path), _size(path.with_name(path.name + ".part"))
            total += size
            part += psize
            if size < f.get("min_bytes", 1):
                ready = False
        first = _norm(file_path(info, mdir))
        items.append({
            "id": info["id"], "kind": info["kind"], "kind_label": KIND_LABELS.get(info["kind"], info["kind"]),
            "name": info["name"], "tag": info.get("tag", ""), "gpu_tier": info.get("gpu_tier", ""),
            "vram": info.get("vram", ""), "source": info.get("source", ""), "variant": info.get("variant", ""),
            "threshold": info.get("threshold"), "expected_mb": info.get("size_mb", 0),
            "exists": ready, "size_mb": _mb(total), "part_mb": _mb(part), "partial": bool(part) and not ready,
            "active": ready and active.get(info["kind"]) == first, "paths": paths,
        })
    dirs = [mdir] + extra_dirs(cfg, root)
    custom, truncated = scan(dirs, skip=known)
    return {"models_dir": str(mdir), "models_dir_exists": mdir.is_dir(),
            "extra_dirs": [{"path": str(d), "exists": d.is_dir()} for d in dirs[1:]],
            "recommended": items, "custom": custom, "custom_truncated": truncated}


def scan(dirs, skip=(), exts=SCAN_EXTS, depth=SCAN_DEPTH, limit=SCAN_LIMIT):
    """在 dirs 裡找模型檔（往下 depth 層）。回傳 ([{filename, path, size_mb, ext, dir, partial}], 是否截斷)。

    skip：已經在推薦清單裡的檔案（_norm 過的路徑）。.part 也列出來（下載一半的自訂檔）。
    """
    skip = set(skip)
    out, seen = [], set()

    def walk(base, folder, level):
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            return False
        for entry in entries:
            if len(out) >= limit:
                return True
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    if level < depth and walk(base, entry.path, level + 1):
                        return True
                    continue
                if not entry.is_file():
                    continue
            except OSError:
                continue
            name = entry.name
            partial = name.lower().endswith(".part")
            stem = name[:-5] if partial else name
            ext = os.path.splitext(stem)[1].lower()
            if ext not in exts:
                continue
            full = os.path.join(folder, name)
            target = os.path.join(folder, stem)
            key = _norm(target)
            if key in skip or _norm(full) in seen:
                continue
            seen.add(_norm(full))
            try:
                size = entry.stat().st_size
            except OSError:
                size = 0
            out.append({"filename": name, "path": full, "size_mb": _mb(size), "ext": ext, "dir": str(base),
                        "rel": os.path.relpath(full, base), "partial": partial})
        return False

    truncated = False
    for base in dirs:
        if Path(base).is_dir() and walk(Path(base), str(base), 1):
            truncated = True
            break
    return out, truncated


# ---------------------------------------------------------------------------
# 下載與刪除
# ---------------------------------------------------------------------------
def _total_from_range(value):
    """Content-Range: bytes 100-199/1000 → (100, 1000)；bytes */1000 → (None, 1000)。"""
    match = re.match(r"bytes\s+(\d+|\*)(?:-\d+)?/(\d+|\*)", str(value or ""))
    if not match:
        return None, None
    start = None if match.group(1) == "*" else int(match.group(1))
    total = None if match.group(2) == "*" else int(match.group(2))
    return start, total


def download_file(url, dst, *, min_bytes=0, on_progress=None, should_stop=None, opener=None, timeout=60):
    """下載一個檔案到 dst（先寫 dst.part，有 .part 就用 Range 續傳）。

    on_progress(done, total)：total 不知道時是 0。should_stop()：回 True 就停（保留 .part，丟 DownloadStopped）。
    opener：可以換掉 urllib.request.urlopen（測試用），簽名 opener(request, timeout=...)。
    回傳 {"path", "size_bytes", "resumed_from"}。
    """
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    open_url = opener or urllib.request.urlopen

    def request(start):
        headers = {"User-Agent": USER_AGENT}
        if start:
            headers["Range"] = "bytes=%d-" % start
        return open_url(urllib.request.Request(url, headers=headers), timeout=timeout)

    existing = _size(tmp)
    try:
        resp = request(existing)
    except urllib.error.HTTPError as error:
        if error.code == 416 and existing:
            # 伺服器說「沒有更多了」：.part 可能已經完整（上次在換名前被打斷），否則重抓。
            _, total = _total_from_range(error.headers.get("Content-Range") if error.headers else "")
            if total == existing and existing >= min_bytes:
                os.replace(tmp, dst)
                return {"path": str(dst), "size_bytes": existing, "resumed_from": existing}
            tmp.unlink(missing_ok=True)
            existing = 0
            try:
                resp = request(0)
            except urllib.error.HTTPError as again:
                raise ModelHubError("下載失敗（HTTP %d）：%s" % (again.code, url))
            except (OSError, ValueError) as again:
                raise ModelHubError("連不上下載來源：%s（%s）" % (url, again))
        else:
            raise ModelHubError("下載失敗（HTTP %d）：%s" % (error.code, url))
    except (OSError, ValueError) as error:
        raise ModelHubError("連不上下載來源：%s（%s）" % (url, error))

    with resp:
        code = getattr(resp, "status", None) or resp.getcode()
        clen = int(resp.headers.get("Content-Length") or 0)
        resuming = code == 206 and existing > 0
        if resuming:
            start, total = _total_from_range(resp.headers.get("Content-Range"))
            if start is not None and start != existing:
                raise ModelHubError("續傳位置不對（伺服器從 %d 開始，本機已有 %d）：請刪除後重新下載" % (start, existing))
            total = total or (existing + clen if clen else 0)
        else:
            total = clen                                   # 200：伺服器不支援續傳，從頭來
        done = existing if resuming else 0
        resumed_from = done
        try:
            with open(tmp, "ab" if resuming else "wb") as fh:
                if on_progress:
                    on_progress(done, total)
                while True:
                    if should_stop and should_stop():
                        raise DownloadStopped("已停止下載（保留 %.1f MB 暫存檔，下次會接著下載）" % (done / 1048576.0))
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if on_progress:
                        on_progress(done, total)
        except DownloadStopped:
            raise
        except (OSError, ValueError) as error:          # 包含 http.client.IncompleteRead、連線被切斷
            raise ModelHubError("下載中斷（已存 %.1f MB，再按一次下載會接著抓）：%s" % (done / 1048576.0, error))
    if total and done != total:
        raise ModelHubError("下載不完整：%.1f／%.1f MB（暫存檔保留，再按一次下載會接著抓）" % (done / 1048576.0, total / 1048576.0))
    if min_bytes and done < min_bytes:
        tmp.unlink(missing_ok=True)
        raise ModelHubError("檔案大小不對（只有 %.1f MB，至少要 %.1f MB），已刪除暫存檔，請重試"
                            % (done / 1048576.0, min_bytes / 1048576.0))
    os.replace(tmp, dst)
    return {"path": str(dst), "size_bytes": done, "resumed_from": resumed_from}


def download_model(model_id, mdir, *, on_progress=None, should_stop=None, opener=None):
    """下載推薦清單的一個模型（已經有、大小夠的檔案略過）。

    on_progress(index, count, filename, done, total)。回傳 {"id", "files": {role: {...}}}。
    """
    info = find(model_id)
    files = info["files"]
    results = {}
    for index, item in enumerate(files):
        dst = Path(mdir) / item["relpath"]
        size = _size(dst)
        if size >= item.get("min_bytes", 1):
            results[item["role"]] = {"path": str(dst), "size_bytes": size, "skipped": True}
            continue

        def progress(done, total, _i=index, _name=dst.name):
            if on_progress:
                on_progress(_i, len(files), _name, done, total)

        results[item["role"]] = download_file(item["url"], dst, min_bytes=item.get("min_bytes", 0),
                                              on_progress=progress, should_stop=should_stop, opener=opener)
    return {"id": info["id"], "files": results}


def delete_model(model_id, mdir):
    """刪掉推薦模型的檔案與 .part；空掉的子資料夾一起刪（不會刪到模型資料夾本身）。回傳刪了幾個檔。"""
    info = find(model_id)
    mdir = Path(mdir)
    removed = 0
    for item in info["files"]:
        path = mdir / item["relpath"]
        for cand in (path, path.with_name(path.name + ".part")):
            if cand.is_file():
                cand.unlink()
                removed += 1
        # 由內往外刪空掉的子資料夾（relpath 裡的每一層），模型資料夾本身不刪
        parts = Path(item["relpath"]).parts[:-1]
        for depth in range(len(parts), 0, -1):
            try:
                mdir.joinpath(*parts[:depth]).rmdir()       # 只刪空的
            except OSError:
                break
    return removed
