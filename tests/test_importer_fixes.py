"""整本匯入（importer）與舊專案遷移（migrate）的回歸測試。"""
from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from modules.t2c import importer
from studio import migrate

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx(tmp_path, body, name="book.docx"):
    xml = ('<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (W_NS, body)).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", xml)
    path = tmp_path / name
    path.write_bytes(buf.getvalue())
    return path


# ---- W1-4 DOCX：巢狀段落不重複、Heading 結構、圖片警告 -------------------------
def test_docx_nested_paragraph_not_duplicated_and_heading_kept(tmp_path):
    body = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>第一章 啟程</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>外層文字</w:t></w:r><w:r><w:txbxContent>'
        '<w:p><w:r><w:t>內層文字</w:t></w:r></w:p>'
        '</w:txbxContent></w:r></w:p>'
    )
    warnings = []
    text = importer.read_docx(_docx(tmp_path, body), warnings)
    assert text.count("內層文字") == 1
    assert text.count("外層文字") == 1
    assert "# 第一章 啟程" in text


def test_docx_skipped_images_reported(tmp_path):
    body = ('<w:p><w:r><w:drawing/><w:t>有圖的段落</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>純文字</w:t></w:r></w:p>')
    warnings = []
    text = importer.read_source(_docx(tmp_path, body), warnings)
    assert "有圖的段落" in text[0] and "純文字" in text[0]
    assert any("圖片" in w and "1" in w for w in warnings)


# ---- W1-4 英文 PART I 不再吃掉第一章 -----------------------------------------
def test_english_part_marker_does_not_swallow_first_chapter():
    text = "PART I\nCHAPTER I\nThe first chapter begins.\nCHAPTER II\nThe second ends.\n"
    pre, chunks = importer.split_text(text, "chapter")
    assert [c["num"] for c in chunks] == [1, 2]
    assert "first chapter" in chunks[0]["body"]
    assert pre == ""


def test_english_part_volume_title_still_skipped():
    text = "PART I\nTHE SEA COOK\nCHAPTER I\nThe first chapter begins.\nCHAPTER II\nThe second ends.\n"
    pre, chunks = importer.split_text(text, "chapter")
    assert [c["num"] for c in chunks] == [1, 2]
    assert "SEA COOK" not in chunks[0]["body"]


# ---- W1-4 第一集是章，不是卷名 -------------------------------------------------
def test_di_yi_ji_is_a_chapter_not_a_volume():
    text = "第一集 啟程\n\n第一個故事開始。\n\n第二集 歸途\n\n第二個故事。\n"
    pre, chunks = importer.split_text(text, "chapter")
    assert [c["num"] for c in chunks] == [1, 2]
    assert [c["title"] for c in chunks] == ["啟程", "歸途"]


# ---- W1-4 非遞增章號：重新編號要警告，並回報編號方式 -------------------------
def test_non_monotonic_chapters_warn_when_renumbered(tmp_path):
    path = tmp_path / "book.txt"
    path.write_text("第3章 丙\n內文丙。\n第1章 甲\n內文甲。\n", encoding="utf-8")
    result = importer.plan([path], {"mode": "chapter"})
    assert [c["no"] for c in result["chapters"]] == [1, 2]
    assert result["renumbered"] is True
    assert result["numbering"] == "sequential"
    assert any("重新編號" in w for w in result["warnings"])
    assert result["mapping"] == [{"from": 3, "to": 1}, {"from": 1, "to": 2}]


def test_explicit_sequential_has_no_renumber_warning_and_start_maps(tmp_path):
    path = tmp_path / "book.txt"
    path.write_text("第3章 丙\n內文丙。\n第1章 甲\n內文甲。\n", encoding="utf-8")
    result = importer.plan([path], {"mode": "chapter", "numbering": "sequential", "start": 10})
    assert [c["no"] for c in result["chapters"]] == [10, 11]
    assert not any("重新編號" in w for w in result["warnings"])


