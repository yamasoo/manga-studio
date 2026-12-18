"""統一背景任務佇列（基於 fekit.JobRunner，並自動將每筆任務的完整 log 永久落盤至 .studio/jobs/）。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from fekit import JobRunner

from . import config as studio_config

JOBS_DIR = studio_config.ROOT / ".studio" / "jobs"
KEEP_HISTORY = 100


def _persist_job(job, jobs_dir: Path = JOBS_DIR) -> None:
    try:
        jobs_dir.mkdir(parents=True, exist_ok=True)
        snap = job.patch(since=0)
        payload = {
            "id": snap.get("id") or job.id,
            "kind": snap.get("kind") or getattr(job, "kind", ""),
            "title": snap.get("title") or getattr(job, "title", ""),
            "status": snap.get("status") or getattr(job, "status", ""),
            "phase": snap.get("phase") or "",
            "note": snap.get("note") or "",
            "error": snap.get("error"),
            "result": snap.get("result"),
            "started_at": snap.get("started_at"),
            "ended_at": snap.get("ended_at") or time.time(),
            "saved_at": time.time(),
            "log": snap.get("log") or [],
            "stream": snap.get("stream") or [],
        }
        dst = jobs_dir / ("%s.json" % payload["id"])
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(dst)
        # 清理超過上限的舊紀錄
        files = sorted(jobs_dir.glob("*.json"), key=_mtime, reverse=True)
        for old in files[KEEP_HISTORY:]:
            try:
                old.unlink()
            except OSError:
                pass
    except Exception:
        pass


class PersistentJobRunner(JobRunner):
    def __init__(self, *args, jobs_dir: Path = JOBS_DIR, **kwargs):
        super().__init__(*args, **kwargs)
        self.jobs_dir = Path(jobs_dir)

    def _run(self, job, fn, args, kwargs):
        try:
            return super()._run(job, fn, args, kwargs)
        finally:
            _persist_job(job, self.jobs_dir)


def _mtime(path: Path) -> float:
    """檔案可能在排序途中被清理掉（舊紀錄修剪、另一個程序），消失的當成最舊。"""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def list_history(limit: int = 50, jobs_dir: Path = JOBS_DIR) -> list[dict]:
    d = Path(jobs_dir)
    if not d.is_dir():
        return []
    files = sorted(d.glob("*.json"), key=_mtime, reverse=True)
    out = []
    for p in files[: max(1, int(limit))]:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({
            "id": data.get("id", p.stem),
            "kind": data.get("kind", ""),
            "title": data.get("title", p.stem),
            "status": data.get("status", ""),
            "note": data.get("note", ""),
            "error": data.get("error"),
            "started_at": data.get("started_at"),
            "ended_at": data.get("ended_at"),
            "log_count": len(data.get("log") or []),
        })
    return out


def read_history(job_id: str, jobs_dir: Path = JOBS_DIR) -> dict | None:
    clean = str(job_id or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        return None
    p = Path(jobs_dir) / ("%s.json" % clean)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


runner = PersistentJobRunner(queue=True)
