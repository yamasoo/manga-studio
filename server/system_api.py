"""系統 API：統一設定、金鑰狀態、llama-server 控制、ComfyUI 檢測、模型中心下載與刪除。"""
from __future__ import annotations

from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import StreamingResponse
import httpx

from fekit import ApiError
from fekit.guard import TOKEN_HEADER, token_matches

from studio import config as studio_config
from studio import llama_mgr, models_mgr

from . import common

router = APIRouter(prefix="/api/system", tags=["system"])

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def require_token(request: Request):
    """敏感 GET 端點用：LocalGuard 只強制非安全方法，這裡補上 X-FE-Token 檢查。"""
    expected = getattr(request.app.state, "fe_token", "")
    if not token_matches(request.headers.get(TOKEN_HEADER, ""), expected):
        raise ApiError(403, "請求權杖不正確，請重新整理頁面再試一次（後端重新啟動後權杖會改變）。", "bad_token")


def _comfy_hosts(cfg) -> set:
    """允許 ComfyUI 連線的主機：loopback，加上 config.json 的 comfy（含 profiles）已設定過的主機。"""
    hosts = set(_LOOPBACK_HOSTS)
    comfy = cfg.get("comfy") if isinstance(cfg.get("comfy"), dict) else {}
    candidates = [comfy.get("url")]
    profiles = comfy.get("profiles")
    if isinstance(profiles, dict):
        for entry in profiles.values():
            if isinstance(entry, dict):
                candidates += [entry.get("url"), entry.get("base_url")]
    for raw in candidates:
        try:
            host = (urlsplit(str(raw or "")).hostname or "").lower()
        except ValueError:
            continue
        if host:
            hosts.add(host)
    return hosts


def _check_comfy_url(base: str, cfg) -> None:
    """只允許 http/https，且主機必須是 loopback 或 config.json 已設定的 comfy 主機。"""
    try:
        parts = urlsplit(base)
        host = (parts.hostname or "").lower()
    except ValueError:
        parts, host = None, ""
    if parts is None or parts.scheme.lower() not in ("http", "https") or not host:
        raise ApiError(400, "ComfyUI 網址只允許 http 或 https，且必須有主機名稱。", "bad_comfy_url")
    if host not in _comfy_hosts(cfg):
        raise ApiError(400, "ComfyUI 網址只允許本機（127.0.0.1、localhost、[::1]）或 config.json 的 comfy 設定主機，已拒絕：%s" % host, "bad_comfy_url")


@router.get("/config")
def get_config():
    c = common.cfg()
    return {
        "config": c,
        "secrets": studio_config.secret_status(c, common.ROOT),
        "paths": {
            "root": str(common.ROOT),
            "library": str(common.library()),
            "models": str(common.models_dir()),
        },
        "llama": llama_mgr.status(c, common.models_dir()),
    }


@router.put("/config")
def put_config(body: Optional[dict] = Body(default=None)):
    with common.guard("bad_config", 400):
        saved = studio_config.save_config(body or {}, common.CONFIG_PATH)
    return {
        "config": saved,
        "secrets": studio_config.secret_status(saved, common.ROOT),
        "paths": {
            "root": str(common.ROOT),
            "library": str(studio_config.library_dir(saved, common.ROOT)),
            "models": str(studio_config.models_dir(saved, common.ROOT)),
        },
    }


@router.post("/secret")
def set_secret(body: Optional[dict] = Body(default=None)):
    data = body or {}
    key_env = str(data.get("key_env") or "").strip()
    value = str(data.get("value") or "")
    if not key_env:
        raise ApiError(400, "請指定 key_env", "bad_secret")
    with common.guard("secret_error", 400):
        studio_config.set_secret(key_env, value)
    return {"ok": True, "secrets": studio_config.secret_status(common.cfg(), common.ROOT)}


@router.get("/llama/status")
def llama_status():
    return {"llama": llama_mgr.status(common.cfg(), common.models_dir())}


