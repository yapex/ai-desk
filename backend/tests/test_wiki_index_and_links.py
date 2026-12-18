"""Tests for Wiki indexer, frontmatter tolerance, wikilink disambiguation, backlinks, asset proxy, and security."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.server import create_app


def _build_fixture_wiki(root: Path) -> Path:
    (root / "entities").mkdir(parents=True)
    (root / "concepts").mkdir(parents=True)
    (root / "raw" / "reports").mkdir(parents=True)
    (root / "_archive").mkdir(parents=True)
    (root / ".obsidian").mkdir(parents=True)
    (root / "assets").mkdir(parents=True)

    # Dummy PNG bytes
    (root / "assets" / "gm-chart.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    (root / ".obsidian" / "workspace.md").write_text("# ignored", encoding="utf-8")
    (root / "定时任务台账.md.bak-20261218-073206").write_text("# backup ignored", encoding="utf-8")
    (root / "bad.md.bak").write_text("# backup ignored", encoding="utf-8")

    (root / "index.md").write_text(
        """---
title: Fixture Index
created: 2026-08-24
updated: 2026-12-18
type: meta
tags: [methodology]
---
# Fixture Index

核心公司：[[腾讯控股]] 和 [安全边际说明](./concepts/安全边际.md)。

| 公司 | 别名链接 | 结论 |
|---|---|---|
| 腾讯 | [[entities/腾讯控股|腾讯(表格)]] | 观察 |
| 转义 | [[concepts/安全边际\\|安全边际(转义)]] | 合格 |

行内代码示例不应转换：``[[未转化示例]]``
```markdown
[[代码块内不转换]]
```
""",
        encoding="utf-8",
    )

    (root / "entities" / "腾讯控股.md").write_text(
        """---
title: 腾讯控股
created: 2026-08-30
updated: 2026-12-09
type: entity
tags: [company, hk-stock]
related_to: [安全边际]
sources: [raw/reports/腾讯控股-3R分析.md]
---
# 腾讯控股（0700.HK）

## ① 当前判定
参考 [[raw/reports/腾讯控股-3R分析|3R 报告]] 与 [[未建新页]]。

![[gm-chart.png|600]]
""",
        encoding="utf-8",
    )

    (root / "raw" / "reports" / "腾讯控股.md").write_text(
        """---
title: 腾讯控股原始快报
---
# 原始快报
同名但位于 raw 下，应被 entities/腾讯控股.md 优先匹配。
""",
        encoding="utf-8",
    )

    (root / "raw" / "reports" / "腾讯控股-3R分析.md").write_text(
        """---
title: 腾讯控股 3R 分析
---
# 腾讯控股 3R 分析
![毛利率图](../../assets/gm-chart.png)
回到 [[腾讯控股]]。
""",
        encoding="utf-8",
    )

    (root / "_archive" / "腾讯控股_归档_20261101.md").write_text(
        """---
title: 腾讯控股归档
---
# 归档快照
""",
        encoding="utf-8",
    )

    # Deliberately malformed YAML colon in frontmatter to verify fallback parser
    (root / "concepts" / "安全边际.md").write_text(
        """---
title: 安全边际: 折价原则
type: concept
tags: [moat, valuation]
related_to: [腾讯控股]
---
# 安全边际

