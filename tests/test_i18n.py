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
