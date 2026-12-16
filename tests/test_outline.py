"""書本企劃／卷綱／章綱／世界觀：資料模組與提示詞注入。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from modules.t2c import outline, prompts
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject


BOOK = {
    "logline": "少年在浮空島尋找失落的機械心臟",
    "main_plot": "主角離島冒險，最後回到故鄉",
    "theme": "成長與放手",
    "tone": "溫暖冒險",
    "world_rules": "浮空島靠蒸氣懸浮",
    "character_arcs": "主角從怕事變得有擔當",
}


def _project(tmp):
    return Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])


class OutlineModuleTests(unittest.TestCase):
    def test_book_requires_all_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp)
            partial = dict(BOOK); partial.pop("main_plot")
            with self.assertRaises(outline.OutlineError) as err:
                outline.save_book(root, partial)
            self.assertIn("主線", str(err.exception))
            saved = outline.save_book(root, BOOK)
            self.assertEqual(saved["logline"], BOOK["logline"])
            self.assertTrue((root / "story" / "book.yaml").is_file())
            self.assertEqual(outline.load_book(root)["theme"], BOOK["theme"])

    def test_volume_allocation_sorted_and_duplicates_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp)
            vol = outline.save_volume(root, 1, {"title": "第一卷","goal": "建立世界",
                "chapters": [{"no": 3, "function": "轉", "page_budget": 20}, {"no": 1, "function": "起"}],
                "foreshadow": ["神祕的鑰匙"], "payoff": ["第一章回收"]})
            self.assertEqual([c["no"] for c in vol["chapters"]], [1, 3])
            self.assertEqual(vol["chapters"][0]["function"], "起")
            self.assertTrue((root / "story" / "volumes" / "vol001.yaml").is_file())
            self.assertEqual(outline.list_volumes(root)[0]["title"], "第一卷")
            with self.assertRaises(outline.OutlineError):
                outline.save_volume(root, 2, {"title": "x", "goal": "y", "chapters": [{"no": 1}, {"no": 1}]})
            with self.assertRaises(outline.OutlineError):
                outline.save_volume(root, 3, {"title": "", "goal": ""})

    def test_chapter_outline_can_exist_before_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp)
            saved = outline.save_chapter_outline(root, 2, {"title": "相遇", "volume": 1,
                "summary": "主角遇到旅人", "beats": ["登場", "衝突"], "hook": "他認出鑰匙"})
            self.assertEqual(saved["chapter"], 2)
            self.assertEqual(saved["beats"], ["登場", "衝突"])
            self.assertTrue((root / "outline" / "ch002.yaml").is_file())
            self.assertEqual(outline.load_chapter_outline(root, 2)["hook"], "他認出鑰匙")
            self.assertIn(2, outline.list_chapter_outlines(root))
            with self.assertRaises(outline.OutlineError):
                outline.save_chapter_outline(root, 3, {"title": "空"})

    def test_world_normalization(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp)
            world = outline.save_world(root, {"setting": "浮空島", "rules": ["蒸氣", "沒有魔法"],
                "factions": ["工坊", {"name": "議會", "summary": "統治者"}], "notes": "備註"})
            self.assertEqual(world["factions"][0], {"name": "工坊", "summary": ""})
            self.assertEqual(world["factions"][1]["summary"], "統治者")
            self.assertTrue((root / "bible" / "world.yaml").is_file())
            self.assertEqual(outline.load_world(root)["rules"], ["蒸氣", "沒有魔法"])


class PromptInjectionTests(unittest.TestCase):
    def _prepared(self, tmp):
        root = _project(tmp)
        outline.save_world(root, {"setting": "浮空島靠蒸氣懸浮", "rules": ["不能飛越雲海"], "factions": [], "notes": ""})
        outline.save_chapter_outline(root, 1, {"title": "離島", "volume": 1,
            "summary": "主角偷跑上飛船", "beats": ["潛入港口", "被船長發現"], "hook": "船長亮出鑰匙"})
        outline.save_volume(root, 1, {"title": "起航", "goal": "離開浮空島", "chapters": [{"no": 1}]})
        chars = root / "bible" / "characters"
        chars.mkdir(parents=True, exist_ok=True)
        body = "前段設定。" + ("個性內向卻倔強，" * 20) + "尾段標記ZZZ"
        (chars / "hero.md").write_text(
            "---\nid: hero\nname: 阿明\nlook_en: A tall young man with short black hair\n"
            "aliases: []\noutfits:\n  default:\n    look_en: Red coat\n---\n\n## 小傳\n" + body + "\n",
            encoding="utf-8")
        return UnifiedT2CProject(root)

    def test_plan_prompt_has_world_outline_and_full_card_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            messages = prompts.plan_messages(proj, "原著文字", proj.pages(), chapter=1)
            user = messages[1]["content"]
            self.assertIn("浮空島靠蒸氣懸浮", user)
            self.assertIn("不能飛越雲海", user)
            self.assertIn("潛入港口", user)
            self.assertIn("被船長發現", user)
            self.assertIn("卷目標：離開浮空島", user)
            self.assertIn("尾段標記ZZZ", user)

    def test_script_prompt_has_world_and_outline(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            tpl = sorted(proj.pages()["templates"])[0]
            plan = {"version": 1, "chapter": 1, "title": "離島", "summary": "主角偷跑上飛船",
                    "pages": [{"page": 1, "template": tpl, "purpose": "定場", "hook": "船長現身",
                               "panels": [{"slot": 1, "beat": "主角在港口", "source": "原文"}]}]}
            messages = prompts.script_messages(proj, "原著文字", plan, plan["pages"][0], proj.pages())
            user = messages[1]["content"]
            self.assertIn("浮空島靠蒸氣懸浮", user)
            self.assertIn("潛入港口", user)
            self.assertIn("尾段標記ZZZ", user)


if __name__ == "__main__":
    unittest.main()
