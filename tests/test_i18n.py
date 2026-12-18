"""i18n 基礎機制測試：T2X_LANG / config.json 預設語言、首頁 meta 注入與語系檔一致性。"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from studio import config as studio_config

ROOT = Path(__file__).resolve().parent.parent


def test_default_ui_lang_priority(monkeypatch):
    monkeypatch.delenv("T2X_LANG", raising=False)
    assert studio_config.default_ui_lang({}) == "zh-TW"
    assert studio_config.default_ui_lang({"language": "ja"}) == "ja"
    assert studio_config.default_ui_lang({"language": "invalid"}) == "zh-TW"

    monkeypatch.setenv("T2X_LANG", "en")
    assert studio_config.default_ui_lang({"language": "ja"}) == "en"

    monkeypatch.setenv("T2X_LANG", "fr")
    assert studio_config.default_ui_lang({"language": "ja"}) == "ja"


def test_index_injects_default_lang_meta(monkeypatch):
    from app import app

    monkeypatch.setenv("T2X_LANG", "ja")
    client = TestClient(app, base_url="http://127.0.0.1:8010")
    resp = client.get("/")
    assert resp.status_code == 200
    assert '<meta name="fe-default-lang" content="ja">' in resp.text


def test_locale_files_parity():
    locales = ROOT / "web" / "static" / "locales"
    en = json.loads((locales / "en.json").read_text(encoding="utf-8"))
    ja = json.loads((locales / "ja.json").read_text(encoding="utf-8"))
    en_keys = {k for k in en if not k.startswith("_")}
    ja_keys = {k for k in ja if not k.startswith("_")}
    assert en_keys == ja_keys
    assert len(en_keys) > 0


def test_check_i18n_strict_passes():
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import check_i18n

    assert check_i18n.main(["--strict"]) == 0


def _locale_dir(monkeypatch, tmp_path, text):
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    import check_i18n

    for code in check_i18n.LANGS:
        (tmp_path / ("%s.json" % code)).write_bytes(text.encode("utf-8"))
    monkeypatch.setattr(check_i18n, "LOCALES_DIR", tmp_path)
    return check_i18n


def test_sort_keeps_content_meta_first_and_newlines(monkeypatch, tmp_path):
    tool = _locale_dir(monkeypatch, tmp_path, '{\r\n  "_meta": "m",\r\n  "頁": "Page",\r\n  "A": "a",\r\n  "A": "a"\r\n}\r\n')
    assert tool.main(["--parity"]) == 1                       # 沒排序、有重複
    assert tool.main(["--sort"]) == 0
    raw = (tmp_path / "en.json").read_bytes()
    assert list(json.loads(raw)) == ["_meta", "A", "頁"] and raw.count(b"\n") == raw.count(b"\r\n") == 5
    assert tool.main(["--parity"]) == 0 and tool.main(["--sort"]) == 0 and (tmp_path / "en.json").read_bytes() == raw


def test_conflict_markers_and_two_translations_are_not_guessed(monkeypatch, tmp_path, capsys):
    broken = '{\n<<<<<<< HEAD\n  "A": "a"\n=======\n  "B": "b"\n>>>>>>> x\n}\n'
    tool = _locale_dir(monkeypatch, tmp_path, broken)
    assert tool.main(["--strict"]) == 1 and tool.main(["--sort"]) == 1
    assert "衝突標記" in capsys.readouterr().out and (tmp_path / "en.json").read_text(encoding="utf-8") == broken
    two = '{\n  "A": "a",\n  "A": "b"\n}\n'
    tool = _locale_dir(monkeypatch, tmp_path, two)
    assert tool.main(["--sort"]) == 1 and (tmp_path / "en.json").read_text(encoding="utf-8") == two