@router.get("/llama/models")
def llama_scan_models():
    """掃描 models.dir、extra_dirs 與 Basalt 模型目錄裡所有 .gguf / .basalt 模型，方便在設定頁直接挑選。"""
    c = common.cfg()
    ll_cfg = llama_mgr.resolve_config(c, common.models_dir())
    dirs = [studio_config.models_dir(c, common.ROOT)] + studio_config.extra_model_dirs(c, common.ROOT)
    broot = llama_mgr.basalt_root(ll_cfg.get("basalt_bin"))
    if broot:
        for cand in (broot / "models", broot):
            if cand.is_dir() and cand not in dirs:
                dirs.append(cand)
    found = []
    seen = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for pat, eng in (("*.gguf", "llama.cpp"), ("*.basalt", "basalt")):
            for p in d.rglob(pat):
                if not p.is_file():
                    continue
                key = str(p.resolve()).lower()
                if key in seen:
                    continue
                seen.add(key)
                found.append({
                    "name": p.name,
                    "path": str(p.resolve()),
                    "size_mb": round(p.stat().st_size / (1024 * 1024), 1),
                    "engine": eng,
                    "has_config": bool(eng == "basalt" and llama_mgr.find_matching_basalt_config(ll_cfg.get("basalt_bin"), p)),
                })
    found.sort(key=lambda x: (0 if x["engine"] == "basalt" else 1, x["name"].lower()))
    return {"models": found}


@router.post("/providers/test")
def test_provider_connection(body: Optional[dict] = Body(default=None)):
    """測試指定 AI 供應商是否可連線、金鑰是否有效。"""
    data = body or {}
    c = common.cfg()
    pid = str(data.get("id") or "").strip()
    prov = None
    for p in c.get("providers") or []:
        if p.get("id") == pid:
            prov = dict(p)
            break
    if not prov:
        raise ApiError(404, "找不到供應商：%s" % pid, "not_found")
    # 允許前端傳入尚未存檔的暫時 url/model
    stored_base = str(prov.get("base_url") or "").strip().rstrip("/")
    req_base = str(data.get("base_url") or "").strip().rstrip("/")
    override = bool(req_base) and req_base != stored_base
    if req_base:
        prov["base_url"] = req_base
    if data.get("model"):
        prov["model"] = str(data["model"]).strip()

    ptype = str(prov.get("type") or "openai").lower()
    base = str(prov.get("base_url") or "").rstrip("/")
    req_key = str(data.get("api_key") or "").strip()
    if override:
        # 換 base_url 時絕不使用已儲存的金鑰，只能用這次請求重新輸入的金鑰
        key = req_key
        if prov.get("key_env") and not key:
            return {"ok": False, "error": "更換 base_url 時請重新輸入 API 金鑰（不會把已儲存的金鑰送給新網址）", "models": []}
    else:
        key = studio_config.get_secret(prov.get("key_env", ""), common.ROOT, provider_id=pid)

    if prov.get("key_env") and not key:
        return {"ok": False, "error": "尚未設定金鑰（%s）" % prov.get("key_env")}

    try:
        if ptype == "gemini":
            headers = {"x-goog-api-key": key} if key else {}
            r = httpx.get(base + "/models", headers=headers, timeout=8.0)
            if 200 <= r.status_code < 300:
                raw_models = (r.json().get("models") or [])
                names = [str(m.get("name") or "").replace("models/", "") for m in raw_models if m.get("name")]
                return {"ok": True, "detail": "Gemini API 連線正常（%d 個模型）" % len(names), "models": names[:80]}
            return {"ok": False, "error": "HTTP %d：%s" % (r.status_code, r.text[:160]), "models": []}
        # OpenAI 相容 / llama.cpp
        headers = {"Authorization": "Bearer " + key} if key else {}
        r = httpx.get(base + "/models", headers=headers, timeout=8.0)
        if 200 <= r.status_code < 300:
            raw_models = (r.json().get("data") or [])
            names = [str(m.get("id") or "") for m in raw_models if m.get("id")]
            return {"ok": True, "detail": "服務連線正常（%d 個模型）" % len(names), "models": names[:80]}
        return {"ok": False, "error": "HTTP %d：%s" % (r.status_code, r.text[:160]), "models": []}
    except Exception as err:
        return {"ok": False, "error": str(err), "models": []}


@router.post("/llama/start")
def llama_start():
    with common.guard("llama_error", 400):
        st = llama_mgr.start(common.cfg(), common.models_dir())
    return {"llama": st}


