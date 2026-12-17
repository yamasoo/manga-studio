import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "modules") not in sys.path:
    sys.path.insert(0, str(ROOT / "modules"))
if str(ROOT / "vendor" / "fekit" / "py") not in sys.path:
    sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))
import tempfile
from pathlib import Path
import unittest

from modules.t2c import workspace
from modules.t2c.project import ProjectError
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject


class CanonicalSourceTests(unittest.TestCase):
    def _project(self, tmp):
        return Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])

    def test_rewriting_unified_source_wins_over_old_root_copy(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            canonical = root / "source" / "novel" / "ch001.txt"
            canonical.parent.mkdir(parents=True, exist_ok=True)
            canonical.write_text("NEW", encoding="utf-8")
            legacy = root / "source" / "ch001.txt"
            legacy.write_text("OLD", encoding="utf-8")
            os.utime(legacy, (1_600_000_000, 1_600_000_000))      # 舊相容層留下的副本較舊
            os.utime(canonical, (1_700_000_000, 1_700_000_000))
            proj = UnifiedT2CProject(root)
            self.assertEqual(proj.load_source(1), "NEW")

    def test_newer_legacy_source_is_not_shadowed(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            canonical = root / "source" / "novel" / "ch001.txt"
            canonical.parent.mkdir(parents=True, exist_ok=True)
            canonical.write_text("OLD", encoding="utf-8")
            legacy = root / "source" / "ch001.txt"
            legacy.write_text("EDITED_BY_OLD_UI", encoding="utf-8")
            os.utime(canonical, (1_600_000_000, 1_600_000_000))
            os.utime(legacy, (1_700_000_000, 1_700_000_000))
            proj = UnifiedT2CProject(root)
            self.assertEqual(proj.load_source(1), "EDITED_BY_OLD_UI")

    def test_old_book_with_only_root_source_is_still_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            legacy = root / "source" / "ch001.txt"
            legacy.write_text("OLD", encoding="utf-8")
            proj = UnifiedT2CProject(root)
            self.assertEqual(proj.load_source(1), "OLD")

    def test_save_source_always_writes_canonical(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            (root / "source" / "ch001.txt").write_text("OLD", encoding="utf-8")
            proj = UnifiedT2CProject(root)
            path = workspace.save_source(proj, 1, "NEW TEXT")
            self.assertEqual(path, root / "source" / "novel" / "ch001.txt")
            self.assertEqual(proj.load_source(1), "NEW TEXT")

    def test_old_root_storyboard_still_readable_canonical_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            legacy_dir = root / "storyboard"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            legacy_dir.joinpath("ch001.json").write_text('{"pages": []}', encoding="utf-8")
            proj = UnifiedT2CProject(root)
            self.assertTrue(proj.read_storyboard_path(1) == legacy_dir / "ch001.json")
            self.assertEqual(proj.storyboard_path(1), root / "create" / "storyboard" / "ch001.json")

    def test_common_project_uses_adapter_and_does_not_write_on_open(self):
        from server.t2c_server.common import project as t2c_project
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            (root / "project.yaml").unlink()          # 舊書沒有 project.yaml 也要能開
            before = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
            proj = t2c_project(root)
            self.assertIsInstance(proj, UnifiedT2CProject)
            after = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
            self.assertEqual(before, after)
            self.assertFalse((root / "project.yaml").exists())

    def test_legacy_t2c_project_without_comic_json_still_opens(self):
        from server.t2c_server.common import project as t2c_project
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "legacy"
            (root / "source").mkdir(parents=True)
            (root / "project.yaml").write_text("title: Old\nstyle: jp_color\nreading: rtl\n", encoding="utf-8")
            (root / "source" / "ch001.txt").write_text("OLD BOOK", encoding="utf-8")
            proj = t2c_project(root)
            self.assertNotIsInstance(proj, UnifiedT2CProject)
            self.assertEqual(proj.load_source(1), "OLD BOOK")

    def test_chapter_numbers_sees_both_layouts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            (root / "source" / "novel").mkdir(parents=True, exist_ok=True)
            (root / "source" / "novel" / "ch001.txt").write_text("A", encoding="utf-8")
            (root / "plan").mkdir(parents=True, exist_ok=True)
            (root / "plan" / "ch002.json").write_text("{}", encoding="utf-8")
            proj = UnifiedT2CProject(root)
            self.assertEqual(workspace.chapter_numbers(proj), [1, 2])


if __name__ == "__main__":
    unittest.main()
