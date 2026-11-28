# CLAUDE.md — manga-studio（本機全離線漫畫翻譯與嵌字工作台）

## 1. 專案定位
匯入漫畫檔案（`CBZ`、`ZIP`、`PDF` 或圖片資料夾），透過本機 ONNX 視覺管線（**CTD 偵測 ＋ manga-ocr ＋ LaMa 局部無痕擦字**）與 **OpenAI 相容翻譯引擎（預設本機 `llama.cpp` ＋ SakuraLLM-1.5B，備用任意外部 OpenAI API）**，完成漫畫翻譯、SVG 互動嵌字微調、繁簡轉換與 `.cbz`／劇本匯出。

## 2. 架構規則
1. **核心與介面分開**：核心邏輯放 `c2t/`，不 import FastAPI／fekit。
2. **免建置前端**：沿用 `vendor/fekit` 與和田三造配色（`web/static/themes.js`），零 Node/npm，不連 CDN，DOM 一律用 `FE.h()` / `FE.svg()`，禁止 `innerHTML`。
3. **本機安全與金鑰保護**：透過 `fekit` 的 `fe.page()` 注入 `X-FE-Token` 保護所有變更端點；API Key 優先讀環境變數、其次 `.env` 與系統金鑰庫（`keyring`），絕不寫入 `config.json`。
4. **原圖唯讀與斷點續跑**：每頁原始圖（`pages/`）、OCR（`ocr/`）、遮罩（`mask/`）、無痕底圖（`clean/`）、成品圖（`rendered/`）各自獨立存檔，批次任務自動略過已完成頁面。
5. **去識別化與版控隔離**：`works/`、`models/`、`config.json`、`.env` 不進 git；公開文件與範本不得包含本機個人絕對路徑。
