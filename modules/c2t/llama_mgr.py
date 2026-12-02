"""本機 llama.cpp（llama-server）生命週期管理（純標準函式庫）。

讓每位使用者可在設定頁自由指定自己的 llama-server 執行檔路徑與 .gguf 模型檔
（模型檔留空時自動使用 models/sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf）。
"""
import atexit
import os
import shlex
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import vision_local

_LOCK = threading.Lock()
_PROC = None
_META = {}


class LlamaError(Exception):
    pass


def _no_proxy_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def resolve_config(cfg, models_dir):
    raw = cfg.get("llama") if isinstance(cfg, dict) and isinstance(cfg.get("llama"), dict) else {}
    server_bin = str(raw.get("server_bin") or "").strip()
    model_path = str(raw.get("model_path") or "").strip()
    using_default_model = not model_path
    if not model_path and models_dir:
        model_path = str(vision_local.model_path(models_dir, "sakura_1_5b"))
    host = str(raw.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    try:
        port = int(raw.get("port") or 8080)
    except (TypeError, ValueError):
        port = 8080
    args = str(raw.get("args") if raw.get("args") is not None else "-ngl 99 -c 8192 -fa on -np 1").strip()
    auto_start = raw.get("auto_start", True) is not False
    return {
        "server_bin": server_bin,
        "model_path": model_path,
        "using_default_model": using_default_model,
        "host": host,
        "port": port,
        "args": args,
        "auto_start": auto_start,
        "base_url": "http://%s:%d/v1" % (host, port),
    }


def probe_alive(host, port, timeout=1.5):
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


def _proc_running():
    return _PROC is not None and _PROC.poll() is None


def status(cfg, models_dir):
    info = resolve_config(cfg, models_dir)
    managed = _proc_running()
    alive = probe_alive(info["host"], info["port"], timeout=0.8)
    bin_exists = bool(info["server_bin"] and Path(info["server_bin"]).is_file())
    model_exists = bool(info["model_path"] and Path(info["model_path"]).is_file())
    return {
        **info,
        "bin_exists": bin_exists,
        "model_exists": model_exists,
        "running": alive or managed,
        "ready": alive,
        "managed": managed,
        "pid": _PROC.pid if managed else None,
        "active_model": _META.get("model_path") if managed else "",
    }


def start(cfg, models_dir, *, wait_seconds=45):
    global _PROC, _META
    info = resolve_config(cfg, models_dir)
    with _LOCK:
        if probe_alive(info["host"], info["port"], timeout=1.0):
            return status(cfg, models_dir)
        if not info["server_bin"] or not Path(info["server_bin"]).is_file():
            raise LlamaError("找不到 llama-server 執行檔：請先在設定頁填入您的 llama-server.exe 路徑")
        if not info["model_path"] or not Path(info["model_path"]).is_file():
            raise LlamaError("找不到翻譯模型檔（%s）：請在設定頁下載 SakuraLLM-1.5B 或指定自己的 .gguf 模型" % info["model_path"])

        if _proc_running():
            _stop_locked()

        cmd = [
            info["server_bin"],
            "-m", info["model_path"],
            "--host", info["host"],
            "--port", str(info["port"]),
        ]
        if info["args"]:
            cmd.extend(shlex.split(info["args"], posix=(os.name != "nt")))

        kwargs = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": str(Path(info["server_bin"]).resolve().parent),
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            _PROC = subprocess.Popen(cmd, **kwargs)
        except OSError as err:
            _PROC = None
            raise LlamaError("啟動 llama-server 失敗：%s" % err)
        _META = {"model_path": info["model_path"], "port": info["port"]}

    deadline = time.time() + float(wait_seconds)
    while time.time() < deadline:
        if not _proc_running():
            code = _PROC.returncode if _PROC else -1
            raise LlamaError("llama-server 啟動後異常結束（退出碼 %s），請檢查啟動參數與模型是否相容" % code)
        if probe_alive(info["host"], info["port"], timeout=1.0):
            return status(cfg, models_dir)
        time.sleep(0.5)
    raise LlamaError("等待 llama-server 就緒逾時（%d 秒），請確認模型大小與 GPU 記憶體" % int(wait_seconds))


def _stop_locked():
    global _PROC, _META
    if _PROC is not None:
        try:
            if _PROC.poll() is None:
                _PROC.terminate()
                try:
                    _PROC.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    _PROC.kill()
        except Exception:
            pass
    _PROC = None
    _META = {}


def stop():
    with _LOCK:
        _stop_locked()
    return {"ok": True, "stopped": True}


def ensure_running(cfg, models_dir):
    """若設定啟用 auto_start 且該 port 尚未啟動，自動拉起 llama-server。"""
    info = resolve_config(cfg, models_dir)
    if probe_alive(info["host"], info["port"], timeout=0.8):
        return True
    if not info["auto_start"]:
        return False
    if not info["server_bin"] or not Path(info["server_bin"]).is_file():
        return False
    if not info["model_path"] or not Path(info["model_path"]).is_file():
        return False
    start(cfg, models_dir)
    return True


atexit.register(stop)
