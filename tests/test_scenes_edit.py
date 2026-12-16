"""切對話（scenes）可編輯：workspace.save_scenes、API、規劃提示詞吃帳本。"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from fekit import ApiError
from modules.t2c import adapt, annotate, prompts, workspace
from server.t2c_server import project_api
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject

SOURCE = "阿明走進圖書館。裡面很安靜。\n\n「你來了。」館長說。"


class ScenesEditTests(unittest.TestCase):
    def _prepared(self, tmp):
        root = Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])
        chars = root / "bible" / "characters"
        chars.mkdir(parents=True, exist_ok=True)
        (chars / "hero.md").write_text(
            "---\nid: hero\nname: 阿明\nlook_en: A tall young man with short black hair\n---\n", encoding="utf-8")
        (chars / "chief.md").write_text(
            "---\nid: chief\nname: 館長\nlook_en: An old librarian with round glasses\n---\n", encoding="utf-8")
        locs = root / "bible" / "locations"
        locs.mkdir(parents=True, exist_ok=True)
        (locs / "library.md").write_text(
            "---\nid: library\nname: 圖書館\nlook_en: A quiet old library\n---\n", encoding="utf-8")
        proj = UnifiedT2CProject(root)
        workspace.save_source(proj, 1, SOURCE)
        return proj

    def _scene_doc(self, proj):
        paragraphs = annotate.split_paragraphs(proj.load_source(1))
        ops = {"scenes": [{
            "title": "圖書館",
            "location": "library",
            "setting_en": "A quiet old library in the afternoon.",
            "cast": [{"id": "hero"}, {"id": "chief"}],
            "ops": [
                {"k": "n", "p": 1, "t": "阿明走進圖書館。裡面很安靜。"},
                {"k": "d", "p": 2, "s": "chief", "t": "你來了。"},
            ],
        }]}
        expanded = annotate.expand(ops, proj, 1, paragraphs, "第一章")
        self.assertEqual([str(i) for i in expanded.issues], [])
        return expanded.scene_doc

    def test_save_scenes_writes_canonical_path_and_updates_fidelity(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            doc = self._scene_doc(proj)
            path, issues = workspace.save_scenes(proj, 1, doc)
            self.assertEqual(path, proj.scenes_path(1))
            self.assertEqual(path, proj.root / "create" / "scenes" / "ch001.json")
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["chapter"], 1)
            self.assertEqual(saved["version"], annotate.SCHEMA_VERSION)
            self.assertEqual(saved["scenes"][0]["lines"][1]["text"], "你來了。")
            self.assertFalse(path.with_name(path.name + ".tmp").exists())
            self.assertFalse([i for i in issues if i["level"] == "error"])
            report = proj.root / "build" / "adapt" / "ch001_scenes_fidelity.md"
            first = report.read_text(encoding="utf-8")
            self.assertIn("# 切對話忠實度報告：第一章", first)
            self.assertIn("對話 1 句", first)

            edited = copy.deepcopy(doc)
            edited["scenes"][0]["lines"][1] = {"type": "narration", "text": "你來了。", "source_para": 2}
            path2, issues2 = workspace.save_scenes(proj, 1, edited)
            self.assertEqual(path2, path)
            self.assertFalse([i for i in issues2 if i["level"] == "error"])
            second = report.read_text(encoding="utf-8")
            self.assertNotEqual(first, second)
            self.assertIn("對話 0 句", second)
            self.assertEqual(proj.load_scenes(1)["scenes"][0]["lines"][1]["type"], "narration")

    def test_invalid_scenes_are_rejected_without_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            doc = self._scene_doc(proj)
            bad = copy.deepcopy(doc)
            bad["scenes"][0]["lines"][0]["text"] = "阿明跑進圖書館。"
            with self.assertRaises(workspace.WorkspaceError) as err:
                workspace.save_scenes(proj, 1, bad)
            message = str(err.exception)
            self.assertIn("沒有存檔", message)
            self.assertIn("不是段落", message)
            self.assertFalse(proj.scenes_path(1).exists())
            self.assertFalse((proj.root / "build" / "adapt" / "ch001_scenes_fidelity.md").exists())

            workspace.save_scenes(proj, 1, doc)
            before = proj.scenes_path(1).read_text(encoding="utf-8")
            with self.assertRaises(workspace.WorkspaceError):
                workspace.save_scenes(proj, 1, bad)
            self.assertEqual(proj.scenes_path(1).read_text(encoding="utf-8"), before)

            missing = copy.deepcopy(doc)
            missing["scenes"][0]["lines"].pop(1)
            with self.assertRaises(workspace.WorkspaceError) as err2:
                workspace.save_scenes(proj, 1, missing)
            self.assertIn("原著有 1 段沒用到", str(err2.exception))
            with self.assertRaises(workspace.WorkspaceError):
                workspace.save_scenes(proj, 1, "[not json")
            with self.assertRaises(workspace.WorkspaceError):
                workspace.save_scenes(proj, 1, None)

    def test_api_scenes_post_and_get_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            doc = self._scene_doc(proj)
            res = project_api.scenes_save({"project": str(proj.root), "chapter": 1, "scenes": doc})
            self.assertEqual(res["path"], str(proj.scenes_path(1)))
            self.assertEqual(res["scenes"]["scenes"][0]["lines"][1]["text"], "你來了。")
            self.assertEqual(res["issues"], [])
            got = project_api.scenes_get(project=str(proj.root), chapter_no=1)
            self.assertTrue(got["exists"])
            self.assertEqual(got["path"], res["path"])
            self.assertEqual(got["scenes"]["scenes"][0]["title"], "圖書館")
            self.assertIn("忠實度報告", got["fidelity"])
            bad = copy.deepcopy(doc)
            bad["scenes"][0]["lines"][0]["text"] = "改寫過的文字。"
            with self.assertRaises(ApiError) as err:
                project_api.scenes_save({"project": str(proj.root), "chapter": 1, "scenes": bad})
            self.assertIn("沒有存檔", err.exception.message)

    def test_plan_messages_includes_scenes_only_when_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            doc = self._scene_doc(proj)
            source = proj.load_source(1)
            base = prompts.plan_messages(proj, source, proj.pages(), chapter=1)
            self.assertEqual(base, prompts.plan_messages(proj, source, proj.pages(), chapter=1, scenes=None))
            self.assertNotIn("切對話帳本", base[1]["content"])
            with_scenes = prompts.plan_messages(proj, source, proj.pages(), chapter=1, scenes=doc)
            user = with_scenes[1]["content"]
            self.assertIn("## 切對話帳本", user)
            self.assertIn("旁白：阿明走進圖書館。裡面很安靜。〔p1〕", user)
            self.assertIn("chief：你來了。〔p2〕", user)
            self.assertIn("原著開始", user)

    def test_plan_prompt_and_run_plan_load_scenes_and_tolerate_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            doc = self._scene_doc(proj)
            workspace.save_scenes(proj, 1, doc)
            adapter = adapt.Adapter(proj, prov=object())
            content = adapter.plan_prompt(1)[1]["content"]
            self.assertIn("## 切對話帳本", content)
            self.assertIn("chief：你來了。〔p2〕", content)

            captured = {}
            def fake_plan_messages(project, source, pages_data, want_pages=None, title_hint="", chapter=None, scenes=None):
                captured["scenes"] = scenes
                return [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
            def fake_generate(chapter, stage, label, messages, validate, as_json=True):
                return {"title": "T", "summary": "s", "pages": [], "omitted": [], "unlisted_characters": []}
            with patch.object(adapt.prompts, "plan_messages", fake_plan_messages), patch.object(adapter, "_generate", fake_generate):
                adapter.run_plan(1)
                self.assertIsInstance(captured["scenes"], dict)
                self.assertEqual(captured["scenes"]["scenes"][0]["title"], "圖書館")
                proj.scenes_path(1).write_text("not json", encoding="utf-8")
                captured.clear()
                adapter.run_plan(1, force=True)
                self.assertIsNone(captured["scenes"])


if __name__ == "__main__":
    unittest.main()
