# Manga Studio — 本機漫畫整合工作台（v2.0）

[繁體中文](README.md) · [English](README.en.md) · [日本語](README.ja.md)

將 **漫畫翻譯與嵌字（`c2t`）**、**分鏡切格與版型萃取（`comicframe`）** 與 **小說轉漫畫與組版（`t2c`）** 整併為單一本機工作台（單一 FastAPI 後端、單一 `.venv`、無建置 `fekit` 前端介面）。

## 核心功能

1. **漫畫翻譯與嵌字（`c2t`）**
   - 支援圖片、資料夾、`.zip` / `.cbz` / `.pdf` 匯入。
   - 本機離線流程：CTD 文字偵測 → `manga-ocr` 辨識 → `llama.cpp`（Sakura）或雲端 API 翻譯 → LaMa 無痕擦字 → 繁中直排／橫排嵌字。
   - 進階校對與匯出：SVG 互動拖曳微調、字體切換、詞彙表 TSV 與批次取代、OpenCC 繁簡轉換、Magi v2 說話者自動標註，以及單頁／整本分層 PSD、PDF、CBZ、劇本／小說匯出。
2. **分鏡切格與版型萃取（`comicframe`）**
   - `RT-DETRv4` 模型支援 DirectML / CUDA GPU 加速，提供挑頁拆格、自動偵測出血邊與疊格畫中畫。
   - 以人類可讀的 SVG 版型線框呈現，可微調單邊出血與疊格，並依 `N格-序號-來自《作品名》pNNN` 命名一鍵匯出為小說轉漫版型模板。
3. **小說轉漫畫與組版（`t2c`）**
   - 支援 `.txt` / `.md` / `.docx` 整本切章，以及從 **Novel Studio（NS）** 書籍目錄唯讀無損匯入正文、結構化視覺卡、角色設定與插圖。
   - 視覺聖經分段編輯（含錯誤／提醒欄位高亮）、七階段改編（原著 → 切對話 → 規劃 → 劇本 → 分鏡 → ComfyUI 出圖 → 嵌字與組版）。
   - 內建 44 套分鏡版型（含 13 套商業日漫單邊出血、滿版出血、斜格出血與疊格畫中畫模板）。

## 快速啟動（Windows）

雙擊 `start.bat`，自動建立單一 `.venv`、安裝相依套件並開啟瀏覽器（預設 `http://127.0.0.1:8010/`）。

或手動啟動：
```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

> **Windows GPU 加速（建議）**：若要讓分鏡偵測與 ONNX 模型使用顯卡加速，可將 `onnxruntime` 換裝為 `onnxruntime-directml`（或 CUDA 環境安裝 `onnxruntime-gpu`）。

## 統一專案結構（`comic.json` v1）

```text
<專案資料夾>/
├── comic.json                 # 專案元資料（類型、閱讀方向、語言、畫風、ComfyUI profile）
├── source/
│   ├── novel/                 # 原著小說章節（ch001.txt / .md）
│   └── pages/                 # 原始漫畫頁（p001.png...，翻譯與分鏡偵測共用、唯讀）
├── bible/                     # 跨模組共用的角色卡、地點卡、glossary.json、drafts/
├── translate/                 # 翻譯與嵌字產出（ocr / mask / clean / cast / rendered）
├── frames/                    # 分鏡偵測產出（detected / overlays / templates）
├── create/                    # 小說轉漫產出（script / storyboard / build / renders / composed）
└── .studio/                   # 工作台備份（backup/ 保留最新 30 份）與任務紀錄（jobs/）
```

## 舊專案無損匯入

支援唯讀無損匯入既有的 **`comics2text`（舊版 `manga-studio`）**、**`comic frame`**、**`text2comics`** 與 **Novel Studio** 專案資料夾（絕不修改或刪除原資料夾）。

## 從 T2VN 搬舊漫畫專案

[text_2_visual_novel](https://github.com/yamasoo/text_2_visual_novel)（T2VN）以前內嵌的漫畫線已移到 Manga Studio。T2VN 裡的舊漫畫專案（`<T2VN works>/<book_id>/comic/<project_id>/`）可以用 `tools/import_t2vn_comics.py` 整份搬進作品櫃：

```powershell
# 在 Manga Studio 資料夾執行；第一個參數是 T2VN 的 works 資料夾
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN 資料夾>\works" --dry-run   # 先試跑：只列出會搬哪些
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN 資料夾>\works"             # 正式搬
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN 資料夾>\works" --book <book_id>   # 只搬一本
```

- **整份照原樣複製**：分鏡、出圖、選圖（`picks/`）、嵌字（`letters/`）、`plan/`、`scenes/`、自訂版型、`project.yaml` 與 `settings.json` 都帶過來；一般的「舊專案匯入」會漏掉選圖與嵌字，所以 T2VN 的專案請用這支工具。
- **專案 ID** 是「書 ID-專案 ID」（例如 `mybook-main`），`comic.json` 的 `source` 會記下來源（`kind: t2vn`、`book_id`、`project_id`，若那本書來自 Novel Studio 書庫還有 `ns_dir`）。
- **來源唯讀、可以重跑**：不改不刪 T2VN 的資料；已搬過的專案會自動略過。搬完後兩邊各是一份副本。
- 作品櫃預設在 `config.json` 的 `library`（沒設就是 `projects/`），也可以用 `--library` 指定。

## 執行測試

```powershell
.venv\Scripts\python.exe -m pytest tests -q
```
