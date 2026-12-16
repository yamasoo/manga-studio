"""頁末 hook 驗證（check_plan）與整章節奏回修（adapt.run_storyboard）。"""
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

from modules.t2c import adapt, check, llm, script as sc, workspace
from studio import project as studio_project
from studio.t2c_adapter import UnifiedT2CProject


def _project(tmp, source="原著文字"):
    root = Path(studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")["path"])
    proj = UnifiedT2CProject(root)
    workspace.save_source(proj, 1, source)
    return proj


def _plan(hooks, template="2v", panels=2):
    return {"title": "測試章", "summary": "一句話",
            "pages": [{"page": i, "template": template, "purpose": "推進", "hook": hook,
                       "panels": [{"slot": s, "beat": "第 %d 格發生的事" % s} for s in range(1, panels + 1)]}
                      for i, hook in enumerate(hooks, 1)],
            "omitted": [], "unlisted_characters": []}


def _reply(data):
    return data, llm.Reply(text=json.dumps(data, ensure_ascii=False), usage={}, finish="stop")


class HookValidationTests(unittest.TestCase):
    def test_non_final_page_needs_hook_and_final_page_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _project(tmp)
            pages_data = proj.pages()
            missing = _plan(["", "最後的懸念"])
            lenient = check.check_plan(proj, missing, pages_data)
            hooks = [i for i in lenient if "hook" in i.message]
            self.assertEqual([(i.level, i.where) for i in hooks], [("warn", "第 1 頁")])
            self.assertEqual(sc.errors(lenient), [])
            strict = check.check_plan(proj, missing, pages_data, strict_hook=True)
            hooks = [i for i in strict if "hook" in i.message]
            self.assertEqual([(i.level, i.where) for i in hooks], [("error", "第 1 頁")])

            self.assertEqual(check.check_plan(proj, _plan(["翻頁前他回頭", ""]), pages_data, strict_hook=True), [])
            self.assertEqual(check.check_plan(proj, _plan(["翻頁前他回頭", "最後一幕"]), pages_data, strict_hook=True), [])

    def test_blank_or_non_string_hook_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _project(tmp)
            pages_data = proj.pages()
            for bad in ("   ", None, 3):
                issues = check.check_plan(proj, _plan([bad, ""]), pages_data, strict_hook=True)
                self.assertTrue([i for i in issues if i.level == "error" and "hook" in i.message], bad)
            final_bad = check.check_plan(proj, _plan(["懸念", 3]), pages_data, strict_hook=True)
            self.assertEqual([(i.level, i.where) for i in final_bad if "hook" in i.message], [("warn", "第 2 頁")])

    def test_save_plan_keeps_old_plans_without_hook_savable(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _project(tmp)
            old = _plan(["", ""])
            path, issues = workspace.save_plan(proj, 1, old)
            self.assertTrue(path.is_file())
            self.assertEqual([i["level"] for i in issues if "hook" in i["message"]], ["warn"])
            read = workspace.read_plan(proj, 1)
            self.assertEqual([i["level"] for i in read["issues"] if "hook" in i["message"]], ["warn"])

    def test_run_plan_repairs_missing_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _project(tmp)
            calls = []
            bad = _plan(["", "轉折"])
            good = _plan(["他發現門沒鎖", "轉折"])

            def fake_chat_json(prov, messages, **kw):
                calls.append(messages)
                return _reply(bad if len(calls) == 1 else good)

            adapter = adapt.Adapter(proj, prov={"id": "fake", "context_tokens": 0}, chat_json=fake_chat_json)
            plan = adapter.run_plan(1)
            self.assertEqual(len(calls), 2)
            self.assertIn("hook", calls[1][-1]["content"])
            self.assertEqual(plan["pages"][0]["hook"], "他發現門沒鎖")
            saved = json.loads(proj.plan_path(1).read_text(encoding="utf-8"))
            self.assertEqual(saved["pages"][0]["hook"], "他發現門沒鎖")


class PacingRepairTests(unittest.TestCase):
    def _prepared(self, tmp, template="4a", count=4, pages=2):
        proj = _project(tmp)
        parts = ["---", "chapter: 1", "title: \"節奏測試\"", "---", "", "# 第 1 話　節奏測試", ""]
        for pno in range(1, pages + 1):
            parts += ["## 第 %d 頁（模板 %s）" % (pno, template), ""]
            parts += ["**%d 格**｜房間裡。" % s for s in range(1, count + 1)]
            parts.append("")
        path = proj.script_path(1)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(parts), encoding="utf-8")
        return proj

    @staticmethod
    def _panels(shots):
        return [{"slot": i, "shot": shot, "angle": "eye", "scene": "A quiet room with a desk."}
                for i, shot in enumerate(shots, 1)]

    def test_pacing_warning_triggers_one_bounded_repair_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            calls, events = [], []
            bad = self._panels(["medium", "medium", "medium", "close"])
            good = self._panels(["wide", "medium", "close", "wide"])

            def fake_chat_json(prov, messages, **kw):
                calls.append(messages)
                return _reply({"panels": bad if len(calls) == 1 else good})

            adapter = adapt.Adapter(proj, prov={"id": "fake", "context_tokens": 0},
                                    chat_json=fake_chat_json, on_event=events.append)
            board = adapter.run_storyboard(1)

            self.assertEqual(len(calls), 3)                 # 2 頁 + 第 1 頁節奏回修 1 次
            self.assertEqual(adapter.usage["calls"], 3)
            self.assertIn("你上一次的輸出沒有通過檢查", calls[2][-1]["content"])
            self.assertIn("景別", calls[2][-1]["content"])
            self.assertEqual([p["shot"] for p in board["pages"][0]["panels"]],
                             ["wide", "medium", "close", "wide"])
            self.assertEqual(check.check_pacing(board, proj.pages()), [])
            saved = proj.load_storyboard(1)
            self.assertEqual([p["shot"] for p in saved["pages"][0]["panels"]],
                             ["wide", "medium", "close", "wide"])

            kinds = [e["kind"] for e in events]
            self.assertIn("pacing", kinds)
            pacing = next(e for e in events if e["kind"] == "pacing")
            self.assertEqual(pacing["pages"], [1])
            self.assertEqual(next(e for e in events if e["kind"] == "pacing_fixed")["page"], 1)
            done = next(e for e in events if e["kind"] == "pacing_done")
            self.assertEqual(done["fixed"], [1])
            self.assertEqual(done["remaining"], [])

    def test_no_pacing_warning_makes_no_extra_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp)
            calls, events = [], []
            good = self._panels(["wide", "medium", "close", "wide"])

            def fake_chat_json(prov, messages, **kw):
                calls.append(messages)
                return _reply({"panels": good})

            adapter = adapt.Adapter(proj, prov={"id": "fake", "context_tokens": 0},
                                    chat_json=fake_chat_json, on_event=events.append)
            board = adapter.run_storyboard(1)
            self.assertEqual(len(calls), 2)
            self.assertEqual(check.check_pacing(board, proj.pages()), [])
            self.assertNotIn("pacing", [e["kind"] for e in events])

    def test_template_determined_pacing_warns_without_spending_llm_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._prepared(tmp, template="5a", count=5)
            calls, events = [], []
            good = self._panels(["wide", "medium", "close", "medium", "wide"])

            def fake_chat_json(prov, messages, **kw):
                calls.append(messages)
                return _reply({"panels": good})

            adapter = adapt.Adapter(proj, prov={"id": "fake", "context_tokens": 0},
                                    chat_json=fake_chat_json, on_event=events.append)
            board = adapter.run_storyboard(1)
            self.assertEqual(len(calls), 2)                 # 高密度頁是模板決定的，不回修
            warnings = check.check_pacing(board, proj.pages())
            self.assertTrue(warnings)
            self.assertEqual({getattr(i, "kind", "") for i in warnings}, {"dense"})
            done = next(e for e in events if e["kind"] == "pacing_done")
            self.assertEqual(done["fixed"], [])
            self.assertTrue(done["remaining"])


if __name__ == "__main__":
    unittest.main()
