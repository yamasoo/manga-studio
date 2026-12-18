"""統一命令列：給 AI Agent（Claude Code、Gemini CLI、Codex…）與批次腳本用的輕量入口。

    python -m studio.cli doctor [--json]
    python -m studio.cli status [--json]
    python -m studio.cli chapter summary --chapter 1 [--json]
    python -m studio.cli compile --chapter 1 [--page 2] [--full] [--json]
    python -m studio.cli render --chapter 1 [--page 2] [--panel p002_k1] [--candidates 3] [--force] [--json]
    python -m studio.cli edit --chapter 1 --image p002_k1_s123.png --request "拿掉多出來的手指" --marks marks.json [--json]

專案用 --project <路徑> 指定，或設環境變數 MANGA_STUDIO_PROJECT。所有指令都有 --json（機器可讀、不印進度）。
長任務（render、edit）執行時會在 <專案>/.studio/external/ 登記，網頁的任務浮窗就會顯示「外部任務進行中」，
結束後網頁偵測到檔案變動自動更新（使用者有未存編輯時會暫緩）。結束碼：0 成功、1 一般錯誤、2 參數錯誤、3 doctor 有 ERR。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "modules", ROOT / "vendor" / "fekit" / "py"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))


class CliError(Exception):
    """給人看的錯誤訊息。"""


def _emit(args, data, text=None):
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        print(text if text is not None else json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _cfg():
    from studio import config as studio_config
    from modules.t2c import dialect
    cfg = studio_config.load_config()
    dialect.set_global(cfg)
    return cfg


def _project(args):
    path = args.project or os.environ.get("MANGA_STUDIO_PROJECT")
    if not path:
        raise CliError("請用 --project 指定專案資料夾（或設環境變數 MANGA_STUDIO_PROJECT）")
    if not Path(path).is_dir():
        raise CliError("找不到專案資料夾：%s" % path)
    from server.t2c_server import common
    try:
        return common.project(path)
    except Exception as error:               # ApiError 的訊息在 .message
        raise CliError(getattr(error, "message", None) or str(error))


def cmd_doctor(args):
    from studio import doctor
    report = doctor.run(_cfg(), ROOT)
    _emit(args, report, doctor.render_text(report))
    return 0 if report["ok"] else 3


def cmd_status(args):
    from studio import project as studio_project
    proj = _project(args)
    summary = studio_project.project_summary(Path(proj.root))
    _emit(args, summary)
    return 0


def _storyboard_rows(proj, chapter):
    board = proj.load_storyboard(chapter)
    rows = []
    for page in board.get("pages") or []:
        for panel in page.get("panels") or []:
            rows.append({"page": page.get("page"), "template": page.get("template"), "slot": panel.get("slot"),
                         "id": panel.get("id") or "p%03d_k%s" % (int(page.get("page") or 0), panel.get("slot")),
                         "shot": panel.get("shot"), "characters": [c.get("id") for c in panel.get("characters") or []],
                         "bubbles": len(panel.get("bubbles") or []), "note": panel.get("note") or "",
                         "scene": str(panel.get("scene") or "")[:120]})
    return rows


def cmd_chapter_summary(args):
    proj = _project(args)
    rows = _storyboard_rows(proj, args.chapter)
    lines = ["第 %d 章：%d 頁、%d 格" % (args.chapter, len({r["page"] for r in rows}), len(rows))]
    for r in rows:
        lines.append("  p%s/%s %-14s %-13s 角色：%s 對話框：%d  %s" % (r["page"], r["slot"], r["id"], r["shot"] or "-",
                                                                  "、".join(r["characters"]) or "-", r["bubbles"], r["note"] or r["scene"]))
    _emit(args, {"chapter": args.chapter, "panels": rows}, "\n".join(lines))
    return 0


def cmd_compile(args):
    from modules.t2c import compile as t2c_compile, render
    cfg = _cfg()
    proj = _project(args)
    profile = render.resolve_profile(cfg, proj, args.profile)
    jobs = render.chapter_jobs(proj, args.chapter, page=args.page, panel=args.panel, profile=profile)
    rows = []
    for job in jobs:
        issues = job.get("validation") or []
        row = {"id": job["id"], "page": job["page"], "slot": job["slot"], "size": [job["width"], job["height"]], "seeds": job["seeds"],
               "format": job.get("format"), "errors": [i for i in issues if i["level"] == "error"],
               "warns": [i for i in issues if i["level"] == "warn"], "warnings": job.get("warnings") or []}
        if args.full:
            row["prompt"], row["negative"] = job["prompt"], t2c_compile.final_negative(job, profile)
        rows.append(row)
    bad = sum(1 for r in rows if r["errors"])
    text = "\n".join("%-14s %dx%d  預檢：%d 錯誤 %d 警告%s" % (r["id"], r["size"][0], r["size"][1], len(r["errors"]), len(r["warns"]) + len(r["warnings"]),
                                                       "".join("\n    - " + w for w in r["warnings"] + [e["message"] for e in r["errors"]])) for r in rows)
    _emit(args, {"jobs": rows, "profile": profile["name"]}, text or "沒有格")
    return 1 if bad else 0


class _Task:
    """把長任務登記成外部任務，結束時一定更新狀態。"""

    def __init__(self, root, title):
        from studio import events
        self.events, self.root = events, root
        self.tid = events.external_start(root, title)

    def note(self, text):
        self.events.external_update(self.root, self.tid, note=text)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.events.external_update(self.root, self.tid, "error" if exc_type else "done", None if exc_type is None else str(exc)[:200])
        return False


def cmd_render(args):
    from modules.t2c import render
    cfg = _cfg()
    proj = _project(args)
    prof = render.resolve_profile(cfg, proj, args.profile)
    jobs = render.chapter_jobs(proj, args.chapter, page=args.page, panel=args.panel, candidates=args.candidates)
    chosen, _preset, _default = render.resolve_preset(cfg, args.preset, prof)
    title = "CLI 出圖：第 %d 章%s%s" % (args.chapter, "第 %d 頁" % args.page if args.page else "", " " + args.panel if args.panel else "")
    with _Task(Path(proj.root), title) as task:
        def on_event(ev):
            if ev.get("kind") in ("render", "skip"):
                task.note("%d/%d %s" % (ev.get("done", 0), ev.get("total", 0), ev.get("file", "")))
                if not args.json:
                    print("[%s] %s" % (ev["kind"], ev.get("file", "")), flush=True)
        written = render.render_jobs(proj, args.chapter, jobs, cfg, preset_name=chosen, force=args.force, on_event=on_event,
                                     profile_name=prof["name"])
    _emit(args, {"written": written, "count": len(written)}, "完成：新出 %d 張" % len(written))
    return 0


def cmd_edit(args):
    from modules.t2c import compose, edit
    cfg = _cfg()
    proj = _project(args)
    try:
        marks = json.loads(Path(args.marks).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CliError("讀不到標記檔 %s：%s" % (args.marks, error))
    folder = proj.out_dir("renders", compose.chapter_name(args.chapter))
    with _Task(Path(proj.root), "CLI 局部修圖：%s" % args.image):
        try:
            result = edit.run(cfg, proj.root, folder, args.image, args.request, marks, seed=args.seed,
                              log=None if args.json else lambda *a, **k: print(*a))
        except edit.EditError as error:
            raise CliError(str(error))
    _emit(args, result, "完成：%s（來源 %s）%s" % (result["name"], result["base"], "\n" + result["note"] if result["note"] else ""))
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="python -m studio.cli", description=__doc__.split("\n\n")[0])
    p.add_argument("--project", help="專案資料夾（或環境變數 MANGA_STUDIO_PROJECT）")
    p.add_argument("--json", action="store_true", help="輸出 JSON（機器可讀）")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="系統診斷").set_defaults(fn=cmd_doctor)
    sub.add_parser("status", help="專案進度摘要").set_defaults(fn=cmd_status)
    ch = sub.add_parser("chapter", help="章節").add_subparsers(dest="sub", required=True)
    s = ch.add_parser("summary", help="分鏡精簡大綱（節省 token）")
    s.add_argument("--chapter", type=int, required=True)
    s.set_defaults(fn=cmd_chapter_summary)
    c = sub.add_parser("compile", help="編譯分鏡並列出預檢結果")
    r = sub.add_parser("render", help="送 ComfyUI 出圖")
    e = sub.add_parser("edit", help="局部修圖")
    for sp in (c, r):
        sp.add_argument("--chapter", type=int, required=True)
        sp.add_argument("--page", type=int)
        sp.add_argument("--panel")
        sp.add_argument("--profile")
    c.add_argument("--full", action="store_true", help="一併輸出完整提示詞")
    c.set_defaults(fn=cmd_compile)
    r.add_argument("--preset")
    r.add_argument("--candidates", type=int)
    r.add_argument("--force", action="store_true")
    r.set_defaults(fn=cmd_render)
    e.add_argument("--chapter", type=int, required=True)
    e.add_argument("--image", required=True, help="候選圖檔名（renders/chNNN/ 裡）")
    e.add_argument("--request", required=True)
    e.add_argument("--marks", required=True, help="標記 JSON 檔：[{shape, color, box|points}]")
    e.add_argument("--seed", type=int)
    e.set_defaults(fn=cmd_edit)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except CliError as error:
        print("錯誤：%s" % error, file=sys.stderr)
        return 1
    except Exception as error:
        name = type(error).__name__
        if name.endswith(("Error", "Exception")) and getattr(error, "args", None):
            print("錯誤：%s" % (getattr(error, "message", None) or error), file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
