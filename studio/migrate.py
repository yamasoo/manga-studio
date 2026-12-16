"""舊專案無損匯入遷移器：將 comics2text / comic frame / text2comics 舊資料夾複製轉為 comic.json v1。

絕不修改或刪除原始資料夾，所有資料以複製方式匯入新專案。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

import yaml

from . import project as proj_mod


class MigrateError(Exception):
    pass


def detect_legacy_kind(src_dir: Path) -> str:
    src = Path(src_dir)
    if not src.is_dir():
        raise MigrateError("來源資料夾不存在：%s" % src)
    if (src / "comic.json").is_file():
        return "comic_studio"
    if (src / "book.json").is_file():
        return "novel_studio"
    if (src / "work.json").is_file():
        return "comics2text"
    if (src / "project.yaml").is_file():
        # 區分 comic frame 與 text2comics
        if (src / "frames").is_dir() or (src / "overlays").is_dir():
            return "comicframe"
        if (src / "bible").is_dir() or (src / "storyboard").is_dir() or (src / "source").is_dir():
            return "text2comics"
        data = yaml.safe_load((src / "project.yaml").read_text(encoding="utf-8")) or {}
        if "style" in data or "comfy_profile" in data:
            return "text2comics"
        return "comicframe"
    raise MigrateError("無法辨識來源格式（找不到 book.json、work.json 或 project.yaml）：%s" % src)


def _copy_tree_contents(src: Path, dst: Path) -> int:
    if not src.is_dir():
        return 0
    dst.mkdir(parents=True, exist_ok=True)
    count = 0
    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
            count += 1
        elif item.is_file():
            shutil.copy2(item, target)
            count += 1
    return count


_FM_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n(.*))?\Z", re.S)
_ID_OK_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


class _IndentDumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def _dump_card_yaml(meta: dict) -> str:
    return yaml.dump(
        meta,
        Dumper=_IndentDumper,
        allow_unicode=True,
        sort_keys=False,
        width=1000,
    ).strip()


def _import_ns_character_images(
    src: Path,
    dst: Path,
    cid: str,
    candidate_names: list[str],
    manifest: dict,
    picks: dict,
    card_meta: dict,
) -> int:
    """從 NS 的 illust/characters/<角色名>/ 複製角色圖至 t2c renders/bible/ 並寫入 picks.json。"""
    char_illust_root = src / "illust" / "characters"
    if not char_illust_root.is_dir():
        return 0
    folder_map = {p.name.lower(): p for p in char_illust_root.iterdir() if p.is_dir()}
    matched_dir = None
    for cand in candidate_names:
        key = str(cand or "").strip().lower()
        if key and key in folder_map:
            matched_dir = folder_map[key]
            break
    if matched_dir is None:
        return 0

    imgs = sorted(
        p for p in matched_dir.iterdir()
        if p.is_file() and p.suffix.lower() in _IMG_EXTS and not p.name.startswith(".")
    )
    if not imgs:
        return 0

    # 若 _illustrations.json 指定主圖，排在最前面
    idx_file = matched_dir / "_illustrations.json"
    if idx_file.is_file():
        try:
            idx_doc = json.loads(idx_file.read_text(encoding="utf-8"))
            primary = str(idx_doc.get("primary") or idx_doc.get("main") or "").strip()
            if primary:
                imgs.sort(key=lambda p: (0 if p.name == primary else 1, p.name.lower()))
        except Exception:
            pass

    from PIL import Image
    out_dir = dst / "renders" / "bible"
    out_dir.mkdir(parents=True, exist_ok=True)
    jid = "ref_c_%s_default_full" % cid
    manifest[jid] = {"kind": "character", "id": cid, "outfit": "default", "view": "full"}

    copied = 0
    first_name = ""
    for seq, img_path in enumerate(imgs[:4], 1):
        out_name = "%s_s%d.png" % (jid, seq)
        out_path = out_dir / out_name
        try:
            with Image.open(img_path) as im:
                im.convert("RGB").save(out_path, format="PNG")
            copied += 1
            if not first_name:
                first_name = out_name
        except Exception:
            continue

    if first_name:
        sig = ""
        try:
            from modules.t2c import bible as t2c_bible
            sig = t2c_bible.card_signature(card_meta, "default")
        except Exception:
            sig = ""
        picks.setdefault("characters", {}).setdefault(cid, {}).setdefault("default", {})["full"] = {
            "image": first_name,
            "sig": sig,
        }
    return copied


def _slugify_card_id(raw_id: str, fallback: str = "") -> str:
    s = re.sub(r"[^a-z0-9_-]+", "_", str(raw_id or "").strip().lower()).strip("_-")
    if s and _ID_OK_RE.match(s):
        return s
    seed = str(fallback or raw_id or "char").strip()
    s2 = re.sub(r"[^a-z0-9_-]+", "_", seed.lower()).strip("_-")
    if s2 and _ID_OK_RE.match(s2):
        return s2
    return "char_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8]


def _parse_md_frontmatter(text: str) -> tuple[dict, str]:
    clean = text.lstrip("\ufeff")
    m = _FM_RE.match(clean)
    if not m:
        return {}, clean.strip()
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    return meta, (m.group(2) or "").strip()


def _extract_prompt_en(body: str) -> str:
    """從 NS 角色卡「## 繪圖提示」抽出英文描述／標籤（若有）。"""
    m = re.search(r"##\s*繪圖提示\b(.*?)(?:\n##\s+|\Z)", body, re.S)
    if not m:
        return ""
    block = m.group(1)
    for pat in (r"[-*]\s*描述[：:]\s*(.+)", r"[-*]\s*標籤[：:]\s*(.+)"):
        hit = re.search(pat, block)
        if hit:
            val = hit.group(1).strip()
            if val and not val.startswith("<!--"):
                return val
    return ""


