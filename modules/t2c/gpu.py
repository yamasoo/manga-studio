"""VRAM 排程（S7）：本機 llama.cpp 與 ComfyUI 不要同時佔 GPU。見 docs/05_介面設計.md 第 4 節。

- 呼叫本機 LLM 前：請 ComfyUI 卸下模型（POST /free）。
- 出圖前：看本機 llama-server 是否還在執行（GET /health）；還在就由呼叫端決定要不要等使用者關掉它。

只用標準函式庫；連不上一律當成「沒在執行」，不丟錯（排程是輔助，不能擋住正常流程）。
"""
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import llm

_LLM_EXE_NAMES = ("llama-server.exe", "llama-server", "basalt.exe", "basalt")


def _open(url, data=None, timeout=3.0):
    body = None if data is None else json.dumps(data).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"} if body else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # 本機服務不走代理
    with opener.open(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def is_local(prov):
    return llm._is_local(str((prov or {}).get("base_url") or ""))


def local_providers(cfg):
    """設定裡網址是本機的 provider（llama.cpp 之類）。"""
    return [p for p in (cfg.get("providers") or []) if isinstance(p, dict) and is_local(p)]


def stage_provider(cfg, stage):
    """某個階段（adapt／script／storyboard／bible）實際會用的 provider；設定錯了回傳 None。"""
    try:
        return llm.find_provider(cfg, stage=stage)
    except llm.LLMError:
        return None


def server_root(prov):
    """OpenAI 相容網址（…/v1）→ 伺服器根網址（llama-server 的 /health 在根目錄）。"""
    base = str(prov.get("base_url") or "").rstrip("/")
    return base[:-3] if base.endswith("/v1") else base


def llm_running(prov, timeout=2.0):
    """本機 LLM 伺服器有沒有在執行。有回應（含 503 載入中）就算在執行。"""
    if not is_local(prov):
        return False
    try:
        _open(server_root(prov) + "/health", timeout=timeout)
        return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _is_llm_image_name(name):
    base = os.path.basename(str(name or "").strip().replace("\\", "/")).lower()
    return base in _LLM_EXE_NAMES


def _pid_image_name(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return ""
    if pid <= 0:
        return ""
    if os.name == "nt":
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                text=True, errors="replace", timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for line in out.splitlines():
                line = line.strip()
                if not line or line.startswith("INFO:"):
                    continue
                parts = [p.strip().strip('"') for p in line.split(",")]
                if len(parts) >= 2 and parts[1].isdigit() and int(parts[1]) == pid:
                    return parts[0]
        except Exception:
            return ""
        return ""
    try:
        return Path("/proc/%d/comm" % pid).read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return ""


def gpu_llm_processes():
    """透過 nvidia-smi 偵測所有佔用 GPU VRAM 的 llama-server / basalt 行程（含外部程式如 Chat Studio／手動 BAT）。"""
    try:
        kwargs = {"text": True, "errors": "replace", "timeout": 3}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"],
            **kwargs,
        )
    except Exception:
        return []
    items, seen = [], set()
    for line in out.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        if not _is_llm_image_name(parts[1]) or pid in seen:
            continue
        seen.add(pid)
        try:
            mem_mb = round(float(parts[2]))
        except ValueError:
            mem_mb = 0
        exe = os.path.basename(parts[1].replace("\\", "/"))
        vram_gb = round(mem_mb / 1024.0, 2)
        items.append({
            "id": "pid:%d" % pid,
            "pid": pid,
            "exe": exe,
            "vram_gb": vram_gb,
            "name": "%s（PID %d，約 %.1f GiB）" % (exe, pid, vram_gb) if mem_mb else "%s（PID %d）" % (exe, pid),
        })
    return items


def kill_llm_pid(pid):
    """核對映像名稱確為 llama-server / basalt 後才關閉，絕不誤殺其他程式。"""
    img = _pid_image_name(pid)
    if not _is_llm_image_name(img):
        return False
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/F", "/T"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=8,
            )
        else:
            os.kill(int(pid), 15)
        time.sleep(0.4)
        return True
    except Exception:
        return False


def running_local_llms(cfg, timeout=2.0):
    gpu_procs = gpu_llm_processes()
    if gpu_procs:
        return gpu_procs
    return [p for p in local_providers(cfg) if llm_running(p, timeout)]


def comfy_stats(url, timeout=3.0):
    """ComfyUI 的 /system_stats（含 VRAM）；連不上回傳 None。"""
    try:
        _, raw = _open(str(url).rstrip("/") + "/system_stats", timeout=timeout)
        return json.loads(raw.decode("utf-8") or "{}")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def comfy_free(url, timeout=5.0):
    """請 ComfyUI 卸下模型、釋放 VRAM。成功回傳 True；ComfyUI 沒開或不支援回傳 False。"""
    try:
        _open(str(url).rstrip("/") + "/free", {"unload_models": True, "free_memory": True}, timeout=timeout)
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def vram_summary(stats):
    """/system_stats → 「GPU 名稱：已用 x／共 y GiB」；沒有資料回傳空字串。"""
    devices = (stats or {}).get("devices") or []
    if not devices:
        return ""
    d = devices[0]
    total, free = d.get("vram_total") or 0, d.get("vram_free") or 0
    if not total:
        return str(d.get("name") or "")
    gib = 1024 ** 3
    return "%s：已用 %.1f／共 %.1f GiB" % (d.get("name") or "GPU", (total - free) / gib, total / gib)
