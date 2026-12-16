"""章節依賴指紋（build/deps/chNNN.json）：只回報 stale／hand_edited，不自動重生。"""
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

from modules.t2c import deps, outline
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject


class DepsTests(unittest.TestCase):
    def _proj(self, tmp):
        root = Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])
        proj = UnifiedT2CProject(root)
        src = root / "source" / "novel" / "ch001.txt"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text("原著一", encoding="utf-8")
        plan = proj.plan_path(1)
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps({"pages": []}), encoding="utf-8")
        return root, proj

    def test_record_and_check_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            deps.record(proj, 1, "plan")
            self.assertTrue((root / "build" / "deps" / "ch001.json").is_file())
            out = deps.check(proj, 1)
            self.assertEqual(out["stages"]["plan"]["state"], "ok")
            self.assertEqual(out["stages"]["script"]["state"], "missing")

    def test_source_change_marks_plan_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            deps.record(proj, 1, "plan")
            (root / "source" / "novel" / "ch001.txt").write_text("原著二", encoding="utf-8")
            out = deps.check(proj, 1)
            self.assertEqual(out["stages"]["plan"]["state"], "stale")
            self.assertIn("原著", out["stages"]["plan"]["reasons"])
            self.assertEqual(json.loads((root / "build" / "deps" / "ch001.json").read_text(encoding="utf-8"))["outputs"]["plan"]["upstream_hashes"]["source"], deps.fingerprints(proj, 1)["source"] and json.loads((root / "build" / "deps" / "ch001.json").read_text(encoding="utf-8"))["outputs"]["plan"]["upstream_hashes"]["source"])

    def test_outline_and_world_change_marks_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            outline.save_chapter_outline(root, 1, {"summary": "A", "beats": ["b"]})
            outline.save_world(root, {"setting": "S1"})
            deps.record(proj, 1, "plan")
            outline.save_chapter_outline(root, 1, {"summary": "B", "beats": ["b"]})
            out = deps.check(proj, 1)
            self.assertEqual(out["stages"]["plan"]["state"], "stale")
            self.assertIn("章綱", out["stages"]["plan"]["reasons"])
            deps.record(proj, 1, "plan")
            outline.save_world(root, {"setting": "S2"})
            out = deps.check(proj, 1)
            self.assertIn("世界觀", out["stages"]["plan"]["reasons"])

    def test_hand_edited_output_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            deps.record(proj, 1, "plan")
            proj.plan_path(1).write_text(json.dumps({"pages": [1]}), encoding="utf-8")
            out = deps.check(proj, 1)
            self.assertEqual(out["stages"]["plan"]["state"], "hand_edited")

    def test_untracked_existing_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            out = deps.check(proj, 1)
            self.assertEqual(out["stages"]["plan"]["state"], "untracked")

    def test_script_stale_after_plan_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, proj = self._proj(tmp)
            script = proj.script_path(1); script.parent.mkdir(parents=True, exist_ok=True); script.write_text("## 第 1 頁", encoding="utf-8")
            deps.record(proj, 1, "plan")
            deps.record(proj, 1, "script")
            proj.plan_path(1).write_text(json.dumps({"pages": [1, 2]}), encoding="utf-8")
            out = deps.check(proj, 1)
            self.assertEqual(out["stages"]["script"]["state"], "stale")
            self.assertIn("改編規劃", out["stages"]["script"]["reasons"])


if __name__ == "__main__":
    unittest.main()
