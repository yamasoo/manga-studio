"""雙通道自更新模組（stable=main / dev=dev）：支援 Git 與 Zipball 退回、外部更新程序防 Windows 鎖檔。

設計重點：
- 保護使用者資料：config.json、.env、projects/、models/、build/、.studio/、.venv/ 一律不覆蓋。
- Git 模式下若有未提交變更（dirty），拒絕自動 pull 並提示使用者先處理變更。
- 更新程序以獨立行程（detached subprocess）執行：等待後端釋放檔案後更新、比對 requirements.txt 決定是否重裝套件，完成後自動重啟 run.py。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO = "yamasoo/manga-studio"
CHANNELS = {
    "stable": "main",
    "dev": "dev",
}
PROTECTED_TOP = (
    ".git",
    ".venv",
    ".env",
    "config.json",
    "config.json.bak",
    "projects",
    "models",
    "build",
    ".studio",
    "Claude outputs",
    "_to_delete",
)
USER_AGENT = "comic-studio-updater/1.0"
STATUS_REL = Path(".studio") / "update_status.json"


def normalize_channel(channel: str | None) -> str:
    val = str(channel or "stable").strip().lower()
    return val if val in CHANNELS else "stable"


def target_branch(channel: str | None) -> str:
    return CHANNELS[normalize_channel(channel)]


def _run_git(root: Path, args: list[str], timeout: float = 15.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except Exception as err:
        return -1, "", str(err)


def current_info(root: Path) -> dict[str, Any]:
    root = Path(root)
    is_git = (root / ".git").exists()
    version = ""
    ver_file = root / "VERSION"
    if ver_file.is_file():
        version = ver_file.read_text(encoding="utf-8", errors="ignore").strip()

    branch = ""
    commit = ""
    dirty = False
    if is_git:
        rc, out, _ = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
        if rc == 0:
            branch = out
        rc, out, _ = _run_git(root, ["rev-parse", "--short", "HEAD"])
        if rc == 0:
            commit = out
        rc, out, _ = _run_git(root, ["status", "--porcelain", "-uno"])
        if rc == 0:
            dirty = bool(out.strip())
        if not version:
            rc, out, _ = _run_git(root, ["describe", "--tags", "--abbrev=0"])
            if rc == 0 and out:
                version = out
    else:
        meta_path = root / STATUS_REL
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                commit = str(meta.get("commit") or "")[:7]
            except Exception:
                pass

    return {
        "is_git": is_git,
        "version": version or commit or "dev",
        "branch": branch,
        "commit": commit,
        "dirty": dirty,
        "repo": REPO,
    }


def read_status(root: Path) -> dict[str, Any]:
    p = Path(root) / STATUS_REL
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_status(root: Path, data: dict[str, Any]) -> None:
    p = Path(root) / STATUS_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_update(root: Path, channel: str | None = "stable") -> dict[str, Any]:
    root = Path(root)
    ch = normalize_channel(channel)
    br = target_branch(ch)
    info = current_info(root)
    res: dict[str, Any] = {
        "ok": True,
        "channel": ch,
        "target_branch": br,
        "mode": "git" if info["is_git"] else "zip",
        "current_version": info["version"],
        "current_branch": info["branch"],
        "current_commit": info["commit"],
        "dirty": info["dirty"],
        "latest_commit": "",
        "behind": 0,
        "has_update": False,
        "notes": [],
        "error": "",
    }

    if info["is_git"]:
        rc, _, err = _run_git(root, ["fetch", "origin", br, "--quiet"], timeout=20.0)
        if rc != 0:
            res["ok"] = False
            res["error"] = "無法連線至 origin/%s：%s" % (br, err or "fetch failed")
            return res
        rc, remote_sha, _ = _run_git(root, ["rev-parse", "--short", f"origin/{br}"])
        if rc == 0:
            res["latest_commit"] = remote_sha
        rc, cnt_out, _ = _run_git(root, ["rev-list", "--count", f"HEAD..origin/{br}"])
        if rc == 0 and cnt_out.isdigit():
            res["behind"] = int(cnt_out)
            res["has_update"] = res["behind"] > 0
        if res["has_update"]:
            rc, log_out, _ = _run_git(root, ["log", "--oneline", "-n", "10", f"HEAD..origin/{br}"])
            if rc == 0 and log_out:
                res["notes"] = [line.strip() for line in log_out.splitlines() if line.strip()]
        return res

    # 非 Git 環境：透過 GitHub API 查詢最新 commit
    api_url = f"https://api.github.com/repos/{REPO}/commits/{br}"
    req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        sha = str(payload.get("sha") or "")[:7]
        msg = str((payload.get("commit") or {}).get("message") or "").splitlines()[0:1]
        res["latest_commit"] = sha
        res["notes"] = msg
        res["has_update"] = bool(sha and sha != info["commit"])
    except Exception as err:
        res["ok"] = False
        res["error"] = "查詢 GitHub 最新版本失敗：%s" % err
    return res


def _build_worker_script() -> str:
    return r'''import hashlib, json, os, shutil, subprocess, sys, time, urllib.request, zipfile
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
root = Path(cfg["root"])
branch = cfg["branch"]
mode = cfg["mode"]
repo = cfg["repo"]
py = cfg["python"]
port = cfg.get("port", 8010)
protected = set(cfg["protected"])
status_path = root / ".studio" / "update_status.json"

def set_status(state, msg="", **extra):
    status_path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"state": state, "message": msg, "updated_at": int(time.time()), **extra}
    status_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

def sha256(p):
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""

try:
    set_status("waiting", "等待主程式結束…")
    time.sleep(2.0)
    req_before = sha256(root / "requirements.txt")
    new_commit = ""

    if mode == "git":
        cur_proc = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
        cur_branch = (cur_proc.stdout or "").strip()
        if cur_branch and cur_branch != branch:
            set_status("updating", f"切換分支：{cur_branch} → {branch}…")
            co = subprocess.run(["git", "checkout", branch], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
            if co.returncode != 0:
                raise RuntimeError((co.stderr or co.stdout or f"git checkout {branch} failed").strip()[-400:])
        set_status("updating", f"執行 git pull origin {branch}…")
        proc = subprocess.run(["git", "pull", "--ff-only", "origin", branch], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "git pull failed").strip()[-400:])
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
        new_commit = (rev.stdout or "").strip()
    else:
        url = f"https://github.com/{repo}/archive/refs/heads/{branch}.zip"
        set_status("downloading", f"下載 {branch} 更新壓縮檔…")
        tmp_zip = root / ".studio" / "_update.zip"
        tmp_dir = root / ".studio" / "_update_extract"
        tmp_zip.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "comic-studio-updater/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(tmp_zip, "wb") as f:
            shutil.copyfileobj(resp, f)
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            zf.extractall(tmp_dir)
        subs = [p for p in tmp_dir.iterdir() if p.is_dir()]
        src_root = subs[0] if subs else tmp_dir
        set_status("updating", "套用更新檔案（保留設定與作品資料）…")
        for item in src_root.iterdir():
            if item.name in protected:
                continue
            dst = root / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)
        tmp_zip.unlink(missing_ok=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    req_after = sha256(root / "requirements.txt")
    if req_after and req_after != req_before:
        set_status("installing", "偵測到 requirements.txt 變更，安裝相依套件…")
        pip = subprocess.run([py, "-m", "pip", "install", "-r", "requirements.txt"], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
        if pip.returncode != 0:
            raise RuntimeError("pip install failed: " + (pip.stderr or pip.stdout or "")[-300:])

    set_status("restarting", "更新完成，正在重新啟動 Comic Studio…", commit=new_commit)
    set_status("done", "已完成更新並啟動服務", commit=new_commit)
except Exception as err:
    set_status("error", str(err))
finally:
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([py, str(root / "run.py"), "--port", str(port), "--no-open"], cwd=str(root), creationflags=flags, close_fds=True)
'''


def start_update(root: Path, channel: str | None = "stable", port: int = 8010) -> dict[str, Any]:
    root = Path(root).resolve()
    ch = normalize_channel(channel)
    br = target_branch(ch)
    info = current_info(root)
    if info["is_git"] and info["dirty"]:
        raise RuntimeError("偵測到尚未提交的本機修改（dirty working tree），為避免覆蓋你的改動，請先 commit 或 stash 後再更新。")

    worker_dir = Path(tempfile.gettempdir()) / "comic_studio_updater"
    worker_dir.mkdir(parents=True, exist_ok=True)
    worker_py = worker_dir / "apply_update.py"
    worker_cfg = worker_dir / "job.json"
    worker_py.write_text(_build_worker_script(), encoding="utf-8")
    worker_cfg.write_text(
        json.dumps(
            {
                "root": str(root),
                "branch": br,
                "mode": "git" if info["is_git"] else "zip",
                "repo": REPO,
                "python": sys.executable,
                "port": int(port or 8010),
                "protected": list(PROTECTED_TOP),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    _write_status(root, {"state": "queued", "message": "已啟動外部更新程序…", "channel": ch, "branch": br})
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([sys.executable, str(worker_py), str(worker_cfg)], cwd=str(worker_dir), creationflags=flags, close_fds=True)
    return {"ok": True, "channel": ch, "branch": br, "mode": "git" if info["is_git"] else "zip"}
