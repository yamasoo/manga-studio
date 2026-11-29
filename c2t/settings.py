"""工具設定讀寫：config.json（不進版控），沒有就退回 config.example.json。"""
import json
import os
import re
from pathlib import Path

WRITABLE = ("providers", "default_provider", "ocr", "llama", "magi")
KEYRING_SERVICE = "novel-studio"
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load(path=None, root=None):
    if not path and not root:
        raise ValueError("settings.load() 需要 path 或 root")
    candidates = [Path(path)] if path else [Path(root) / "config.json", Path(root) / "config.example.json"]
    for cand in candidates:
        if cand.is_file():
            data = json.loads(cand.read_text(encoding="utf-8"))
            data["_path"] = str(cand)
            return data
    raise FileNotFoundError("找不到 config.json 或 config.example.json")


def save(data, path=None, root=None):
    if not isinstance(data, dict):
        raise ValueError("設定必須是物件")
    target = Path(path) if path else Path(root) / "config.json"
    current = {}
    if target.is_file():
        current = json.loads(target.read_text(encoding="utf-8"))
    elif root:
        ex = Path(root) / "config.example.json"
        if ex.is_file():
            current = json.loads(ex.read_text(encoding="utf-8"))
    merged = {k: v for k, v in current.items() if not str(k).startswith("_")}
    extra = sorted(k for k in data if k not in WRITABLE)
    if extra:
        raise ValueError("不允許寫入這些設定鍵：%s" % "、".join(extra))
    for key, value in data.items():
        old = merged.get(key)
        merged[key] = {**old, **value} if isinstance(old, dict) and isinstance(value, dict) else value
    _validate(merged)
    if target.is_file():
        target.with_name(target.name + ".bak").write_bytes(target.read_bytes())
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    merged["_path"] = str(target)
    return merged


def _validate(cfg):
    provs = cfg.get("providers")
    if provs is not None:
        if not isinstance(provs, list) or not all(isinstance(p, dict) for p in provs):
            raise ValueError("providers 必須是物件陣列")
        ids = []
        for p in provs:
            pid = str(p.get("id") or "").strip()
            if not pid:
                raise ValueError("每個 provider 都要有 id")
            if pid in ids:
                raise ValueError("provider id 重複：%s" % pid)
            ids.append(pid)
            if not str(p.get("base_url") or "").strip():
                raise ValueError("provider %s 缺少 base_url" % pid)
        default = str(cfg.get("default_provider") or "").strip()
        if default and ids and default not in ids:
            raise ValueError("default_provider「%s」不在 providers 裡" % default)
    if "ocr" in cfg and not isinstance(cfg["ocr"], dict):
        raise ValueError("ocr 必須是物件")
    if "magi" in cfg:
        magi = cfg["magi"]
        if not isinstance(magi, dict):
            raise ValueError("magi 必須是物件")
        try:
            sim = float(magi.get("similarity", 0.72))
            threads = int(magi.get("threads") or 0)
        except (TypeError, ValueError):
            raise ValueError("magi.similarity 必須是數字、magi.threads 必須是整數")
        if not 0.3 <= sim <= 0.99:
            raise ValueError("magi.similarity 要在 0.3～0.99 之間")
        if threads < 0:
            raise ValueError("magi.threads 不可為負數")


def load_dotenv(root):
    out = {}
    if not root:
        return out
    p = Path(root) / ".env"
    if not p.is_file():
        return out
    try:
        for raw in p.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            if k:
                out[k] = v
    except OSError:
        return {}
    return out


def save_dotenv_key(root, env_name, secret):
    """將指定金鑰寫入專案根目錄的 .env（保留其他設定，原子覆寫）。"""
    if not root:
        raise ValueError("缺少專案根目錄")
    env_name = str(env_name or "").strip()
    if not _ENV_NAME_RE.match(env_name):
        raise ValueError("無效的環境變數名稱：%s" % env_name)
    secret = str(secret or "").strip()
    if not secret:
        raise ValueError("金鑰不能空白")
    if "\n" in secret or "\r" in secret:
        raise ValueError("金鑰不能包含換行字元")
    p = Path(root) / ".env"
    lines = p.read_text(encoding="utf-8-sig").splitlines() if p.is_file() else []
    encoded = json.dumps(secret, ensure_ascii=False) if any(ch in secret for ch in (" ", "#", '"', "'")) else secret
    new_line = "%s=%s" % (env_name, encoded)
    out = []
    replaced = False
    for raw in lines:
        stripped = raw.strip()
        check = stripped[7:].strip() if stripped.startswith("export ") else stripped
        if check and not check.startswith("#") and "=" in check:
            k = check.split("=", 1)[0].strip()
            if k == env_name:
                if not replaced:
                    out.append(new_line)
                    replaced = True
                continue
        out.append(raw)
    if not replaced:
        out.append(new_line)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    tmp.replace(p)
    return p


def delete_dotenv_key(root, env_name):
    """從專案根目錄的 .env 移除指定鍵；若移除後無內容則刪檔。"""
    if not root or not env_name:
        return False
    p = Path(root) / ".env"
    if not p.is_file():
        return False
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    out = []
    removed = False
    for raw in lines:
        stripped = raw.strip()
        check = stripped[7:].strip() if stripped.startswith("export ") else stripped
        if check and not check.startswith("#") and "=" in check:
            if check.split("=", 1)[0].strip() == env_name:
                removed = True
                continue
        out.append(raw)
    if not removed:
        return False
    if any(line.strip() for line in out):
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
        tmp.replace(p)
    else:
        p.unlink()
    return True


def keyring_available():
    try:
        import keyring
        return hasattr(keyring, "get_password")
    except Exception:
        return False


def keyring_get(account):
    try:
        import keyring
        return (keyring.get_password(KEYRING_SERVICE, account) or "").strip()
    except Exception:
        return ""


def keyring_set(account, secret):
    secret = str(secret or "").strip()
    if not secret:
        raise ValueError("金鑰不能空白")
    import keyring
    keyring.set_password(KEYRING_SERVICE, account, secret)


def resolve_api_key(prov, root=None):
    """金鑰來源順序：環境變數 → .env → 系統金鑰庫（服務 novel-studio）。"""
    env = str(prov.get("key_env") or "").strip()
    if not env:
        return ""
    if os.environ.get(env, "").strip():
        return os.environ[env].strip()
    dv = load_dotenv(root).get(env, "").strip()
    if dv:
        return dv
    return keyring_get(str(prov.get("key_id") or prov.get("id") or ""))
