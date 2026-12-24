"""Tests for native LLM Wiki engine, `ai-desk wiki` CLI, Playground bootstrap, and native writeback."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings, default_wiki_profiles
from ai_desk.db import DeskStore
from ai_desk.server import create_app
from ai_desk.wiki_engine import (
    ensure_playground_wiki,
    init_llm_wiki,
    run_wiki_cli,
    save_wiki_asset,
    write_wiki_idea,
    write_wiki_page,
    write_wiki_report,
)
from ai_desk.writeback import apply_writeback, detect_wiki_adapter, revert_writeback_run


def test_wiki_engine_init_page_report_archive_idea_and_asset(tmp_path: Path) -> None:
    vault = tmp_path / "my_wiki"
    init_res = init_llm_wiki(vault, title="Test Wiki", init_git=True, today_iso="2026-12-24")
    assert init_res["git_initialized"] is True
    assert (vault / "index.md").is_file()
    assert (vault / "SCHEMA.md").is_file()
    assert (vault / "log.md").is_file()
    assert (vault / "entities").is_dir()

    # Live page creation updates index.md and log.md idempotently
    t1 = write_wiki_page(
        vault,
        page_type="entity",
        name="腾讯控股",
        markdown="# 腾讯控股\n社交与游戏核心护城河。\n",
        tags=["company", "hk"],
        sources=["2026Q3财报"],
        summary="中国互联网核心平台",
        today_iso="2026-12-24",
    )
    assert "entities/腾讯控股.md" in t1
    assert "index.md" in t1
    assert "log.md" in t1
    idx_txt = (vault / "index.md").read_text(encoding="utf-8")
    assert "[[腾讯控股]]" in idx_txt

    # Updating the same page does not duplicate index.md entry
    write_wiki_page(
        vault,
        page_type="entity",
        name="腾讯控股",
        markdown="新增回购进展跟踪。\n",
        tags=["company"],
        sources=["公告"],
        today_iso="2026-12-25",
    )
    assert (vault / "index.md").read_text(encoding="utf-8").count("腾讯控股") == 1

    # Fixed-name report rotates prior version into _archive/
    r1 = write_wiki_report(
        vault,
        company="腾讯控股",
        title="3R分析",
        fixed_name="3R分析",
        markdown="第一版 3R 分析。\n",
        tags=["3r"],
        sources=["bundle-v1"],
        today_iso="2026-12-20",
    )
    assert r1[0] == "raw/reports/腾讯控股/腾讯控股-3R分析.md"

    r2 = write_wiki_report(
        vault,
        company="腾讯控股",
        title="3R分析",
        fixed_name="3R分析",
        markdown="第二版 3R 分析。\n",
        tags=["3r"],
        sources=["bundle-v2"],
        today_iso="2026-12-24",
    )
    assert "raw/reports/腾讯控股/腾讯控股-3R分析.md" in r2
    assert "raw/reports/腾讯控股/_archive/腾讯控股-3R分析_归档_20261224.md" in r2
    assert "第二版" in (vault / "raw/reports/腾讯控股/腾讯控股-3R分析.md").read_text(encoding="utf-8")
    assert "第一版" in (vault / "raw/reports/腾讯控股/_archive/腾讯控股-3R分析_归档_20261224.md").read_text(encoding="utf-8")

    # Dated report
    rd = write_wiki_report(
        vault,
        company="腾讯控股",
        title="2026Q3财报拆解",
        markdown="单季毛利率提升。\n",
        today_iso="2026-12-24",
    )
    assert rd[0] == "raw/reports/腾讯控股/腾讯控股-2026Q3财报拆解-20261224.md"

    # Idea and asset
    idea_t = write_wiki_idea(vault, title="定价权思考", category="对话产出", markdown="提价不丢量。\n", today_iso="2026-12-24")
    assert idea_t[0] == "raw/ideas/对话产出/定价权思考.md"
    asset_rel = save_wiki_asset(vault, content=b"<html><body>chart</body></html>", name="rev-chart", ext=".html", company="腾讯控股")
    assert asset_rel.startswith("assets/") and asset_rel.endswith(".html")
    assert (vault / asset_rel).is_file()


def test_wiki_cli_and_playground_auto_init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    wikis_root = tmp_path / "empty_wikis"
    wikis_root.mkdir()
    monkeypatch.delenv("AI_DESK_WIKIS_JSON", raising=False)
    monkeypatch.delenv("WIKI_DESK_WIKIS_JSON", raising=False)
    monkeypatch.setenv("AI_DESK_WIKIS_ROOT", str(wikis_root))
    monkeypatch.setenv("AI_DESK_AUTO_INIT_PLAYGROUND", "1")

    profiles = default_wiki_profiles()
    assert len(profiles) == 1
    assert profiles[0]["id"] == "workspace"
    ws = Path(profiles[0]["root_path"])
    assert (ws / "index.md").is_file()

    # Subsequent call is a no-op
    assert ensure_playground_wiki(wikis_root) is None

    # CLI lint works cleanly on initialized wiki
    rc = run_wiki_cli(["lint", str(ws), "--json"])
    assert rc == 0
    lint_data = json.loads(capsys.readouterr().out)
    assert "counts" in lint_data


@pytest.mark.asyncio
async def test_native_wiki_writeback_without_external_ob_wiki_and_revert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_desk.wiki_index import WikiIndexManager

    monkeypatch.setenv("AI_DESK_LEGACY_OB_WIKI", "0")
    vault = tmp_path / "yapex_ob"
    init_llm_wiki(vault, title="Native Vault", init_git=True)
    # Even if AGENTS.md mentions ob-wiki, disabling legacy_ob_wiki forces native_wiki
    (vault / "AGENTS.md").write_text("ob-wiki/scripts/wiki.py\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(vault), "add", "AGENTS.md"], check=True)
    subprocess.run(["git", "-C", str(vault), "commit", "-m", "add agents"], check=True, capture_output=True)

    cfg = Settings(
        data_dir=tmp_path / "state",
        ob_wiki_scripts_dir=tmp_path / "nonexistent-ob-wiki",
        legacy_ob_wiki_enabled=False,
    )
    store = DeskStore(cfg)
    wiki = store.upsert_wiki(wiki_id="yapex_ob", name="Native OB", root_path=str(vault))
    assert detect_wiki_adapter(cfg, wiki) == "native_wiki"

    idx_mgr = WikiIndexManager()
    run = await apply_writeback(
        cfg,
        store,
        idx_mgr,
        wiki_id="yapex_ob",
        intent="new_topic",
        title="现金流护城河",
        page_type="concept",
        tags=["methodology"],
        sources=["session:1"],
        markdown="自由现金流是企业可支配利润的核心标尺。\n",
    )
    assert run["status"] == "committed"
    assert "concepts/现金流护城河.md" in run["target_paths"]
    assert (vault / "concepts/现金流护城河.md").is_file()

    # Git revert restores clean state
    rev = await revert_writeback_run(cfg, store, idx_mgr, run_id=run["id"])
    assert rev["status"] == "reverted"
    assert not (vault / "concepts/现金流护城河.md").exists()


def test_native_wiki_inbox_single_doc_and_mp_ingest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_LEGACY_OB_WIKI", "0")
    vault = tmp_path / "workspace"
    init_llm_wiki(vault, title="Playground", init_git=True)
    wikis_json = json.dumps(
        [
            {
                "id": "workspace",
                "name": "Playground",
                "root_path": str(vault),
                "entry_page": "index.md",
                "schema_page": "SCHEMA.md",
                "agents_page": "",
                "log_page": "log.md",
            }
        ],
        ensure_ascii=False,
    )
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", wikis_json)
    cfg = Settings(
        data_dir=tmp_path / "state",
        ob_wiki_scripts_dir=tmp_path / "missing-ob-wiki",
        legacy_ob_wiki_enabled=False,
    )
    client = TestClient(create_app(cfg))

    doc = client.post(
        "/api/docs",
        json={
            "title": "现金流笔记草稿",
            "format": "markdown",
            "content": "# 现金流笔记草稿\n\n自由现金流优于表观利润。",
        },
    ).json()
    ov = {"category": "对话产出", "title": "现金流问答沉淀"}
    plan = client.post(
        f"/api/docs/{doc['doc_id']}/ingest/plan",
        json={"wiki_id": "workspace", "overrides": ov},
    ).json()
    assert plan["adapter"] == "native_wiki"
    assert plan["to_write"][0]["target_rel_path"] == "raw/ideas/对话产出/现金流问答沉淀.md"

    executed = client.post(
        f"/api/docs/{doc['doc_id']}/ingest/execute",
        json={"wiki_id": "workspace", "overrides": ov},
    ).json()
    assert executed["run"]["status"] == "committed"
    assert executed["run"]["lint_report"]["regressed"] is False
    assert (vault / "raw/ideas/对话产出/现金流问答沉淀.md").is_file()

    mp_doc = client.post(
        "/api/docs",
        json={
            "title": "好生意十问",
            "format": "markdown",
            "content": "# 好生意十问\n\n来源：https://mp.weixin.qq.com/s/example123\n\n正文。",
        },
    ).json()
    from datetime import date

    expected_mp_rel = f"raw/mp/{date.today().strftime('%Y%m%d')}_好生意十问.md"
    mp_plan = client.post(f"/api/docs/{mp_doc['doc_id']}/ingest/plan", json={"wiki_id": "workspace"}).json()
    assert mp_plan["to_write"][0]["target_rel_path"] == expected_mp_rel

    mp_exec = client.post(
        f"/api/docs/{mp_doc['doc_id']}/ingest/execute",
        json={"wiki_id": "workspace"},
    ).json()
    assert mp_exec["run"]["status"] == "committed"
    assert mp_exec["run"]["lint_report"]["regressed"] is False
    assert (vault / expected_mp_rel).is_file()


def test_builtin_llm_wiki_skill_survives_external_invest_skills_mount(tmp_path: Path) -> None:
    from ai_desk.config import list_available_invest_skills
    from ai_desk.pi_invest_agent import build_pi_command

    ext_skills = tmp_path / "ext_invest_skills"
    (ext_skills / "data-pipeline").mkdir(parents=True)
    (ext_skills / "data-pipeline" / "SKILL.md").write_text("---\nname: data-pipeline\n---\n", encoding="utf-8")

    builtin_skills = tmp_path / "builtin_skills"
    (builtin_skills / "llm-wiki").mkdir(parents=True)
    (builtin_skills / "llm-wiki" / "SKILL.md").write_text("---\nname: llm-wiki\n---\n", encoding="utf-8")

    listed = list_available_invest_skills(ext_skills, extra_dirs=[builtin_skills])
    assert any(item["id"] == "llm-wiki" for item in listed)

    cfg = Settings(
        data_dir=tmp_path / "state",
        invest_skills_dir=ext_skills,
        builtin_skills_dir=builtin_skills,
        pi_bin="/usr/local/bin/pi",
    )
    cmd = build_pi_command(
        cfg,
        session_id="sess-test",
        provider="deepseek",
        model="deepseek-chat",
        skills=("data-pipeline", "llm-wiki"),
        prompt="hello",
    )
    assert str(ext_skills / "data-pipeline") in cmd
    assert str(builtin_skills / "llm-wiki") in cmd
