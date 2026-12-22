"""譯文長度控制：上限推算、告訴模型、只縮超長的、縮壞了就保留原譯文。"""
from __future__ import annotations

import copy
import json

import pytest

from modules.c2t import fit_length, ocr, vlm

LONG = "所以說我從一開始就已經很清楚地告訴過你這件事情了啊"


def _item(original, translation, kind="speech", **extra):
    return dict({"kind": kind, "speaker": "", "original": original, "translation": translation, "bbox": [1, 1, 50, 50]}, **extra)


def _doc(*items):
    return {"page": 1, "scene": "", "panels": [{"slot": 1, "scene": "", "items": list(items)}]}


def _texts(doc):
    return [i["translation"] for p in doc["panels"] for i in p["items"]]


def test_budget_follows_the_size_of_the_original():
    assert fit_length.max_chars("だから言っただろう") == 10                       # 9 字 × 1.1
    assert fit_length.max_chars("え") == 4                                        # 短句有下限
    assert fit_length.max_chars("I told you so already.") == 10                    # 英文字母算半個字
    assert fit_length.max_chars("だから言っただろう", "英文") == 20                 # 譯成英文可以放兩倍字母
    assert fit_length.max_chars("") is None and fit_length.max_chars(" \n") is None


def test_only_clearly_long_dialogue_counts():
    assert fit_length.too_long(_item("だから言っただろう", LONG))
    assert not fit_length.too_long(_item("だから言っただろう", "所以我早就說過了不是嗎"))   # 只超一點點，不為它多呼叫
    assert not fit_length.too_long(_item("ドン", LONG, kind="sfx"))
    assert not fit_length.too_long(_item("だから", LONG, review=True))               # 機翻失敗的等人校對
    assert not fit_length.too_long(_item("", LONG))


def test_shorten_calls_once_and_only_sends_long_lines(monkeypatch):
    calls = []

    def fake(prov, system, prompt, **kw):
        calls.append(prompt)
        return {"items": [{"id": 1, "translation": "我早就跟你說過了"}, {"id": "壞", "translation": "x"}, {"id": 9, "translation": "x"}, "壞"]}

    monkeypatch.setattr(vlm, "chat_json", fake)
    doc = _doc(_item("うん", "嗯"), _item("だから言っただろう", LONG))
    assert fit_length.shorten({}, doc) == 1 and len(calls) == 1
    assert _texts(doc) == ["嗯", "我早就跟你說過了"]
    assert '"max_chars": 10' in calls[0] and "嗯" not in calls[0]
    assert fit_length.shorten({}, doc) == 0 and len(calls) == 1                     # 沒有超長就不呼叫


@pytest.mark.parametrize("answer", [
    {"items": [{"id": 1, "translation": ""}]}, {"items": [{"id": 1, "translation": "說"}]},
    {"items": [{"id": 1, "translation": LONG + "喔喔喔"}]}, {"items": []}, [], vlm.VLMError("逾時")])
def test_bad_answers_keep_the_original_translation(monkeypatch, answer):
    def fake(*a, **kw):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(vlm, "chat_json", fake)
    doc = _doc(_item("だから言っただろう", LONG))
    assert fit_length.shorten({}, doc) == 0 and _texts(doc) == [LONG]


def test_glossary_terms_must_survive_and_cancel_propagates(monkeypatch):
    doc = _doc(_item("ジオンが来るぞ", "吉翁的大軍馬上就要打到我們這裡來了大家快跑"))
    monkeypatch.setattr(vlm, "chat_json", lambda *a, **k: {"items": [{"id": 1, "translation": "敵人要來了"}]})
    assert fit_length.shorten({}, doc, glossary=[{"src": "ジオン", "dst": "吉翁"}]) == 0
    monkeypatch.setattr(vlm, "chat_json", lambda *a, **k: {"items": [{"id": 1, "translation": "吉翁要來了"}]})
    assert fit_length.shorten({}, doc, glossary=[{"src": "ジオン", "dst": "吉翁"}]) == 1

    def cancelled(*a, **k):
        raise vlm.VLMError("已取消")

    monkeypatch.setattr(vlm, "chat_json", cancelled)
    with pytest.raises(vlm.VLMError):
        fit_length.shorten({}, _doc(_item("だから", LONG)), should_stop=lambda: True)


def _retranslate(monkeypatch, model="gpt-x", **kw):
    calls = []

    def fake_json(prov, system, prompt, **k):
        calls.append(prompt)
        if system == fit_length.SHORTEN_SYSTEM:
            return {"items": [{"id": 1, "translation": "早就說過了"}]}
        return {"panels": [{"slot": 1, "items": [{"translation": LONG, "bbox": [1, 1, 50, 50]}]}]}

    monkeypatch.setattr(vlm, "chat_json", fake_json)
    monkeypatch.setattr(vlm, "chat_text", lambda *a, **k: calls.append(a[2]) or LONG)
    source = _doc(_item("だから言っただろう", "舊"))
    before = copy.deepcopy(source)
    out = ocr.retranslate_page({"id": "p", "model": model}, source, 1, **kw)
    assert source == before
    return _texts(out), calls


def test_retranslate_applies_limit_off_switch_and_skips_sakura(monkeypatch):
    texts, calls = _retranslate(monkeypatch)
    assert texts == ["早就說過了"] and len(calls) == 2 and '"max_chars": 10' in calls[0]
    texts, calls = _retranslate(monkeypatch, fit=False)
    assert texts == [LONG] and len(calls) == 1 and "max_chars" not in calls[0]
    texts, calls = _retranslate(monkeypatch, model="sakura-1.5b")
    assert texts == [LONG] and not any("max_chars" in c for c in calls)


def test_first_translation_paths_get_the_limit(monkeypatch, tmp_path):
    seen = []
    page = {"panels": [{"slot": 1, "items": [_item("だから言っただろう", "早就說過了")]}]}
    monkeypatch.setattr(vlm, "vision_json", lambda prov, path, system, user, **k: seen.append(system) or page)
    ocr.ocr_page({"id": "v"}, tmp_path / "x.png", 1)
    ocr.ocr_page({"id": "v"}, tmp_path / "x.png", 1, fit=False)
    assert fit_length.VISION_RULE in seen[0] and fit_length.VISION_RULE not in seen[1]

    monkeypatch.setattr(ocr.vision_local, "detect_comic_text", lambda *a, **k: {"boxes": [[1, 1, 50, 50]]})
    monkeypatch.setattr(ocr.vision_local, "ocr_manga_page_boxes", lambda *a, **k: [{"bbox": [1, 1, 50, 50], "text": "だから言っただろう"}])
    monkeypatch.setattr(vlm, "chat_json", lambda prov, system, prompt, **k: seen.append(prompt) or page)
    ocr.ocr_page({"id": "l", "type": "local_ocr"}, tmp_path / "x.png", 1, models_dir=tmp_path)
    assert json.dumps({"max_chars": 10})[1:-1] in seen[-1] and fit_length.RULE in seen[-1]
