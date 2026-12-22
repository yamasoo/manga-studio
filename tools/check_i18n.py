#!/usr/bin/env python3
"""Manga Studio 前端 i18n 覆蓋率與雙語一致檢查工具（含 JS 字串拼接還原）。

用法：
    python tools/check_i18n.py           # 印出各語系覆蓋率與主要缺口檔案
    python tools/check_i18n.py --missing # 列出所有未覆蓋的字串
    python tools/check_i18n.py --parity  # 只檢查 en.json / ja.json 鍵集合與格式
    python tools/check_i18n.py --strict  # 若有任何缺翻、萬用鍵、格式錯誤或沒排序即回傳非 0
    python tools/check_i18n.py --sort    # 把 en.json / ja.json 依鍵排序（加完新翻譯後跑一次）

語系檔依鍵排序：新句子會散在各處，兩個分支同時加翻譯時才不會都改到最後一行而衝突。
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
KANA_RE = re.compile(r"[\u3040-\u30fa\u30fc-\u30ff]")
PLACEHOLDER_RE = re.compile(r"\{(\d+)\}")
SAME = "=="
_DYN = "\x00"


def _strip_comments(src: str) -> str:
    """移除 JS 註解（保留字串字面值內的 // 與 /* */）。"""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in ("'", '"'):
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            out.append(src[i : j + 1])
            i = j + 1
            continue
        if c == "`":
            j = i + 1
            depth = 0
            while j < n:
                ch = src[j]
                if depth == 0:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == "`":
                        break
                    if src.startswith("${", j):
                        depth = 1
                        j += 2
                        continue
                    j += 1
                else:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                    elif ch in ("'", '"'):
                        k = j + 1
                        while k < n and src[k] != ch and src[k] != "\n":
                            k += 2 if src[k] == "\\" else 1
                        j = k + 1
                        continue
                    j += 1
            out.append(src[i : j + 1])
            i = j + 1
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i)
            i = n if j < 0 else j + 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _tokenize_js(src: str) -> list[tuple[str, str]]:
    """簡易 JS tokenizer：區分 STR / TMPL / PLUS / SEP / EXPR，供還原 `+` 拼接用。"""
    tokens: list[tuple[str, str]] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
            continue
        if c in ("'", '"'):
            j = i + 1
            buf: list[str] = []
            while j < n and src[j] != c and src[j] != "\n":
                if src[j] == "\\" and j + 1 < n:
                    nxt = src[j + 1]
                    buf.append("\n" if nxt == "n" else ("\t" if nxt == "t" else nxt))
                    j += 2
                    continue
                buf.append(src[j])
                j += 1
            tokens.append(("STR", "".join(buf)))
            i = j + 1
            continue
        if c == "`":
            j = i + 1
            buf = []
            depth = 0
            while j < n:
                ch = src[j]
                if depth == 0:
                    if ch == "\\" and j + 1 < n:
                        nxt = src[j + 1]
                        buf.append("\n" if nxt == "n" else ("\t" if nxt == "t" else nxt))
                        j += 2
                        continue
                    if ch == "`":
                        break
                    if src.startswith("${", j):
                        depth = 1
                        buf.append(_DYN)
                        j += 2
                        continue
                    buf.append(ch)
                    j += 1
                else:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            j += 1
                            continue
                    elif ch in ("'", '"', "`"):
                        k = j + 1
                        while k < n and src[k] != ch:
                            k += 2 if src[k] == "\\" else 1
                        inner = src[j : k + 1]
                        # 巢狀字串（例如三元運算子內的中文選項）也一併抓出
                        for tk in _tokenize_js(inner):
                            if tk[0] in ("STR", "TMPL"):
                                tokens.append(("INNER", tk[1]))
                        j = k + 1
                        continue
                    j += 1
            tokens.append(("TMPL", "".join(buf)))
            i = j + 1
            continue
        if c == "+" and src[i : i + 2] != "++" and src[i : i + 2] != "+=":
            tokens.append(("PLUS", "+"))
            i += 1
            continue
        if c in ",;:?={}[]":
            tokens.append(("SEP", c))
            i += 1
            continue
        if c == "(":
            # 平衡括號包成單一 EXPR（若裡面有字串則遞迴抽出來，外層當作一個動態值）
            j = i + 1
            depth = 1
            while j < n and depth > 0:
                ch = src[j]
                if ch in ("'", '"'):
                    j += 1
                    while j < n and src[j] != ch and src[j] != "\n":
                        j += 2 if src[j] == "\\" else 1
                elif ch == "`":
                    j += 1
                    while j < n and src[j] != "`":
                        j += 2 if src[j] == "\\" else 1
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                j += 1
            inner = src[i + 1 : j - 1]
            # 只有當外層不是拼接運算元時才不壓扁；一律先記錄成 PAREN，之後再遞迴抽內部字串
            tokens.append(("PAREN", inner))
            i = j
            continue
        if c == ")":
            tokens.append(("SEP", c))
            i += 1
            continue
        # 識別字 / 屬性存取 / 數字
        j = i + 1
        while j < n and (src[j].isalnum() or src[j] in "_$."):
            j += 1
        tokens.append(("EXPR", src[i:j]))
        i = j
    return tokens


