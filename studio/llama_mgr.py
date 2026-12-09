"""共用本機推論引擎（llama-server / Basalt）生命週期管理（c2t 與 t2c 共用）。"""
from __future__ import annotations

import atexit
import json
import os
import shlex
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

_LOCK = threading.Lock()
_PROC = None
_META: dict = {}

DEFAULT_SAKURA_FILENAME = "sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf"
_LLAMA_ONLY_VAL_FLAGS = {
    "-ngl", "--n-gpu-layers", "-c", "--ctx-size", "-fa", "--flash-attn",
    "-ctk", "--cache-type-k", "-ctv", "--cache-type-v", "-np", "--parallel",
    "--mmproj", "-m", "--model", "--host", "--port",
}


class LlamaError(Exception):
    pass


def _no_proxy_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def is_basalt_model(path: str | Path | None) -> bool:
    return str(path or "").strip().lower().endswith(".basalt")


def is_basalt_bin(path: str | Path | None) -> bool:
    s = str(path or "").strip()
    return bool(s) and Path(s).stem.lower().startswith("basalt")


def basalt_root(basalt_bin: str | Path | None) -> Path | None:
    s = str(basalt_bin or "").strip()
    if not s:
        return None
    p = Path(s).resolve()
    return p.parent.parent if p.parent.name.lower() == "bin" else p.parent


def find_matching_basalt_config(basalt_bin: str | Path | None, target_model: str | Path | None) -> Path | None:
    broot = basalt_root(basalt_bin)
    if not broot:
        return None
    cfg_file = broot / "basalt_config.json"
    if not cfg_file.is_file():
        return None
    target_name = Path(str(target_model or "")).name.lower()
    if not target_name:
        return None
    try:
        data = json.loads(cfg_file.read_text(encoding="utf-8"))
    except Exception:
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if isinstance(models, list):
        for item in models:
            m = item.get("model") if isinstance(item, dict) else ""
            if m and Path(str(m)).name.lower() == target_name:
                return cfg_file
    return None


def _filter_basalt_args(args: str) -> list[str]:
    if not args:
        return []
    tokens = shlex.split(args, posix=(os.name != "nt"))
    out: list[str] = []
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        low = tok.lower()
        if low in _LLAMA_ONLY_VAL_FLAGS:
            skip_next = True
            continue
        if any(low.startswith(flag + "=") for flag in _LLAMA_ONLY_VAL_FLAGS):
            continue
        if tok.startswith("--"):
            out.append(tok)
    return out


