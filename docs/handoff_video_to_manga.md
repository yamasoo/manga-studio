# 動畫轉漫畫管線（M1–M3）開發完成換手報告

> **專案**：`yamasoo/manga-studio`  
> **完成範圍**：M1（核心切鏡／抽選／橫格對焦與前後端打通）、M2（`yt-dlp` 線上網址與 `faster-whisper` 無字幕 ASR）、M3（雙人一鏡拆兩格、LLM 智慧排頁拆氣泡、硬字幕底部 Vision OCR）  
> **驗證結果**：`pytest -q tests` **356 passed, 2 skipped**；`tools/check_i18n.py --strict` **en / ja 100.0%（1953 / 1953）**

---

## 一、端到端資料流與架構總覽

```text
[輸入來源]
  ├─ 本機影片 (.mp4/.mkv/.mov/.webm) + 外掛字幕 (.srt/.ass/.ssa/.vtt) / 內封字幕軌
  ├─ 線上影音網址 (YouTube 等，經可選 yt-dlp 探測 Chapters 與 --download-sections 片段下載＋快取)
  └─ 無字幕影片 → 可選 faster-whisper 語音辨識 (.srt) 或 Vision LLM 底部硬字幕 OCR
        │
        ▼  tools/video_ingest.py + server/video_api.py (背景任務 common.runner)
[暫存工作階段 build/ingest/<session_id>/]
  ├─ frames/scene_NNNN.png   (OpenCV 清晰度／亮度最佳幀，無 cv2 則退回 ffmpeg 中點)
  └─ manifest.json           (時間軸、對齊台詞、dHash 去重、推薦標籤、三級主體 focus/zoom/faces)
        │
        ▼  web/static/page_import_video.js (Contact Sheet 鏡頭抽選器)
[人工篩選與排頁匯出]
  ├─ 智慧預篩 / 目標格數 Top-N 預算抽選 / 單格點選切換
  ├─ 刪鏡不掉詞（未選鏡頭台詞併入上一鏡／下一鏡）
  ├─ 雙人遠景自動一鏡拆兩格（rtl/ltr 排序、各自特寫對焦與台詞分配）
  ├─ 排頁模式：wide（3h/4w/2h）/ smart（權重動態）/ llm（t2c/llm.py＋安全降級）/ classic
  └─ 規則或 LLM 長句拆氣泡、語氣分類（speech/thought/narration/shout）、氣泡避臉、硬字幕裁切
        │
        ▼  export_manga_studio_project()
[標準 Manga Studio 專案（comic.json + project.yaml）]
  ├─ create/storyboard/chNNN.json
  ├─ picks/chNNN.json & create/picks/chNNN.json
  ├─ renders/chNNN/<panel_id>_s0.png & create/renders/chNNN/<panel_id>_s0.png
  └─ 銜接既有 t2c 分鏡、stylize.py 線稿網點、compose.py 組版、letter.py 嵌字與輸出
```

---

## 二、新增與修改檔案清單

| 檔案路徑 | 異動類型 | 說明 |
| --- | --- | --- |
| `docs/plan_video_to_manga.md` | 新增 | M1–M3 實作計畫書與完成狀態 |
| `docs/handoff_video_to_manga.md` | 新增 | 本份開發換手報告 |
| `modules/t2c/data/pages.json` | 修改 | 新增 16:9 橫格模板 `3h`（三段橫條）與 `4w`（四格寬條） |
| `tools/video_ingest.py` | 大幅升級 | M1–M3 全核心管線（CLI 與 Web 共用，不強制依賴選配套件） |
| `server/video_api.py` | 新增 | FastAPI `/api/video/*` 路由（11 支端點，整合 `common.runner` 與縮圖 LRU 快取） |
| `app.py` | 修改 | 掛載 `server.video_api` Router |
| `web/static/page_import_video.js` | 新增 | 左側獨立「匯入動畫（轉漫畫）」頁（本機／線上分頁、ASR／OCR、Contact Sheet、M3 匯出） |
| `web/static/app.js` | 修改 | 左側「工作台」導覽列新增 `匯入動畫（轉漫畫）`（`#/import-video`） |
| `web/index.html` | 修改 | 載入 `/static/page_import_video.js` |
| `web/static/page_shelf.js` | 修改 | 空作品櫃補上「匯入動畫」引導按鈕；作品櫃卡片顯示「動畫轉漫」來源小標籤 |
| `web/static/locales/en.json` | 修改 | 同步所有新增前端英文翻譯並依鍵排序 |
| `web/static/locales/ja.json` | 修改 | 同步所有新增前端日文翻譯並依鍵排序 |
| `tests/test_video_ingest.py` | 擴充 | 共 17 項單元測試（字幕解析、區間、dHash、對焦、避臉、yt-dlp 快取、ASR、雙人拆格、LLM 排頁／降級、硬字幕 OCR） |
| `tests/test_video_api.py` | 新增 | 共 3 項整合測試（能力、工作階段縮圖、預算挑選、URL 探測驗證、M1/M3 專案匯出） |

---

## 三、後端 API 一覽（`/api/video`）

