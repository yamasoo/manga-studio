"""統一專案的頁面輸出位置：compose.pages_dir 走 adapter 的 create/composed，舊書 pages/chNNN 仍可讀。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from modules.t2c import compose
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject


class PagesDirTests(unittest.TestCase):
    def test_newest_directory_wins_and_single_side_falls_back(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])
            proj = UnifiedT2CProject(root)
            canonical = root / "create" / "composed" / "ch001"
            canonical.mkdir(parents=True, exist_ok=True)
            (canonical / "p001.png").write_bytes(b"c")
            self.assertEqual(compose.pages_dir(proj, 1), canonical)
            legacy = root / "pages" / "ch002"
            legacy.mkdir(parents=True, exist_ok=True)
            self.assertEqual(compose.pages_dir(proj, 2), legacy)
            # 兩邊都有：用檔案較新的那一邊（避免舊副本蓋掉新頁面）
            legacy1 = root / "pages" / "ch001"
            legacy1.mkdir(parents=True, exist_ok=True)
            (legacy1 / "p001.png").write_bytes(b"l")
            os.utime(canonical / "p001.png", (1_600_000_000, 1_600_000_000))
            os.utime(legacy1 / "p001.png", (1_700_000_000, 1_700_000_000))
            self.assertEqual(compose.pages_dir(proj, 1), legacy1)
            os.utime(canonical / "p001.png", (1_800_000_000, 1_800_000_000))
            self.assertEqual(compose.pages_dir(proj, 1), canonical)
            self.assertEqual(compose.pages_dir(proj, 3), root / "create" / "composed" / "ch003")

    def test_base_project_keeps_root_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])
            from modules.t2c.project import Project
            proj = Project(root)
            self.assertEqual(compose.pages_dir(proj, 1), root / "pages" / "ch001")

    def test_exception_classes_are_single_identity(self):
        import modules.t2c.project as mproject
        from modules.t2c import workspace as mworkspace
        from server.t2c_server import common as t2c_common
        self.assertIn(mproject.ProjectError, t2c_common.CORE_ERRORS)
        self.assertIn(mworkspace.WorkspaceError, t2c_common.CORE_ERRORS)


if __name__ == "__main__":
    unittest.main()
