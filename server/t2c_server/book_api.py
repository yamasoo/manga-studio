"""整本／單卷輸出 API（/api/export）：範圍清單、整本與單卷的 PDF／CBZ 下載。

- 所有端點都帶 project（統一路徑或舊 t2c 專案路徑）。
- 輸出檔同時留在 <專案>/out/，回應用 FileResponse（no-store，不讓瀏覽器快取）。
- QA 規則與單章匯出相同：缺頁面 PNG 一律擋；嵌字排版阻擋要 override=true 才照樣輸出。
"""
from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from modules.t2c import book_export

from .common import guard
from .common import project as open_project

router = APIRouter(prefix="/api/export", tags=["export"])

MEDIA = {
    ".pdf": "application/pdf",
    ".cbz": "application/vnd.comicbook+zip",
}


def _download(path):
    return FileResponse(path, media_type=MEDIA.get(path.suffix.lower(), "application/octet-stream"),
                        filename=path.name, headers={"Cache-Control": "no-store"})


@router.get("/scope")
def export_scope(project: str = ""):
    """介面用：可匯出的卷（每卷含解析後的章號）與專案裡的章節清單。"""
    proj = open_project(project)
    with guard("export_failed"):
        return book_export.scope(proj)


@router.get("/book")
def export_book_download(project: str = "", format: str = "pdf", override: bool = False):
    """下載整本的 PDF／CBZ（依章序、頁序串成一本）。"""
    proj = open_project(project)
    with guard("export_failed"):
        path, _warnings = book_export.export_book(proj, format, scope="book", override=bool(override))
    return _download(path)


@router.get("/volume")
def export_volume_download(project: str = "", volume: int = Query(0, alias="volume"), format: str = "pdf",
                           override: bool = False):
    """下載第 volume 卷的 PDF／CBZ。"""
    proj = open_project(project)
    with guard("export_failed"):
        path, _warnings = book_export.export_book(proj, format, scope="volume", volume_no=volume,
                                                  override=bool(override))
    return _download(path)
