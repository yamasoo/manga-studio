"""ComfyUI-Manga-Screentone 節點包和 MS 共用的檔案要一致（節點包資料夾不在時略過）。"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "comfyui" / "ComfyUI-Manga-Screentone"

PAIRS = [
    ("modules/t2c/finish.py", "screentone/finish.py"),                 # MS 為準
    ("modules/t2c/stylize.py", "screentone/stylize.py"),
    ("modules/t2c/data/comic_palettes.json", "screentone/data/comic_palettes.json"),
    ("modules/t2c_extra/parts.py", "screentone/parts.py"),
    ("modules/t2c_extra/face_detect.py", "screentone/face_detect.py"),
    ("vendor/manga_screentone/spec.py", "screentone/spec.py"),         # 節點包為準
    ("vendor/manga_screentone/workflow.py", "screentone/workflow.py"),
]


@pytest.mark.skipif(not PACK.is_dir(), reason="沒有節點包資料夾")
@pytest.mark.parametrize("ms, pack", PAIRS)
def test_same_file(ms, pack):
    assert (ROOT / ms).read_bytes() == (PACK / pack).read_bytes(), "%s 和節點包的 %s 不一致（見節點包的 SYNC.md）" % (ms, pack)


def test_exported_workflow_matches_settings():
    from vendor.manga_screentone import spec, workflow
    from modules.t2c import finish
    cfg = finish.normalize_finish({"mode": "screentone", "tone_cell": 6,
                                   "regions": {"enabled": True, "use_parts": True, "hair": {"tone": "solid"}}})
    wf = workflow.build(cfg, image="a.png")
    types = [n["type"] for n in wf["nodes"]]
    assert types.count("MangaRegionTone") == 5 and "MangaBodyParts" in types and "MangaDepthMask" not in types
    tone = next(n for n in wf["nodes"] if n["type"] == "MangaScreentone")
    vals = dict(zip([n for n, _t, _o in spec.SCREENTONE_WIDGETS], tone["widgets_values"]))
    assert vals["tone_cell"] == 6.0 and vals["regions"] is True and vals["use_parts"] is True
    hair = next(n for n in wf["nodes"] if "hair_tone" in n.get("title", ""))
    assert hair["widgets_values"][0] == "solid"
    assert next(n for n in wf["nodes"] if n["type"] == "LoadImage")["widgets_values"][0] == "a.png"