def _import_ns_bible(src: Path, dst: Path) -> dict:
    """將 NS 書籍的 bible/visual-cards、bible/characters 與參考設定無損轉入 t2c 視覺聖經。"""
    ns_bible = src / "bible"
    stats = {
        "visual_cards_confirmed": 0,
        "visual_cards_draft": 0,
        "character_cards_draft": 0,
        "ns_notes_copied": 0,
        "character_images_copied": 0,
    }
    if not ns_bible.is_dir():
        return stats

    # 若 NS 有封面圖（illust/cover/），複製一張作專案封面
    cover_dir = src / "illust" / "cover"
    if cover_dir.is_dir():
        cover_imgs = sorted(
            p for p in cover_dir.iterdir()
            if p.is_file() and p.suffix.lower() in _IMG_EXTS and not p.name.startswith(".")
        )
        if cover_imgs:
            try:
                from PIL import Image
                with Image.open(cover_imgs[0]) as im:
                    im.convert("RGB").save(dst / "cover.png", format="PNG")
            except Exception:
                pass

    manifest: dict = {}
    picks: dict = {"version": 1, "characters": {}, "locations": {}}

    # 1. 複製原始參考設定至 bible/ns_notes/（唯讀備存，供 t2c 掃描原著＋成卡自動引用）
    notes_dst = dst / "bible" / "ns_notes"
    for sub in ("characters", "world", "factions"):
        sub_src = ns_bible / sub
        if not sub_src.is_dir():
            continue
        for p in sorted(sub_src.iterdir()):
            if p.is_file() and p.suffix.lower() in (".md", ".txt") and not p.name.startswith((".", "_")):
                target = notes_dst / sub / p.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, target)
                stats["ns_notes_copied"] += 1
    for fname in ("story-core.md", "style.md", "glossary.md", "author-prefs.md", "author-preferences.md"):
        fp = ns_bible / fname
        if fp.is_file():
            notes_dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fp, notes_dst / fname)
            stats["ns_notes_copied"] += 1
    if (ns_bible / "glossary.json").is_file():
        shutil.copy2(ns_bible / "glossary.json", dst / "bible" / "glossary.json")

    # 嘗試載入 t2c bible_check 以判斷已確認視覺卡是否可直接定案入庫
    try:
        from modules.t2c import bible_check as t2c_bc
        from modules.t2c import script as t2c_script
    except Exception:
        t2c_bc, t2c_script = None, None

    used_ids: set[str] = set()
    covered_sources: set[str] = set()
    covered_names: set[str] = set()

    # 2. 優先匯入 NS 結構化視覺卡（bible/visual-cards/*.md）→ 原生相容 t2c sections/outfits 格式
    vc_dir = ns_bible / "visual-cards"
    if vc_dir.is_dir():
        for vp in sorted(vc_dir.glob("*.md")):
            if vp.name.startswith((".", "_")):
                continue
            raw = vp.read_text(encoding="utf-8", errors="replace")
            meta, body = _parse_md_frontmatter(raw)
            if not meta:
                continue

            cid = _slugify_card_id(str(meta.get("id") or vp.stem), fallback=str(meta.get("name") or vp.stem))
            base_cid = cid
            idx = 2
            while cid in used_ids:
                cid = "%s_%d" % (base_cid, idx)
                idx += 1
            used_ids.add(cid)

            name = str(meta.get("name") or vp.stem).strip()
            aliases = [str(a).strip() for a in (meta.get("aliases") or []) if str(a).strip()]
            src_rel = str(meta.get("source") or "").strip().replace("\\", "/")
            if src_rel:
                covered_sources.add(src_rel.lower())
                covered_sources.add(Path(src_rel).name.lower())
            covered_names.add(name)
            covered_names.update(aliases)

            # 轉成純 t2c 視覺卡 frontmatter（移除 NS 專屬的 vn / source 欄位）
            t2c_meta: dict = {
                "id": cid,
                "name": name,
                "aliases": aliases,
            }
            if isinstance(meta.get("sections"), dict):
                t2c_meta["sections"] = meta["sections"]
            elif meta.get("look_en"):
                t2c_meta["look_en"] = str(meta["look_en"]).strip()
            if isinstance(meta.get("outfits"), dict):
                t2c_meta["outfits"] = meta["outfits"]

            status = str(meta.get("status") or "draft").strip().lower()
            is_confirmed = status == "confirmed"
            if is_confirmed and t2c_bc and t2c_script:
                try:
                    issues = t2c_bc.check_card(t2c_meta, "character")
                    if t2c_script.errors(issues):
                        is_confirmed = False
                except Exception:
                    is_confirmed = False

            if not is_confirmed:
                t2c_meta["status"] = "draft"

            fm = _dump_card_yaml(t2c_meta)
            md_out = "---\n%s\n---\n\n%s\n" % (fm, body) if body else "---\n%s\n---\n" % fm

            if is_confirmed:
                target = dst / "bible" / "characters" / ("%s.md" % cid)
                stats["visual_cards_confirmed"] += 1
            else:
                target = dst / "bible" / "drafts" / "characters" / ("%s.md" % cid)
                stats["visual_cards_draft"] += 1
            proj_mod.write_atomic(target, md_out)

            # 一併匯入 NS 既有角色插圖（illust/characters/<角色名>/）
            cand_names = [Path(src_rel).stem] if src_rel else []
            cand_names += [name, *aliases, cid]
            stats["character_images_copied"] += _import_ns_character_images(
                src, dst, cid, cand_names, manifest, picks, t2c_meta,
            )

    # 3. 補齊尚未建立 visual-card 的 bible/characters/*.md → 轉為 t2c 視覺聖經草稿卡
    char_dir = ns_bible / "characters"
    if char_dir.is_dir():
        for cp in sorted(char_dir.glob("*.md")):
            if cp.name.startswith((".", "_")):
                continue
            rel_key = ("bible/characters/" + cp.name).lower()
            if rel_key in covered_sources or cp.name.lower() in covered_sources:
                continue

            raw = cp.read_text(encoding="utf-8", errors="replace")
            meta, body = _parse_md_frontmatter(raw)
            name = str(meta.get("name") or "").strip()
            if not name:
                h1 = re.search(r"^#\s+(.+)$", body, re.M)
                name = h1.group(1).strip() if h1 else cp.stem
            raw_aliases = meta.get("aliases") or []
            if isinstance(raw_aliases, str):
                raw_aliases = [raw_aliases]
            aliases = [str(a).strip() for a in raw_aliases if str(a).strip()]
            single_alias = str(meta.get("alias") or "").strip()
            if single_alias and single_alias not in aliases and single_alias != name:
                aliases.append(single_alias)

            if name in covered_names or cp.stem in covered_names or any(a in covered_names for a in aliases):
                continue

            cid = _slugify_card_id(str(meta.get("id") or cp.stem), fallback=name)
            base_cid = cid
            idx = 2
            while cid in used_ids:
                cid = "%s_%d" % (base_cid, idx)
                idx += 1
            used_ids.add(cid)

            look_en = _extract_prompt_en(body)
            t2c_meta = {
                "id": cid,
                "name": name,
                "aliases": aliases,
                "status": "draft",
                "look_en": look_en,
                "outfits": {"default": ""},
            }
            fm = _dump_card_yaml(t2c_meta)
            md_out = "---\n%s\n---\n\n%s\n" % (fm, body) if body else "---\n%s\n---\n" % fm
            proj_mod.write_atomic(dst / "bible" / "drafts" / "characters" / ("%s.md" % cid), md_out)
            stats["character_cards_draft"] += 1

            stats["character_images_copied"] += _import_ns_character_images(
                src, dst, cid, [cp.stem, name, *aliases, cid], manifest, picks, t2c_meta,
            )

    if manifest:
        proj_mod.write_json_atomic(dst / "renders" / "bible" / "manifest.json", manifest)
    if picks.get("characters") or picks.get("locations"):
        proj_mod.write_json_atomic(dst / "bible" / "picks.json", picks)

    return stats


