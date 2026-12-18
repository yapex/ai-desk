"""Read-only smoke verification against real local yapex_ob and warren_buffett_wiki if present."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.server import create_app

YAPEX_OB = Path.home() / "workspace" / "yapex_ob"
BUFFETT_WIKI = Path.home() / "workspace" / "warren_buffett_wiki"


def _git_status(repo: Path) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout


@pytest.mark.skipif(
    not (YAPEX_OB.is_dir() and BUFFETT_WIKI.is_dir()),
    reason="Local yapex_ob / warren_buffett_wiki directories not present",
)
def test_real_wikis_readonly_smoke(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("WIKI_DESK_WIKIS_JSON", raising=False)
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))

    yapex_before = _git_status(YAPEX_OB)
    buffett_before = _git_status(BUFFETT_WIKI)

    client = TestClient(create_app(Settings(data_dir=data_dir)))

    wikis_resp = client.get("/api/wikis")
    assert wikis_resp.status_code == 200
    wiki_ids = {w["id"] for w in wikis_resp.json()["wikis"]}
    assert "yapex_ob" in wiki_ids
    assert "warren_buffett_wiki" in wiki_ids

    # Tree ignores *.bak*
    tree_y = client.get("/api/wikis/yapex_ob/tree").json()
    assert tree_y["total_pages"] > 0
    assert ".bak-" not in repr(tree_y["tree"])

    # Read Tencent entity page + backlinks
    tx_page = client.get("/api/wikis/yapex_ob/page", params={"path": "entities/腾讯控股.md"})
    assert tx_page.status_code == 200
    tx = tx_page.json()
    assert tx["title"] == "腾讯控股"
    assert len(tx["backlinks"]) > 0

    # Read report with relative ../../../assets/*.png and serve asset
    rep_page = client.get(
        "/api/wikis/yapex_ob/page",
        params={"path": "raw/reports/腾讯控股/腾讯控股-3R分析.md"},
    )
    assert rep_page.status_code == 200
    assert "/api/wikis/yapex_ob/asset?path=assets/tencent-3r-2026q3-gm.png" in rep_page.json()["processed_markdown"]

    img_resp = client.get(
        "/api/wikis/yapex_ob/asset",
        params={"path": "assets/tencent-3r-2026q3-gm.png"},
    )
    assert img_resp.status_code == 200
    assert len(img_resp.content) > 1000

    # Buffett wiki page with related_to & relative .md link on index.md
    b_idx = client.get("/api/wikis/warren_buffett_wiki/page", params={"path": "index.md"})
    assert b_idx.status_code == 200
    assert "#wikilink/" in b_idx.json()["processed_markdown"]

    b_con = client.get(
        "/api/wikis/warren_buffett_wiki/page",
        params={"path": "wiki/concepts/创始人因素.md"},
    )
    assert b_con.status_code == 200
    assert len(b_con.json()["related_to"]) > 0

    # Search using zg (or lexical) returns hits
    sr = client.get("/api/wikis/yapex_ob/search", params={"q": "腾讯 资本开支"})
    assert sr.status_code == 200
    assert (len(sr.json()["page_hits"]) + len(sr.json()["content_hits"])) > 0

    # Assert zero mutation on both real wikis
    assert _git_status(YAPEX_OB) == yapex_before
    assert _git_status(BUFFETT_WIKI) == buffett_before