def _normalize_dyn(raw: str) -> str:
    """將 \\x00 依序替換為 {0}、{1}… 並去掉首尾空白。"""
    s = raw.strip()
    idx = 0

    def _rep(_m):
        nonlocal idx
        tok = "{%d}" % idx
        idx += 1
        return tok

    return re.sub(r"\x00+", _rep, s)


def _extract_js_strings(src: str) -> set[str]:
    """抽取 JS 裡的完整介面字串：
    - 支援 `"下載（" + mb + " MB）"` 拼接還原為 `"下載（{0} MB）"`
    - 支援樣板字串 `` `第 ${n} 頁` `` 還原為 `"第 {0} 頁"`
    - 支援括號內與三元運算子內的巢狀字串
    """
    clean = _strip_comments(src)
    found: set[str] = set()

    def scan(code: str) -> None:
        toks = _tokenize_js(code)
        # 先把 INNER 取出
        for kind, val in toks:
            if kind == "INNER":
                s = _normalize_dyn(val)
                if s and CJK_RE.search(s):
                    found.add(s)

        # 過濾掉 INNER 後，按 PLUS 串成拼接群組
        seq = [(k, v) for k, v in toks if k != "INNER"]
        i, m = 0, len(seq)
        while i < m:
            k, v = seq[i]
            if k == "PAREN":
                # 括號可能是拼接的一部分（例如 `"共 " + (a + b) + " 頁"`），若後面不是 PLUS 才直接遞迴
                if not (i + 1 < m and seq[i + 1][0] == "PLUS"):
                    scan(v)
                    i += 1
                    continue
            if k in ("STR", "TMPL", "EXPR", "PAREN"):
                # 嘗試往右吃 `PLUS (STR|TMPL|EXPR|PAREN)` 串列
                parts = [(k, v)]
                j = i
                while j + 2 < m and seq[j + 1][0] == "PLUS" and seq[j + 2][0] in ("STR", "TMPL", "EXPR", "PAREN"):
                    parts.append(seq[j + 2])
                    j += 2
                # 不管是不是拼接，所有 PAREN 內部的字串都遞迴掃一次（避免漏掉三元運算子或函式參數）
                for pk, pv in parts:
                    if pk == "PAREN":
                        scan(pv)
                # 只有當拼接串列裡含至少一個 STR/TMPL 且含 CJK 時才組合成整句
                has_cjk_lit = any(pk in ("STR", "TMPL") and CJK_RE.search(pv) for pk, pv in parts)
                if has_cjk_lit:
                    if len(parts) == 1:
                        s = _normalize_dyn(parts[0][1])
                        if s and CJK_RE.search(s):
                            found.add(s)
                    else:
                        buf = []
                        for pk, pv in parts:
                            if pk in ("STR", "TMPL"):
                                buf.append(pv)
                            else:
                                buf.append(_DYN)
                        s = _normalize_dyn("".join(buf))
                        # 過濾掉只剩變數的無意義片段（如 `{0}`）或開頭是程式碼/URL 的字串
                        if s and CJK_RE.search(s) and not s.startswith(("data:image/", "http://", "https://")):
                            found.add(s)
                i = j + 1
                continue
            i += 1

    scan(clean)
    return found


