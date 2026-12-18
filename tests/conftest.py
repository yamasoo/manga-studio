"""共用測試設定。

嵌字相關的測試要有一套中文字型（Noto Sans CJK 等，見 modules/t2c/letter.py 的 FONT_PATTERNS）。
機器上找不到時（例如精簡的 Linux 容器／CI）改成略過並寫明原因，而不是用「找不到中文字型」假裝程式壞了。
Debian／Ubuntu：apt-get install fonts-noto-cjk。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

NEEDS_CJK_FONT = {
    "test_letter_blocker_requires_override_for_whole_book",
    "test_draw_page_bubble_break_frame_overlays_gutter_and_oblique_poly",
    "test_cross_module_frames_to_t2c_compile",
    "test_qa_gate_blocks_letter_reading_order_and_override_exports",
    "test_create_api_qa_gate_and_override_download",
    "test_draw_page_sfx_break_frame_overlays_gutter_and_oblique_poly",
    "test_export_layered_psd_single_and_chapter_zip",
}


def pytest_collection_modifyitems(config, items):
    from modules.t2c import letter
    if letter.find_font("dialogue"):
        return
    skip = pytest.mark.skip(reason="找不到中文字型（Noto Sans CJK 等）；安裝後才能跑嵌字測試：apt-get install fonts-noto-cjk")
    for item in items:
        if item.name in NEEDS_CJK_FONT:
            item.add_marker(skip)
