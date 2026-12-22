# Manga Studio — Local Integrated Manga Workbench (v2.0)

[繁體中文](README.md) · [English](README.en.md) · [日本語](README.ja.md)

Unifies **Comic Translation & Lettering (`c2t`)**, **Panel Detection & Layout Extraction (`comicframe`)**, and **Novel-to-Manga & Composition (`t2c`)** into a single local workbench (one FastAPI backend, one `.venv`, zero-build `fekit` frontend).

## Core Features

1. **Comic Translation & Lettering (`c2t`)**
   - Supports importing images, folders, `.zip`, `.cbz`, and `.pdf`.
   - Translation length control: estimates a limit per line from the original length and tells the model; lines still much too long are sent back once to be shortened (never cut off). Can be turned off in Settings; not applied to SakuraLLM.
   - Fully offline pipeline: CTD text detection → `manga-ocr` recognition → `llama.cpp` (Sakura) or cloud API translation → LaMa inpainting → vertical/horizontal lettering.
   - Interactive SVG proofreading & export: drag-and-resize bubbles, font switching, TSV glossary & batch replace, OpenCC conversion, Magi v2 speaker tagging, and single-page/full-book layered PSD, PDF, CBZ, and script/novel export.
2. **Panel Detection & Layout Extraction (`comicframe`)**
   - `RT-DETRv4` model with DirectML / CUDA GPU acceleration, page-level panel splitting, bleed detection, and inset panel detection.
   - Human-readable SVG layout wireframes with single-edge bleed & inset editing, and one-click export as `t2c` storyboard templates.
3. **Novel-to-Manga & Composition (`t2c`)**
   - Supports `.txt` / `.md` / `.docx` chapter splitting and read-only import of manuscripts, structured visual cards, character sheets, and illustrations from **Novel Studio (NS)**.
   - Structured Visual Bible editing with validation highlights, seven-stage adaptation pipeline (Source → Dialogue Split → Plan → Script → Storyboard → ComfyUI Render → Lettering & Composition).
   - 44 built-in storyboard layouts (including 13 commercial manga bleed, full-bleed, diagonal, and inset templates).
   - Wordless check ("Wordless check" on the Pages tab): shows the page without dialogue to the vision model, asks what it sees, then compares that with the storyboard and lists panels whose action, emotion or order did not come across, with visual fixes. Uses the model assigned to "Vision QA" in Settings, two calls per page; it only reports, never edits the storyboard or blocks export.

## Quick Start (Windows)

Double-click `start.bat` to automatically create `.venv`, install dependencies, and open the browser (default `http://127.0.0.1:8010/`).

Or launch manually:
```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

> **Windows GPU Acceleration (Recommended)**: Install `onnxruntime-directml` (or `onnxruntime-gpu` for CUDA) in place of `onnxruntime` for accelerated panel detection and ONNX models.

## Unified Project Layout (`comic.json` v1)

```text
<project-folder>/
├── comic.json                 # Project metadata (kind, reading direction, language, style, ComfyUI profile)
├── source/
│   ├── novel/                 # Source novel chapters (ch001.txt / .md)
│   └── pages/                 # Original comic pages (p001.png..., shared read-only by c2t & comicframe)
├── bible/                     # Shared character/location cards, glossary.json, drafts/
├── translate/                 # Translation & lettering outputs (ocr / mask / clean / cast / rendered)
├── frames/                    # Panel detection outputs (detected / overlays / templates)
├── create/                    # Novel-to-manga outputs (script / storyboard / build / renders / composed)
└── .studio/                   # Backups (latest 30 in backup/) and job history (jobs/)
```

## Read-Only Legacy Import

Supports read-only lossless import from legacy **`comics2text`**, **`comic frame`**, **`text2comics`**, and **Novel Studio** project folders (source folders are never modified or deleted).

## Migrating Legacy Comic Projects from T2VN

The legacy comic pipeline previously embedded in [text_2_visual_novel](https://github.com/yamasoo/text_2_visual_novel) (T2VN) has moved to Manga Studio. Use `tools/import_t2vn_comics.py` to copy legacy T2VN comic projects (`<T2VN works>/<book_id>/comic/<project_id>/`) into your library:

```powershell
# Run inside the Manga Studio folder; first argument is T2VN's works folder
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN folder>\works" --dry-run   # Preview only
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN folder>\works"             # Perform copy
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN folder>\works" --book <book_id>   # Single book
```

- **Full copy**: Preserves storyboards, renders, picks (`picks/`), lettering (`letters/`), `plan/`, `scenes/`, custom layouts, `project.yaml`, and `settings.json`.
- **Read-only & idempotent**: Never modifies or deletes T2VN data; already-migrated projects are skipped automatically.

## Running Tests

```powershell
.venv\Scripts\python.exe -m pytest tests -q
```
