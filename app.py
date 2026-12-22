#!/usr/bin/env python3
"""Comic Studio FastAPI 主入口：掛載 fekit 本機保護、共用系統／專案 API 與三大漫畫模組。"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MODULES_DIR = ROOT / "modules"
if str(MODULES_DIR) not in sys.path:
    sys.path.insert(0, str(MODULES_DIR))
FEKIT_PY = ROOT / "vendor" / "fekit" / "py"
if str(FEKIT_PY) not in sys.path:
    sys.path.insert(0, str(FEKIT_PY))

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from fekit import install
from server import common, fs_api, projects_api, system_api

WEB = ROOT / "web"
KIT = ROOT / "vendor" / "fekit"


class NoCacheStaticFiles(StaticFiles):
    """靜態檔一律 no-cache + ETag 重新驗證，開發與更新後不需硬重整。"""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("html", False)
        super().__init__(*args, **kwargs)

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.setdefault("cache-control", "no-cache")
        return response


app = FastAPI(title="Comic Studio 漫畫工作台", docs_url=None, redoc_url=None)
fe = install(app, app_name="comic-studio", jobs={"/api/jobs": common.runner}, fs=False)
app.state.fe_token = fe.token

app.include_router(system_api.router)
app.include_router(fs_api.router)
app.include_router(projects_api.router)

# 可選模組 Router（隨階段掛載）
for _mod_name in ("frames_api", "translate_api", "create_api", "video_api"):
    try:
        _mod = __import__("server." + _mod_name, fromlist=["router"])
        app.include_router(_mod.router)
    except ImportError as _err:
        logging.getLogger(__name__).warning("可選模組 %s 沒有載入：%s", _mod_name, _err)

# 原版 text2comics 完整後端 Router（專案/畫風/網點/LoRA/視覺聖經/分鏡/出圖/嵌字/輸出/看圖校對）
for _t2c_mod in ("project_api", "bible_api", "tasks", "letter_api", "finish_lab_api", "outline_api", "deps_api", "book_api"):
    _m = __import__("server.t2c_server." + _t2c_mod, fromlist=["router"])
    app.include_router(_m.router)

# 網點分區（人物／背景）的遮罩產生器：沒裝 onnxruntime／numpy 時只會在組版警告裡說明
from server.t2c_server import common as _t2c_common  # noqa: E402
_t2c_common.install_region_generator()

if (KIT / "css").is_dir():
    app.mount("/fekit/css", NoCacheStaticFiles(directory=KIT / "css"), name="fekit-css")
if (KIT / "fe").is_dir():
    app.mount("/fekit/fe", NoCacheStaticFiles(directory=KIT / "fe"), name="fekit-fe")
if (KIT / "vendor").is_dir():
    app.mount("/fekit/vendor", NoCacheStaticFiles(directory=KIT / "vendor"), name="fekit-vendor")
if (WEB / "static").is_dir():
    app.mount("/static", NoCacheStaticFiles(directory=WEB / "static"), name="static")


@app.get("/")
def index():
    from studio import config as studio_config

    html_text = (WEB / "index.html").read_text(encoding="utf-8")
    lang = studio_config.default_ui_lang(common.cfg())
    meta = '<meta name="fe-default-lang" content="%s">' % lang
    html_text = html_text.replace("<head>", "<head>\n" + meta, 1)
    return fe.page(html_text)
