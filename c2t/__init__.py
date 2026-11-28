"""comics2text 核心：漫畫匯入（CBZ/ZIP/PDF/資料夾）→ VLM OCR 與翻譯 → 劇本／雙語匯出。

只用標準函式庫與 Pillow（PDF 拆頁選配 pypdfium2 或 pymupdf），不依賴 FastAPI／fekit。
"""
__version__ = "0.1.0"
