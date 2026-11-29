# manga-studio — 本機全離線漫畫翻譯與嵌字工作台

一套在 **localhost** 執行的長篇漫畫漢化與劇本轉換工作台。整合 **CTD 漫畫文字偵測**、**manga-ocr 日漫辨識**、**LaMa 局部高解析無痕擦字**、**本機 llama.cpp（預設 SakuraLLM-1.5B）翻譯**、**SVG 互動嵌字微調** 與 **繁簡一鍵轉換**，讓漫畫從匯入、無痕擦字、翻譯排版到匯出 `.cbz`／劇本都能在本機全離線完成。

---

## 核心特色

- **100% 本機全離線閉環（免 PyTorch）**
  - **文字偵測與遮罩**：CTD ONNX（`comic-text-detector`）單次推論同時產出對話框座標與像素級文字遮罩。
  - **日漫專用 OCR**：量化／標準 ONNX 版 `manga-ocr`（純 ONNX Runtime + NumPy，不需安裝 PyTorch）。
  - **無痕擦字**：LaMa ONNX 依文字遮罩連通區**局部裁切高解析度修補**，只將文字區羽化貼回，保留原圖網點與線條 100% 銳利度。
  - **本機翻譯管理**：內建可自訂路徑的 `llama-server` 生命週期管理，支援一鍵下載 **SakuraLLM-1.5B（GGUF）** 並於辨識時自動背景啟動、結束時自動關閉。
  - **外部備用 API**：完全相容標準 **OpenAI API 格式**（`/v1/chat/completions`），可隨時切換 OpenAI、OpenRouter、DeepSeek、Ollama 或任何 OpenAI 相容服務。
- **作品分頁總覽與一鍵流水線**
  - 作品點入即顯示「一頁一列」進度總覽（`① 辨識翻譯`、`② 無痕擦字`、`③ 成品存檔`）。
  - 支援 **⚡ 全書一鍵完成（斷點續跑）** 與 **⚡ 一鍵完成本頁**，自動存檔至 `works/<id>/rendered/pNNN.png`。
- **直／橫排繁中嵌字與視覺化 SVG 微調**
  - 繁中直排標點旋轉、縱中橫、禁則斷行與字型備援鏈（自動補齊 `♡`、`☆`、`♪` 等特殊符號不出現方框）。
  - 畫布直接拖曳移動、右下角縮放、頂端旋轉手把、調整圖層順序（`↑↓`）、**✂ 連體氣泡拆框**、**＋ 純白遮罩框**、切換字體（黑體／粗黑體／標楷體／明體／細黑體）。
- **繁簡自動轉換與多格式匯出**
  - 內建 OpenCC（`s2twp` / `s2t` / `t2s`），自動將譯文轉為繁體中文（台灣用語），並提供單頁／全書一鍵繁簡互換。
  - 匯出格式：**翻譯版漫畫 `.cbz`**、**單頁成品 `.png`**、**劇本 Markdown**、**雙語對照 Markdown**、**純文字小說草稿 `.txt`**、**結構化 `.json`**。
- **零前端建置**：純原生 DOM 與 CSS，不需 Node.js / npm，不連外部 CDN。

---

## 處理流程

```text
匯入漫畫 (.cbz / .zip / .pdf / 圖片資料夾)
   ↓
CTD (ONNX) 偵測對話框與像素級文字遮罩
   ↓
manga-ocr (ONNX) 逐框辨識日漫原文
   ↓
llama.cpp (預設 SakuraLLM-1.5B) 或外部 OpenAI 相容 API 翻譯 ＋ OpenCC 繁簡轉換
   ↓
LaMa (ONNX) 局部高解析無痕擦原字 → 產生無字底圖 (clean/pNNN.png)
   ↓
直／橫排繁中嵌字 ＋ SVG 拖曳／旋轉／拆框微調 → 存檔成品圖 (rendered/pNNN.png)
   ↓
匯出翻譯漫畫 (.cbz) ／ 單頁 PNG ／ 劇本 Markdown ／ 雙語對照 ／ 小說草稿
```

---

## 快速開始

### 1. 建立環境並安裝相依套件
```powershell
git clone <your-repo-url> manga-studio
cd manga-studio
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 選配：若需直接匯入 PDF 漫畫
.venv\Scripts\pip install pypdfium2
```

