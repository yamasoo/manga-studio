"""outline_api 端點函式（直接呼叫，不經 HTTP）：儲存、驗證與 overview。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from fekit import ApiError
from studio import project as studio_project
from server.t2c_server import outline_api

BOOK = {"logline": "a", "main_plot": "b", "theme": "c", "tone": "d", "world_rules": "e", "character_arcs": "f"}


class OutlineApiTests(unittest.TestCase):
    def _root(self, tmp):
        return Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])

    def test_book_roundtrip_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            res = outline_api.post_book({"project": str(root), "book": BOOK})
            self.assertEqual(res["book"]["logline"], "a")
            self.assertEqual(outline_api.get_book(str(root))["book"]["theme"], "c")
            with self.assertRaises(ApiError) as err:
                outline_api.post_book({"project": str(root), "book": dict(BOOK, theme="")})
            self.assertIn("主題", err.exception.message)

    def test_volume_and_chapter_and_world(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            vol = outline_api.post_volume({"project": str(root), "no": 1, "volume": {"title": "第一卷", "goal": "g", "chapters": [{"no": 1, "function": "起"}]}})
            self.assertEqual(vol["volumes"][0]["title"], "第一卷")
            ch = outline_api.post_chapter({"project": str(root), "chapter": 2, "outline": {"title": "相遇", "volume": 1, "summary": "s", "beats": ["b1"], "hook": "h"}})
            self.assertEqual(ch["outline"]["chapter"], 2)
            w = outline_api.post_world({"project": str(root), "world": {"setting": "浮空島", "rules": ["r1"]}})
            self.assertEqual(w["world"]["setting"], "浮空島")
            overview = outline_api.outline_overview(str(root))
            self.assertEqual(overview["volumes"][0]["no"], 1)
            self.assertIn(2, overview["outlines"])
            self.assertEqual(overview["world"]["rules"], ["r1"])
            self.assertIn(1, overview["chapters"])
            removed = outline_api.delete_volume({"project": str(root), "no": 1})
            self.assertTrue(removed["removed"])
            removed_ch = outline_api.delete_chapter({"project": str(root), "chapter": 2})
            self.assertTrue(removed_ch["removed"])

    def test_missing_project_is_reported(self):
        with self.assertRaises(ApiError):
            outline_api.get_world("")


if __name__ == "__main__":
    unittest.main()
