import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "modules") not in sys.path:
    sys.path.insert(0, str(ROOT / "modules"))
if str(ROOT / "vendor" / "fekit" / "py") not in sys.path:
    sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))
import json
import tempfile
from pathlib import Path
import unittest

from modules.t2c import styles


class StyleMappingTests(unittest.TestCase):
    def test_legacy_ids_resolve_to_presets(self):
        for raw, want in (("jp_bw", "mono"), ("jp_color", "color"), ("us_color", "american")):
            got = styles.resolve({"style": raw})
            self.assertEqual(got["preset"], want)
            self.assertEqual(got["style"], styles.preset(want)["style"], raw)
            self.assertEqual(got["gray"], styles.preset(want)["gray"], raw)

    def test_legacy_alias_in_style_preset_field(self):
        self.assertEqual(styles.resolve({"style_preset": "jp_color"})["preset"], "color")

    def test_old_compat_style_value_is_not_a_style_description(self):
        got = styles.resolve({"style": "color"})
        self.assertEqual(got["preset"], "color")
        self.assertEqual(got["style"], styles.preset("color")["style"])

    def test_explicit_style_description_still_overrides(self):
        got = styles.resolve({"style_preset": "color", "style": "hand drawn ink"})
        self.assertEqual(got["preset"], "color")
        self.assertEqual(got["style"], "hand drawn ink")

    def test_default_preset_unchanged(self):
        self.assertEqual(styles.resolve({})["preset"], styles.default_name())


class AdapterStyleTests(unittest.TestCase):
    def test_comic_style_jp_color_gives_color_preset(self):
        from studio import project as studio_project
        from studio.t2c_adapter import UnifiedT2CProject
        with tempfile.TemporaryDirectory() as tmp:
            summary = studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_color")
            root = Path(summary["path"])
            self.assertIn("style_preset: color", (root / "project.yaml").read_text(encoding="utf-8"))
            proj = UnifiedT2CProject(root)
            self.assertEqual(styles.resolve(proj.config)["preset"], "color")

    def test_old_compat_yaml_style_does_not_override_comic_style(self):
        from studio import project as studio_project
        from studio.t2c_adapter import UnifiedT2CProject
        with tempfile.TemporaryDirectory() as tmp:
            summary = studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_color")
            root = Path(summary["path"])
            (root / "project.yaml").write_text("title: T\nstyle: jp_bw\nreading: rtl\n", encoding="utf-8")
            proj = UnifiedT2CProject(root)
            self.assertEqual(styles.resolve(proj.config)["preset"], "color")

    def test_update_meta_style_syncs_project_yaml(self):
        from studio import project as studio_project
        from studio.t2c_adapter import UnifiedT2CProject
        with tempfile.TemporaryDirectory() as tmp:
            summary = studio_project.create_project(Path(tmp), "T", kind="novel", style="jp_bw")
            root = Path(summary["path"])
            studio_project.update_meta(root, {"style": "us_color"})
            self.assertEqual(styles.resolve(UnifiedT2CProject(root).config)["preset"], "american")


if __name__ == "__main__":
    unittest.main()
