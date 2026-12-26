"""Tests for native wiki activity dashboard (today + deduped 14-day recent items)."""

from __future__ import annotations

import datetime as dt
import os
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.server import create_app
from ai_desk.wiki_activity import collect_wiki_activity
from ai_desk.wiki_index import WikiIndexManager


def _git(repo: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Tester",
        "GIT_AUTHOR_EMAIL": "tester@local",
        "GIT_COMMITTER_NAME": "Tester",
        "GIT_COMMITTER_EMAIL": "tester@local",
    }
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env)


def _git_commit_dated(repo: Path, date_iso: str, message: str) -> None:
    ts = f"{date_iso}T12:00:00+08:00"
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Tester",
        "GIT_AUTHOR_EMAIL": "tester@local",
        "GIT_COMMITTER_NAME": "Tester",
        "GIT_COMMITTER_EMAIL": "tester@local",
        "GIT_AUTHOR_DATE": ts,
        "GIT_COMMITTER_DATE": ts,
    }
    _git(repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", message],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def _make_snapshot(wiki_id: str, root: Path, log_page: str = "log.md", entry_page: str = "index.md"):
    mgr = WikiIndexManager()
    return mgr.get_snapshot(
        {
            "id": wiki_id,
            "root_path": str(root),
            "include_top": [],
            "log_page": log_page,
            "entry_page": entry_page,
        },
        force=True,
    )


def test_structured_log_window_dedupe_and_filters(tmp_path: Path) -> None:
    root = tmp_path / "yapex_ob"
    (root / "entities").mkdir(parents=True)
    (root / "research").mkdir(parents=True)
    (root / "raw" / "ideas").mkdir(parents=True)
    (root / "raw" / "reports" / "_archive").mkdir(parents=True)
    (root / "assets").mkdir(parents=True)

    (root / "index.md").write_text("# Index\n", encoding="utf-8")
    (root / "SCHEMA.md").write_text("# Schema\n", encoding="utf-8")
    (root / "定时任务台账.md").write_text("# Cron Ledger\n", encoding="utf-8")
    (root / "entities" / "腾讯控股.md").write_text("---\ntitle: 腾讯控股\nupdated: 2026-12-26\n---\n# 腾讯控股\n", encoding="utf-8")
    (root / "research" / "携程结构.md").write_text("---\ntitle: 携程结构\nupdated: 2026-12-19\n---\n# 携程结构\n", encoding="utf-8")
    (root / "raw" / "ideas" / "泡泡玛特笔记.md").write_text("---\ntitle: 泡泡玛特笔记\nupdated: 2026-12-25\n---\n# 泡泡玛特笔记\n", encoding="utf-8")
    (root / "raw" / "ideas" / "边界日文章.md").write_text("---\ntitle: 边界日文章\nupdated: 2026-12-12\n---\n# 边界日文章\n", encoding="utf-8")
    (root / "raw" / "ideas" / "超窗旧文.md").write_text("---\ntitle: 超窗旧文\nupdated: 2026-12-10\n---\n# 超窗旧文\n", encoding="utf-8")
    (root / "raw" / "ideas" / "纯元数据修复.md").write_text("---\ntitle: 纯元数据修复\nupdated: 2026-12-26\n---\n# 纯元数据修复\n", encoding="utf-8")
    (root / "raw" / "reports" / "_archive" / "旧归档.md").write_text("# archived\n", encoding="utf-8")
    (root / "assets" / "chart.png").write_bytes(b"png")

    (root / "log.md").write_text(
        "\n".join(
            [
                "## [2026-12-10] create | idea: 超窗旧文",
                "- /Users/yapex/workspace/yapex_ob/raw/ideas/超窗旧文.md",
                "## [2026-12-12] create | idea: 边界日文章",
                "- /Users/Shared/workspace/yapex_ob/raw/ideas/边界日文章.md",
                "## [2026-12-13] create | research: 携程结构",
                "- /data/wikis/yapex_ob/research/携程结构.md",
                "## [2026-12-19] update | research: 携程结构",
                "- /Users/yapex/workspace/yapex_ob/research/携程结构.md",
                "## [2026-12-20] create | idea: 已删除文章",
                "- /Users/yapex/workspace/yapex_ob/raw/ideas/已删除文章.md",
                "## [2026-12-24] update | entity: 腾讯控股",
                "- /Users/yapex/workspace/yapex_ob/entities/腾讯控股.md",
                "## [2026-12-25] page | 泡泡玛特笔记",
                "- 变更：`raw/ideas/泡泡玛特笔记.md`",
                "## [2026-12-25] archive | report: 旧归档",
                "- /Users/yapex/workspace/yapex_ob/raw/reports/_archive/旧归档.md",
                "## [2026-12-26] update | entity: 腾讯控股",
                "- /Users/yapex/workspace/yapex_ob/entities/腾讯控股.md",
                "## [2026-12-26] update | frontmatter: raw/ideas/纯元数据修复.md",
                "- /Users/yapex/workspace/yapex_ob/raw/ideas/纯元数据修复.md",
                "## [2026-12-26] asset | chart.png",
                "- /Users/yapex/workspace/yapex_ob/assets/chart.png",
                "## [2026-12-26] update | meta: 定时任务台账",
                "- /Users/yapex/workspace/yapex_ob/定时任务台账.md",
                "## [2026-12-26] update | meta: index",
                "- /Users/yapex/workspace/yapex_ob/index.md",
                "## [2026-12-26] tidy | vault",
                "- /Users/yapex/workspace/yapex_ob/SCHEMA.md",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    snap = _make_snapshot("yapex_ob", root)
    res = collect_wiki_activity(snap, log_page="log.md", entry_page="index.md", today=dt.date(2026, 12, 26), days=14)

    assert res["today"] == "2026-12-26"
    assert res["window_days"] == 14
    assert res["window_start"] == "2026-12-12"
    assert res["window_end"] == "2026-12-25"
    assert "log" in res["sources_used"]

    today_paths = [x["rel_path"] for x in res["today_items"]]
    recent_paths = [x["rel_path"] for x in res["recent_items"]]

    assert today_paths == ["entities/腾讯控股.md"]
    assert res["today_total"] == 1
    assert set(today_paths).isdisjoint(set(recent_paths))

    assert "entities/腾讯控股.md" not in recent_paths
    assert "raw/ideas/超窗旧文.md" not in recent_paths
    assert "raw/ideas/已删除文章.md" not in recent_paths
    assert "raw/ideas/纯元数据修复.md" not in recent_paths
    assert "raw/reports/_archive/旧归档.md" not in recent_paths
    assert "定时任务台账.md" not in recent_paths
    assert "index.md" not in recent_paths
    assert "SCHEMA.md" not in recent_paths

    assert recent_paths == [
        "raw/ideas/泡泡玛特笔记.md",
        "research/携程结构.md",
        "raw/ideas/边界日文章.md",
    ]
    assert res["recent_total"] == 3

    by_path = {x["rel_path"]: x for x in res["recent_items"]}
    assert by_path["research/携程结构.md"]["date"] == "2026-12-19"
    assert by_path["research/携程结构.md"]["action"] == "update"
    assert by_path["raw/ideas/泡泡玛特笔记.md"]["action"] == "create"
    assert res["today_duplicates"] == []


def test_today_duplicate_detection_body_hash_and_wechat_url(tmp_path: Path) -> None:
    root = tmp_path / "yapex_ob"
    (root / "raw" / "ideas").mkdir(parents=True)
    (root / "raw" / "mp").mkdir(parents=True)
    (root / "index.md").write_text("# Index\n", encoding="utf-8")

    repeated_body = "这是一段用于测试去空白正文完全重复判定的长文本内容。" * 10
    (root / "raw" / "ideas" / "原稿A.md").write_text(
        f"---\ntitle: 原稿A\n---\n\n{repeated_body}\n",
        encoding="utf-8",
    )
    (root / "raw" / "ideas" / "副本B.md").write_text(
        f"---\ntitle: 副本B\ntags: [review]\n---\n\n  {repeated_body.replace('。', '。\n')}  \n",
        encoding="utf-8",
    )

    (root / "raw" / "mp" / "旧微信文章.md").write_text(
        "---\ntitle: 旧微信文章\n---\n来源：https://mp.weixin.qq.com/s/AbCdEf123456\n内容甲乙丙丁。\n",
        encoding="utf-8",
    )
    (root / "raw" / "mp" / "今日重复微信.md").write_text(
        "---\ntitle: 今日重复微信\n---\n转载：https://mp.weixin.qq.com/s/AbCdEf123456\n完全不同的转述内容。\n",
        encoding="utf-8",
    )

    (root / "log.md").write_text(
        "\n".join(
            [
                "## [2026-12-20] create | idea: 原稿A",
                "- 变更：`raw/ideas/原稿A.md`",
                "## [2026-12-21] mp | 旧微信文章",
                "- 变更：`raw/mp/旧微信文章.md`",
                "## [2026-12-26] create | idea: 副本B",
                "- 变更：`raw/ideas/副本B.md`",
                "## [2026-12-26] mp | 今日重复微信",
                "- 变更：`raw/mp/今日重复微信.md`",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    snap = _make_snapshot("yapex_ob", root)
    res = collect_wiki_activity(snap, today=dt.date(2026, 12, 26), days=14)

    dups = res["today_duplicates"]
    assert len(dups) == 2
    by_rel = {d["rel_path"]: d for d in dups}
    assert by_rel["raw/ideas/副本B.md"]["kind"] == "body_identical"
    assert by_rel["raw/ideas/副本B.md"]["matches"] == ["raw/ideas/原稿A.md"]
    assert by_rel["raw/mp/今日重复微信.md"]["kind"] == "wechat_url"
    assert by_rel["raw/mp/今日重复微信.md"]["matches"] == ["raw/mp/旧微信文章.md"]


def test_freeform_buffett_log_skips_sources_and_merges_git(tmp_path: Path) -> None:
    root = tmp_path / "warren_buffett_wiki"
    (root / "wiki" / "research").mkdir(parents=True)
    (root / "wiki" / "companies").mkdir(parents=True)

    (root / "index.md").write_text("# Buffett Index\n", encoding="utf-8")
    (root / "wiki" / "research" / "index.md").write_text("# Research Index\n", encoding="utf-8")
    (root / "wiki" / "research" / "老引用研究.md").write_text("# 老引用研究\n", encoding="utf-8")
    (root / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")

    _git(root, "init", "-b", "main")
    _git_commit_dated(root, "2026-11-01", "init base")

    # Add a 2026-12-21 research note with commit, and mention an old page under ### 来源
    (root / "wiki" / "research" / "苹果投资复盘.md").write_text(
        "---\ntitle: 苹果投资复盘\n---\n# 苹果投资复盘\n",
        encoding="utf-8",
    )
    (root / "wiki" / "research" / "index.md").write_text("# Research Index\n- 苹果投资复盘\n", encoding="utf-8")
    (root / "wiki" / "companies" / "苹果.md").write_text("# 苹果\n", encoding="utf-8")
    (root / "wiki" / "log.md").write_text(
        "\n".join(
            [
                "# Log",
                "",
                "## 2026-12-21",
                "**操作**: query",
                "### 完成的工作",
                "- 新建研究笔记 `wiki/research/苹果投资复盘.md`",
                "### 来源",
                "- 参考 `wiki/research/老引用研究.md` 与 [[苹果]]",
                "",
                "## 2026-12-22",
                "### 完成的工作: 写入 `wiki/research/方法论借鉴.md`",
                "### 来源: `wiki/research/老引用研究.md`, [[wiki/companies/苹果]]",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    _git_commit_dated(root, "2026-12-22", "feat: 苹果研究")

    # Commit a maintenance frontmatter change on old doc — must be skipped
    (root / "wiki" / "research" / "老引用研究.md").write_text(
        "---\ncreated: 2026-11-01\n---\n# 老引用研究\n",
        encoding="utf-8",
    )
    _git_commit_dated(root, "2026-12-25", "chore(fm): backfill created")

    # Add 方法论借鉴.md and an uncommitted draft today
    (root / "wiki" / "research" / "方法论借鉴.md").write_text(
        "---\ntitle: 方法论借鉴\n---\n# 方法论借鉴\n",
        encoding="utf-8",
    )
    _git_commit_dated(root, "2026-12-22", "feat: add 方法论借鉴")

    (root / "wiki" / "research" / "今日草稿.md").write_text(
        "---\ntitle: 今日草稿\nupdated: 2026-12-26\n---\n# 今日草稿\n",
        encoding="utf-8",
    )

    snap = _make_snapshot("warren_buffett_wiki", root, log_page="wiki/log.md", entry_page="index.md")
    res = collect_wiki_activity(
        snap,
        log_page="wiki/log.md",
        entry_page="index.md",
        today=dt.date(2026, 12, 26),
        days=14,
    )

    assert "log" in res["sources_used"]
    assert "git" in res["sources_used"]

    today_paths = [x["rel_path"] for x in res["today_items"]]
    recent_paths = [x["rel_path"] for x in res["recent_items"]]

    assert today_paths == ["wiki/research/今日草稿.md"]
    assert "wiki/research/index.md" not in recent_paths
    assert "wiki/research/老引用研究.md" not in recent_paths
    assert "wiki/research/方法论借鉴.md" in recent_paths
    assert "wiki/research/苹果投资复盘.md" in recent_paths
    assert "wiki/companies/苹果.md" in recent_paths


def test_activity_api_and_is_entry_page_flag(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "demo_wiki"
    (root / "notes").mkdir(parents=True)
    (root / "index.md").write_text("# Demo Index\n", encoding="utf-8")
    (root / "notes" / "alpha.md").write_text("---\ntitle: Alpha\nupdated: 2026-12-26\n---\n# Alpha\n", encoding="utf-8")
    today_str = dt.date.today().isoformat()
    (root / "log.md").write_text(
        f"## [{today_str}] create | note: Alpha\n- 变更：`notes/alpha.md`\n",
        encoding="utf-8",
    )

    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        f'[{{"id":"demo","name":"Demo","root_path":"{root}","entry_page":"index.md","log_page":"log.md"}}]',
    )
    data_dir = tmp_path / "state"
    client = TestClient(create_app(Settings(data_dir=data_dir)))

    idx_resp = client.get("/api/wikis/demo/page", params={"path": "index.md"})
    assert idx_resp.status_code == 200
    assert idx_resp.json()["is_entry_page"] is True

    note_resp = client.get("/api/wikis/demo/page", params={"path": "notes/alpha.md"})
    assert note_resp.status_code == 200
    assert note_resp.json()["is_entry_page"] is False

    act_resp = client.get("/api/wikis/demo/activity", params={"days": 14})
    assert act_resp.status_code == 200
    body = act_resp.json()
    for key in (
        "today",
        "window_days",
        "window_start",
        "window_end",
        "today_total",
        "recent_total",
        "today_items",
        "recent_items",
        "today_duplicates",
        "sources_used",
    ):
        assert key in body
    assert body["today"] == today_str
    assert body["window_days"] == 14
    assert body["today_total"] == 1
    assert body["today_items"][0]["rel_path"] == "notes/alpha.md"
    assert body["recent_total"] == 0