def _extract_html_strings(src: str) -> set[str]:
    found: set[str] = set()
    # title / placeholder / aria-label 與文字節點
    for m in re.finditer(r'(?:title|placeholder|aria-label)="([^"]*)"', src):
        s = m.group(1).strip()
        if s and CJK_RE.search(s):
            found.add(s)
    no_script = re.sub(r"<(script|style)\b[\s\S]*?</\1>", "", src, flags=re.IGNORECASE)
    for part in re.split(r"<[^>]+>", no_script):
        s = part.strip()
        if s and CJK_RE.search(s):
            found.add(s)
    return found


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
        if path.suffix == ".js":
            by_file[rel] = _extract_js_strings(text)
        else:
            by_file[rel] = _extract_html_strings(text)
    return by_file


def load_locale(code: str) -> dict[str, str]:
    path = LOCALES_DIR / ("%s.json" % code)
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, str)}


def _key_order(key: str) -> tuple[bool, str]:
    return (not key.startswith("_"), key)             # _meta 這類說明排最前面


def check_file_layout(code: str, text: str) -> list[str]:
    """檔案本身的問題（json.loads 看不出來的）：衝突標記、重複的鍵、沒排序。"""
    name = "%s.json" % code
    if re.search(r"^(<{7}|={7}$|>{7})", text, re.M):
        return ["%s 還有 git 衝突標記（<<<<<<<／>>>>>>>）：兩邊的翻譯都保留、刪掉標記，再跑 --sort" % name]
    try:
        keys = [k for k, _ in json.loads(text, object_pairs_hook=list)]
    except ValueError as error:
        return ["%s 不是合法的 JSON：%s" % (name, error)]
    errors = []
    dupes = sorted({k for k in keys if keys.count(k) > 1}) if len(set(keys)) != len(keys) else []
    if dupes:
        errors.append("%s 有重複的鍵（%d）：%s" % (name, len(dupes), "、".join(k[:30] for k in dupes[:5])))
    if keys != sorted(keys, key=_key_order):
        errors.append("%s 沒有依鍵排序：請跑 python tools/check_i18n.py --sort" % name)
    return errors


def sort_locales() -> int:
    """依鍵排序並存檔，保留原本的換行格式。重複的鍵若翻譯不同，不猜哪個對，請人先處理。"""
    for code in LANGS:
        path = LOCALES_DIR / ("%s.json" % code)
        raw = path.read_bytes().decode("utf-8")
        blocking = [e for e in check_file_layout(code, raw) if "沒有依鍵排序" not in e and "重複的鍵" not in e]
        table: dict[str, str] = {}
        if not blocking:
            for key, value in json.loads(raw, object_pairs_hook=list):
                if table.setdefault(key, value) != value:
                    blocking.append("%s.json 的「%s」有兩種翻譯，請先留下一種" % (code, key[:40]))
        if blocking:
            for error in blocking:
                print("  [ERR]", error)
            return 1
        out = json.dumps({k: table[k] for k in sorted(table, key=_key_order)}, ensure_ascii=False, indent=2) + "\n"
        if "\r\n" in raw:
            out = out.replace("\n", "\r\n")
        if out != raw:
            path.write_bytes(out.encode("utf-8"))
        print("%s.json：%s（%d 條）" % (code, "已排序" if out != raw else "本來就排好了", len(table)))
    return 0


def is_wildcard_key(key: str) -> bool:
    """只由 {0} 與空白組成的萬用鍵（會把任何字串都誤判為已翻譯）。"""
    return not re.sub(r"\{\d+\}|\s+", "", key)


def compile_patterns(table: dict[str, str]) -> list[re.Pattern]:
    """比照 fekit/fe/i18n.js：值為 '==' 的鍵不會編譯成 pattern，萬用鍵也排除。"""
    pats: list[re.Pattern] = []
    for key, val in table.items():
        if val == SAME or is_wildcard_key(key) or not PLACEHOLDER_RE.search(key):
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


def is_covered(text: str, table: dict[str, str], pats: list[re.Pattern]) -> bool:
    if text in table:
        return True
    return any(p.match(text) for p in pats)


