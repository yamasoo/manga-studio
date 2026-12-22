# 動畫轉漫畫管線導入 `manga-studio` 實作計畫

> **目標**：將現有獨立 CLI 工具 `tools/video_ingest.py` 升級並整合進 `manga-studio` 的前後端與組版核心，打通「動畫影片 → 區間切鏡 → 字幕對齊 → 縮圖抽選（Contact Sheet）→ 16:9 主體對焦與橫格適配 → 專案分鏡／組版／嵌字」完整工作流。

---

## 一、架構總覽

```text
[輸入：本機動畫 .mp4/.mkv/.mov/.webm + 外掛/內封字幕 .srt/.ass/.ssa/.vtt]
        │  （M2 擴充：YouTube 網址 yt-dlp 片段下載、無字幕 faster-whisper ASR）
        ▼
[Step 1：區間切鏡與分析（tools/video_ingest.py + server/video_api.py）]
  - 支援起訖時間區間（-ss / -to），避免整集 24 分鐘爆量處理
  - 切鏡（PySceneDetect 優先，自動退回 ffmpeg scene filter）
  - 字幕解析（.srt / .ass / .ssa / .vtt 與 .mkv 內封字幕軌抽取）
  - 品質與去重分析：清晰度（Laplacian）、亮度（避開全黑/全白）、感知雜湊（dHash 去重）
  - 主體對焦分析：人臉／顯著性重心計算 focus [fx, fy]、zoom（含硬字幕底部避讓）、氣泡避臉 anchor
  - 輸出暫存工作階段：build/ingest/<session_id>/{frames/, manifest.json}
        │
        ▼
[Step 2：鏡頭抽選器 Contact Sheet（web/static/page_import_video.js）]
  - 縮圖網格檢視每個鏡頭的關鍵幀、時間戳、狀態標籤與對齊台詞
  - 智慧預篩：自動取消勾選過暗／過白／重複幀／極短過場
  - 預算抽選：依目標頁數／格數自動挑出 Top-N 高資訊量鏡頭
  - 刪鏡不掉詞：取消勾選鏡頭時可選擇將該鏡台詞自動併入上一鏡或下一鏡
        │
        ▼
[Step 3：橫格適配與專案匯出（銜接既有 t2c 流程）]
  - 優先配對 16:9 友善橫格模板（pages.json 新增 3h / 4w，搭配既有 2h / 3a / 4e）
  - 寫入標準 comic.json 專案（storyboard/chNNN.json、picks/chNNN.json、renders/chNNN/、project.yaml）
  - 匯出後直接銜接既有 t2c 分鏡、網點線稿化（stylize.py）、組版（compose.py）與嵌字（letter.py）
```

---

## 二、分階段里程碑

### M1（已完成）：核心管線與前後端打通
1. **橫向漫畫模板（`modules/t2c/data/pages.json`）**
   - 新增 `3h`（三段橫條）與 `4w`（四格寬條），讓 16:9 動畫截圖在 B5 漫畫頁中不必過度裁切。
2. **核心引擎強化（`tools/video_ingest.py`）**
   - 支援起訖時間區間（`start_sec` / `end_sec`）切鏡與字幕時間軸對齊。
   - 支援 `.vtt` 字幕解析，以及 `ffprobe` / `ffmpeg` 偵測與抽取 `.mkv`/`.mp4` 內封字幕軌。
   - 補上 `progress` 與 `checkpoint` 回呼，供背景任務即時回報進度與中途取消。
   - 實作 64-bit 感知雜湊（dHash）去重與智慧預篩（標記 `recommended` / `skip_reason`），以及依格數預算自動挑選 Top-N。
   - 實作三級 16:9 主體對焦（人臉偵測 → 邊緣／膚色顯著性重心 → 預設中心）、硬字幕底部自動裁切（`zoom` + `fy` 偏移）與氣泡 `anchor` 自動避臉。
   - 支援「刪鏡不掉詞」（未選鏡頭的台詞併入相鄰已選鏡頭）與多種排頁模式（`wide` 橫格優先 / `smart` 權重動態排頁 / `classic` 經典四格）。
   - 修正／補齊 `export_manga_studio_project()` 與 `UnifiedT2CProject` / `compose.py` 的路徑相容（同步寫入 `renders/chNNN/`、`picks/chNNN.json`、`create/renders/chNNN/`、`create/storyboard/chNNN.json`、`project.yaml` 與 `comic.json`），並支援匯入至既有專案的指定話數。