@router.post("/llama/stop")
def llama_stop():
    llama_mgr.stop()
    return {"llama": llama_mgr.status(common.cfg(), common.models_dir())}


@router.get("/runtime")
def system_runtime():
    """回傳目前 GPU VRAM 使用率與本機 llama-server 實際載入的模型狀態（供頂部 Bar 顯示）。"""
    import subprocess

    c = common.cfg()
    ll = llama_mgr.status(c, common.models_dir())

    # 若 llama-server 運作中，嘗試從 /v1/models 取得實際模型名
    loaded_model = ""
    if ll.get("ready"):
        try:
            r = httpx.get(ll["base_url"].rstrip("/") + "/models", timeout=1.5)
            if 200 <= r.status_code < 300:
                items = (r.json().get("data") or [])
                if items:
                    loaded_model = str(items[0].get("id") or "")
        except Exception:
            pass
        if not loaded_model and ll.get("active_model"):
            from pathlib import Path
            loaded_model = Path(ll["active_model"]).name
        elif not loaded_model and ll.get("model_path"):
            from pathlib import Path
            loaded_model = Path(ll["model_path"]).name

    gpu = None
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
            timeout=2.0,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        if out:
            first = out.splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 3:
                used_mb = float(parts[1])
                total_mb = float(parts[2])
                gpu = {
                    "name": parts[0],
                    "used_gb": round(used_mb / 1024.0, 1),
                    "total_gb": round(total_mb / 1024.0, 1),
                    "percent": int(round(used_mb * 100.0 / total_mb)) if total_mb > 0 else 0,
                }
    except Exception:
        gpu = None

    return {
        "gpu": gpu,
        "llama": {
            "ready": bool(ll.get("ready")),
            "running": bool(ll.get("running")),
            "managed": bool(ll.get("managed")),
            "engine": ll.get("engine") or "",
            "model": loaded_model,
            "port": ll.get("port"),
        },
    }


@router.post("/pick-path")
def pick_local_path(body: Optional[dict] = Body(default=None)):
    """開啟本機系統檔案／資料夾選擇器，回傳使用者選取的路徑。"""
    import tkinter as tk
    from tkinter import filedialog

    data = body or {}
    mode = str(data.get("mode") or "file").lower()
    title = str(data.get("title") or ("選擇資料夾" if mode == "dir" else "選擇檔案"))
    filetypes = data.get("filetypes")

    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if mode == "dir":
            picked = filedialog.askdirectory(title=title)
        else:
            ft = [("所有檔案", "*.*")]
            if isinstance(filetypes, list) and filetypes:
                ft = [(str(x[0]), str(x[1])) for x in filetypes if isinstance(x, (list, tuple)) and len(x) >= 2]
            picked = filedialog.askopenfilename(title=title, filetypes=ft)
        root.destroy()
        return {"path": str(picked or "")}
    except Exception as err:
        raise ApiError(400, "無法開啟本機選擇視窗：%s" % err, "pick_failed")


@router.get("/comfy/ping")
def comfy_ping():
    c = common.cfg()
    url = str((c.get("comfy") or {}).get("url") or "http://127.0.0.1:8188").rstrip("/")
    try:
        r = httpx.get(url + "/system_stats", timeout=3.0)
        return {"ok": 200 <= r.status_code < 300, "url": url, "status": r.status_code}
    except Exception as err:
        return {"ok": False, "url": url, "error": str(err)}


# ---- 診斷與即時同步 -------------------------------------------------------------------

@router.get("/doctor")
def system_doctor():
    """一鍵診斷：ONNX 加速、ComfyUI 與各 profile、修圖 workflow、llama.cpp、模型檔、嵌字字型（同 `python -m studio.cli doctor`）。"""
    from studio import doctor

    with common.guard("doctor_failed", 400):
        return doctor.run(common.cfg(), common.ROOT)