def build_launch_spec(info: dict) -> dict:
    model_path = str(info.get("model_path") or "").strip()
    host = str(info.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    port = int(info.get("port") or 8080)
    args = str(info.get("args") or "").strip()
    server_bin = str(info.get("server_bin") or "").strip()
    basalt_bin = str(info.get("basalt_bin") or "").strip()

    use_basalt = is_basalt_model(model_path) or is_basalt_bin(server_bin)
    if use_basalt:
        exe = basalt_bin or (server_bin if is_basalt_bin(server_bin) else "")
        if not exe or not Path(exe).is_file():
            raise LlamaError("找不到 basalt.exe 執行檔：請先在設定頁填入您的 basalt.exe 路徑")
        broot = basalt_root(exe) or Path(exe).resolve().parent
        matched_cfg = find_matching_basalt_config(exe, model_path)
        if matched_cfg:
            cmd = [exe, "serve", "--config", str(matched_cfg), "--host", host, "--port", str(port), "--fit-max-tokens"]
        else:
            extra = _filter_basalt_args(args)
            extra_low = {t.split("=", 1)[0].lower() for t in extra}
            cmd = [exe, "serve", model_path, "--host", host, "--port", str(port)]
            if "--max-context" not in extra_low:
                cmd.extend(["--max-context", "32768"])
            if "--fit-max-tokens" not in extra_low:
                cmd.append("--fit-max-tokens")
            cmd.extend(extra)
        return {
            "engine": "basalt",
            "exe": exe,
            "cmd": cmd,
            "cwd": str(broot),
            "config_file": str(matched_cfg) if matched_cfg else "",
        }

    if not server_bin or not Path(server_bin).is_file():
        raise LlamaError("找不到 llama-server 執行檔：請先在設定頁填入您的 llama-server.exe 路徑")
    cmd = [server_bin, "-m", model_path, "--host", host, "--port", str(port)]
    if args:
        cmd.extend(shlex.split(args, posix=(os.name != "nt")))
    return {
        "engine": "llama.cpp",
        "exe": server_bin,
        "cmd": cmd,
        "cwd": str(Path(server_bin).resolve().parent),
        "config_file": "",
    }


def resolve_config(cfg: dict, models_dir: Path | str | None = None) -> dict:
    raw = cfg.get("llama") if isinstance(cfg, dict) and isinstance(cfg.get("llama"), dict) else {}
    server_bin = str(raw.get("server_bin") or "").strip()
    basalt_bin = str(raw.get("basalt_bin") or "").strip()
    model_path = str(raw.get("model_path") or "").strip()
    using_default_model = not model_path
    if not model_path and models_dir:
        model_path = str(Path(models_dir) / DEFAULT_SAKURA_FILENAME)
    host = str(raw.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    try:
        port = int(raw.get("port") or 8080)
    except (TypeError, ValueError):
        port = 8080
    args = str(raw.get("args") if raw.get("args") is not None else "-ngl 99 -c 8192 -fa on -np 1").strip()
    auto_start = raw.get("auto_start", True) is not False
    return {
        "server_bin": server_bin,
        "basalt_bin": basalt_bin,
        "model_path": model_path,
        "using_default_model": using_default_model,
        "host": host,
        "port": port,
        "args": args,
        "auto_start": auto_start,
        "base_url": "http://%s:%d/v1" % (host, port),
    }


def probe_alive(host: str, port: int, timeout: float = 1.5) -> bool:
    import socket
    try:
        with socket.create_connection((host, int(port)), timeout=min(float(timeout), 0.25)):
            pass
    except OSError:
        return False
    opener = _no_proxy_opener()
    for path in ("/health", "/v1/models"):
        url = "http://%s:%d%s" % (host, int(port), path)
        try:
            with opener.open(url, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    return True
        except Exception:
            continue
    return False


def _proc_running() -> bool:
    return _PROC is not None and _PROC.poll() is None


def status(cfg: dict, models_dir: Path | str | None = None) -> dict:
    info = resolve_config(cfg, models_dir)
    managed = _proc_running()
    alive = probe_alive(info["host"], info["port"], timeout=0.8)
    bin_exists = bool(info["server_bin"] and Path(info["server_bin"]).is_file())
    basalt_exists = bool(info["basalt_bin"] and Path(info["basalt_bin"]).is_file())
    model_exists = bool(info["model_path"] and Path(info["model_path"]).is_file())
    return {
        **info,
        "bin_exists": bin_exists,
        "basalt_exists": basalt_exists,
        "model_exists": model_exists,
        "engine": _META.get("engine", "") if managed else "",
        "running": alive or managed,
        "ready": alive,
        "managed": managed,
        "pid": _PROC.pid if managed else None,
        "active_model": _META.get("model_path") if managed else "",
    }


def _stop_locked() -> None:
    global _PROC, _META
    proc = _PROC
    _PROC = None
    _META = {}
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def start(cfg: dict, models_dir: Path | str | None = None, *, wait_seconds: int = 45) -> dict:
    global _PROC, _META
    info = resolve_config(cfg, models_dir)
    with _LOCK:
        if _proc_running() and str(_META.get("model_path") or "").lower() != info["model_path"].lower():
            _stop_locked()
        if probe_alive(info["host"], info["port"], timeout=1.0):
            return status(cfg, models_dir)
        if not info["model_path"] or not Path(info["model_path"]).is_file():
            raise LlamaError(
                "找不到模型檔（%s）：請在模型中心下載 SakuraLLM-1.5B 或指定自己的 .gguf / .basalt 模型"
                % info["model_path"]
            )
        spec = build_launch_spec(info)
        engine_label = "Basalt" if spec["engine"] == "basalt" else "llama-server"
        if _proc_running():
            _stop_locked()
        kwargs: dict = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": spec["cwd"],
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            _PROC = subprocess.Popen(spec["cmd"], **kwargs)
        except OSError as err:
            raise LlamaError("啟動 %s 失敗：%s" % (engine_label, err))
        _META = {"engine": spec["engine"], "model_path": info["model_path"], "port": info["port"]}

    deadline = time.time() + max(5, int(wait_seconds))
    while time.time() < deadline:
        if not _proc_running():
            raise LlamaError("%s 啟動後提前結束，請檢查模型檔與啟動參數" % engine_label)
        if probe_alive(info["host"], info["port"], timeout=1.0):
            return status(cfg, models_dir)
        time.sleep(0.5)
    raise LlamaError("等待 %s 就緒超時（%d 秒）" % (engine_label, wait_seconds))


def stop() -> dict:
    with _LOCK:
        _stop_locked()
    return {"stopped": True}


atexit.register(stop)