3. **後端 API（`server/video_api.py` 並掛載於 `app.py`）**
   - `GET /api/video/capabilities`：檢查本機工具鏈（ffmpeg / ffprobe / cv2 / scenedetect / yt-dlp / faster-whisper）。
   - `POST /api/video/probe`：探測本機影片片長、解析度與內封字幕軌清單。
   - `POST /api/video/ingest`：啟動背景任務（`common.runner`），支援本機路徑或檔案上傳，完成後產出 `build/ingest/<session_id>/manifest.json`。
   - `GET /api/video/sessions` / `GET /api/video/sessions/{sid}` / `DELETE /api/video/sessions/{sid}`：管理切鏡暫存工作階段。
   - `GET /api/video/sessions/{sid}/frame/{name}`：提供縮圖預覽（經 `common.thumbnail_response` LRU 快取）。
   - `POST /api/video/sessions/{sid}/export`：依 Contact Sheet 抽選結果建立新專案或匯入既有專案某話。
4. **前端入口與頁面（`web/static/page_import_video.js`）**
   - `web/static/app.js` 左側「工作台」新增 `匯入動畫（轉漫畫）`（`#/import-video`）。
   - `web/index.html` 載入 `page_import_video.js`。
   - `web/static/page_shelf.js` 空作品櫃補上「匯入動畫」引導按鈕，卡片顯示動畫來源小標籤。
   - 實作三段式介面：來源與區間設定 → Contact Sheet 鏡頭抽選器 → 匯出至專案。
   - 同步更新 `web/static/locales/en.json`、`ja.json`，通過 `check_i18n.py --sort` 與 `--strict`。
5. **自動化測試**
   - 擴充 `tests/test_video_ingest.py`，新增 `tests/test_video_api.py`，並執行全套 `pytest`。

### M2（已完成）：線上來源與無字幕辨識
- 整合可選 `yt-dlp`：貼上 YouTube 等影音連結 → `POST /api/video/url-probe` 預覽標題／片長／官方與自動字幕語系／Chapters 快選 → `POST /api/video/ingest-url` 透過 `--download-sections` 片段下載、`build/ingest/_url_cache/` 下載快取與字幕時間軸偏移校正。
- 整合可選 `faster-whisper`：無字幕影片支援區間音訊抽取與語音轉帶時間軸 `.srt`（`transcribe_audio_faster_whisper()`），完整銜接現有字幕對齊與 Contact Sheet 流程。

### M3（已完成）：漫畫分鏡質感強化
- 選配 LLM 智慧排頁（`arrange_pages_with_llm()` 複用 `t2c/llm.py`，依 `pages.json` 的 `mood` / `turn` 安排翻頁懸念、拆分過長台詞為多氣泡與標記 `thought`/`shout`/`narration`，未設定 LLM 時自動降級規則排頁與規則式拆氣泡 `refine_bubbles_rule_based()`）。
- 雙人遠景「一鏡自動拆兩格」（`expand_two_shot_scenes()` 共用原圖、依閱讀方向 `rtl`/`ltr` 排序左右各自特寫對焦與分配台詞）。
- 硬字幕底部區域 OCR（`extract_hardsub_ocr()` 串接 `modules/t2c/vision.py` 掃描底部 20% 條帶並自動去重與避讓裁切）。
