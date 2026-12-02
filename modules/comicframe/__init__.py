"""分鏡檢測與產生器的核心。只依賴標準函式庫、numpy、Pillow 與 OpenCV。

這個套件不准 import FastAPI 或 fekit —— 那是 server/ 與 web/ 的事(docs/01_架構與流程.md 第 2 節)。
匯入順序:ingest → detect → bubbles → order → storyboard,pipeline 把他們串起來。
"""
from .errors import CoreError

__all__ = ["CoreError"]