def validate_locales(locales: dict[str, dict[str, str]]) -> list[str]:
    errors: list[str] = []
    en, ja = locales["en"], locales["ja"]
    only_en = sorted(set(en) - set(ja))
    only_ja = sorted(set(ja) - set(en))
    if only_en:
        errors.append("Only in en.json (%d): %s" % (len(only_en), ", ".join(only_en[:8])))
    if only_ja:
        errors.append("Only in ja.json (%d): %s" % (len(only_ja), ", ".join(only_ja[:8])))
    for code, tbl in locales.items():
        for k, v in tbl.items():
            if is_wildcard_key(k):
                errors.append("%s.json contains wildcard key: %r" % (code, k))
            if not v.strip() and len(k.strip()) > 4:
                errors.append("%s.json empty value for: %s" % (code, k[:40]))
            if v != SAME:
                ks = sorted(PLACEHOLDER_RE.findall(k))
                vs = sorted(PLACEHOLDER_RE.findall(v))
                if ks != vs:
                    errors.append("%s.json placeholder mismatch: %s (key %s vs val %s)" % (code, k[:40], ks, vs))
            if code == "en" and v != SAME and KANA_RE.search(v):
                errors.append("en.json contains kana: %s -> %s" % (k[:30], v[:30]))
    return errors


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="檢查 Manga Studio 前端 i18n 覆蓋率與雙語一致性")
    parser.add_argument("--parity", action="store_true", help="只檢查 en/ja 鍵集合與格式是否正確")
    parser.add_argument("--missing", action="store_true", help="列出所有尚未覆蓋的字串")
    parser.add_argument("--strict", action="store_true", help="有缺翻、萬用鍵或格式錯誤即回傳非 0")
    parser.add_argument("--sort", action="store_true", help="把 en.json / ja.json 依鍵排序後存檔")
    args = parser.parse_args(argv)

    if args.sort:
        return sort_locales()
    layout: list[str] = []
    for code in LANGS:
        path = LOCALES_DIR / ("%s.json" % code)
        if path.is_file():
            layout += check_file_layout(code, path.read_text(encoding="utf-8"))
    if any("衝突標記" in e or "合法的 JSON" in e for e in layout):      # 讀不進來，後面的檢查都做不了
        for e in layout:
            print("  [ERR]", e)
        return 1

    locales = {code: load_locale(code) for code in LANGS}
    errors = layout + validate_locales(locales)
    print("Locale parity & format (en=%d, ja=%d): %s" % (len(locales["en"]), len(locales["ja"]), "OK" if not errors else "FAIL"))
    for e in errors[:20]:
        print("  [ERR]", e)

    if args.parity:
        return 0 if not errors else 1

    by_file = extract_frontend_strings()
    all_strings: set[str] = set()
    for s in by_file.values():
        all_strings |= s

    any_missing = False
    missing_by_lang: dict[str, list[str]] = {}
    for code in LANGS:
        tbl = locales[code]
        pats = compile_patterns(tbl)
        missing = sorted(s for s in all_strings if not is_covered(s, tbl, pats))
        missing_by_lang[code] = missing
        if missing:
            any_missing = True
        covered = len(all_strings) - len(missing)
        pct = (covered * 100.0 / len(all_strings)) if all_strings else 100.0
        print("\n[%s] covered %d / %d (%.1f%%), missing %d" % (code, covered, len(all_strings), pct, len(missing)))

    if args.missing:
        for code in LANGS:
            ms = missing_by_lang.get(code) or []
            if ms:
                print("\nMissing strings [%s] (%d):" % (code, len(ms)))
                for s in ms:
                    print(" ", s)

    en_pats = compile_patterns(locales["en"])
    gaps = []
    for rel, strings in by_file.items():
        miss = sum(1 for s in strings if not is_covered(s, locales["en"], en_pats))
        if miss:
            gaps.append((miss, len(strings), rel))
    gaps.sort(reverse=True)
    if gaps:
        print("\nTop files with missing translations (by en.json):")
        for miss, total, rel in gaps[:15]:
            print("  %4d / %4d  %s" % (miss, total, rel))

    if args.strict and (errors or any_missing):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