### 2. 啟動工作台
```powershell
# Windows 雙擊或執行：
.\start.bat

# 或直接以 Python 啟動（預設 http://127.0.0.1:8010/）：
.venv\Scripts\python.exe run.py
```

### 3. 下載本機模型與設定 `llama-server`
1. 開啟瀏覽器進入 **「設定」** 頁。
2. 點擊 **「一鍵下載全部本機模型（含 SakuraLLM-1.5B）」**（自動下載 CTD、LaMa、manga-ocr 與 SakuraLLM-1.5B 至本機 `models/` 目錄）。
3. 在 **「本機 llama.cpp 翻譯伺服器」** 卡片填入你的 `llama-server` 執行檔路徑（可用「選檔案…」挑選），按右上角 **「儲存設定」**。
4. 回到 **「匯入漫畫」** 匯入 `.cbz` / `.zip` / `.pdf` / 圖片資料夾，進入作品總覽頁即可點 **「⚡ 全書一鍵完成」** 或 **「⚡ 一鍵完成本頁」**！

> 若不裝 `llama.cpp`，也可以在設定頁將預設 provider 切為 **「外部 OpenAI 相容 API 翻譯」**，填入任意 OpenAI 相容服務的 `base_url`、`model` 與 API Key（自動存入系統金鑰庫 `keyring`）。

---

## 效能與選配加速

- **顯卡加速（選配）**：`requirements.txt` 預設安裝的 `onnxruntime` 只會用 CPU，CTD 偵測、LaMa 擦字與 manga-ocr 都跑在 CPU 上（實測 Ryzen 7 5700X 約 260 ms／對話框）。有顯卡時可改裝其中一個 GPU 版，程式會自動依 CUDA → DirectML → CPU 的順序選用：
  ```powershell
  .venv\Scripts\pip uninstall -y onnxruntime
  .venv\Scripts\pip install onnxruntime-directml   # 任何支援 DirectX 12 的顯卡，免裝 CUDA
  # 或 onnxruntime-gpu（需另行安裝相符版本的 CUDA 與 cuDNN）
  ```
  想換回 CPU 版時，反向操作即可。
- **manga-ocr int8 量化版（選配）**：設定頁不會自動下載。可先用 `tools/bench_ocr.py <作品ID> --download` 比較速度與辨識差異，目前預設仍使用原版 fp32。
- 已實測、但沒有採用的作法：整批 OCR 推論在 CPU 上反而慢了 2.5 倍；manga-ocr 的 BERT 解碼器也無法用 Optimum 匯出 KV cache。

## 說話者辨識試跑（Magi v2，選配）

`tools/magi_trial.py` 會用 [Magi v2](https://huggingface.co/ragavsachdeva/magiv2) 判斷每個文字框是哪個角色說的，並與 OCR 文字框比對。使用前請注意：
- 需要 PyTorch，請另外建一個虛擬環境安裝，不要裝進 `.venv`。
- 模型作者只授權非商業用途。
- 需要準備「角色圖鑑」資料夾：每個角色一個子資料夾，資料夾名稱就是角色名，裡面放 2–3 張該角色的截圖。

這個工具預設只輸出比對報告；加上 `--apply` 才會把結果填進原本空白的說話者欄位。詳細步驟見腳本開頭的說明。

## 資料目錄與隱私保護

以下目錄與檔案已列於 `.gitignore`，不會進入版控：
- `works/`：匯入的作品原圖（`pages/`）、OCR 與嵌字資料（`ocr/`）、文字遮罩（`mask/`）、無痕底圖（`clean/`）與成品圖（`rendered/`）。原圖永遠唯讀不被覆蓋。
- `models/`：下載的 ONNX 與 GGUF 模型檔。
- `config.json` / `.env`：本機個人設定與金鑰（請參考 `config.example.json`）。

---

## 執行測試

```powershell
.venv\Scripts\python.exe -m pytest -v tests\test_c2t.py
```

---

## 致謝與授權

本專案使用之開源模型權重依循各自原作者授權條款（下載後僅存於使用者本機 `models/` 目錄）：
- **comic-text-detector (CTD)**：漫畫文字框與遮罩偵測
- **manga-ocr**（`kha-white/manga-ocr-base` / `onnx-community`）：日漫 OCR
- **LaMa**（`advimman/lama` / `Carve/LaMa-ONNX`）：無痕影像修補
- **SakuraLLM-1.5B**：日漫／輕小說翻譯模型

程式碼以 [MIT License](LICENSE) 釋出。
