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
    def test_canonical_then_legacy_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])
            proj = UnifiedT2CProject(root)
            canonical = root / "create" / "composed" / "ch001"
            canonical.mkdir(parents=True, exist_ok=True)
            self.assertEqual(compose.pages_dir(proj, 1), canonical)
            legacy = root / "pages" / "ch002"
            legacy.mkdir(parents=True, exist_ok=True)
            self.assertEqual(compose.pages_dir(proj, 2), legacy)
            # 兩邊都存在時 canonical 優先；都沒有時回 canonical（寫入位置）
            legacy1 = root / "pages" / "ch001"
            legacy1.mkdir(parents=True, exist_ok=True)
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
