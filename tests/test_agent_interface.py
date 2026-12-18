"""AI Agent 協作介面：doctor、即時狀態（revision／SSE）、外部任務登記、統一 CLI。"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as cs_app
from server import common
from studio import cli, doctor, events
from studio import config as studio_config


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    studio_config.save_config({"library": str(tmp_path / "projects")}, cfg_path)
    monkeypatch.setattr(common, "CONFIG_PATH", cfg_path)
    c = TestClient(cs_app.app, base_url="http://127.0.0.1")
    c.headers.update({"X-FE-Token": cs_app.fe.token})
    r = c.post("/api/projects", json={"title": "agent", "kind": "novel"})
    assert r.status_code == 201, r.text
    c.folder = Path(r.json()["project"]["path"])
    return c


def test_revision_changes_when_files_change(tmp_path):
    root = tmp_path / "p"
    (root / "storyboard").mkdir(parents=True)
    a = events.revision(root)
    assert a and events.revision(root) == a
    time.sleep(0.01)
    (root / "storyboard" / "ch001.json").write_text("{}", encoding="utf-8")
    assert events.revision(root) != a
    assert events.revision(tmp_path / "nope") == ""


def test_external_task_lifecycle(tmp_path):
    tid = events.external_start(tmp_path, "CLI 出圖")
    assert [t["status"] for t in events.external_tasks(tmp_path)] == ["running"]
    events.external_update(tmp_path, tid, "done", "ok")
    rows = events.external_tasks(tmp_path)
    assert rows[0]["status"] == "done" and rows[0]["note"] == "ok"
    assert events.external_tasks(tmp_path, keep_finished_seconds=-1) == []


def test_doctor_report_shape_and_failures_do_not_crash(monkeypatch):
    cfg = studio_config.default_config()
    cfg["comfy"]["url"] = "http://127.0.0.1:9"          # 連不上
    report = doctor.run(cfg, studio_config.ROOT)
    ids = {i["id"] for i in report["items"]}
    assert {"python", "onnx", "font", "models", "llama", "comfy"} <= ids
    assert report["ok"] is False and report["counts"]["err"] >= 1
    assert "共" in doctor.render_text(report)


def test_doctor_endpoint(client):
    r = client.get("/api/system/doctor")
    assert r.status_code == 200 and "items" in r.json()


def test_revision_and_sse_resync(client):
    r = client.get("/api/system/revision", params={"project": str(client.folder)})
    assert r.status_code == 200 and r.json()["revision"]
    with client.stream("GET", "/api/system/events", params={"project": str(client.folder), "once": "true"}) as s:
        assert s.status_code == 200 and s.headers["content-type"].startswith("text/event-stream")
        body = "".join(s.iter_text())
    assert body.startswith("event: resync") and json.loads(body.split("data: ", 1)[1].split("\n")[0])["revision"] == r.json()["revision"]


def test_workflow_scan_endpoint(client, tmp_path):
    wf = tmp_path / "w.json"
    wf.write_text(json.dumps({"1": {"class_type": "X", "inputs": {"text": "{{prompt}}", "steps": "{{steps:20}}"}}}), encoding="utf-8")
    r = client.get("/api/system/comfy/workflow/scan", params={"path": str(wf)}, headers={"X-FE-Token": cs_app.fe.token})
    assert r.status_code == 200 and r.json()["mode"] == "placeholders" and {p["name"] for p in r.json()["params"]} == {"prompt", "steps"}
    assert client.get("/api/system/comfy/workflow/scan", params={"path": str(tmp_path / "x.txt")}).status_code == 400


def test_cli_doctor_json_and_errors(capsys, monkeypatch):
    monkeypatch.setattr(cli, "_cfg", lambda: dict(studio_config.default_config(), comfy={"url": "http://127.0.0.1:9"}))
    assert cli.main(["--json", "doctor"]) == 3
    assert json.loads(capsys.readouterr().out)["items"]
    assert cli.main(["status"]) == 1                      # 沒給專案
    assert "--project" in capsys.readouterr().err


def test_cli_compile_and_summary_on_real_project(client, capsys, monkeypatch):
    folder = client.folder
    sb = folder / "create" / "storyboard" / "ch001.json"
    sb.parent.mkdir(parents=True, exist_ok=True)
    sb.write_text(json.dumps({"pages": [{"page": 1, "template": "2v", "panels": [
        {"slot": 1, "id": "p001_k1", "shot": "wide", "scene": "A harbor at dawn."},
        {"slot": 2, "id": "p001_k2", "shot": "close", "scene": "A hand on a rope."}]}]}), encoding="utf-8")
    monkeypatch.setattr(cli, "_cfg", lambda: studio_config.default_config())
    assert cli.main(["--project", str(folder), "chapter", "summary", "--chapter", "1"]) == 0
    assert "p001_k2" in capsys.readouterr().out
    assert cli.main(["--project", str(folder), "--json", "compile", "--chapter", "1", "--full"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [j["id"] for j in data["jobs"]] == ["p001_k1", "p001_k2"] and all(not j["errors"] for j in data["jobs"]) and data["jobs"][0]["prompt"]
