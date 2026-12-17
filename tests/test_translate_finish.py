"""漫畫翻譯／嵌字的可選組版後處理：finish 預設 off，有開才先套在底圖再畫字。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from modules.c2t import typeset
from modules.t2c import translate_finish, workspace
from studio import project as studio_project


class TranslateFinishTests(unittest.TestCase):
    def _project(self, tmp):
        root = Path(studio_project.create_project(Path(tmp), "T", kind="comic", style="jp_bw")["path"])
        page = root / "source" / "pages" / "p001.png"
        page.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (64, 64), (200, 190, 170))
        for x in range(8, 56, 8):
            for y in range(8, 56, 8):
                for dx in range(4):
                    for dy in range(4):
                        img.putpixel((x + dx, y + dy), (40, 30, 30))
        img.save(page, format="PNG")
        return root, page

    def _capture(self):
        calls = []
        def fake(path, ocr_data, *, reading="rtl", clean_base=False):
            p = Path(path)
            calls.append({"path": p, "bytes": p.read_bytes(), "reading": reading, "clean_base": clean_base, "exists": p.is_file()})
            return b"OUT"
        return calls, fake

    def test_finish_off_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, page = self._project(tmp)
            calls, fake = self._capture()
            original = typeset.render_page_png_bytes
            typeset.render_page_png_bytes = fake
            try:
                out = translate_finish.render_page_png(root, 1, page, {"page": 1, "panels": []}, reading="rtl", clean_base=True)
            finally:
                typeset.render_page_png_bytes = original
            self.assertEqual(out, b"OUT")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["path"], page)
            self.assertTrue(calls[0]["clean_base"])

    def test_finish_on_applies_to_base_before_typeset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, page = self._project(tmp)
            workspace.set_finish(SimpleNamespace(root=root), {"mode": "screentone"})
            calls, fake = self._capture()
            original = typeset.render_page_png_bytes
            typeset.render_page_png_bytes = fake
            try:
                out = translate_finish.render_page_png(root, 1, page, {"page": 1, "panels": []}, reading="rtl", clean_base=True)
            finally:
                typeset.render_page_png_bytes = original
            self.assertEqual(out, b"OUT")
            self.assertEqual(len(calls), 1)
            self.assertNotEqual(calls[0]["path"], page)
            self.assertTrue(calls[0]["exists"])
            self.assertNotEqual(calls[0]["bytes"], page.read_bytes())      # 底圖已被組版後處理
            self.assertTrue(calls[0]["clean_base"])
            self.assertFalse(calls[0]["path"].exists())                     # 暫存檔用完就刪

    def test_unknown_finish_config_falls_back_to_plain_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, page = self._project(tmp)
            (root / "project.yaml").write_text("title: T\nstyle_preset: mono\nfinish:\n  mode: bogus\n", encoding="utf-8")
            calls, fake = self._capture()
            original = typeset.render_page_png_bytes
            typeset.render_page_png_bytes = fake
            try:
                out = translate_finish.render_page_png(root, 1, page, {"page": 1, "panels": []})
            finally:
                typeset.render_page_png_bytes = original
            self.assertEqual(out, b"OUT")
            self.assertEqual(calls[0]["path"], page)


if __name__ == "__main__":
    unittest.main()
