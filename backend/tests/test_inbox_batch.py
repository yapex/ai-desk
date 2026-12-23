"""Tests for Inbox batch operations API (POST /api/docs/batch)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.server import create_app


def _make_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, Settings]:
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")
    settings = Settings(data_dir=data_dir)
    app = create_app(settings)
    return TestClient(app), settings


def _build_temp_git_wiki(root: Path) -> Path:
    (root / "entities").mkdir(parents=True)
    (root / "wiki" / "research").mkdir(parents=True)
    (root / "raw" / "other").mkdir(parents=True)
    (root / "index.md").write_text("# Index\n\n- [[腾讯控股]]\n", encoding="utf-8")
    (root / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")
    (root / "entities" / "腾讯控股.md").write_text(
        "---\ntitle: 腾讯控股\ncreated: 2026-08-30\nupdated: 2026-12-09\ntype: entity\ntags: [company]\nsources: []\n---\n\n# 腾讯控股\n\n核心判断：视频号广告高速增长。\n",
        encoding="utf-8",
    )
    for args in (
        ["git", "-C", str(root), "init"],
        ["git", "-C", str(root), "config", "user.name", "Wiki Desk Test"],
        ["git", "-C", str(root), "config", "user.email", "test@ai-desk.local"],
        ["git", "-C", str(root), "add", "."],
        ["git", "-C", str(root), "commit", "-m", "init batch test repo"],
    ):
        subprocess.run(args, check=True, capture_output=True, text=True)
    return root


def _make_wiki_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, Path, Settings]:
    wiki_root = _build_temp_git_wiki(tmp_path / "wiki")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "w1", "name": "Temp Wiki", "root_path": str(wiki_root)}]),
    )
    settings = Settings(data_dir=data_dir, writeback_trigger_hooks=False)
    app = create_app(settings)
    return TestClient(app), wiki_root, settings


def test_batch_set_status_pin_unpin_and_validation(tmp_path: Path, monkeypatch) -> None:
    client, wiki_root, _ = _make_wiki_client(tmp_path, monkeypatch)
    d1 = client.post("/api/docs", json={"content": "# 稿件一\n内容1", "title": "稿件一"}).json()
    d2 = client.post("/api/docs", json={"content": "# 稿件二\n内容2", "title": "稿件二"}).json()
    d3 = client.post("/api/docs", json={"content": "# 稿件三\n内容3", "title": "稿件三"}).json()

    # Empty doc_ids -> 422
    empty_resp = client.post("/api/docs/batch", json={"action": "pin", "doc_ids": []})
    assert empty_resp.status_code == 422

    # Missing review_status for set_status -> 400
    missing_status = client.post(
        "/api/docs/batch",
        json={"action": "set_status", "doc_ids": [d1["doc_id"]]},
    )
    assert missing_status.status_code == 400

    # review_status=ingested forbidden in batch set_status -> 400
    forbidden_ingested = client.post(
        "/api/docs/batch",
        json={"action": "set_status", "doc_ids": [d1["doc_id"]], "review_status": "ingested"},
    )
    assert forbidden_ingested.status_code == 400

    # Ingest d3 so we can verify set_status protects ingested docs
    ing_resp = client.post(f"/api/docs/{d3['doc_id']}/ingest/execute", json={"wiki_id": "w1"})
    assert ing_resp.status_code == 200
    assert ing_resp.json()["doc"]["review_status"] == "ingested"

    # pending -> rejected (d1 ok, d3 skipped because ingested, missing_doc skipped, bad id error)
    rej = client.post(
        "/api/docs/batch",
        json={
            "action": "set_status",
            "doc_ids": [d1["doc_id"], d3["doc_id"], "notfound12", "../bad"],
            "review_status": "rejected",
        },
    )
    assert rej.status_code == 200
    rej_data = rej.json()
    assert rej_data["action"] == "set_status"
    assert rej_data["requested"] == 4
    assert rej_data["succeeded"] == 1
    assert rej_data["skipped"] == 2
    assert rej_data["failed"] == 1
    assert rej_data["counts"] == {"all": 3, "pending": 1, "ingested": 1, "rejected": 1}

    by_id = {r["doc_id"]: r for r in rej_data["results"]}
    assert by_id[d1["doc_id"]]["status"] == "ok"
    assert by_id[d1["doc_id"]]["doc"]["review_status"] == "rejected"
    assert by_id[d3["doc_id"]]["status"] == "skipped"
    assert "已入库" in by_id[d3["doc_id"]]["reason"]
    assert by_id[d3["doc_id"]]["doc"]["review_status"] == "ingested"
    assert by_id["notfound12"]["status"] == "skipped"
    assert by_id["../bad"]["status"] == "error"

    # Idempotent set_status -> skipped
    rej_again = client.post(
        "/api/docs/batch",
        json={"action": "set_status", "doc_ids": [d1["doc_id"]], "review_status": "rejected"},
    )
    assert rej_again.status_code == 200
    assert rej_again.json()["succeeded"] == 0
    assert rej_again.json()["skipped"] == 1

    # rejected -> pending
    restore = client.post(
        "/api/docs/batch",
        json={"action": "set_status", "doc_ids": [d1["doc_id"], d2["doc_id"]], "review_status": "pending"},
    )
    assert restore.status_code == 200
    assert restore.json()["succeeded"] == 1
    assert restore.json()["skipped"] == 1
    assert restore.json()["counts"] == {"all": 3, "pending": 2, "ingested": 1, "rejected": 0}

    # Pin & ordering & idempotent skip
    pin_resp = client.post("/api/docs/batch", json={"action": "pin", "doc_ids": [d1["doc_id"]]})
    assert pin_resp.status_code == 200
    assert pin_resp.json()["succeeded"] == 1
    assert pin_resp.json()["results"][0]["doc"]["pinned"] is True

    pin_again = client.post("/api/docs/batch", json={"action": "pin", "doc_ids": [d1["doc_id"]]})
    assert pin_again.status_code == 200
    assert pin_again.json()["succeeded"] == 0
    assert pin_again.json()["skipped"] == 1

    listed = client.get("/api/docs").json()["documents"]
    assert listed[0]["doc_id"] == d1["doc_id"]
    assert listed[0]["pinned"] is True

    # Unpin & idempotent skip
    unpin_resp = client.post(
        "/api/docs/batch",
        json={"action": "unpin", "doc_ids": [d1["doc_id"], d2["doc_id"]]},
    )
    assert unpin_resp.status_code == 200
    assert unpin_resp.json()["succeeded"] == 1
    assert unpin_resp.json()["skipped"] == 1
    assert client.get(f"/api/docs/{d1['doc_id']}").json()["pinned"] is False
    assert (wiki_root / "index.md").is_file()


def test_batch_delete_cleans_db_and_files(tmp_path: Path, monkeypatch) -> None:
    client, settings = _make_client(tmp_path, monkeypatch)
    d1 = client.post("/api/docs", json={"content": "# 待删1\nA", "title": "待删1"}).json()
    d2 = client.post("/api/docs", json={"content": "# 待删2\nB", "title": "待删2"}).json()
    d3 = client.post("/api/docs", json={"content": "# 保留\nC", "title": "保留"}).json()

    assert (settings.inbox_docs_dir / d1["doc_id"]).is_dir()
    assert (settings.inbox_docs_dir / d2["doc_id"]).is_dir()

    resp = client.post(
        "/api/docs/batch",
        json={
            "action": "delete",
            "doc_ids": [d1["doc_id"], d2["doc_id"], d1["doc_id"], "missing99", "bad/id"],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["action"] == "delete"
    assert data["requested"] == 4  # deduped d1
    assert data["succeeded"] == 2
    assert data["skipped"] == 1
    assert data["failed"] == 1
    assert set(data["deleted_ids"]) == {d1["doc_id"], d2["doc_id"]}
    assert data["counts"] == {"all": 1, "pending": 1, "ingested": 0, "rejected": 0}

    assert not (settings.inbox_docs_dir / d1["doc_id"]).exists()
    assert not (settings.inbox_docs_dir / d2["doc_id"]).exists()
    assert (settings.inbox_docs_dir / d3["doc_id"]).is_dir()
    assert [d["doc_id"] for d in client.get("/api/docs").json()["documents"]] == [d3["doc_id"]]


def test_batch_ingest_commits_each_doc_and_isolates_failures(tmp_path: Path, monkeypatch) -> None:
    client, wiki_root, _ = _make_wiki_client(tmp_path, monkeypatch)
    d1 = client.post("/api/docs", json={"content": "# 批量稿件甲\n内容甲", "title": "批量稿件甲"}).json()
    d2 = client.post("/api/docs", json={"content": "# 批量稿件乙\n内容乙", "title": "批量稿件乙"}).json()

    resp = client.post(
        "/api/docs/batch",
        json={
            "action": "ingest",
            "doc_ids": [d1["doc_id"], "missing99", "bad/id", d2["doc_id"]],
            "wiki_id": "w1",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["action"] == "ingest"
    assert data["requested"] == 4
    assert data["succeeded"] == 2
    assert data["skipped"] == 1
    assert data["failed"] == 1
    assert data["counts"] == {"all": 2, "pending": 0, "ingested": 2, "rejected": 0}

    by_id = {r["doc_id"]: r for r in data["results"]}
    assert by_id[d1["doc_id"]]["status"] == "ok"
    assert by_id[d2["doc_id"]]["status"] == "ok"
    assert by_id[d1["doc_id"]]["run_id"] != by_id[d2["doc_id"]]["run_id"]
    assert by_id[d1["doc_id"]]["wiki_id"] == "w1"
    assert len(by_id[d1["doc_id"]]["target_paths"]) >= 1
    assert by_id[d1["doc_id"]]["doc"]["review_status"] == "ingested"
    assert by_id[d2["doc_id"]]["doc"]["review_status"] == "ingested"
    assert by_id["missing99"]["status"] == "skipped"
    assert by_id["bad/id"]["status"] == "error"

    # Git should have initial commit + 2 independent commits (one per doc)
    log_out = subprocess.run(
        ["git", "-C", str(wiki_root), "rev-list", "--count", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert int(log_out) == 3

    # Re-running with skip_ingested=True skips both already-ingested docs
    rerun = client.post(
        "/api/docs/batch",
        json={
            "action": "ingest",
            "doc_ids": [d1["doc_id"], d2["doc_id"]],
            "wiki_id": "w1",
            "skip_ingested": True,
        },
    )
    assert rerun.status_code == 200
    rerun_data = rerun.json()
    assert rerun_data["succeeded"] == 0
    assert rerun_data["skipped"] == 2
    assert all("已入库" in r["reason"] for r in rerun_data["results"])
