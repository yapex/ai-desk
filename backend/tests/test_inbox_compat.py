"""Tests for ask-ai-inline compatible Inbox endpoints (/api/docs, /d/{doc_id}, assets, retention)."""

from __future__ import annotations

import base64
from pathlib import Path

from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.server import create_app


def _make_client(tmp_path: Path, monkeypatch, *, retention: int = 50) -> TestClient:
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")
    settings = Settings(data_dir=data_dir, inbox_retention_limit=retention)
    app = create_app(settings)
    return TestClient(app)


def test_submit_markdown_idempotent_and_assets(tmp_path: Path, monkeypatch) -> None:
    client = _make_client(tmp_path, monkeypatch)

    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nDEMO").decode("ascii")
    r1 = client.post(
        "/api/docs",
        json={
            "content": "---\ntitle: 腾讯 3R 测试报告\n---\n# 腾讯 3R 测试报告\n\n![chart](assets/chart.png)\n",
            "format": "markdown",
            "source_key": "report://tx-3r",
            "source_hint": "raw/reports/tx-3r.md",
            "assets": {"assets/chart.png": f"data:image/png;base64,{png_b64}"},
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    doc_id = d1["doc_id"]
    assert d1["title"] == "腾讯 3R 测试报告"
    assert d1["format"] == "markdown"
    assert d1["url_path"] == f"/d/{doc_id}"
    assert d1["raw_url"] == f"/d/{doc_id}/raw"

    # Idempotent update preserves doc_id
    r2 = client.post(
        "/api/docs",
        json={
            "content": "# 腾讯 3R 测试报告 v2\n更新内容。",
            "format": "markdown",
            "source_key": "report://tx-3r",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["doc_id"] == doc_id
    assert r2.json()["title"] == "腾讯 3R 测试报告 v2"

    # Fetch detail with include_content & raw html
    detail = client.get(f"/api/docs/{doc_id}", params={"include_content": "true"})
    assert detail.status_code == 200
    assert "更新内容" in detail.json()["markdown_content"]

    raw_html = client.get(f"/d/{doc_id}/raw")
    assert raw_html.status_code == 200
    assert "更新内容" in raw_html.text

    # Re-submit with asset and check asset serving
    client.post(
        "/api/docs",
        json={
            "content": "# 图表报告",
            "source_key": "report://tx-3r",
            "assets": {"chart.png": png_b64},
        },
    )
    asset_resp = client.get(f"/d/{doc_id}/assets/chart.png")
    assert asset_resp.status_code == 200
    assert asset_resp.content.startswith(b"\x89PNG")


def test_inbox_security_and_retention(tmp_path: Path, monkeypatch) -> None:
    client = _make_client(tmp_path, monkeypatch, retention=2)

    # Blocked extension / traversal -> 403
    bad_ext = client.post(
        "/api/docs",
        json={
            "content": "# Test",
            "assets": {"evil.exe": base64.b64encode(b"MZ").decode("ascii")},
        },
    )
    assert bad_ext.status_code == 403

    bad_path = client.post(
        "/api/docs",
        json={
            "content": "# Test",
            "assets": {"../escape.png": base64.b64encode(b"PNG").decode("ascii")},
        },
    )
    assert bad_path.status_code == 403

    # Pinned doc survives retention overflow
    d_pin = client.post("/api/docs", json={"content": "# Pinned", "title": "Pinned"}).json()
    client.patch(f"/api/docs/{d_pin['doc_id']}", json={"pinned": True})

    d_old = client.post("/api/docs", json={"content": "# Old", "title": "Old"}).json()
    d_mid = client.post("/api/docs", json={"content": "# Mid", "title": "Mid"}).json()
    d_new = client.post("/api/docs", json={"content": "# New", "title": "New"}).json()

    listed = client.get("/api/docs").json()["documents"]
    listed_ids = {d["doc_id"] for d in listed}
    assert d_pin["doc_id"] in listed_ids
    assert d_mid["doc_id"] in listed_ids
    assert d_new["doc_id"] in listed_ids
    assert d_old["doc_id"] not in listed_ids
