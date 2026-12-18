"""無字讀懂度：第一次呼叫不能洩漏分鏡；快取、過期、缺圖、失敗與任務接線；改編提示詞的視覺化規則。"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
from PIL import Image

from modules.t2c import compose, llm, prompts, silent_read
from modules.t2c.project import Project

SEEN = {"story": "長髮女生把傘塞給別人就跑走。", "panels": [{"slot": 1, "seen": "女生遞傘"}, {"slot": 9, "seen": "多出來的格"}],
        "unclear": ["第 2 格在看什麼"]}
CHECK = {"verdict": "partial", "summary": "主線懂，猶豫沒看出來", "items": [
    {"slot": 2, "issue": "分鏡要演猶豫，讀者看成發呆", "fix": "手指收緊傘柄的特寫"}, {"slot": 2, "issue": ""}]}


def _board(pages=2):
    def panel(page, slot):
        return {"slot": slot, "id": "p%03d_k%d" % (page, slot), "shot": "medium", "angle": "eye", "scene": "SECRET scene %d" % slot,
                "characters": [{"id": "mei", "pose": "SECRET pose", "expression": "hesitant"}],
                "bubbles": [{"kind": "speech", "speaker": "mei", "text": "機密台詞"}]}
    return {"chapter": 1, "pages": [{"page": n, "template": "2v", "panels": [panel(n, 1), panel(n, 2)]} for n in range(1, pages + 1)]}


@pytest.fixture
def proj(tmp_path):
    (tmp_path / "project.yaml").write_text("title: t\n", encoding="utf-8")
    cards = tmp_path / "bible" / "characters"
    cards.mkdir(parents=True)
    (cards / "mei.md").write_text("---\nid: mei\nname: 機密小美\nlook_en: A young woman with long black hair\n---\n", encoding="utf-8")
    (tmp_path / "storyboard").mkdir()
    board = _board()
    (tmp_path / "storyboard" / "ch001.json").write_text(json.dumps(board), encoding="utf-8")
    (tmp_path / "plan").mkdir()
    (tmp_path / "plan" / "ch001.json").write_text(json.dumps({"pages": [
        {"page": 1, "purpose": "機密作用", "panels": [{"slot": 2, "beat": "機密節拍"}]}]}), encoding="utf-8")
    renders = tmp_path / "renders" / "ch001"
    renders.mkdir(parents=True)
    for page in board["pages"]:
        for p in page["panels"]:
            Image.new("RGB", (64, 64), (120, 120, 120)).save(renders / (p["id"] + "_s1.png"))
    return Project(tmp_path)


class Model:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, prov, messages, **kw):
        self.calls.append(messages)
        answer = self.answers.pop(0) if self.answers else (SEEN if len(self.calls) % 2 else CHECK)
        if isinstance(answer, Exception):
            raise answer
        return answer, None


def _run(proj, model, **kw):
    return silent_read.read_chapter(proj, 1, {"id": "v", "model": "vl"}, chat_json=model, **kw)


def test_reader_never_sees_the_storyboard(proj):
    model = Model()
    _run(proj, model)
    for index in (0, 2):
        parts = model.calls[index][1]["content"]
        text = json.dumps([model.calls[index][0], parts[0]], ensure_ascii=False)
        assert "SECRET" not in text and "機密" not in text and "long black hair" not in text
        assert parts[1]["image_url"]["url"].startswith("data:image/jpeg")
    assert SEEN["story"] not in model.calls[0][1]["content"][0]["text"]
    assert SEEN["story"] in model.calls[2][1]["content"][0]["text"]            # 第 2 頁接著第 1 頁讀到的內容
    compare = model.calls[1][1]["content"]
    for word in ("SECRET pose", "機密台詞", "機密節拍", "機密作用", "long black hair", SEEN["story"]):
        assert word in compare


def test_saved_skipped_and_stale(proj):
    out = _run(proj, Model())
    assert out["done"] == 2 and out["verdicts"] == {1: "partial", 2: "partial"}
    rows = silent_read.status(proj, 1)
    assert rows["1"]["items"] == [{"slot": 2, "issue": "分鏡要演猶豫，讀者看成發呆", "fix": "手指收緊傘柄的特寫"}]
    assert [p["slot"] for p in rows["1"]["seen"]["panels"]] == [1] and not rows["1"]["stale"]

    again = Model()
    assert _run(proj, again)["skipped"] == 2 and not again.calls
    assert _run(proj, Model(), page=2)["done"] == 1                            # 指定單頁＝使用者要重做
    assert _run(proj, Model(), force=True)["done"] == 2

    compose.save_picks(proj, 1, {"p001_k1": {"image": "p001_k1_s1.png", "focus": [0.2, 0.5], "zoom": 1.5}})
    rows = silent_read.status(proj, 1)
    assert rows["1"]["stale"] and not rows["2"]["stale"]
    assert _run(proj, Model())["done"] == 1


def test_missing_render_is_skipped_not_judged(proj):
    os.remove(proj.root / "renders" / "ch001" / "p001_k2_s1.png")
    out = _run(proj, Model())
    assert out["missing"] == [1] and out["done"] == 1 and "1" not in silent_read.status(proj, 1)


def test_one_bad_page_keeps_the_rest_and_cancel_stops(proj):
    out = _run(proj, Model(llm.LLMError("逾時"), SEEN, CHECK))
    assert out["done"] == 1 and "第 1 頁" in out["errors"][0]
    assert len(_run(proj, Model({"story": ""}, {"story": ""}), force=True)["errors"]) == 2
    with pytest.raises(llm.Cancelled):
        _run(proj, Model(llm.Cancelled("停")), force=True)
    with pytest.raises(silent_read.SilentReadError):
        _run(proj, Model(), page=99)


def test_broken_result_file_and_no_plan(proj):
    path = silent_read.result_path(proj, 1)
    path.parent.mkdir(parents=True)
    path.write_text("{壞", encoding="utf-8")
    os.remove(proj.root / "plan" / "ch001.json")
    assert silent_read.status(proj, 1) == {}
    assert _run(proj, Model())["done"] == 2


def test_task_and_status_endpoint(proj, monkeypatch):
    from server.t2c_server import tasks
    job = SimpleNamespace(stopping=False, checkpoint=lambda: None, set=lambda **k: None, said=[],
                          say=lambda text, tone="": job.said.append(text))
    monkeypatch.setattr(tasks, "config_or_fail", lambda: {})
    monkeypatch.setattr(tasks, "config", lambda: {})
    with pytest.raises(tasks.JobError, match="看圖模型"):
        tasks.silent_read_task(job, str(proj.root), 1)
    assert tasks.silent_read_status(str(proj.root), 1) == {"ready": False, "reason": tasks.vision.provider({})[1], "pages": {}}

    monkeypatch.setattr(tasks.vision, "provider", lambda cfg: ({"id": "v", "base_url": "https://example.com/v1"}, ""))
    monkeypatch.setattr(tasks.silent_read.llm, "chat_json", Model())
    result = tasks.silent_read_task(job, str(proj.root), 1)
    assert "檢查 2 頁" in result["text"] and "第 1、2 頁" in result["text"] and result["refresh"] == ["pages"]
    assert set(tasks.silent_read_status(str(proj.root), 1)["pages"]) == {"1", "2"}


def test_adaptation_prompts_teach_visualizing_without_new_events():
    rules = prompts.plan_rules("黑白日漫")
    assert "已經有的" in rules and "不要憑空加原著沒有的道具" in rules and "一頁最多一格" in rules
    assert "不要改回旁白解釋" in prompts.SCRIPT_RULES
