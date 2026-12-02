"""建議模型清單、下載與驗證。著陸在 <專案根>/models/(config 的 models.dir 可覆寫)。

本工具不綁定任何外部服務:模型下載一次之後完全離線推論,不需要 API key。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIR_NAME = "models"

# 每一筆都是一個「建議下載」;設定頁拿 suggests() 直接畫成一張卡。
SUGGESTED = [
    {
        "id": "rtdetrv4-x-manga109s",
        "name": "RT-DETRv4-X Manga109-s(分鏡格 + 對話框 + 人物)",
        "url": "https://huggingface.co/aoiandroid/rtdetrv4-x-manga109s/resolve/main/model.onnx",
        "sha256": "fba50583bfaaba3eed33f3eac6ca37be09b8c4882bac05da93f96697010a45b1",
        "bytes": 250157337,
        "license": "Apache-2.0",
        "provider": "huggingface.co/aoiandroid",
        "input_size": 1280,
        # 輸出的 label 對應(模型卡的 0/1/2)
        "classes": {"0": "body", "1": "text", "2": "frame"},
        "notes": "Manga109-s 15,264 張單頁微調;frame mAP 96.4% / AP50 98.6%。",
    },
]

DEFAULT = SUGGESTED[0]["id"]


def directory(root=None, override=None) -> Path:
    """模型放哪裡。override 來自 config 的 models.dir。"""
    if override:
        return Path(override)
    return Path(root or ROOT) / DIR_NAME


def filename(model_id: str) -> str:
    return "%s.onnx" % model_id


def path_for(model_id: str, root=None, override=None) -> Path:
    return directory(root, override) / filename(model_id)


def info(model_id: str) -> dict:
    for item in SUGGESTED:
        if item["id"] == model_id:
            return dict(item)
    raise KeyError(model_id)


def installed(model_id: str, root=None, override=None) -> Path | None:
    """已下載且大小相符才回傳路徑;不存在的回 None。"""
    target = path_for(model_id, root, override)
    if not target.is_file():
        return None
    try:
        meta = info(model_id)
    except KeyError:
        return target
    if target.stat().st_size != int(meta["bytes"]):
        return None
    return target


def sha256_of(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def suggests(root=None, override=None) -> list[dict]:
    """給設定頁的清單:每一筆加上 installed / path。"""
    out = []
    for item in SUGGESTED:
        found = installed(item["id"], root, override)
        entry = dict(item)
        entry["installed"] = found is not None
        entry["path"] = str(found or path_for(item["id"], root, override))
        out.append(entry)
    return out


def download(model_id: str, root=None, override=None, *, progress=None, timeout: float = 1800.0) -> Path:
    """串流下載並驗證大小與 sha256;先寫 .part 再改名,中斷不會留下半個檔案。

    progress(done_bytes, total_bytes) 會被反覆呼叫;total 未知時給 0。
    """
    import httpx

    meta = info(model_id)
    target = path_for(model_id, root, override)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".onnx.part")
    done = 0
    try:
        with httpx.stream("GET", meta["url"], follow_redirects=True, timeout=timeout) as response:
            response.raise_for_status()
            total = int(response.headers.get("content-length") or 0)
            with open(tmp, "wb") as handle:
                for chunk in response.iter_bytes(1 << 20):
                    handle.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total or int(meta["bytes"]))
        got = tmp.stat().st_size
        if got != int(meta["bytes"]):
            raise ValueError("下載大小不符:預期 %d 位元組,收到 %d" % (meta["bytes"], got))
        if sha256_of(tmp) != meta["sha256"]:
            raise ValueError("下載檔案的 sha256 不符,請重試")
        tmp.replace(target)
        return target
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
