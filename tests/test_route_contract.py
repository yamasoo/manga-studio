"""路由契約測試（不開瀏覽器）：解析 web/index.html 實際載入的腳本，確認 PAGES 路由與所有 #/ 連結、舊入口轉址都對得上。"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
KIT = ROOT / "vendor" / "fekit"

SCRIPT_RE = re.compile(r'<script\s+src="([^"]+)"')
PAGES_RE = re.compile(r"""PAGES(?:\.([A-Za-z_$][\w$]*)|\[\s*["\']([^"\']+)["\']\s*\])\s*=""")
REDIRECT_RE = re.compile(r"""PAGES(?:\.([A-Za-z_$][\w$]*)|\[\s*["\']([^"\']+)["\']\s*\])\s*=\s*\(ctx\)\s*=>\s*redirectToT2C\(ctx,\s*["\'](#/[^"\']+)["\']\)""")
GO_REDIRECT_RE = re.compile(r"""PAGES(?:\.([A-Za-z_$][\w$]*)|\[\s*["\']([^"\']+)["\']\s*\])\s*=\s*\([^)]*\)\s*=>\s*\{?\s*FE\.go\(\s*["\'](#/[^"\']+)["\']\s*\)""")
HASH_RE = re.compile(r"""(["\'`])(#/[^"\'`\s]*)\1""")


def _declared_script_paths() -> list[Path]:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    paths: list[Path] = []
    for src in SCRIPT_RE.findall(html):
        if src.startswith("/static/"):
            paths.append(WEB / src.lstrip("/"))
        elif src.startswith("/fekit/"):
            paths.append(KIT / src[len("/fekit/"):])
    return paths


def _script_paths() -> list[Path]:
    return [path for path in _declared_script_paths() if path.is_file()]


def _sources() -> dict[str, str]:
    return {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8") for p in _script_paths()}


def _registered_routes(sources: dict[str, str]) -> set[str]:
    routes: set[str] = set()
    for text in sources.values():
        for dot, bracket in PAGES_RE.findall(text):
            routes.add(dot or bracket)
    return routes


def _redirect_targets(sources: dict[str, str]) -> dict[str, str]:
    targets: dict[str, str] = {}
    for text in sources.values():
        for dot, bracket, target in REDIRECT_RE.findall(text):
            targets[dot or bracket] = target
    return targets


def _go_redirect_targets(sources: dict[str, str]) -> dict[str, str]:
    targets: dict[str, str] = {}
    for text in sources.values():
        for dot, bracket, target in GO_REDIRECT_RE.findall(text):
            targets[dot or bracket] = target
    return targets


def _route_matches(route: str, href: str) -> bool:
    """比照 vendor/fekit/fe/core.js 的 matchPage：路由段是前綴，:param 吃任一段。"""
    path = href.lstrip("#").lstrip("/").split("?", 1)[0]
    if path.endswith("/"):
        path += "x"      # 字面只寫到「/」再接變數的連結，補一段代表動態 id
    wanted = [seg for seg in path.split("/") if seg] or ["home"]
    segs = [seg for seg in route.split("/") if seg]
    if not segs or len(segs) > len(wanted):
        return False
    return all(seg.startswith(":") or seg == wanted[i] for i, seg in enumerate(segs))


def _resolves(routes: set[str], href: str) -> bool:
    return any(_route_matches(route, href) for route in routes)


def test_page_create_is_not_loaded():
    names = {p.name for p in _script_paths()}
    assert "page_create.js" not in names


def test_declared_scripts_exist():
    missing = [p.relative_to(ROOT).as_posix() for p in _declared_script_paths() if not p.is_file()]
    assert missing == [], f"index.html 參照的腳本不存在：{missing}"


def test_filepicker_script_is_loaded_and_table_script_removed():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "/fekit/fe/filepicker.js" in html
    assert (KIT / "fe" / "filepicker.js").is_file()
    assert "/fekit/fe/table.js" not in html, "table.js 沒有任何 FE.table 使用者，不應載入"


def test_outline_script_is_loaded_and_exists():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "/static/t2c/outline.js" in html
    declared = {p.relative_to(ROOT).as_posix() for p in _declared_script_paths()}
    assert "web/static/t2c/outline.js" in declared
    assert (WEB / "static" / "t2c" / "outline.js").is_file()


def test_required_routes_resolve():
    routes = _registered_routes(_sources())
    required = [
        "#/", "#/bible", "#/layouts", "#/chapter/1", "#/project", "#/project/demo",
        "#/translate/demo", "#/frames/demo", "#/projects", "#/new", "#/?new=1",
        "#/import-comic", "#/import-novel", "#/finish-lab", "#/story",
        "#/models", "#/jobs", "#/settings",
    ]
    dead = [href for href in required if not _resolves(routes, href)]
    assert dead == [], f"這些入口沒有 PAGES 路由：{dead}"


def test_legacy_create_routes_redirect_to_live_routes():
    sources = _sources()
    routes = _registered_routes(sources)
    redirects = _redirect_targets(sources)
    assert redirects.get("create/:id") == "#/chapter/1"
    assert redirects.get("create/:id/bible") == "#/bible"
    assert redirects.get("create/:id/layouts") == "#/layouts"
    assert redirects.get("create/:id/chapter/:ch") == "#/chapter/:ch"
    assert redirects.get("create/:id/chapter/:ch/storyboard") == "#/chapter/:ch?tab=storyboard"
    assert redirects.get("create/:id/chapter/:ch/panels") == "#/chapter/:ch?tab=panels"
    assert redirects.get("create/:id/chapter/:ch/pages") == "#/chapter/:ch?tab=pages"
    for source, target in redirects.items():
        assert source in routes
        assert _resolves(routes, target), f"{source} 轉址到不存在的 {target}"


def test_new_route_redirects_to_unified_shelf():
    sources = _sources()
    routes = _registered_routes(sources)
    targets = _go_redirect_targets(sources)
    assert targets.get("new") == "#/?new=1"
    assert _resolves(routes, targets["new"]), "PAGES.new 的轉址目標不存在"
    assert "/api/project/create" not in sources["web/static/t2c/project.js"], "舊的 t2c 建立專案表單已移除"


def test_all_literal_hash_links_resolve():
    sources = _sources()
    routes = _registered_routes(sources)
    dead: list[tuple[str, str]] = []
    for name, text in sources.items():
        for line in text.splitlines():
            if line.lstrip().startswith(("//", "*", "/*")):
                continue      # 註解裡的範例不是連結
            for _, href in HASH_RE.findall(line):
                if ":" in href or "${" in href:
                    continue
                if not _resolves(routes, href):
                    dead.append((name, href))
    assert dead == [], f"找不到 PAGES 路由的 #/ 連結：{dead}"
