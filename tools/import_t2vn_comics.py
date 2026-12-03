#!/usr/bin/env python3
"""把 T2VN（text_2_visual_novel）裡的舊漫畫專案整份搬進 Manga Studio 作品櫃。

為什麼不用「舊專案匯入」：那條路是給獨立的 text2comics 專案用的，會把 renders/、pages/ 等搬到
create/ 底下，也不帶 picks/（選圖）、letters/（嵌字）、plan/、scenes/ 與 project.yaml 的完整設定。
T2VN 的漫畫專案用的是 text2comics 原版目錄，Manga Studio 的 t2c 後端也直接讀這套目錄，
所以這裡整份照原樣複製，再補上 comic.json，選圖與嵌字都不會遺失。

來源一律唯讀：只讀 <works_dir>/<book_id>/comic/<project_id>/，不改、不刪。
重跑安全：已經搬過的專案（comic.json 的 source 記錄相同）會跳過。

用法（在 E:\\manga-studio 執行）：
    .venv\\Scripts\\python.exe tools\\import_t2vn_comics.py "E:\\text_2_visual_novel\\works" --dry-run
    .venv\\Scripts\\python.exe tools\\import_t2vn_comics.py "E:\\text_2_visual_novel\\works"
    .venv\\Scripts\\python.exe tools\\import_t2vn_comics.py "E:\\text_2_visual_novel\\works" --book qingkong
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from studio import config as studio_config  # noqa: E402
from studio import project as studio_project  # noqa: E402

# T2VN（t2c）的畫風預設集 → Manga Studio comic.json 的 style
STYLE_MAP = {"mono": "jp_bw", "color": "jp_color", "american": "us_color"}
SKIP_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}


def find_projects(works_dir: Path, only_book: str = "") -> list[dict]:
    """列出 works/<book>/comic/<pid>/project.yaml。"""
    found = []
    if not works_dir.is_dir():
        raise SystemExit("找不到 T2VN 作品資料夾：%s" % works_dir)
    for book in sorted(works_dir.iterdir()):
        if not book.is_dir() or (only_book and book.name != only_book):
            continue
        comic_root = book / "comic"
        if not comic_root.is_dir():
            continue
        book_meta = {}
        if (book / "book.json").is_file():
            try:
                book_meta = json.loads((book / "book.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                book_meta = {}
        for proj in sorted(comic_root.iterdir()):
            if proj.is_dir() and (proj / "project.yaml").is_file():
                found.append({"book_id": book.name, "project_id": proj.name, "path": proj, "book": book_meta})
    return found


def already_migrated(library: Path) -> dict[tuple[str, str], str]:
    """作品櫃裡已經從 T2VN 搬來的專案：(book_id, project_id) → MS 專案 ID。"""
    done: dict[tuple[str, str], str] = {}
    if not library.is_dir():
        return done
    for folder in library.iterdir():
        meta_path = folder / "comic.json"
        if not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        src = meta.get("source") or {}
        if isinstance(src, dict) and src.get("kind") == "t2vn":
            done[(str(src.get("book_id") or ""), str(src.get("project_id") or ""))] = folder.name
    return done


def tree_stats(src: Path) -> tuple[int, int]:
    files = [p for p in src.rglob("*") if p.is_file() and not (set(p.parts) & SKIP_NAMES)]
    return len(files), sum(p.stat().st_size for p in files)


def copy_tree(src: Path, dst: Path) -> int:
    """整份複製（保留時間戳）；目的地已有同名檔就不覆蓋。回傳複製的檔案數。"""
    count = 0
    for path in sorted(src.rglob("*")):
        if set(path.relative_to(src).parts) & SKIP_NAMES:
            continue
        target = dst / path.relative_to(src)
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            count += 1
    return count


def migrate_one(library: Path, item: dict) -> dict:
    src: Path = item["path"]
    cfg = yaml.safe_load((src / "project.yaml").read_text(encoding="utf-8")) or {}
    title = str(cfg.get("title") or item["project_id"]).strip() or item["project_id"]
    preset = str(cfg.get("style_preset") or "mono")
    # 專案 ID 用 <book_id>-<project_id>（中文書名會被 slugify 成 comic-<時間戳>，不好認）
    pid = re.sub(r"[^a-z0-9_-]+", "-", ("%s-%s" % (item["book_id"], item["project_id"])).lower()).strip("-_")[:64]
    if not pid or not pid[0].isalnum() or (library / pid).exists():
        pid = ""
    created = studio_project.create_project(
        library,
        title,
        kind="novel",
        reading=str(cfg.get("reading") or "rtl"),
        style=STYLE_MAP.get(preset, "jp_bw"),
        comfy_profile=str(cfg.get("comfy_profile") or ""),
        pid=pid,
    )
    dst = Path(created["path"]) if created.get("path") else library / created["id"]

    copied = copy_tree(src, dst)

    # MS 自己的作品櫃與小說轉漫視圖讀 source/novel/；t2c 原版讀 source/。兩邊都放。
    novel_dir = dst / "source" / "novel"
    novel_dir.mkdir(parents=True, exist_ok=True)
    for f in sorted((src / "source").glob("ch*")):
        if f.is_file() and f.suffix.lower() in (".txt", ".md") and not (novel_dir / f.name).exists():
            shutil.copy2(f, novel_dir / f.name)

    book_source = (item.get("book") or {}).get("source") or {}
    meta = studio_project.read_meta(dst)
    meta["source"] = {
        "kind": "t2vn",
        "book_id": item["book_id"],
        "project_id": item["project_id"],
        "path": str(src),
        # T2VN 這本書若來自 Novel Studio 書庫，記下書資料夾名，Portal 可以拿來對 NS 的書
        "ns_dir": str(book_source.get("dir_name") or "") if book_source.get("kind") == "library" else "",
        "migrated_at": int(time.time()),
    }
    studio_project.write_json_atomic(dst / "comic.json", meta)
    return {"id": meta.get("id") or dst.name, "path": str(dst), "copied": copied}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="把 T2VN 的舊漫畫專案整份搬進 Manga Studio")
    parser.add_argument("works_dir", help="T2VN 的作品資料夾（config.yaml 的 works_dir），例如 E:\\text_2_visual_novel\\works")
    parser.add_argument("--book", default="", help="只搬這一本（book_id）")
    parser.add_argument("--library", default="", help="Manga Studio 作品櫃；預設讀 config.json 的 library")
    parser.add_argument("--dry-run", action="store_true", help="只列出會搬哪些，不寫任何檔案")
    args = parser.parse_args(argv)

    works_dir = Path(args.works_dir).expanduser().resolve()
    library = Path(args.library).expanduser().resolve() if args.library else studio_config.library_dir(studio_config.load_config())
    items = find_projects(works_dir, args.book.strip())
    done = already_migrated(library)

    print("T2VN 作品資料夾：%s" % works_dir)
    print("Manga Studio 作品櫃：%s" % library)
    if not items:
        print("沒有找到漫畫專案。")
        return 0

    moved = 0
    for item in items:
        key = (item["book_id"], item["project_id"])
        n_files, n_bytes = tree_stats(item["path"])
        label = "%s/%s（%d 個檔，%.1f MB）" % (key[0], key[1], n_files, n_bytes / 1048576)
        if key in done:
            print("  [略過] %s：已經搬過 → %s" % (label, done[key]))
            continue
        if args.dry_run:
            print("  [會搬] %s" % label)
            continue
        result = migrate_one(library, item)
        moved += 1
        print("  [完成] %s → %s（複製 %d 個檔）" % (label, result["path"], result["copied"]))

    if args.dry_run:
        print("（--dry-run：沒有寫入任何檔案）")
    else:
        print("搬了 %d 個專案。T2VN 裡的原資料夾保持不動，確認 Manga Studio 裡都正常後再決定要不要刪。" % moved)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
