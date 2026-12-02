"""作品術語表：人名、專有名詞的固定譯法，存成 works/<id>/glossary.tsv。

每行一條「原文<TAB>譯文<TAB>備註」，也接受 Sakura 格式「原文->譯文 #備註」；
# 開頭的行是註解。翻譯時只送出本頁原文真的有出現的詞條，讓小模型不會被無關詞條干擾。
"""
from pathlib import Path

FILENAME = "glossary.tsv"
MAX_ENTRIES = 2000


def parse(text):
    """把使用者貼上的文字解析成 [{"src","dst","note"}]，重複的原文以後面那條為準。"""
    entries = {}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" in raw:
            parts = [p.strip() for p in raw.split("\t")]
            src = parts[0]
            dst = parts[1] if len(parts) > 1 else ""
            note = parts[2] if len(parts) > 2 else ""
        elif "->" in line:
            src, _, rest = line.partition("->")
            dst, _, note = rest.partition("#")
            src, dst, note = src.strip(), dst.strip(), note.strip()
        else:
            continue
        if not src or not dst:
            continue
        entries[src] = {"src": src[:100], "dst": dst[:100], "note": note[:200]}
        if len(entries) >= MAX_ENTRIES:
            break
    return list(entries.values())


def to_tsv(entries):
    lines = ["# 原文\t譯文\t備註"]
    for e in entries or []:
        cols = [e.get("src", ""), e.get("dst", ""), e.get("note", "")]
        lines.append("\t".join(str(c).replace("\t", " ").replace("\n", " ") for c in cols).rstrip("\t"))
    return "\n".join(lines) + "\n"


def path_for(work_root):
    return Path(work_root) / FILENAME


def load(work_root):
    p = path_for(work_root)
    if not p.is_file():
        return []
    return parse(p.read_text(encoding="utf-8"))


def save(work_root, entries):
    p = path_for(work_root)
    tmp = p.with_suffix(".tsv.tmp")
    tmp.write_text(to_tsv(entries), encoding="utf-8")
    tmp.replace(p)
    return entries


def match(entries, texts):
    """回傳原文有出現在 texts 任一句中的詞條（長詞優先，避免「花子」吃掉「山田花子」）。"""
    joined = "\n".join(str(t or "") for t in texts)
    if not joined.strip():
        return []
    hits = [e for e in entries or [] if e.get("src") and e["src"] in joined]
    return sorted(hits, key=lambda e: -len(e["src"]))


def sakura_lines(entries):
    """Sakura v1.0 官方術語表格式：每行「原文->譯文 #備註」。"""
    out = []
    for e in entries:
        line = "%s->%s" % (e["src"], e["dst"])
        if e.get("note"):
            line += " #%s" % e["note"]
        out.append(line)
    return "\n".join(out)


def prompt_lines(entries):
    """給一般 LLM／VLM 的術語表提示（每行「原文 → 譯文（備註）」）。"""
    out = []
    for e in entries:
        line = "%s → %s" % (e["src"], e["dst"])
        if e.get("note"):
            line += "（%s）" % e["note"]
        out.append(line)
    return "\n".join(out)
