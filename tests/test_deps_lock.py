"""章節產物鎖定：deps.set_lock／is_locked、/api/deps/lock 與背景任務拒絕重生成。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from modules.t2c import deps
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject


class LockTests(unittest.TestCase):
    def _proj(self, tmp):
        root = Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])
        proj = UnifiedT2CProject(root)
        src = root / "source" / "novel" / "ch001.txt"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("原著", encoding="utf-8")
        plan = proj.plan_path(1)
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps({"pages": []}), encoding="utf-8")
        return root, proj

    def test_lock_toggle_and_check_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            deps.record(proj, 1, "plan")
            self.assertFalse(deps.is_locked(proj, 1, "plan"))
            deps.set_lock(proj, 1, "plan", True)
            self.assertTrue(deps.is_locked(proj, 1, "plan"))
            out = deps.check(proj, 1)
            self.assertTrue(out["stages"]["plan"]["locked"])
            self.assertFalse(out["stages"]["script"]["locked"])
            deps.set_lock(proj, 1, "plan", False)
            self.assertFalse(deps.is_locked(proj, 1, "plan"))

    def test_lock_untracked_stage_records_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            deps.set_lock(proj, 1, "plan", True)
            self.assertTrue(deps.is_locked(proj, 1, "plan"))
            self.assertEqual(deps.check(proj, 1)["stages"]["plan"]["state"], "ok")

    def test_lock_does_not_block_when_output_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            deps.set_lock(proj, 1, "script", True)
            out = deps.check(proj, 1)["stages"]["script"]
            self.assertEqual(out["state"], "missing")
            self.assertTrue(out["locked"])

    def test_unknown_stage_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            with self.assertRaises(ValueError):
                deps.set_lock(proj, 1, "bogus", True)

    def test_adapt_task_refuses_locked_stage(self):
        from server.t2c_server import tasks
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            deps.record(proj, 1, "plan")
            deps.set_lock(proj, 1, "plan", True)
            with self.assertRaises(tasks.JobError):
                tasks.adapt_task(None, str(root), 1, "plan", force=True)
            deps.set_lock(proj, 1, "plan", False)
            self.assertEqual(tasks._stage_lock_name("annotate"), "scenes")

    def test_deps_api_lock_roundtrip(self):
        from server.t2c_server import deps_api
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            deps.record(proj, 1, "plan")
            res = deps_api.deps_lock({"project": str(root), "chapter": 1, "stage": "plan", "locked": True})
            self.assertTrue(res["locked"])
            self.assertTrue(deps_api.deps_status(str(root), 1)["stages"]["plan"]["locked"])
            res2 = deps_api.deps_lock({"project": str(root), "chapter": 1, "stage": "plan", "locked": False})
            self.assertFalse(res2["locked"])


if __name__ == "__main__":
    unittest.main()
