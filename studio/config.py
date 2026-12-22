"""統一設定管理（config.json + 環境變數 + .env + keyring）。

對標 Novel Studio 的設定慣例：
- 預設值來自 config.example.json，使用者覆寫寫入 config.json（寫前先備份 config.json.bak）。
- 只有 WRITABLE 白名單內的頂層鍵可由 API 寫入，底線開頭的說明鍵不寫出。
- 金鑰查詢順序：環境變數 -> .env -> 系統金鑰庫（服務名 novel-studio，與 Novel Studio / t2vn 共用）。
"""
from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = ROOT / "config.example.json"
DEFAULT_CONFIG_PATH = ROOT / "config.json"
KEYRING_SERVICE = "novel-studio"

WRITABLE = (
    "library",
    "reading",
    "language",
    "providers",
    "default_provider",
    "stage_providers",
    "llama",
    "comfy",
    "models",
    "ocr",
    "magi",
    "detect",
    "preview",
    "import",
    "lettering",
    "qa",
    "update",
)


class ConfigError(Exception):
    pass


def _strip_meta(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_meta(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [_strip_meta(v) for v in obj]
    return obj


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if str(k).startswith("_"):
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def default_config(example_path: Path = EXAMPLE_PATH) -> dict:
    if example_path.is_file():
        raw = json.loads(example_path.read_text(encoding="utf-8"))
        return _strip_meta(raw)
    return {
        "library": "",
        "reading": "rtl",
        "language": "zh-TW",
        "providers": [],
        "default_provider": "",
        "stage_providers": {},
        "llama": {"server_bin": "", "basalt_bin": "", "model_path": "", "host": "127.0.0.1", "port": 8080, "args": "", "auto_start": True},
        "comfy": {"url": "http://127.0.0.1:8188", "default_profile": "moss", "profiles": {}},
        "models": {"dir": "", "extra_dirs": []},
        "ocr": {"max_edge": 1600, "jpeg_quality": 88, "default_source_lang": "日文", "default_target_lang": "繁體中文（台灣用語）", "default_reading": "rtl"},
        "detect": {"engine": "auto", "model": {"id": "rtdetrv4-x-manga109s", "conf": 0.5}},
        "preview": {"max_side": 1400},
        "import": {"max_pages": 400, "max_upload_mb": 300},
        "lettering": {"dialogue_font": "", "shout_font": "", "narration_font": "", "sfx_font": "", "vertical": True, "dialogue_pt": 9, "narration_pt": 8.5},
        "qa": {"face_model": "", "face_variant": "face_detect_v1.4_s", "face_threshold": 0.307, "color_threshold": 0.01, "vision_max_side": 768},
    }


def load_config(config_path: Path = DEFAULT_CONFIG_PATH, example_path: Path = EXAMPLE_PATH) -> dict:
    base = default_config(example_path)
    path = Path(config_path)
    if path.is_file():
        try:
            user_cfg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            raise ConfigError("無法讀取設定檔 %s：%s" % (path, err))
        if isinstance(user_cfg, dict):
            base = _deep_merge(base, user_cfg)
    # 支援 t2x-suite 環境變數 fallback（不覆蓋使用者已設的值）
    if not str(base.get("library") or "").strip():
        env_lib = os.environ.get("CS_LIBRARY_DIR") or os.environ.get("T2X_COMIC_LIBRARY_DIR") or ""
        if env_lib.strip():
            base["library"] = env_lib.strip()
    if not str((base.get("comfy") or {}).get("url") or "").strip():
        env_comfy = os.environ.get("T2X_COMFYUI_URL") or ""
        if env_comfy.strip():
            base.setdefault("comfy", {})["url"] = env_comfy.strip()
    return base


SUPPORTED_UI_LANGS = ("zh-TW", "en", "ja")


def default_ui_lang(cfg: dict | None = None) -> str:
    """回傳預設介面語言：優先取 T2X_LANG 環境變數，其次 config.json 的 language，最後 zh-TW。"""
    env_lang = os.environ.get("T2X_LANG", "").strip()
    if env_lang in SUPPORTED_UI_LANGS:
        return env_lang
    cfg_lang = str((cfg or {}).get("language") or "").strip()
    if cfg_lang in SUPPORTED_UI_LANGS:
        return cfg_lang
    return "zh-TW"


def _validate(cfg: dict) -> None:
    if not isinstance(cfg, dict):
        raise ConfigError("設定必須是 JSON 物件")
    if "providers" in cfg and not isinstance(cfg["providers"], list):
        raise ConfigError("providers 必須是陣列")
    if "reading" in cfg and cfg["reading"] not in ("rtl", "ltr"):
        raise ConfigError("reading 只能是 rtl 或 ltr")
    models = cfg.get("models")
    if models is not None:
        if not isinstance(models, dict):
            raise ConfigError("models 必須是物件")
        if "extra_dirs" in models and not isinstance(models["extra_dirs"], list):
            raise ConfigError("models.extra_dirs 必須是陣列")


def save_config(patch: dict, config_path: Path = DEFAULT_CONFIG_PATH, example_path: Path = EXAMPLE_PATH) -> dict:
    if not isinstance(patch, dict):
        raise ConfigError("設定內容必須是物件")
    current = load_config(config_path, example_path)
    filtered = {k: _strip_meta(v) for k, v in patch.items() if k in WRITABLE}
    merged = _deep_merge(current, filtered)
    # providers / extra_dirs 以 patch 取代陣列（避免殘留已刪除項目）
    if "providers" in filtered:
        merged["providers"] = copy.deepcopy(filtered["providers"])
    if isinstance(filtered.get("models"), dict) and "extra_dirs" in filtered["models"]:
        merged["models"]["extra_dirs"] = copy.deepcopy(filtered["models"]["extra_dirs"])
    _validate(merged)

    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        bak = path.with_name(path.name + ".bak")
        shutil.copy2(path, bak)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return merged


def library_dir(cfg: dict | None = None, root: Path = ROOT) -> Path:
    raw = str((cfg or {}).get("library") or "").strip()
    if not raw:
        return Path(root) / "projects"
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    return p if p.is_absolute() else (Path(root) / p)


def models_dir(cfg: dict | None = None, root: Path = ROOT) -> Path:
    raw = str(((cfg or {}).get("models") or {}).get("dir") or "").strip()
    if not raw:
        return Path(root) / "models"
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    return p if p.is_absolute() else (Path(root) / p)


def extra_model_dirs(cfg: dict | None = None, root: Path = ROOT) -> list[Path]:
    main = os.path.normcase(str(models_dir(cfg, root).resolve()))
    seen = {main}
    out: list[Path] = []
    for raw in ((cfg or {}).get("models") or {}).get("extra_dirs") or []:
        text = str(raw or "").strip()
        if not text:
            continue
        p = Path(os.path.expandvars(os.path.expanduser(text)))
        p = p if p.is_absolute() else (Path(root) / p)
        key = os.path.normcase(str(p.resolve()))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


# ---------------------------------------------------------------------------
# 金鑰管理（環境變數 -> .env -> keyring）
# ---------------------------------------------------------------------------
def _read_dotenv(root: Path = ROOT) -> dict[str, str]:
    env_file = Path(root) / ".env"
    if not env_file.is_file():
        return {}
    out: dict[str, str] = {}
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def get_secret(key_env: str, root: Path = ROOT, *, provider_id: str = "") -> str:
    names = [s for s in (str(key_env or "").strip(), str(provider_id or "").strip()) if s]
    if not names:
        return ""
    for name in names:
        val = os.environ.get(name, "").strip()
        if val:
            return val
    dotenv = _read_dotenv(root)
    for name in names:
        if dotenv.get(name):
            return dotenv[name]
    try:
        import keyring
        for name in names:
            stored = keyring.get_password(KEYRING_SERVICE, name)
            if stored:
                return stored.strip()
    except Exception:
        pass
    return ""


def set_secret(key_env: str, value: str) -> None:
    name = str(key_env or "").strip()
    if not name:
        raise ConfigError("未指定金鑰名稱")
    try:
        import keyring
        if value:
            keyring.set_password(KEYRING_SERVICE, name, value.strip())
        else:
            try:
                keyring.delete_password(KEYRING_SERVICE, name)
            except Exception:
                pass
    except Exception as err:
        raise ConfigError("無法寫入系統金鑰庫：%s" % err)


def secret_status(cfg: dict, root: Path = ROOT) -> dict[str, dict]:
    """回傳每個 provider 的金鑰存在狀態（絕不回傳明文）。相容 key_env 與 provider id。"""
    out: dict[str, dict] = {}
    dotenv = _read_dotenv(root)
    for p in cfg.get("providers") or []:
        if not isinstance(p, dict):
            continue
        key_env = str(p.get("key_env") or "").strip()
        pid = str(p.get("id") or "").strip()
        if not key_env or key_env in out:
            continue
        src = ""
        if os.environ.get(key_env, "").strip():
            src = "env"
        elif dotenv.get(key_env):
            src = "dotenv"
        elif get_secret(key_env, root, provider_id=pid):
            src = "keyring"
        out[key_env] = {"has_key": bool(src), "source": src}
    return out


def get_provider(cfg: dict, stage: str = "") -> dict:
    providers = {p.get("id"): p for p in (cfg.get("providers") or []) if isinstance(p, dict) and p.get("id")}
    pid = ""
    if stage:
        pid = str((cfg.get("stage_providers") or {}).get(stage) or "").strip()
    if not pid:
        pid = str(cfg.get("default_provider") or "").strip()
    if pid in providers:
        return dict(providers[pid])
    if providers:
        return dict(next(iter(providers.values())))
    raise ConfigError("尚未設定任何 AI 供應商")
