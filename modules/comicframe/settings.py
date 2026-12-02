"""工具設定(config.json)。讀寫規則比照 text2comics:t2c/settings.py。

config.json 放在專案根目錄,不存在時讀 config.example.json 當預設值;寫入永遠只寫 config.json。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "config.json"
EXAMPLE = "config.example.json"
WRITABLE = ("reading", "language", "detect", "preview", "import", "models")


class SettingsError(ValueError):
    """設定檔壞掉或寫入了不允許的鍵。"""


def path_for(root=None) -> Path:
    return Path(root or ROOT) / NAME


def load(root=None) -> dict:
    """讀設定;config.json 不在就用 config.example.json。回傳的 dict 有 _path 指到實際檔案。"""
    base = Path(root or ROOT)
    target = base / NAME
    example = base / EXAMPLE
    source = target if target.exists() else example
    if not source.exists():
        raise SettingsError("找不到 %s,也沒有 %s 可以當預設值" % (NAME, EXAMPLE))
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise SettingsError("%s 不是合法的 JSON:%s" % (source.name, error))
    if not isinstance(data, dict):
        raise SettingsError("%s 的最外層要是 JSON 物件" % source.name)
    if source != example and example.exists():
        # 使用者手上的 config.json 是舊的:新版本加的設定區塊要補進去,
        # 不然新功能會讀不到自己的預設值(而且看起來像壞掉)。
        try:
            data = _merge_missing(json.loads(example.read_text(encoding="utf-8")), data)
        except (OSError, json.JSONDecodeError):
            pass
    data["_path"] = str(target)
    return data


def _merge_missing(defaults, actual):
    """defaults 有、actual 沒有的鍵補進去;actual 有的值一律不覆蓋。"""
    if not isinstance(defaults, dict) or not isinstance(actual, dict):
        return actual
    out = dict(actual)
    for key, value in defaults.items():
        if key not in out:
            out[key] = value
        elif isinstance(value, dict) and isinstance(out[key], dict):
            out[key] = _merge_missing(value, out[key])
    return out


def clean(data: dict) -> dict:
    """拿掉底線開頭的說明鍵,只留寫得進去的區塊。"""
    if not isinstance(data, dict):
        raise SettingsError("設定要是 JSON 物件")
    out = {}
    for key, value in data.items():
        if key.startswith("_"):
            continue
        if key not in WRITABLE:
            raise SettingsError("「%s」不是可以寫入的設定區塊" % key)
        out[key] = _strip(value)
    return out


def _strip(value):
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if not k.startswith("_")}
    return value


def save(patch: dict, root=None) -> dict:
    """一層合併後寫回 config.json(先備份成 .bak,再寫 .tmp 後替換)。"""
    base = Path(root or ROOT)
    target = path_for(base)
    current = load(base)
    current.pop("_path", None)
    merged = {k: v for k, v in current.items() if not k.startswith("_")}
    for key, value in clean(patch).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    validate(merged)
    if target.exists():
        try:
            target.replace(target.with_suffix(".json.bak"))
        except OSError:
            pass
    text = json.dumps(merged, ensure_ascii=False, indent=2) + "\n"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(target)
    return load(base)


def validate(data: dict) -> dict:
    """只檢查會讓偵測炸掉的值;故意不做完整 schema,改參數時不用改兩邊。"""
    reading = data.get("reading")
    if reading not in ("rtl", "ltr"):
        raise SettingsError("reading 只能是 rtl 或 ltr,收到 %r" % (reading,))
    detect_cfg = data.get("detect")
    if not isinstance(detect_cfg, dict):
        raise SettingsError("detect 要是物件")
    engine = str(detect_cfg.get("engine") or "auto").lower()
    if engine not in ("auto", "model", "cv"):
        raise SettingsError("detect.engine 只能是 auto / model / cv,收到 %r" % (engine,))
    conf = (detect_cfg.get("model") or {}).get("conf", 0.5)
    if not isinstance(conf, (int, float)) or not 0.0 < float(conf) < 1.0:
        raise SettingsError("detect.model.conf 要在 0–1 之間")
    ratio = detect_cfg.get("min_panel_ratio")
    if not isinstance(ratio, (int, float)) or not 0.0 < float(ratio) < 1.0:
        raise SettingsError("detect.min_panel_ratio 要在 0–1 之間")
    import_cfg = data.get("import")
    if not isinstance(import_cfg, dict):
        raise SettingsError("import 要是物件")
    pages = import_cfg.get("max_pages")
    if not isinstance(pages, int) or pages < 1:
        raise SettingsError("import.max_pages 要是正整數")
    return data


def detect_options(cfg: dict | None = None) -> dict:
    """把設定檔的 detect 區塊攤成 pipeline.analyze_page 吃的參數。"""
    cfg = cfg if cfg is not None else load()
    detect_cfg = cfg.get("detect") or {}
    # 說明鍵(_說明)要濾掉:第一次啟動讀的是 config.example.json,那些鍵會被攤成
    # bubbles.detect_bubbles(**bubble_opts) 的關鍵字參數而 TypeError。
    bubble_cfg = {k: v for k, v in (detect_cfg.get("bubbles") or {}).items() if not str(k).startswith("_")}
    bubble_cfg.setdefault("enabled", True)
    # gutter 的子鍵會原樣傳給 detect.detect_page();說明鍵(_說明)要先濾掉,不然會變成未知參數。
    gutter_cfg = {k: v for k, v in (detect_cfg.get("gutter") or {}).items() if not str(k).startswith("_")}
    frame_cfg = {k: v for k, v in (detect_cfg.get("frame") or {}).items() if not str(k).startswith("_")}
    model_cfg = {k: v for k, v in (detect_cfg.get("model") or {}).items() if not str(k).startswith("_")}
    return {
        "engine": str(detect_cfg.get("engine") or "auto").lower(),
        "model_conf": float(model_cfg.get("conf", 0.5)),
        "model_id": str(model_cfg.get("id") or ""),
        "min_panel_ratio": float(detect_cfg.get("min_panel_ratio", 0.01)),
        "max_panels": int(detect_cfg.get("max_panels", 12)),
        "bubble_opts": bubble_cfg,
        "gutter": gutter_cfg,
        "frame": frame_cfg,
    }
