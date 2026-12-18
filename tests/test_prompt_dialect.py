"""提示詞方言外部化與 MOSS 實戰防呆規則。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from modules.t2c import bible_check, dialect, layout
from modules.t2c import compile as t2c_compile


def _project(cards=None, config=None):
    cards = cards or {}
    return SimpleNamespace(characters=cards, locations={}, config=config or {"candidates": 1}, root=None, extras=None)


def _settings(**over):
    s = {"page": layout.load_pages()["page"], "style": "Black and white manga.", "meta": ["manga panel"], "sfx": "", "megapixels": 1.0,
         "negative": "", "sfx_mode": "overlay", "candidates": 1, "seed_base": 0, "base_names": [], "base_tags": ""}
    s.update(over)
    return s


def _compile(panel, settings=None, project=None):
    pages = layout.load_pages()
    page = {"page": 1, "template": next(iter(pages["templates"]))}
    box = pages["templates"][page["template"]]["panels"][0]
    panel = dict({"slot": 1, "shot": "medium", "scene": "A quiet room."}, **panel)
    return t2c_compile.compile_panel(project or _project(), page, panel, box, settings or _settings())


def test_builtin_matches_old_constants():
    assert t2c_compile.SHOT["close"] == "close-up shot" and "no border" in t2c_compile.NO_FRAME
    assert t2c_compile.cast_sentence(2).startswith("This panel shows exactly two people")


def test_layered_override_object_keys_merge_and_strings_replace():
    d = dialect.resolve({"prompt_dialect": {"shot": {"close": "tight close-up"}, "no_frame": "No border."}},
                        {"prompt_dialect": {"angle": {"eye": "straight-on view"}}})
    assert d["shot"]["close"] == "tight close-up" and d["shot"]["wide"] == "wide shot"
    assert d["no_frame"] == "No border." and d["angle"]["eye"] == "straight-on view"
    with pytest.raises(dialect.DialectError):
        dialect.resolve({"prompt_dialect": {"bogus": 1}})


def test_override_reaches_compile():
    job = _compile({}, _settings(dialect=dialect.resolve({"prompt_dialect": {"shot": {"medium": "waist-up framing"}}})))
    assert "aist-up framing" in job["layout"]["summary"]["caption"]


def test_mono_color_warning_and_optional_filter():
    panel = {"scene": "Golden sunset over a red banner."}
    warn_only = _compile(panel, _settings(mono=True))
    assert warn_only["warnings"] and "golden sunset" in warn_only["layout"]["summary"]["caption"].lower()
    fixed = _compile(panel, _settings(mono=True, dialect=dialect.resolve({"prompt_dialect": {"mono_color_filter": True}})))
    cap = fixed["layout"]["summary"]["caption"].lower()
    assert "strong backlight" in cap and "red" not in cap
    assert _compile(panel, _settings(mono=False))["warnings"] == []


def test_is_mono_detection():
    assert dialect.is_mono("Black and white manga") and dialect.is_mono("x", ["screentone"]) and dialect.is_mono("x", gray=True)
    assert not dialect.is_mono("Full color watercolor", ["manga panel"])


CARD = {"id": "aya", "name": "Aya", "look_en": "a charming 19-year-old woman with a pony tail and twin tails, dark eyes, slim build"}


def test_detail_close_up_becomes_object_label():
    card = {"id": "aya", "name": "Aya", "look_en": "a 19-year-old woman with long black hair and a mole under her eye, slim build"}
    project = _project({"aya": card})
    job = _compile({"shot": "extreme_close", "characters": [{"id": "aya", "detail": True, "pose": "her trembling hand gripping a pen"}]}, project=project)
    item = [i for i in job["layout"]["items"] if "ONLY" in i["caption"]][0]
    assert item["label"] == "object" and item["caption"].startswith("Extreme close-up showing ONLY her trembling hand")
    normal = _compile({"shot": "extreme_close", "characters": [{"id": "aya"}]}, project=project)
    assert [i["label"] for i in normal["layout"]["items"]] == ["character"]


def test_contrast_prefix_only_from_second_character():
    cards = {k: {"id": k, "name": k, "look_en": "a 20-year-old %s with short black hair, slim build" % g} for k, g in (("a", "man"), ("b", "woman"))}
    d = dialect.resolve({"prompt_dialect": {"contrast_prefix": "In sharp contrast,"}})
    job = _compile({"characters": [{"id": "a", "box": [0, 0, .5, 1]}, {"id": "b", "box": [.5, 0, 1, 1]}]}, _settings(dialect=d), _project(cards))
    caps = [i["caption"] for i in job["layout"]["items"]]
    assert not caps[0].startswith("In sharp") and caps[1].startswith("In sharp contrast,")


def test_bible_hygiene_warnings():
    issues = bible_check.check_card(dict(CARD, look_en=CARD["look_en"] + ", wearing nothing"), mono=False)
    text = " ".join(i.message for i in issues if i.level == "warn")
    assert "pony tail" in text and "twin tails" in text and "抽象氣質詞" in text and "硬辨識標記" in text
    mono = bible_check.check_card({"id": "b", "name": "B", "look_en": "a 30-year-old man with red hair and blue eyes, a scar, lean build"}, mono=True)
    assert any("顏色詞" in i.message for i in mono)


def test_generated_docs_pass_validation_for_every_template():
    pages = layout.load_pages()
    for name, tpl in pages["templates"].items():
        page = {"page": 1, "template": name}
        for slot, box in enumerate(tpl["panels"], 1):
            job = t2c_compile.compile_panel(_project(), page, {"slot": slot, "shot": "wide", "scene": "x"}, box, _settings())
            assert t2c_compile.moss_errors(job["validation"]) == [], (name, slot, job["validation"])


SEC_CARD = {"id": "kai", "name": "Kai", "sections": {"head": ["a 17-year-old boy", "short black hair"], "body": ["lean build"]},
            "variants": {"ponytail": {"head": ["hair tied in a short ponytail"], "note": "臨時綁馬尾"},
                         "age_10": {"head": {"replace": ["a 10-year-old boy", "short black hair"]}, "body": ["small child build"]}}}


def test_variants_append_replace_and_fingerprint():
    from modules.t2c import look
    base = look.caption_parts(SEC_CARD, "medium")
    assert [p["text"] for p in base][0] == "a 17-year-old boy, short black hair"
    pony = look.caption_parts(SEC_CARD, "medium", variant_ids=("ponytail",))
    assert pony[0]["text"] == "a 17-year-old boy, short black hair, hair tied in a short ponytail" and pony[0]["source"] == "head+variants.ponytail.head"
    young = look.caption_parts(SEC_CARD, "full", variant_ids=("age_10",))
    assert young[0]["text"] == "a 10-year-old boy, short black hair" and "small child build" in young[1]["text"]
    assert look.fingerprint(SEC_CARD, "medium") != look.fingerprint(SEC_CARD, "medium", variant_ids=("ponytail",))
    with pytest.raises(KeyError, match="沒有 variant"):
        look.caption_parts(SEC_CARD, "medium", variant_ids=("nope",))


def test_variant_reaches_compile_and_bad_variant_is_compile_error():
    project = _project({"kai": SEC_CARD})
    job = _compile({"characters": [{"id": "kai", "variant": "ponytail"}]}, project=project)
    assert "short ponytail" in job["layout"]["items"][0]["caption"]
    with pytest.raises(t2c_compile.CompileError, match="沒有 variant"):
        _compile({"characters": [{"id": "kai", "variant": "nope"}]}, project=project)


def test_variants_validation_and_card_roundtrip():
    issues = bible_check.check_variants(dict(SEC_CARD, variants={"bad id!": {"head": ["笑"]}, "x": {"zzz": ["a"]}, "y": {"note": "n"}}), "kai")
    text = " ".join(i.message for i in issues)
    assert "a-z" in text and "英文" in text and "不認得的欄位" in text and "沒有任何段落內容" in text
    assert bible_check.check_variants(SEC_CARD, "kai") == []
    from modules.t2c import bible
    card = dict(SEC_CARD, aliases=[], outfits={})
    md = bible.render_card(card, "body", status="confirmed")
    import yaml
    meta = yaml.safe_load(md.split("---")[1])
    assert meta["variants"]["age_10"]["head"] == {"replace": ["a 10-year-old boy", "short black hair"]}


def test_page_draft_builds_valid_page_layout(tmp_path):
    from modules.t2c import page_draft
    pages = layout.load_pages()
    name = next(k for k, v in pages["templates"].items() if len(v["panels"]) == 3)
    cards = {"aya": {"id": "aya", "name": "Aya", "look_en": "a 19-year-old woman with long black hair and a mole, slim build"}}
    project = _project(cards, {"candidates": 1, "style": "Black and white manga."})
    project.pages = lambda: pages
    board = {"pages": [{"page": 1, "template": name, "panels": [
        {"slot": 1, "shot": "wide", "scene": "A harbor.", "characters": [{"id": "aya", "box": [0.3, 0.2, 0.7, 1]}]},
        {"slot": 2, "shot": "close", "scene": "A hand."}, {"slot": 3, "shot": "medium", "scene": "A door."}]}]}
    built = page_draft.build(project, board, 1)
    assert t2c_compile.moss_errors(built["validation"]) == [], built["validation"]
    assert built["width"] % 16 == 0 and built["height"] > built["width"]
    frames = [i for i in built["doc"]["items"] if i["caption"].startswith("Panel ")]
    assert len(frames) == 3 and len(built["doc"]["items"]) >= 4
    chars = [i for i in built["doc"]["items"] if i["label"] == "character"]
    f1 = frames[0]["bbox"]
    assert chars and f1[0] <= chars[0]["bbox"][0] and chars[0]["bbox"][2] <= f1[2] + 1       # 角色框落在第 1 格的框內
    with pytest.raises(page_draft.DraftError):
        page_draft.build(project, board, 9)