def _live_state(project: str):
    """目前的即時狀態：專案指紋、背景任務摘要、外部（CLI）任務。"""
    from studio import events

    root = Path(project) if project else None
    if root is not None and not root.is_dir():
        root = None
    jobs = [{"id": j.get("id"), "kind": j.get("kind"), "title": j.get("title"), "status": j.get("status")}
            for j in (_job_rows() or [])]
    return {"revision": events.revision(root) if root else "", "jobs": jobs,
            "external": events.external_tasks(root) if root else []}


def _job_rows():
    try:
        return [j.summary() if hasattr(j, "summary") else j for j in common.runner.jobs()]
    except Exception:
        return []


@router.get("/revision")
def system_revision(project: str = ""):
    """低頻輪詢的兜底：專案指紋變了就代表磁碟上有改動（SSE 斷線或漏事件時前端用它補）。"""
    return _live_state(project)


@router.get("/events")
async def system_events(request: Request, project: str = "", once: bool = False):
    """SSE：連上先送一次完整狀態（resync），之後只在專案指紋、任務或外部任務有變時送 state；每 15 秒一個 ping。
    once=true 只送一次就結束（測試與 curl 用）。"""
    import asyncio
    import json as _json

    from starlette.concurrency import run_in_threadpool

    def frame(event, data):
        return "event: %s\ndata: %s\n\n" % (event, _json.dumps(data, ensure_ascii=False))

    async def stream():
        last, idle = None, 0.0
        while True:
            if await request.is_disconnected():
                return
            state = await run_in_threadpool(_live_state, project)
            if last is None:
                yield frame("resync", state)
                if once:
                    return
            elif state != last:
                yield frame("state", state)
                idle = 0.0
            last = state
            await asyncio.sleep(1.5)
            idle += 1.5
            if idle >= 15:
                yield frame("ping", {"t": 0})
                idle = 0.0

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/comfy/workflow/scan", dependencies=[Depends(require_token)])
def comfy_workflow_scan(path: str = ""):
    """掃描自訂 workflow（ComfyUI API JSON）裡的 {{名稱}}／{{名稱:預設}} 佔位符，設定頁用它動態生成參數欄位。"""
    from modules.t2c import comfy as t2c_comfy

    p = Path(str(path or "").strip())
    if not str(path or "").strip() or p.suffix.lower() != ".json":
        raise ApiError(400, "請給 workflow 的 .json 檔路徑", "bad_workflow")
    if not p.is_file() or p.stat().st_size > 8 * 1024 * 1024:
        raise ApiError(400, "找不到檔案，或檔案太大（上限 8 MB）：%s" % p, "bad_workflow")
    with common.guard("bad_workflow", 400):
        wf = t2c_comfy.load_workflow(p)
        if not isinstance(wf, dict):
            raise t2c_comfy.ComfyError("workflow 最外層要是物件（ComfyUI 選單 Export (API)）")
        params = t2c_comfy.scan_placeholders(wf)
    builtin = list(t2c_comfy.BUILTIN_PARAMS) + ["image"]
    return {"ok": True, "placeholders": bool(params), "params": params, "builtin": builtin,
            "mode": "placeholders" if params else "ksampler-trace"}


@router.get("/comfy/models", dependencies=[Depends(require_token)])
def comfy_models(url: str = ""):
    """從 ComfyUI /object_info 抓回本機已安裝的 unet / clip / vae / lora / sampler / scheduler 清單。"""
    from modules.t2c import comfy as t2c_comfy

    c = common.cfg()
    base = (url or str((c.get("comfy") or {}).get("url") or "http://127.0.0.1:8188")).rstrip("/")
    _check_comfy_url(base, c)
    with common.guard("comfy_error", 400):
        lists = t2c_comfy.available_models(base, timeout=15)
    return {
        "ok": True,
        "url": base,
        "lists": lists,
        "guess": {
            "moss": t2c_comfy.guess_models("moss", lists),
            "anima": t2c_comfy.guess_models("anima", lists),
        },
    }


@router.get("/models")
def list_models():
    return models_mgr.catalog_status(common.cfg(), common.ROOT)