| 方法與路徑 | 用途 |
| --- | --- |
| `GET /api/video/capabilities` | 檢查 `ffmpeg` / `ffprobe` / `cv2` / `scenedetect` / `yt_dlp` / `faster_whisper` / `pil` |
| `POST /api/video/probe` | 探測本機影片片長、解析度與可抽取的內封文字字幕軌清單 |
| `POST /api/video/url-probe` | 以 `yt-dlp` 探測線上影片標題、片長、官方／自動字幕語系與 Chapters |
| `POST /api/video/ingest` | 啟動本機路徑背景切鏡任務（支援時間區間、內封字幕、ASR、硬字幕 OCR） |
| `POST /api/video/ingest-upload` | 瀏覽器上傳影片／字幕並啟動背景切鏡任務 |
| `POST /api/video/ingest-url` | 透過 `yt-dlp` 下載線上片段（快取於 `build/ingest/_url_cache/`）並接續切鏡任務 |
| `GET /api/video/sessions` | 列出近期切鏡工作階段摘要（自動忽略 `_url_cache` 等底線目錄） |
| `GET /api/video/sessions/{sid}` | 取得工作階段完整 `manifest.json`（供 Contact Sheet 渲染） |
| `DELETE /api/video/sessions/{sid}` | 刪除暫存工作階段（不影響已匯出專案） |
| `GET /api/video/sessions/{sid}/frame/{name}?w=360` | 取得關鍵幀 JPEG 縮圖（走 `common.thumbnail_response` LRU 快取） |
| `POST /api/video/sessions/{sid}/select-budget` | 依目標格數 `target_panels` 計算 Top-N 推薦鏡頭索引 |
| `POST /api/video/sessions/{sid}/export` | 依抽選結果、排頁模式（`wide`/`smart`/`llm`/`classic`）、`split_two_shot`、`refine_bubbles`、`crop_hardsub` 匯出新建或既有專案話數 |

---

## 四、CLI 快速用法

```powershell
# 1. 本機動畫區間切鏡 + 外掛字幕 + 橫格匯出專案
.venv\Scripts\python.exe tools\video_ingest.py episode.mkv --start 01:30 --end 05:00 --sub episode.ass --skip-style OP --skip-style ED --out build/ingest/ep01 --export-project projects/ep01 --layout-mode wide --title "第一話"

# 2. 無字幕動畫使用 faster-whisper 語音辨識
.venv\Scripts\python.exe tools\video_ingest.py clip.mp4 --asr --asr-model small --asr-lang ja --out build/ingest/clip01
```

---

## 五、本機環境與選配套件狀態

- **已就緒**：`ffmpeg`、`OpenCV (cv2 5.1.0)`、`Pillow`、`FastAPI`（不裝任何額外套件即可完整使用本機切鏡、對焦、Contact Sheet、雙人拆格與 LLM 排頁／Vision OCR）。
- **選配安裝指令**（依需要再裝即可，未安裝時 UI 會顯示明確提示而不報錯）：
  ```powershell
  .venv\Scripts\pip.exe install scenedetect[opencv]   # 更精準的動漫硬切偵測
  .venv\Scripts\pip.exe install yt-dlp                # YouTube 等線上網址解析與片段下載
  .venv\Scripts\pip.exe install faster-whisper        # 無字幕影片本地離線語音轉字幕
  ```
- **動漫人臉模型（選配）**：若將 `lbpcascade_animeface.xml` 放至 `models/lbpcascade_animeface.xml`，對焦與雙人拆格會自動優先使用動漫人臉偵測（否則自動退回 OpenCV 內建人臉偵測 → 邊緣顯著性重心）。
- **LLM 與 Vision OCR 設定**：複用「設定」頁中的 `stage_providers.storyboard`（LLM 排頁）與 `stage_providers.qa`（硬字幕 Vision OCR）。

---

## 六、驗證紀錄

1. **自動化測試**：
   - `.venv\Scripts\python.exe -m pytest -q tests/test_video_ingest.py tests/test_video_api.py` → **20 passed**
   - `.venv\Scripts\python.exe -m pytest -q tests` → **356 passed, 2 skipped**（略過項為既有環境字型相依測試）
2. **多語系檢查**：
   - `.venv\Scripts\python.exe tools\check_i18n.py --strict` → `Locale parity & format (en=2146, ja=2146): OK`，`[en] 1953/1953 (100.0%)`、`[ja] 1953/1953 (100.0%)`

---

## 七、後續建議（給下一位接手者）

1. **實片端到端微調**：拿 1–2 部真實 1080p 動畫片段（含 `.ass` 與熟肉硬字幕各一）在 Web UI 跑完整「切鏡 → 抽選 → 匯出 → `stylize.py` 線稿網點 → `compose.py` 組版 → `letter.py` 嵌字」，依實際體感微調 `DEFAULT_TEMPLATES` 權重門檻與 `crop_hardsub` 預設倍率（目前為 `1.16`）。
2. **ASR 後自動翻譯**：若常處理無字幕日文生肉，可在 `run_ingest()` 的 ASR 產出 `.srt` 後串接 `modules/t2c/llm.py` 做批次繁中口語潤飾。
3. **Contact Sheet 單格微調**：目前在匯出後可進既有的 `panels` / `letter` 頁拖曳裁切焦點與氣泡；若需要匯出前就能在 Contact Sheet 內直接編輯某鏡台詞文字，可在 `page_import_video.js` 卡片內將台詞文字改為可編輯 `<textarea>` 並隨 `export` 送出。
