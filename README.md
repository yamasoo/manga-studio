# manga-studio — 本機全離線漫畫翻譯與嵌字工作台

一套在 **localhost** 執行的長篇漫畫漢化與劇本轉換工作台。整合 **CTD 漫畫文字偵測**、**manga-ocr 日漫辨識**、**LaMa 局部高解析無痕擦字**、**本機 llama.cpp（預設 SakuraLLM-1.5B）翻譯**、**SVG 互動嵌字微調** 與 **繁簡一鍵轉換**，讓漫畫從匯入、無痕擦字、翻譯排版到匯出 `.cbz`／劇本都能在本機全離線完成。

---

## 核心特色

- **100% 本機全離線閉環（免 PyTorch）**
  - **文字偵測與遮罩**：CTD ONNX（`comic-text-detector`）單次推論同時產出對話框座標與像素級文字遮罩；CTD 把連在一起的兩個對話框框成一個時，會沿泡泡的細腰自動拆成兩框（`c2t/joined.py`），一般的單一泡泡不受影響。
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
  - 匯出格式：**翻譯版整本漫畫 `.cbz`／`.zip`／`.pdf`**（作品列表的「匯出整本」，已出圖的頁用成品圖，還沒出圖的頁可選放原圖、略過或當場嵌字）、**分層 PSD**（原圖、無字底圖、每個文字框各一層，給 Photoshop／Krita 精修；嵌字頁可下載單頁，「匯出整本」可選頁碼範圍打包成 ZIP。文字層是點陣圖、不是可編輯文字，一頁約 10～15 MB）、**單頁成品 `.png`**、**劇本 Markdown**、**雙語對照 Markdown**、**純文字小說草稿 `.txt`**、**結構化 `.json`**。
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
匯出翻譯漫畫 (.cbz / .zip / .pdf) ／ 分層 PSD ／ 單頁 PNG ／ 劇本 Markdown ／ 雙語對照 ／ 小說草稿
```

---

## 快速開始

### 1. 下載專案並啟動（Windows）
```powershell
git clone https://github.com/yamasoo/manga-studio manga-studio
```
進入資料夾後**雙擊 `start.bat`**，它會自動完成以下步驟，再開啟瀏覽器（預設 http://127.0.0.1:8010/）：

1. 找 Python 3.10 以上的版本（優先挑 3.12）。找不到時會告訴你怎麼安裝：在命令提示字元執行 `winget install -e --id Python.Python.3.12`，或到 python.org 下載並勾選「Add python.exe to PATH」。
2. 在專案裡建立專用的 `.venv`，不會動到電腦上其他 Python 環境。
3. 第一次安裝 `requirements.txt` 的套件（約 300 MB，需要幾分鐘）。之後每次啟動只做檢查，已經裝好就直接略過；`requirements.txt` 更新或有套件壞掉時才會補裝。
4. 啟動工作台。

常用參數（在命令提示字元執行 `start.bat 參數`）：

| 參數 | 用途 |
|---|---|
| `--with-pdf` | 一併安裝 PDF 匯入支援（pypdfium2），之後的啟動也會保留 |
| `--port 8020` | 換一個埠 |
| `--no-open` | 不自動開瀏覽器 |
| `--reinstall` | 重新安裝一次相依套件 |
| `--skip-install` | 不檢查套件（離線時使用） |
| `--check` | 只檢查環境，不啟動 |

macOS／Linux 改執行 `./start.sh`，參數相同。

### 2. 手動安裝（進階）
不想用 `start.bat` 時：
```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

### 3. 下載本機模型與設定 `llama-server`
1. 開啟瀏覽器進入 **「設定」** 頁。
2. 點擊 **「一鍵下載全部本機模型（含 SakuraLLM-1.5B）」**（自動下載 CTD、LaMa、manga-ocr 與 SakuraLLM-1.5B 至本機 `models/` 目錄）。
3. 在 **「本機 llama.cpp 翻譯伺服器」** 卡片填入你的 `llama-server` 執行檔路徑（可用「選檔案…」挑選），按右上角 **「儲存設定」**。
4. 回到 **「匯入漫畫」** 匯入 `.cbz` / `.zip` / `.pdf` / 圖片資料夾，進入作品總覽頁即可點 **「⚡ 全書一鍵完成」** 或 **「⚡ 一鍵完成本頁」**！

> 若不裝 `llama.cpp`，也可以在設定頁將預設 provider 切為 **「外部 OpenAI 相容 API 翻譯」**，填入任意 OpenAI 相容服務的 `base_url`、`model` 與 API Key（自動存入系統金鑰庫 `keyring`）。

### 4.（選配）自動說話者：角色圖鑑
不想手動一句一句填說話者時，可以裝選配的 [Magi v2](https://huggingface.co/ragavsachdeva/magiv2) 元件（模型只授權**非商業用途**）：
1. 在 **「設定」** 頁展開 **「自動說話者（選配：Magi v2，CPU）」**，按 **「下載並安裝自動說話者元件」**。會在 `models/magi/` 建一個獨立的 Python 環境（PyTorch CPU 版＋模型，約 5 GB），主程式仍然只用 ONNX。
2. 作品總覽頁點 **「角色圖鑑（自動說話者）」**，先挑一段頁碼按 **「偵測角色」**（CPU 每頁約 2～3 秒）。
3. 偵測完會把長得像的角色臉自動分組；替主要角色每組輸入名字，雜物或路人按「不是角色」。點縮圖可放大看角色在原圖的位置與他說的台詞；分錯的臉可以單獨改名，或勾選多張一起改。
4. 按 **「套用」** 自動填入空白的說話者。把握度低的會標成「待確認」，在校對頁與嵌字頁以橘色框提示。
5. 圖鑑命名過之後，再用「一鍵完成」處理新頁面時，會自動先偵測角色、辨識完順便填好說話者（只填空白的）。

---

## 未來構想（尚未實作）

以下項目已經評估或實際測試過，目前只保留構想，程式碼裡還沒有實作：

- **顯卡加速**：`requirements.txt` 預設安裝的 `onnxruntime` 只用 CPU，CTD、LaMa 和 manga-ocr 都在 CPU 上執行（實測 Ryzen 7 5700X 約 260 ms／對話框）。程式本身已會依 CUDA → DirectML → CPU 的順序挑選執行環境，所以只要把套件換成 `onnxruntime-directml` 或 `onnxruntime-gpu` 就能用上顯卡。
- **manga-ocr 加速**：
  - 已測試、證明不可行的作法：在 CPU 上整批推論反而慢了 2.5 倍；BERT 解碼器也無法用 Optimum 匯出 KV cache。
  - 還可以嘗試的作法：改用 onnx-community 提供的 int8 量化版（編碼器 87 MB、解碼器 30 MB），但要先確認辨識準確度不會下降。
- **分層 PSD 匯出**：把原圖、無字底圖、每個文字框分別存成一層，方便在 Photoshop 或 Krita 裡精修。這個功能不需要額外的模型。
- **換用其他文字偵測模型**（例如 YOLO 系列）：這類模型只輸出文字框，擦字時仍需要 CTD 產生的遮罩。換之前應先在自己的作品上做 A/B 比較，看漏偵測率是否真的比較低。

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