_CN_NUM_CHARS = "零〇一二三四五六七八九十百千兩"


def _chapter_sort_key(path: Path) -> tuple[int, str]:
    """先看阿拉伯數字（含全形），再看中文數字（第一章、第十二回…），讓章節照章號排。"""
    stem = path.stem.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    m = re.search(r"(\d+)", stem)
    no = int(m.group(1)) if m else None
    if no is None:
        m = re.search(r"第\s*([" + _CN_NUM_CHARS + r"]+)", stem) or re.search(r"([" + _CN_NUM_CHARS + r"]+)", stem)
        if m:
            from modules.t2c import importer as t2c_importer
            no = t2c_importer.cn_to_int(m.group(1))
    if not no or no <= 0:
        no = 10**9
    return (no, path.name.lower())


def import_novel_studio(
    library: Path,
    ns_dir: Path,
    *,
    title_override: str = "",
    style: str = "jp_bw",
    reading: str = "rtl",
) -> dict:
    """無損唯讀匯入 Novel Studio（v3.0+）書籍資料夾至小說轉漫專案。

    絕不修改或刪除來源目錄及其 .studio/。
    """
    src = Path(ns_dir).resolve()
    if not src.is_dir():
        raise MigrateError("Novel Studio 書籍資料夾不存在：%s" % src)

    book_json = src / "book.json"
    meta: dict = {}
    if book_json.is_file():
        try:
            meta = json.loads(book_json.read_text(encoding="utf-8"))
        except Exception as exc:
            raise MigrateError("無法讀取 book.json：%s" % exc)
    elif not (src / "manuscript").is_dir():
        raise MigrateError("來源資料夾缺少 book.json 與 manuscript/，不是有效的 Novel Studio 書籍目錄：%s" % src)

    ms_dir = src / "manuscript"
    if not ms_dir.is_dir():
        raise MigrateError("找不到 manuscript/ 正文目錄：%s" % ms_dir)

    src_files = sorted(
        (
            p for p in ms_dir.iterdir()
            if p.is_file()
            and p.suffix.lower() in (".md", ".txt")
            and not p.name.startswith((".", "_"))
        ),
        key=_chapter_sort_key,
    )
    if not src_files:
        raise MigrateError("manuscript/ 目錄中尚無任何章節定稿（*.md / *.txt）")

    title = title_override.strip() or str(meta.get("title") or src.name)
    created = proj_mod.create_project(
        library,
        title,
        kind="novel",
        reading=reading or "rtl",
        style=style or "jp_bw",
    )
    dst = Path(created["path"])

    used_nos: set[int] = set()
    imported_chapters: list[dict] = []
    warnings: list[str] = []
    from modules.t2c import importer as t2c_importer
    for seq, sf in enumerate(src_files, 1):
        text, encoding = t2c_importer.decode(sf.read_bytes())
        text = text.strip()
        if not text:
            continue
        if encoding not in ("UTF-8", "UTF-16"):
            warnings.append("「%s」不是 UTF-8，已用 %s 解碼。" % (sf.name, encoding))
        m = re.search(r"(\d+)", sf.stem)
        ch_no = int(m.group(1)) if m and int(m.group(1)) > 0 else seq
        while ch_no in used_nos:
            ch_no += 1
        used_nos.add(ch_no)

        fname = "ch%03d.txt" % ch_no
        proj_mod.write_atomic(dst / "source" / "novel" / fname, text + "\n")
        proj_mod.write_atomic(dst / "source" / fname, text + "\n")

        first_line = text.splitlines()[0].lstrip("#").strip() if text else ""
        imported_chapters.append({"no": ch_no, "file": fname, "title": first_line,
                                  "chars": len(text), "encoding": encoding})

    if not imported_chapters:
        raise MigrateError("manuscript/ 中的章節檔案皆為空白")

    # 記下來源書，t2x-suite Portal 與深連結（#/open?ns=）靠它對應 Novel Studio 的書
    meta_now = proj_mod.read_meta(dst)
    meta_now["source"] = {"kind": "novel_studio", "dir": src.name, "path": str(src)}
    proj_mod.write_json_atomic(dst / "comic.json", meta_now)

    # 同步匯入 NS 視覺聖經（visual-cards / characters / 參考設定）
    bible_stats = _import_ns_bible(src, dst)

    # 同步寫入 t2c 的 project.yaml（畫風只寫 style_preset）
    proj_mod.write_t2c_settings(dst, {"title": title, "style": style or "jp_bw", "reading": reading or "rtl"})

    total_cards = (
        bible_stats["visual_cards_confirmed"]
        + bible_stats["visual_cards_draft"]
        + bible_stats["character_cards_draft"]
    )
    return {
        "kind": "novel_studio",
        "chapters": len(imported_chapters),
        "chapters_list": imported_chapters,
        "bible": bible_stats,
        "cards_imported": total_cards,
        "warnings": warnings,
        "project": proj_mod.project_summary(dst),
    }