def _download_job(job, model_id: str):
    c = common.cfg()
    spec = models_mgr.get_spec(model_id)

    def on_progress(done: int, total: int):
        pct = min(99, int(done * 100 / total)) if total else 0
        job.set(
            phase="downloading",
            progress=(pct, 100),
            note="下載 %s（%.1f / %.1f MB）" % (
                spec["name"], done / (1024 * 1024), (total or 1) / (1024 * 1024),
            ),
        )

    job.set(phase="downloading", progress=(0, 100), note="準備下載 %s…" % spec["name"])
    path = models_mgr.download_model(
        model_id, c, common.ROOT, progress=on_progress,
        stop_check=lambda: bool(job.stopping),
    )
    job.set(progress=(100, 100), note="下載完成")
    return {"id": model_id, "path": str(path)}


@router.post("/models/{model_id}/download")
def start_model_download(model_id: str):
    with common.guard("unknown_model", 404):
        spec = models_mgr.get_spec(model_id)
    job = common.runner.start(
        _download_job, model_id, kind="model_download", title="下載模型：%s" % spec["name"]
    )
    return {"job": job.summary()}


@router.delete("/models/{model_id}")
def delete_model(model_id: str):
    with common.guard("model_error", 400):
        removed = models_mgr.delete_model(model_id, common.cfg(), common.ROOT)
    return {"ok": True, "removed": removed}


_PIP_GROUPS = {
    "video": {
        "title": "安裝動畫轉漫畫選配套件（requirements-video.txt）",
        "args": ["-r", "requirements-video.txt"],
    },
    "pdf": {
        "title": "安裝 PDF 匯入支援（pypdfium2）",
        "args": ["pypdfium2>=4.30"],
    },
}


def _pip_install_job(job, group: str):
    import subprocess
    import sys

    spec = _PIP_GROUPS[group]
    cmd = [sys.executable, "-m", "pip", "install", *spec["args"]]
    job.set(phase="installing", progress=(10, 100), note=spec["title"] + "…")
    proc = subprocess.run(
        cmd,
        cwd=str(common.ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError("pip 安裝失敗（code %d）：%s" % (proc.returncode, tail))
    job.set(progress=(100, 100), note="安裝完成")
    return {"group": group, "ok": True}


@router.post("/packages/install")
def install_optional_packages(body: Optional[dict] = Body(default=None)):
    group = str((body or {}).get("group") or "").strip().lower()
    spec = _PIP_GROUPS.get(group)
    if not spec:
        raise ApiError(400, "不支援的套件分組：%s" % group, "bad_group")
    job = common.runner.start(
        _pip_install_job, group, kind="pip_install", title=spec["title"]
    )
    return {"job": job.summary()}


@router.get("/update/info")
def update_info():
    from studio import updater
    c = common.cfg()
    ch = updater.normalize_channel((c.get("update") or {}).get("channel"))
    return {
        "current": updater.current_info(common.ROOT),
        "channel": ch,
        "status": updater.read_status(common.ROOT),
    }


@router.get("/update/check")
def update_check(channel: str = ""):
    from studio import updater
    c = common.cfg()
    ch = channel or (c.get("update") or {}).get("channel") or "stable"
    return updater.check_update(common.ROOT, ch)


@router.post("/update/apply")
def update_apply(request: Request, body: Optional[dict] = Body(default=None)):
    import os
    import threading
    from studio import updater

    data = body or {}
    c = common.cfg()
    ch = str(data.get("channel") or (c.get("update") or {}).get("channel") or "stable")
    port = int(data.get("port") or (request.url.port or 8010))
    with common.guard("update_error", 400):
        res = updater.start_update(common.ROOT, ch, port=port)

    if data.get("restart", True):
        def _exit_soon():
            import time
            time.sleep(0.8)
            os._exit(0)
        threading.Thread(target=_exit_soon, daemon=True).start()
    return res


@router.get("/jobs/history")
def jobs_history(limit: int = 50):
    from studio import jobs as studio_jobs
    return {"jobs": studio_jobs.list_history(limit=limit, jobs_dir=studio_jobs.runner.jobs_dir)}


@router.get("/jobs/history/{jid}")
def jobs_history_detail(jid: str):
    from studio import jobs as studio_jobs
    doc = studio_jobs.read_history(jid, jobs_dir=studio_jobs.runner.jobs_dir)
    if doc is None:
        raise ApiError(404, "找不到任務紀錄：%s" % jid, "not_found")
    return {"job": doc}