一切估值皆以 [[腾讯控股#① 当前判定|腾讯当前判定]] 为样本，详见 [index](../index.md)。
""",
        encoding="utf-8",
    )
    return root


def _make_client(tmp_path: Path, wiki_root: Path, monkeypatch) -> TestClient:
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps(
            [
                {
                    "id": "fixture_wiki",
                    "name": "Fixture Wiki",
                    "root_path": str(wiki_root),
                    "entry_page": "index.md",
                    "schema_page": "index.md",
                }
            ]
        ),
    )
    settings = Settings(data_dir=data_dir)
    app = create_app(settings)
    return TestClient(app)


def test_tree_ignores_backups_and_hidden_dirs(tmp_path: Path, monkeypatch) -> None:
    wiki_root = _build_fixture_wiki(tmp_path / "wiki")
    client = _make_client(tmp_path, wiki_root, monkeypatch)

    resp = client.get("/api/wikis/fixture_wiki/tree")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total_pages"] == 6

    serialized = json.dumps(payload["tree"], ensure_ascii=False)
    assert ".obsidian" not in serialized
    assert ".bak" not in serialized

    # _archive directory should appear after entities and concepts
    top_dirs = [n["name"] for n in payload["tree"] if n["kind"] == "dir"]
    assert top_dirs.index("entities") < top_dirs.index("raw") < top_dirs.index("_archive")


def test_wikilink_disambiguation_tables_and_backlinks(tmp_path: Path, monkeypatch) -> None:
    wiki_root = _build_fixture_wiki(tmp_path / "wiki")
    client = _make_client(tmp_path, wiki_root, monkeypatch)

    # Disambiguation: [[腾讯控股]] resolves to entities/ over raw/ and _archive/
    res = client.get("/api/wikis/fixture_wiki/resolve", params={"target": "腾讯控股"})
    assert res.status_code == 200
    assert res.json()["resolved_path"] == "entities/腾讯控股.md"

    # Index page preprocessing: tables, code fences, inline backticks, relative .md links
    idx_resp = client.get("/api/wikis/fixture_wiki/page", params={"path": "index.md"})
    assert idx_resp.status_code == 200
    idx = idx_resp.json()
    pm = idx["processed_markdown"]

    assert "[腾讯(表格)](#wikilink/entities/%E8%85%BE%E8%AE%AF%E6%8E%A7%E8%82%A1.md)" in pm
    assert "[安全边际(转义)](#wikilink/concepts/%E5%AE%89%E5%85%A8%E8%BE%B9%E9%99%85.md)" in pm
    assert "[安全边际说明](#wikilink/concepts/%E5%AE%89%E5%85%A8%E8%BE%B9%E9%99%85.md)" in pm
    assert "``[[未转化示例]]``" in pm
    assert "[[代码块内不转换]]" in pm

    # Entity page: frontmatter dates serialized, embeds & backlinks populated
    ent_resp = client.get("/api/wikis/fixture_wiki/page", params={"path": "entities/腾讯控股.md"})
    assert ent_resp.status_code == 200
    ent = ent_resp.json()
    assert ent["created"] == "2026-08-30"
    assert ent["updated"] == "2026-12-09"
    assert "![gm-chart](/api/wikis/fixture_wiki/asset?path=assets/gm-chart.png)" in ent["processed_markdown"]
    assert "[未建新页](#wikilink-missing/" in ent["processed_markdown"]

    backlink_sources = {b["source_path"] for b in ent["backlinks"]}
    assert "index.md" in backlink_sources
    assert "concepts/安全边际.md" in backlink_sources
    assert "raw/reports/腾讯控股-3R分析.md" in backlink_sources

    # Malformed frontmatter colon fallback works
    c_resp = client.get("/api/wikis/fixture_wiki/page", params={"path": "concepts/安全边际.md"})
    assert c_resp.status_code == 200
    assert c_resp.json()["title"] == "安全边际: 折价原则"


def test_relative_image_asset_and_security_guards(tmp_path: Path, monkeypatch) -> None:
    wiki_root = _build_fixture_wiki(tmp_path / "wiki")
    client = _make_client(tmp_path, wiki_root, monkeypatch)

    rep = client.get("/api/wikis/fixture_wiki/page", params={"path": "raw/reports/腾讯控股-3R分析.md"})
    assert rep.status_code == 200
    assert "![毛利率图](/api/wikis/fixture_wiki/asset?path=assets/gm-chart.png)" in rep.json()["processed_markdown"]

    asset_ok = client.get("/api/wikis/fixture_wiki/asset", params={"path": "assets/gm-chart.png"})
    assert asset_ok.status_code == 200
    assert asset_ok.content.startswith(b"\x89PNG")

    # Traversal and disallowed extensions blocked with 403
    assert client.get("/api/wikis/fixture_wiki/page", params={"path": "../etc/passwd"}).status_code == 403
    assert client.get("/api/wikis/fixture_wiki/asset", params={"path": "../secret.png"}).status_code == 403
    assert client.get("/api/wikis/fixture_wiki/asset", params={"path": "entities/腾讯控股.md"}).status_code == 403
