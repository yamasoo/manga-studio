"""核心例外。server 端把 CoreError 的子類別一律轉成 ApiError(400)。"""


class CoreError(ValueError):
    """分鏡核心的所有錯誤的父類別。訊息要是人看得懂的繁體中文,而且指出是哪一頁。"""


class IngestError(CoreError):
    """匯入失敗:ZIP 壞掉、資料夾裡沒有圖片、頁數超過上限。"""


class DetectError(CoreError):
    """切格失敗:圖片讀不進來、尺寸不合理。"""


class BubbleError(CoreError):
    """對話框偵測失敗。"""


class OrderError(CoreError):
    """閱讀順序排序失敗(例如 reading 不是 rtl/ltr)。"""


class StoryboardError(CoreError):
    """分鏡檔內容不合格式。"""


class AnnotateError(CoreError):
    """疊框預覽產生失敗。"""


class ExportError(CoreError):
    """匯出成 text2comics 格式失敗。"""