def import_legacy(library: Path, src_dir: Path, *, title_override: str = "") -> dict:
    src = Path(src_dir).resolve()
    kind = detect_legacy_kind(src)
    if kind == "comic_studio":
        raise MigrateError("來源已經是 Comic Studio 專案（已有 comic.json）")
    if kind == "novel_studio":
        return import_novel_studio(library, src, title_override=title_override)

    if kind == "comics2text":
        meta = json.loads((src / "work.json").read_text(encoding="utf-8"))
        title = title_override.strip() or str(meta.get("title") or src.name)
        created = proj_mod.create_project(
            library,
            title,
            kind="comic",
            reading=meta.get("reading", "rtl"),
            source_lang=meta.get("source_lang", "日文"),
            target_lang=meta.get("target_lang", "繁體中文（台灣用語）"),
        )
        dst = Path(created["path"])
        _copy_tree_contents(src / "pages", dst / "source" / "pages")
        _copy_tree_contents(src / "ocr", dst / "translate" / "ocr")
        _copy_tree_contents(src / "mask", dst / "translate" / "mask")
        _copy_tree_contents(src / "clean", dst / "translate" / "clean")
        _copy_tree_contents(src / "rendered", dst / "translate" / "rendered")
        _copy_tree_contents(src / "cast", dst / "translate" / "cast")
        if (src / "glossary.json").is_file():
            shutil.copy2(src / "glossary.json", dst / "bible" / "glossary.json")
        if meta.get("pages"):
            proj_mod.update_meta(dst, {"pages": meta["pages"]})
        return {"kind": kind, "project": proj_mod.project_summary(dst)}

    if kind == "comicframe":
        meta = yaml.safe_load((src / "project.yaml").read_text(encoding="utf-8")) or {}
        title = title_override.strip() or str(meta.get("name") or src.name)
        created = proj_mod.create_project(library, title, kind="comic", reading=meta.get("reading", "rtl"))
        dst = Path(created["path"])
        _copy_tree_contents(src / "pages", dst / "source" / "pages")
        _copy_tree_contents(src / "frames", dst / "frames" / "detected")
        _copy_tree_contents(src / "overlays", dst / "frames" / "overlays")
        return {"kind": kind, "project": proj_mod.project_summary(dst)}

    # text2comics
    meta = yaml.safe_load((src / "project.yaml").read_text(encoding="utf-8")) or {}
    title = title_override.strip() or str(meta.get("title") or meta.get("name") or src.name)
    created = proj_mod.create_project(
        library,
        title,
        kind="novel",
        reading=meta.get("reading", "rtl"),
        style=str(meta.get("style") or {"mono": "jp_bw", "color": "jp_color", "american": "us_color"}.get(str(meta.get("style_preset") or ""), "jp_bw")),
        comfy_profile=str(meta.get("comfy_profile") or ""),
    )
    dst = Path(created["path"])
    _copy_tree_contents(src / "source", dst / "source" / "novel")
    _copy_tree_contents(src / "bible", dst / "bible")
    _copy_tree_contents(src / "picks", dst / "picks")
    _copy_tree_contents(src / "letters", dst / "letters")
    _copy_tree_contents(src / "script", dst / "create" / "script")
    _copy_tree_contents(src / "storyboard", dst / "create" / "storyboard")
    _copy_tree_contents(src / "plan", dst / "create" / "plan")
    _copy_tree_contents(src / "scenes", dst / "create" / "scenes")
    _copy_tree_contents(src / "build", dst / "create" / "build")
    _copy_tree_contents(src / "renders", dst / "create" / "renders")
    _copy_tree_contents(src / "pages", dst / "create" / "composed")
    if (src / "pages.json").is_file():
        shutil.copy2(src / "pages.json", dst / "create" / "pages.json")
    if meta.get("layout"):
        proj_mod.update_meta(dst, {"layout": meta["layout"]})
    # 保留舊 project.yaml 的完整設定（lettering、comfy、providers…），不被基本設定蓋掉
    dst_yaml = dst / "project.yaml"
    try:
        dst_settings = yaml.safe_load(dst_yaml.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        dst_settings = {}
    if not isinstance(dst_settings, dict):
        dst_settings = {}
    merged = dict(dst_settings)
    if isinstance(meta, dict):
        merged.update(meta)
    merged["title"] = title
    proj_mod.write_atomic(dst_yaml, yaml.safe_dump(merged, allow_unicode=True, sort_keys=False))
    return {"kind": kind, "project": proj_mod.project_summary(dst)}
