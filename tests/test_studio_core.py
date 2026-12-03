"""Comic Studio 底座與統一 API 測試（設定、comic.json、原子備份、舊專案遷移、FastAPI 端點）。"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "vendor" / "fekit" / "py") not in sys.path:
    sys.path.insert(0, str(ROOT / "vendor" / "fekit" / "py"))

import app as cs_app
from server import common
from studio import config as studio_config
from studio import migrate as studio_migrate
from studio import project as studio_project


def _png_bytes(w=32, h=48, color=(240, 240, 240)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def test_config_load_and_save_creates_backup(tmp_path):
    cfg_path = tmp_path / "config.json"
    c1 = studio_config.load_config(cfg_path)
    assert c1["reading"] == "rtl"
    assert isinstance(c1["providers"], list) and len(c1["providers"]) >= 3

    saved = studio_config.save_config({"reading": "ltr", "library": str(tmp_path / "lib")}, cfg_path)
    assert saved["reading"] == "ltr"
    assert cfg_path.is_file()

    saved2 = studio_config.save_config({"reading": "rtl"}, cfg_path)
    assert saved2["reading"] == "rtl"
    assert (tmp_path / "config.json.bak").is_file()


def test_project_layout_and_backup_keep(tmp_path):
    lib = tmp_path / "projects"
    proj = studio_project.create_project(lib, "測試漫畫")
    root = Path(proj["path"])
    assert (root / "comic.json").is_file()
    for rel in ("source/pages", "source/novel", "bible/characters", "translate/ocr", "frames/detected", "create/composed", ".studio/backup"):
        assert (root / rel).is_dir()

    target = root / "source" / "novel" / "ch001.txt"
    studio_project.write_atomic(target, "v0")
    for i in range(5):
        studio_project.backup(root, target, keep=3)
        studio_project.write_atomic(target, "v%d" % (i + 1))
    backups = list((root / ".studio" / "backup").glob("*ch001.txt__*"))
    assert len(backups) == 3


def test_legacy_migration_all_three_kinds(tmp_path):
    lib = tmp_path / "lib"

    # 1. comics2text
    c2t_src = tmp_path / "old_c2t"
    (c2t_src / "pages").mkdir(parents=True)
    (c2t_src / "ocr").mkdir(parents=True)
    (c2t_src / "pages" / "p001.png").write_bytes(_png_bytes())
    (c2t_src / "ocr" / "p001.json").write_text('{"blocks":[]}', encoding="utf-8")
    (c2t_src / "work.json").write_text(json.dumps({"id": "old", "title": "舊翻譯漫", "reading": "rtl"}), encoding="utf-8")

    r1 = studio_migrate.import_legacy(lib, c2t_src)
    assert r1["kind"] == "comics2text"
    assert r1["project"]["stats"]["source_pages"] == 1
    assert r1["project"]["stats"]["translate_ocr"] == 1

    # 2. comic frame
    cf_src = tmp_path / "old_cf"
    (cf_src / "pages").mkdir(parents=True)
    (cf_src / "frames").mkdir(parents=True)
    (cf_src / "pages" / "p001.png").write_bytes(_png_bytes())
    (cf_src / "frames" / "ch001.json").write_text('{"pages":[]}', encoding="utf-8")
    (cf_src / "project.yaml").write_text("id: cf1\nname: 舊分鏡\nreading: rtl\n", encoding="utf-8")

    r2 = studio_migrate.import_legacy(lib, cf_src)
    assert r2["kind"] == "comicframe"
    assert r2["project"]["stats"]["source_pages"] == 1
    assert r2["project"]["stats"]["frames_detected"] == 1

    # 3. text2comics
    t2c_src = tmp_path / "old_t2c"
    (t2c_src / "source").mkdir(parents=True)
    (t2c_src / "pages").mkdir(parents=True)
    (t2c_src / "bible" / "characters").mkdir(parents=True)
    (t2c_src / "source" / "ch001.txt").write_text("第一章內容", encoding="utf-8")
    (t2c_src / "pages" / "p001.png").write_bytes(_png_bytes())
    (t2c_src / "project.yaml").write_text("title: 舊轉漫\nstyle: jp_bw\nreading: rtl\n", encoding="utf-8")

    r3 = studio_migrate.import_legacy(lib, t2c_src)
    assert r3["kind"] == "text2comics"
    assert r3["project"]["stats"]["source_novels"] == 1
    assert r3["project"]["stats"]["create_composed"] == 1


def test_api_system_and_projects_roundtrip(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    lib_path = tmp_path / "projects"
    studio_config.save_config({"library": str(lib_path)}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)

    client = TestClient(cs_app.app, base_url="http://127.0.0.1")
    headers = {"X-FE-Token": cs_app.fe.token}

    # Config & Runtime API
    r = client.get("/api/system/config", headers=headers)
    assert r.status_code == 200
    assert r.json()["paths"]["library"] == str(lib_path)

    rrt = client.get("/api/system/runtime", headers=headers)
    assert rrt.status_code == 200
    assert "llama" in rrt.json() and "gpu" in rrt.json()

    rgg = client.get("/api/system/llama/models", headers=headers)
    assert rgg.status_code == 200
    assert isinstance(rgg.json()["models"], list)

    # Models API
    rm = client.get("/api/system/models", headers=headers)
    assert rm.status_code == 200
    ids = {m["id"] for m in rm.json()["models"]}
    assert {"ctd", "lama", "rtdetrv4-x-manga109s", "anime_face_v1_4_s"}.issubset(ids)

    # 驗證 _download_job 的 job.set 進度回調不會報錯
    from server import system_api
    fake_file = tmp_path / "dummy.onnx"
    fake_file.write_bytes(b"ok")

    def fake_dl(model_id, cfg, root, *, progress=None, stop_check=None):
        assert not stop_check()
        progress(512 * 1024, 1024 * 1024)
        return fake_file

    monkeypatch.setattr(system_api.models_mgr, "download_model", fake_dl)
    rdl = client.post("/api/system/models/ctd/download", headers=headers)
    assert rdl.status_code == 200
    jid = rdl.json()["job"]["id"]
    import time
    for _ in range(30):
        rj = client.get(f"/api/jobs/{jid}", headers=headers)
        st = rj.json()["status"]
        if st in ("done", "error", "cancelled"):
            assert st == "done", rj.json()
            break
        time.sleep(0.05)

    # 驗證任務結束後已永久落盤至 .studio/jobs/ 並可由歷史紀錄 API 讀回
    rhist = client.get("/api/system/jobs/history", headers=headers)
    assert rhist.status_code == 200
    assert any(j["id"] == jid for j in rhist.json()["jobs"])
    rhdet = client.get(f"/api/system/jobs/history/{jid}", headers=headers)
    assert rhdet.status_code == 200
    assert rhdet.json()["job"]["status"] == "done"

    # Create project
    rc = client.post("/api/projects", json={"title": "我的第一部漫畫"}, headers=headers)
    assert rc.status_code == 201
    pid = rc.json()["project"]["id"]

    # Upload source page
    ru = client.post(
        f"/api/projects/{pid}/source/pages",
        files=[("files", ("01.png", _png_bytes(), "image/png"))],
        headers=headers,
    )
    assert ru.status_code == 200
    assert ru.json()["added"] == 1
    assert ru.json()["project"]["stats"]["source_pages"] == 1

    # Save novel chapter
    rn = client.post(
        f"/api/projects/{pid}/source/novel",
        json={"chapter": 1, "text": "夜色降臨，屋頂上的便當還沒吃完。"},
        headers=headers,
    )
    assert rn.status_code == 200
    assert rn.json()["project"]["stats"]["source_novels"] == 1

    # Import Novel Studio (NS) book directory (含 visual-cards + characters + world)
    ns_book = tmp_path / "ns_book_demo"
    (ns_book / "manuscript").mkdir(parents=True)
    (ns_book / "bible" / "visual-cards").mkdir(parents=True)
    (ns_book / "bible" / "characters").mkdir(parents=True)
    (ns_book / "bible" / "world").mkdir(parents=True)
    (ns_book / "book.json").write_text(
        json.dumps({"format_version": 3, "title": "海風與燈塔", "lang": "zh-TW"}),
        encoding="utf-8",
    )
    (ns_book / "manuscript" / "ch-0001.md").write_text("# 第一章 啟程\n清晨的港口起霧了。", encoding="utf-8")
    (ns_book / "manuscript" / "ch-0002.md").write_text("# 第二章 暴風\n燈塔的光穿透海面。", encoding="utf-8")
    (ns_book / "bible" / "visual-cards" / "lin_yue.md").write_text(
        "---\nid: lin_yue\nname: 林月\naliases:\n- 小月\nstatus: draft\nsource: bible/characters/林月.md\n"
        "sections:\n  head:\n  - 20-year-old woman\n  - short black hair\n  body:\n  - slender build\n"
        "  upper: []\n  lower: []\n  accessory: []\n"
        "outfits:\n  default:\n    top:\n    - white cotton shirt\n    bottom:\n    - dark blue jeans\n"
        "    set: []\n    notes: 日常\n"
        "vn:\n  sprite_pose: standing\n---\n\n外觀依據：俐落短髮。\n",
        encoding="utf-8",
    )
    (ns_book / "bible" / "characters" / "林月.md").write_text(
        "---\ntype: character\nname: 林月\naliases: [小月]\n---\n# 林月\n主角。\n",
        encoding="utf-8",
    )
    (ns_book / "bible" / "characters" / "老船長.md").write_text(
        "---\ntype: character\nname: 陳海\nalias: 老船長\n---\n# 陳海\n\n## 繪圖提示\n- 描述：55-year-old weathered fisherman with gray beard\n",
        encoding="utf-8",
    )
    (ns_book / "bible" / "world" / "燈塔.md").write_text("# 燈塔\n港口最南端的石造燈塔。\n", encoding="utf-8")
    (ns_book / "illust" / "characters" / "林月").mkdir(parents=True)
    (ns_book / "illust" / "characters" / "林月" / "portrait_01.png").write_bytes(_png_bytes(64, 96, (100, 140, 200)))

    rns = client.post(
        "/api/projects/import-ns",
        json={"source_dir": str(ns_book), "style": "jp_bw"},
        headers=headers,
    )
    assert rns.status_code == 201, rns.text
    ns_res = rns.json()
    assert ns_res["kind"] == "novel_studio"
    assert ns_res["chapters"] == 2
    assert ns_res["cards_imported"] == 2
    assert ns_res["bible"]["visual_cards_draft"] == 1
    assert ns_res["bible"]["character_cards_draft"] == 1
    assert ns_res["bible"]["character_images_copied"] == 1
    assert ns_res["bible"]["ns_notes_copied"] >= 3
    assert ns_res["project"]["title"] == "海風與燈塔"
    assert ns_res["project"]["kind"] == "novel"
    dst_root = Path(ns_res["project"]["path"])
    assert (dst_root / "source" / "novel" / "ch001.txt").is_file()
    assert (dst_root / "source" / "ch001.txt").is_file()
    assert (dst_root / "source" / "novel" / "ch002.txt").is_file()
    assert (dst_root / "project.yaml").is_file()
    assert (dst_root / "bible" / "drafts" / "characters" / "lin_yue.md").is_file()
    assert "vn:" not in (dst_root / "bible" / "drafts" / "characters" / "lin_yue.md").read_text(encoding="utf-8")
    assert (dst_root / "bible" / "ns_notes" / "world" / "燈塔.md").is_file()
    assert (dst_root / "renders" / "bible" / "ref_c_lin_yue_default_full_s1.png").is_file()
    assert (dst_root / "bible" / "picks.json").is_file()
    # 驗證 t2c 視覺聖經 API 能直接讀出這兩張匯入的角色卡
    rb = client.get("/api/bible", params={"project": str(dst_root)}, headers=headers)
    assert rb.status_code == 200, rb.text
    card_names = {c["name"] for c in rb.json()["cards"]}
    assert {"林月", "陳海"}.issubset(card_names)
    # 確認來源 NS 目錄原封不動
    assert (ns_book / "manuscript" / "ch-0001.md").is_file()

    # t2x-suite（2026-12-03）：記下來源書，摘要帶 ns_dir，/api/projects/find 可用書資料夾名或完整路徑找回
    assert ns_res["project"]["ns_dir"] == ns_book.name
    assert ns_res["project"]["source"]["kind"] == "novel_studio"
    pid = ns_res["project"]["id"]
    for key in (ns_book.name, str(ns_book)):
        rf = client.get("/api/projects/find", params={"ns": key}, headers=headers)
        assert rf.status_code == 200, rf.text
        assert [p["id"] for p in rf.json()["projects"]] == [pid]
    rmiss = client.get("/api/projects/find", params={"ns": "不存在的書"}, headers=headers)
    assert rmiss.json() == {"projects": [], "suggest_path": ""}
    other = tmp_path / "另一本書"
    rabs = client.get("/api/projects/find", params={"ns": str(other)}, headers=headers)
    assert rabs.json()["projects"] == [] and rabs.json()["suggest_path"] == str(other)