def test_titles_numbering_rejects_non_monotonic(tmp_path):
    path = tmp_path / "book.txt"
    path.write_text("第2章 乙\n內文。\n第1章 甲\n內文。\n", encoding="utf-8")
    with pytest.raises(importer.ImporterError):
        importer.plan([path], {"mode": "chapter", "numbering": "titles"})


# ---- W1-4 Novel Studio 遷移：編碼、中文數字檔名排序 ---------------------------
def test_chapter_sort_key_orders_chinese_numerals():
    names = ["第十一章.md", "第二章.md", "第十章.md", "第一章.md"]
    ordered = sorted(names, key=lambda n: migrate._chapter_sort_key(Path(n)))
    assert ordered == ["第一章.md", "第二章.md", "第十章.md", "第十一章.md"]


def test_novel_studio_import_decodes_big5_and_warns(tmp_path):
    ns = tmp_path / "ns_book"
    ms = ns / "manuscript"
    ms.mkdir(parents=True)
    (ns / "book.json").write_text('{"title": "舊書"}', encoding="utf-8")
    text = "第一章 啟程\n這是繁體中文的內容。\n"
    (ms / "第一章.md").write_bytes(text.encode("cp950"))
    (ms / "第二章.md").write_text("第二章 結尾\n結束。\n", encoding="utf-8")
    (ms / "第十章.md").write_text("第十章 尾聲\n尾聲。\n", encoding="utf-8")
    result = migrate.import_novel_studio(tmp_path / "lib", ns)
    assert result["chapters"] == 3
    dst = Path(result["project"]["path"])
    assert "這是繁體中文的內容" in (dst / "source" / "novel" / "ch001.txt").read_text(encoding="utf-8")
    assert "尾聲" in (dst / "source" / "novel" / "ch003.txt").read_text(encoding="utf-8")
    assert any("不是 UTF-8" in w for w in result["warnings"])


# ---- W1-4 舊 text2comics 專案：picks/letters/plan/scenes/project.yaml 都要保留 -
def test_legacy_t2c_import_keeps_picks_letters_plan_scenes_settings(tmp_path):
    src = tmp_path / "legacy"
    src.mkdir()
    settings = {
        "title": "舊作", "style_preset": "mono", "reading": "rtl", "comfy_profile": "p1",
        "lettering": {"font": "x"}, "providers": {"default": "a"}, "layout": {"width": 1},
    }
    (src / "project.yaml").write_text(yaml.safe_dump(settings, allow_unicode=True), encoding="utf-8")
    for rel, data in {
        "picks/ch001.json": '{"p1": {"image": "a.png"}}',
        "letters/ch001.json": '{"p1": {"text": "hi"}}',
        "plan/ch001.json": '{"scenes": []}',
        "scenes/ch001.json": '{"scenes": []}',
        "source/ch001.txt": "第一章 啟程\n本文。\n",
        "script/ch001.md": "# script\n",
        "storyboard/ch001.json": "{}",
        "build/adapt/ch001.json": "{}",
        "renders/ch001/p001.png": "x",
        "pages/ch001/p001.png": "x",
        "pages.json": "{}",
    }.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")
    result = migrate.import_legacy(tmp_path / "lib", src)
    assert result["kind"] == "text2comics"
    dst = Path(result["project"]["path"])
    assert (dst / "picks" / "ch001.json").is_file()
    assert (dst / "letters" / "ch001.json").is_file()
    assert (dst / "create" / "plan" / "ch001.json").is_file()
    assert (dst / "create" / "scenes" / "ch001.json").is_file()
    assert (dst / "create" / "script" / "ch001.md").is_file()
    assert (dst / "source" / "novel" / "ch001.txt").is_file()
    merged = yaml.safe_load((dst / "project.yaml").read_text(encoding="utf-8"))
    assert merged["lettering"] == {"font": "x"}
    assert merged["providers"] == {"default": "a"}
    assert merged["comfy_profile"] == "p1"
    assert merged["style_preset"] == "mono"
    assert merged["title"] == "舊作"
