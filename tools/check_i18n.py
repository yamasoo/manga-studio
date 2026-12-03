#!/usr/bin/env python3
"""Manga Studio 前端 i18n 覆蓋率與雙語一致檢查工具。

用法：
    python tools/check_i18n.py           # 印出各語系覆蓋率與主要缺口檔案
    python tools/check_i18n.py --parity  # 只檢查 en.json / ja.json 鍵集合是否一致（適合 CI）
    python tools/check_i18n.py --strict  # 若有缺翻或雙語不一致即回傳非 0
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
LOCALES_DIR = WEB / "static" / "locales"
LANGS = ("en", "ja")

# 未被 web/index.html 載入的舊檔，預設略過不列入待翻清單
IGNORED_RELPATHS = {
    "static/page_create.js",
}

CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
STR_RE = re.compile(r'"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|`((?:\\.|[^`\\])*)`')
BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
LINE_COMMENT_RE = re.compile(r"(?m)^\s*//.*$")
PLACEHOLDER_RE = re.compile(r"\{(\d+)\}")


def extract_frontend_strings(web_dir: Path = WEB) -> dict[str, set[str]]:
    """掃描啟用中的前端 JS/HTML 檔案，回傳 {相對路徑: set(含 CJK 字串)}。"""
    by_file: dict[str, set[str]] = {}
    for path in sorted(web_dir.rglob("*")):
        if path.suffix not in (".js", ".html"):
            continue
        rel = path.relative_to(web_dir).as_posix()
        if rel in IGNORED_RELPATHS or rel.startswith("static/locales/"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        text = BLOCK_COMMENT_RE.sub("", text)
        text = LINE_COMMENT_RE.sub("", text)
        found: set[str] = set()
        for m in STR_RE.finditer(text):
            raw = next(g for g in m.groups() if g is not None).strip()
            if not raw or not CJK_RE.search(raw):
                continue
            # 過濾明顯為 JS 模板插值的字串片段，將 ${...} 正規化為 {0} 以便比對
            if "${" in raw:
                idx = 0

                def _repl(_match):
                    nonlocal idx
                    tok = "{%d}" % idx
                    idx += 1
                    return tok

                raw = re.sub(r"\$\{[^}]+\}", _repl, raw)
            found.add(raw)
        by_file[rel] = found
    return by_file


def load_locale(code: str) -> dict[str, str]:
    path = LOCALES_DIR / ("%s.json" % code)
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, str)}


def compile_patterns(keys: set[str]) -> list[re.Pattern]:
    pats: list[re.Pattern] = []
    for key in keys:
        if not PLACEHOLDER_RE.search(key):
            continue
        parts = re.split(r"(\{\d+\})", key)
        buf = ["^"]
        for part in parts:
            if re.fullmatch(r"\{\d+\}", part):
                buf.append(r"[\s\S]*?")
            else:
                buf.append(re.escape(part))
        buf.append("$")
        pats.append(re.compile("".join(buf)))
    return pats


def is_covered(text: str, exact: set[str], pats: list[re.Pattern]) -> bool:
    if text in exact:
        return True
    return any(p.match(text) for p in pats)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="檢查 Manga Studio 前端 i18n 覆蓋率與雙語一致性")
    parser.add_argument("--parity", action="store_true", help="只檢查 en/ja 鍵集合是否一致")
    parser.add_argument("--strict", action="store_true", help="有缺翻或雙語不一致即回傳非 0")
    args = parser.parse_args(argv)

    locales = {code: load_locale(code) for code in LANGS}
    en_keys = set(locales["en"].keys())
    ja_keys = set(locales["ja"].keys())
    only_en = sorted(en_keys - ja_keys)
    only_ja = sorted(ja_keys - en_keys)
    parity_ok = not only_en and not only_ja

    print("Locale parity (en=%d, ja=%d): %s" % (len(en_keys), len(ja_keys), "OK" if parity_ok else "MISMATCH"))
    if only_en:
        print("  Only in en.json (%d): %s" % (len(only_en), ", ".join(only_en[:10])))
    if only_ja:
        print("  Only in ja.json (%d): %s" % (len(only_ja), ", ".join(only_ja[:10])))

    if args.parity:
        return 0 if parity_ok else 1

    by_file = extract_frontend_strings()
    all_strings: set[str] = set()
    for s in by_file.values():
        all_strings |= s

    any_missing = False
    for code in LANGS:
        keys = set(locales[code].keys())
        pats = compile_patterns(keys)
        missing = sorted(s for s in all_strings if not is_covered(s, keys, pats))
        if missing:
            any_missing = True
        covered = len(all_strings) - len(missing)
        pct = (covered * 100.0 / len(all_strings)) if all_strings else 100.0
        print("\n[%s] covered %d / %d (%.1f%%), missing %d" % (code, covered, len(all_strings), pct, len(missing)))

    # 依檔案顯示尚未翻譯的相對缺口（以 en 為基準）
    en_pats = compile_patterns(en_keys)
    gaps = []
    for rel, strings in by_file.items():
        miss = sum(1 for s in strings if not is_covered(s, en_keys, en_pats))
        if miss:
            gaps.append((miss, len(strings), rel))
    gaps.sort(reverse=True)
    print("\nTop files with missing translations (by en.json):")
    for miss, total, rel in gaps[:12]:
        print("  %4d / %4d  %s" % (miss, total, rel))

    if args.strict and (not parity_ok or any_missing):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
