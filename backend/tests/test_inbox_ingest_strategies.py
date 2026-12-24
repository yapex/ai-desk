"""Tests for simplified Inbox ingest planning, extensible strategies, and atomic multi-file execution."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.server import create_app

SCRIPTS_DIR = Path(
    os.environ.get("AI_DESK_OB_WIKI_SCRIPTS_DIR")
    or (Path.home() / "workspace" / "yapex-skills" / "ob-wiki" / "scripts")
)


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init")
    _git(repo, "config", "user.name", "Wiki Desk Test")
    _git(repo, "config", "user.email", "test@ai-desk.local")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init ob test repo")


def _build_base_ob_repo(root: Path) -> Path:
    (root / "entities").mkdir(parents=True, exist_ok=True)
    (root / "concepts").mkdir(parents=True, exist_ok=True)
    (root / "industries").mkdir(parents=True, exist_ok=True)
    (root / "research").mkdir(parents=True, exist_ok=True)
    (root / "raw" / "ideas" / "精读").mkdir(parents=True, exist_ok=True)
    (root / "raw" / "公众号文章").mkdir(parents=True, exist_ok=True)
    (root / "raw" / "reports").mkdir(parents=True, exist_ok=True)

    (root / "AGENTS.md").write_text(
        "# AGENTS.md\n走 `~/workspace/yapex-skills/ob-wiki/scripts/wiki.py` 写入。\n",
        encoding="utf-8",
    )
    (root / "SCHEMA.md").write_text("# Wiki Schema\n测试规范。\n", encoding="utf-8")
    (root / "log.md").write_text("# Log\n", encoding="utf-8")
    (root / "index.md").write_text(
        "---\ntitle: Index\ncreated: 2026-08-24\nupdated: 2026-12-04\ntype: meta\ntags: [methodology]\nsources: []\n---\n\n"
        "# Index\n\n## Entities\n\n## Concepts\n- [[自由现金流]]\n- [[好公司的样子]]\n\n## Industries\n\n## Research\n",
        encoding="utf-8",
    )
    (root / "concepts" / "自由现金流.md").write_text(
        "---\ntitle: 自由现金流\ncreated: 2026-01-01\nupdated: 2026-01-01\ntype: concept\ntags: [fcf]\nsources: []\n---\n\n# 自由现金流\n\n参见 [[好公司的样子]]。\n",
        encoding="utf-8",
    )
    (root / "concepts" / "好公司的样子.md").write_text(
        "---\ntitle: 好公司的样子\ncreated: 2026-01-01\nupdated: 2026-01-01\ntype: concept\ntags: [methodology]\nsources: []\n---\n\n# 好公司的样子\n\n参见 [[自由现金流]]。\n",
        encoding="utf-8",
    )
    return root


def _make_client(
    tmp_path: Path,
    monkeypatch,
    *,
    ob_repo: Path,
    gd_archive_dir: Path | None = None,
    ir_materials_dir: Path | None = None,
) -> TestClient:
    if not (SCRIPTS_DIR / "wiki.py").is_file():
        pytest.skip("optional legacy ob-wiki CLI not installed")
    data_dir = tmp_path / "state"
    arch_dir = gd_archive_dir or (tmp_path / "gd_archive")
    ir_dir = ir_materials_dir or (tmp_path / "ir_materials")
    arch_dir.mkdir(parents=True, exist_ok=True)
    ir_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_GEMINI_DOCK_ARCHIVE_DIR", str(arch_dir))
    monkeypatch.setenv("WIKI_DESK_IR_MATERIALS_DIR", str(ir_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps(
            [
                {
                    "id": "yapex_ob",
                    "name": "投研与认知库 (yapex_ob)",
                    "root_path": str(ob_repo),
                    "entry_page": "index.md",
                    "schema_page": "SCHEMA.md",
                    "agents_page": "AGENTS.md",
                    "log_page": "log.md",
                }
            ],
            ensure_ascii=False,
        ),
    )
    cfg = Settings(
        data_dir=data_dir,
        ob_wiki_scripts_dir=SCRIPTS_DIR,
        ir_materials_dir=ir_dir,
        writeback_trigger_hooks=False,
    )
    app = create_app(cfg)
    return TestClient(app)


def _write_workup_files(
    *,
    reports_dir: Path,
    symbol: str,
    company_name: str,
    period: str,
    version_tag: str = "v1",
) -> dict[str, Path]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    summary_p = reports_dir / f"00_summary_{symbol}_{period}.md"
    r3_p = reports_dir / f"01_3r_{symbol}_{period}.md"
    risk_p = reports_dir / f"02_risk_scan_{symbol}_{period}.md"
    td_p = reports_dir / f"03_teardown_{symbol}_{period}.md"

    summary_p.write_text(f"# {symbol}（{period}）三环投资分析总览\n\n仅导航总览。\n", encoding="utf-8")
    r3_p.write_text(
        f"# {company_name}（{symbol}）3R 分析 ({version_tag})\n\n"
        f"**摘要定级**：**买入池候选**——商业模式高壁垒 ({version_tag})。理想买入区间 **100–120 元**。\n\n"
        f"## 1. Right Business\n正文内容 {version_tag}。\n",
        encoding="utf-8",
    )
    risk_p.write_text(
        f"# 财报排雷报告 · {company_name}（{symbol}）({version_tag})\n\n"
        f"## 结论\n\n**综合判定：🟢 低风险 — 财务真实可靠 ({version_tag})**\n\n"
        f"## 一、硬伤红灯\n通过 {version_tag}。\n",
        encoding="utf-8",
    )
    td_p.write_text(
        f"# {company_name}（{symbol}）{period} 财报拆解 ({version_tag})\n\n"
        f"## 核心结论\n\n**综合研判：{company_name} {period} 核心指标稳健 ({version_tag})。**\n\n"
        f"## 一、利润与现金流\n正文 {version_tag}。\n",
        encoding="utf-8",
    )
    return {
        "summary": summary_p,
        "3r": r3_p,
        "risk-scan": risk_p,
        "teardown": td_p,
    }


def test_invest_workup_plan_and_execute_brand_new_company(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_new")
    _init_git_repo(ob_repo)

    ir_dir = tmp_path / "ir_materials"
    (ir_dir / "usSPGI").mkdir(parents=True)

    run_id = "SPGI_2026Q3__20261216-222449"
    case_dir = tmp_path / "gd_sandbox" / "inbox" / "companies" / "SPGI_2026Q3"
    (case_dir / "materials" / "transcripts").mkdir(parents=True)
    (case_dir / "materials" / "SPGI_2026_q3.txt").write_text("RAW FILING CONTENT", encoding="utf-8")
    (case_dir / "materials" / "transcripts" / "2026Q3.md").write_text("RAW TRANSCRIPT CONTENT", encoding="utf-8")

    gd_archive = tmp_path / "gd_archive"
    arch_reports = gd_archive / run_id / "reports"
    paths = _write_workup_files(
        reports_dir=arch_reports,
        symbol="SPGI",
        company_name="标普全球",
        period="2026Q3",
        version_tag="2026Q3-new",
    )
    manifest_data = {
        "run_id": run_id,
        "symbol": "SPGI",
        "company_dir": "usSPGI",
        "company_name": "标普全球",
        "period": "2026Q3",
        "as_of": "2026-12-16",
        "currency": "USD",
        "source_case_dir": str(case_dir),
        "md_paths": {k: str(v) for k, v in paths.items()},
    }
    (gd_archive / run_id / "run_manifest.json").write_text(
        json.dumps(manifest_data, ensure_ascii=False), encoding="utf-8"
    )

    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo, gd_archive_dir=gd_archive, ir_materials_dir=ir_dir)
    doc = client.post(
        "/api/docs",
        json={
            "title": "标普全球（SPGI 2026Q3）三环投研整包",
            "format": "html",
            "content": "<html><body><div>UI bundle with filings</div></body></html>",
            "source_key": f"geminidock://run/{run_id}",
            "source_hint": f"GeminiDock 整包 · {run_id} · 三环总览+3R+排雷+拆解+财报原文(3)+电话会议(2)",
            "companion_backend": "geminidock",
            "geminidock_meta": {
                "task_type": "invest.workup",
                "run_id": run_id,
                "case_dir": str(case_dir),
                "model": "Hydrogen",
            },
        },
    ).json()
    doc_id = doc["doc_id"]

    plan_resp = client.post(f"/api/docs/{doc_id}/ingest/plan", json={"wiki_id": "yapex_ob"})
    assert plan_resp.status_code == 200
    plan = plan_resp.json()
    assert plan["strategy"] == "invest_workup_bundle"
    assert plan["mode"] == "new_company"
    assert plan["company"] == "标普全球"
    assert plan["to_archive"] == []
    write_paths = [a["target_rel_path"] for a in plan["to_write"]]
    assert "raw/reports/标普全球/标普全球-3R分析.md" in write_paths
    assert "raw/reports/标普全球/标普全球-排雷报告.md" in write_paths
    assert "raw/reports/标普全球/标普全球-2026Q3财报拆解.md" in write_paths
    assert "entities/标普全球.md" in write_paths
    assert not any("00_summary" in p for p in write_paths)
    skipped_text = " ".join(f"{s['label']} {s['reason']}" for s in plan["skipped_items"])
    assert "总览" in skipped_text
    assert "财报" in skipped_text
    assert "电话" in skipped_text

    exec_resp = client.post(f"/api/docs/{doc_id}/ingest/execute", json={"wiki_id": "yapex_ob"})
    assert exec_resp.status_code == 200
    executed = exec_resp.json()
    run = executed["run"]
    doc_after = executed["doc"]
    assert run["status"] == "committed"
    assert doc_after["review_status"] == "ingested"
    assert doc_after["ingested_paths"][0] == "entities/标普全球.md"
    assert run["lint_report"]["engine"] == "lint_extended"
    assert run["lint_report"]["regressed"] is False

    assert (ob_repo / "raw" / "reports" / "标普全球" / "标普全球-3R分析.md").is_file()
    assert (ob_repo / "raw" / "reports" / "标普全球" / "标普全球-排雷报告.md").is_file()
    assert (ob_repo / "raw" / "reports" / "标普全球" / "标普全球-2026Q3财报拆解.md").is_file()
    ent_file = ob_repo / "entities" / "标普全球.md"
    assert ent_file.is_file()
    ent_text = ent_file.read_text(encoding="utf-8")
    assert "[[raw/reports/标普全球/标普全球-3R分析|" in ent_text
    assert "[[标普全球]]" in (ob_repo / "index.md").read_text(encoding="utf-8")
    assert _git(ob_repo, "status", "--porcelain") == ""

    # Revert atomically removes all 4 created files & resets inbox doc
    rev = client.post(f"/api/writeback/runs/{run['id']}/revert")
    assert rev.status_code == 200
    assert rev.json()["status"] == "reverted"
    assert not ent_file.exists()
    assert not (ob_repo / "raw" / "reports" / "标普全球" / "标普全球-3R分析.md").exists()
    assert "[[标普全球]]" not in (ob_repo / "index.md").read_text(encoding="utf-8")
    assert _git(ob_repo, "status", "--porcelain") == ""
    assert client.get(f"/api/docs/{doc_id}").json()["review_status"] == "pending"


def test_invest_workup_existing_company_archives_legacy_dated_and_repairs_links(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_legacy_dated")
    pm_reports = ob_repo / "raw" / "reports" / "泡泡玛特"
    pm_reports.mkdir(parents=True)
    old_3r = pm_reports / "泡泡玛特-3R分析-20260829.md"
    old_risk = pm_reports / "泡泡玛特-排雷报告-20260829.md"
    old_td = pm_reports / "泡泡玛特-财报拆解-2026H1-20260829.md"
    unrelated_topic = pm_reports / "泡泡玛特-护城河双向战史专题.md"
    unrelated_q3 = pm_reports / "泡泡玛特-2026Q3业绩分析与重估-20261028.md"

    old_3r.write_text("---\ntitle: 泡泡玛特-3R分析-20260829\ncreated: 2026-08-29\nupdated: 2026-08-29\ntype: report\ntags: [company]\nsources: []\n---\nOLD 3R\n", encoding="utf-8")
    old_risk.write_text("---\ntitle: 泡泡玛特-排雷报告-20260829\ncreated: 2026-08-29\nupdated: 2026-08-29\ntype: report\ntags: [company]\nsources: []\n---\nOLD RISK\n", encoding="utf-8")
    old_td.write_text("---\ntitle: 泡泡玛特-财报拆解-2026H1-20260829\ncreated: 2026-08-29\nupdated: 2026-08-29\ntype: report\ntags: [company]\nsources: []\n---\nOLD TD\n", encoding="utf-8")
    unrelated_topic.write_text("---\ntitle: 泡泡玛特-护城河双向战史专题\ncreated: 2026-10-28\nupdated: 2026-10-28\ntype: report\ntags: [company]\nsources: []\n---\nKEEP TOPIC\n", encoding="utf-8")
    unrelated_q3.write_text("---\ntitle: 泡泡玛特-2026Q3业绩分析与重估-20261028\ncreated: 2026-10-28\nupdated: 2026-10-28\ntype: report\ntags: [company]\nsources: []\n---\nKEEP Q3\n", encoding="utf-8")

    (ob_repo / "entities" / "泡泡玛特.md").write_text(
        "---\ntitle: 泡泡玛特\ncreated: 2026-08-26\nupdated: 2026-10-28\ntype: entity\ntags: [company]\n"
        "sources: [raw/reports/泡泡玛特/]\n---\n\n# 泡泡玛特（09992.HK）\n\n"
        "关联 [[潮玩行业]] 与 [[好公司的样子]]。\n\n## 四、产出物导航\n\n"
        "- [[raw/reports/泡泡玛特/泡泡玛特-3R分析-20260829|3R 分析]] · 0829\n"
        "- [[raw/reports/泡泡玛特/泡泡玛特-排雷报告-20260829|排雷报告]] · 🟢\n"
        "- [[raw/reports/泡泡玛特/泡泡玛特-财报拆解-2026H1-20260829|2026H1 财报拆解]] · 旧版\n"
        "- [[raw/reports/泡泡玛特/泡泡玛特-护城河双向战史专题|护城河]]\n",
        encoding="utf-8",
    )
    (ob_repo / "industries" / "潮玩行业.md").write_text(
        "---\ntitle: 潮玩行业\ncreated: 2026-08-29\nupdated: 2026-10-28\ntype: industry\ntags: [industry]\n"
        "sources: [raw/reports/泡泡玛特/泡泡玛特-3R分析-20260829.md, raw/reports/泡泡玛特/泡泡玛特-排雷报告-20260829.md, raw/reports/泡泡玛特/泡泡玛特-财报拆解-2026H1-20260829.md, entities/泡泡玛特.md]\n"
        "---\n\n# 潮玩行业\n\n参见 [[泡泡玛特]] 与 [[好公司的样子]]。\n",
        encoding="utf-8",
    )
    idx = (ob_repo / "index.md").read_text(encoding="utf-8")
    idx = idx.replace("## Entities\n", "## Entities\n- [[泡泡玛特]] — 活状态页\n").replace(
        "## Industries\n", "## Industries\n- [[潮玩行业]] — 行业页\n"
    )
    (ob_repo / "index.md").write_text(idx, encoding="utf-8")
    _init_git_repo(ob_repo)

    run_id = "09992.HK_2026H1__20261218-115440"
    case_dir = tmp_path / "gd_sandbox" / "inbox" / "companies" / "09992.HK_2026H1"
    gd_archive = tmp_path / "gd_archive"
    paths = _write_workup_files(
        reports_dir=gd_archive / run_id / "reports",
        symbol="09992.HK",
        company_name="泡泡玛特",
        period="2026H1",
        version_tag="2026H1-v2",
    )
    (gd_archive / run_id / "run_manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "symbol": "09992.HK",
                "company_dir": "hk09992",
                "company_name": "泡泡玛特",
                "period": "2026H1",
                "as_of": "2026-12-18",
                "currency": "CNY",
                "source_case_dir": str(case_dir),
                "md_paths": {k: str(v) for k, v in paths.items()},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo, gd_archive_dir=gd_archive)
    doc = client.post(
        "/api/docs",
        json={
            "title": "泡泡玛特（09992.HK 2026H1）三环投研整包",
            "format": "html",
            "content": "<html><body>Bundle</body></html>",
            "source_key": f"geminidock://run/{run_id}",
            "source_hint": f"GeminiDock 整包 · {run_id} · 三环总览+3R+排雷+拆解+财报原文(8)+电话会议(1)",
            "companion_backend": "geminidock",
            "geminidock_meta": {"task_type": "invest.workup", "run_id": run_id, "case_dir": str(case_dir)},
        },
    ).json()
    doc_id = doc["doc_id"]

    plan = client.post(f"/api/docs/{doc_id}/ingest/plan", json={"wiki_id": "yapex_ob"}).json()
    assert plan["mode"] == "update_existing"
    arch_srcs = sorted(a["source_rel_path"] for a in plan["to_archive"])
    assert arch_srcs == [
        "raw/reports/泡泡玛特/泡泡玛特-3R分析-20260829.md",
        "raw/reports/泡泡玛特/泡泡玛特-排雷报告-20260829.md",
        "raw/reports/泡泡玛特/泡泡玛特-财报拆解-2026H1-20260829.md",
    ]

    exec_resp = client.post(f"/api/docs/{doc_id}/ingest/execute", json={"wiki_id": "yapex_ob"})
    assert exec_resp.status_code == 200
    run = exec_resp.json()["run"]
    assert run["status"] == "committed"
    assert run["lint_report"]["engine"] == "lint_extended"
    assert run["lint_report"]["regressed"] is False

    # Old dated files moved into _archive/, new fixed-name files written, unrelated files intact
    assert not old_3r.exists()
    assert not old_risk.exists()
    assert not old_td.exists()
    archived_files = list((pm_reports / "_archive").glob("*_归档_*.md"))
    assert len(archived_files) == 3
    assert unrelated_topic.is_file()
    assert unrelated_q3.is_file()
    assert "2026H1-v2" in (pm_reports / "泡泡玛特-3R分析.md").read_text(encoding="utf-8")
    assert "2026H1-v2" in (pm_reports / "泡泡玛特-排雷报告.md").read_text(encoding="utf-8")
    assert "2026H1-v2" in (pm_reports / "泡泡玛特-2026H1财报拆解.md").read_text(encoding="utf-8")

    # Broken wikilinks and frontmatter sources repaired
    pm_ent = (ob_repo / "entities" / "泡泡玛特.md").read_text(encoding="utf-8")
    assert "泡泡玛特-3R分析-20260829" not in pm_ent
    assert "[[raw/reports/泡泡玛特/泡泡玛特-3R分析|3R 分析]]" in pm_ent
    ind_txt = (ob_repo / "industries" / "潮玩行业.md").read_text(encoding="utf-8")
    assert "_archive/" in ind_txt
    assert _git(ob_repo, "status", "--porcelain") == ""

    # Git revert restores everything cleanly
    rev = client.post(f"/api/writeback/runs/{run['id']}/revert")
    assert rev.status_code == 200
    assert old_3r.is_file()
    assert "OLD 3R" in old_3r.read_text(encoding="utf-8")
    assert not (pm_reports / "泡泡玛特-3R分析.md").exists()
    assert "泡泡玛特-3R分析-20260829" in (ob_repo / "entities" / "泡泡玛特.md").read_text(encoding="utf-8")
    assert _git(ob_repo, "status", "--porcelain") == ""


def test_invest_workup_existing_company_archives_fixed_name_via_wiki_py(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_fixed")
    tx_reports = ob_repo / "raw" / "reports" / "腾讯控股"
    tx_reports.mkdir(parents=True)
    for fname, body in (
        ("腾讯控股-3R分析.md", "OLD FIXED 3R"),
        ("腾讯控股-排雷报告.md", "OLD FIXED RISK"),
        ("腾讯控股-2026Q3财报拆解.md", "OLD FIXED TEARDOWN"),
    ):
        (tx_reports / fname).write_text(
            f"---\ntitle: {fname[:-3]}\ncreated: 2026-12-01\nupdated: 2026-12-01\ntype: report\ntags: [company]\nsources: []\n---\n{body}\n",
            encoding="utf-8",
        )

    # Create a 192-line entity page to verify oversized safeguard avoids pushing past 200 lines
    filler_lines = [f"- 历史条目 {i}" for i in range(175)]
    (ob_repo / "entities" / "腾讯控股.md").write_text(
        "---\ntitle: 腾讯控股\ncreated: 2026-08-30\nupdated: 2026-12-09\ntype: entity\ntags: [company, hk-stock]\nsources: [raw/reports/腾讯控股/]\n---\n\n"
        "# 腾讯控股\n\n关联 [[好公司的样子]] 与 [[自由现金流]]。\n\n" + "\n".join(filler_lines) + "\n",
        encoding="utf-8",
    )
    idx = (ob_repo / "index.md").read_text(encoding="utf-8").replace("## Entities\n", "## Entities\n- [[腾讯控股]] — 活状态页\n")
    (ob_repo / "index.md").write_text(idx, encoding="utf-8")
    _init_git_repo(ob_repo)

    run_id = "00700.HK_2026Q3__20261218-120000"
    gd_archive = tmp_path / "gd_archive"
    case_dir = tmp_path / "gd_sandbox" / "inbox" / "companies" / "00700.HK_2026Q3"
    paths = _write_workup_files(
        reports_dir=gd_archive / run_id / "reports",
        symbol="00700.HK",
        company_name="腾讯控股",
        period="2026Q3",
        version_tag="2026Q3-v2",
    )
    (gd_archive / run_id / "run_manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "symbol": "00700.HK",
                "company_dir": "hk00700",
                "company_name": "腾讯控股",
                "period": "2026Q3",
                "as_of": "2026-12-18",
                "currency": "CNY",
                "source_case_dir": str(case_dir),
                "md_paths": {k: str(v) for k, v in paths.items()},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo, gd_archive_dir=gd_archive)
    doc = client.post(
        "/api/docs",
        json={
            "title": "腾讯控股（00700.HK 2026Q3）三环投研整包",
            "format": "html",
            "content": "<html><body>Bundle</body></html>",
            "source_key": f"geminidock://run/{run_id}",
            "companion_backend": "geminidock",
            "geminidock_meta": {"task_type": "invest.workup", "run_id": run_id, "case_dir": str(case_dir)},
        },
    ).json()

    plan = client.post(f"/api/docs/{doc['doc_id']}/ingest/plan", json={"wiki_id": "yapex_ob"}).json()
    assert len(plan["to_archive"]) == 3
    exec_resp = client.post(f"/api/docs/{doc['doc_id']}/ingest/execute", json={"wiki_id": "yapex_ob"})
    assert exec_resp.status_code == 200
    run = exec_resp.json()["run"]
    assert run["status"] == "committed"
    assert run["lint_report"]["regressed"] is False
    assert _git(ob_repo, "status", "--porcelain") == ""

    assert len(list((tx_reports / "_archive").glob("*_归档_*.md"))) == 3
    assert "2026Q3-v2" in (tx_reports / "腾讯控股-3R分析.md").read_text(encoding="utf-8")
    assert len((ob_repo / "entities" / "腾讯控股.md").read_text(encoding="utf-8").splitlines()) <= 200

    rev = client.post(f"/api/writeback/runs/{run['id']}/revert")
    assert rev.status_code == 200
    assert "OLD FIXED 3R" in (tx_reports / "腾讯控股-3R分析.md").read_text(encoding="utf-8")
    assert _git(ob_repo, "status", "--porcelain") == ""


def test_declared_manifest_strategy_extensible_protocol(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_manifest")
    _init_git_repo(ob_repo)
    f1 = tmp_path / "part1.md"
    f1.write_text("# 组合周报 2026W51\n\n持仓跟踪正常，参见 [[自由现金流]]。\n", encoding="utf-8")

    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo)
    doc = client.post(
        "/api/docs",
        json={
            "title": "组合周报 W51 整包",
            "format": "html",
            "content": "<html><body>Weekly Bundle</body></html>",
            "ingest_meta": {
                "strategy": "manifest",
                "summary": "组合周报按声明清单入库",
                "skipped": [{"label": "行情抓取日志", "reason": "运行过程日志不入知识库"}],
                "items": [
                    {
                        "action": "write_report",
                        "title": "持仓周报2026W51",
                        "company": "组合",
                        "markdown": f1.read_text(encoding="utf-8"),
                    }
                ],
            },
        },
    ).json()

    plan = client.post(f"/api/docs/{doc['doc_id']}/ingest/plan", json={"wiki_id": "yapex_ob"}).json()
    assert plan["strategy"] == "declared_manifest"
    assert len(plan["to_write"]) == 1
    assert len(plan["skipped_items"]) == 1

    executed = client.post(f"/api/docs/{doc['doc_id']}/ingest/execute", json={"wiki_id": "yapex_ob"}).json()
    assert executed["run"]["status"] == "committed"
    assert executed["doc"]["review_status"] == "ingested"
    assert executed["run"]["lint_report"]["regressed"] is False
    assert _git(ob_repo, "status", "--porcelain") == ""


def test_single_doc_auto_plan_and_execute_zero_form(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_single")
    _init_git_repo(ob_repo)
    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo)

    # Normal markdown note -> raw/ideas/精读/
    doc = client.post(
        "/api/docs",
        json={
            "title": "护城河复盘随笔",
            "format": "markdown",
            "content": "# 护城河复盘随笔\n\n从 [[好公司的样子]] 看 [[自由现金流]] 的复利质量。",
            "source_hint": "网页端手动投稿",
        },
    ).json()
    doc_id = doc["doc_id"]

    plan = client.post(f"/api/docs/{doc_id}/ingest/plan", json={}).json()
    assert plan["wiki_id"] == "yapex_ob"
    assert plan["strategy"] == "single_doc_auto"
    assert plan["can_customize_single"] is True
    assert plan["to_write"][0]["target_rel_path"] == "raw/ideas/精读/护城河复盘随笔.md"

    executed = client.post(
        f"/api/docs/{doc_id}/ingest/execute",
        json={"wiki_id": "yapex_ob"},
    ).json()
    assert executed["run"]["status"] == "committed"
    assert executed["doc"]["review_status"] == "ingested"
    assert executed["run"]["lint_report"]["regressed"] is False
    written = (ob_repo / "raw" / "ideas" / "精读" / "护城河复盘随笔.md").read_text(encoding="utf-8")
    assert f"会话:ai-desk/inbox/{doc_id}" in written
    assert _git(ob_repo, "status", "--porcelain") == ""

    # Single doc with QA notes + overrides (advanced collapsed drawer flow)
    qa_doc = client.post(
        "/api/docs",
        json={
            "title": "现金流笔记草稿",
            "format": "markdown",
            "content": "# 现金流笔记草稿\n\n探讨 [[自由现金流]] 的真实性。",
        },
    ).json()
    from ai_desk.db import DeskStore
    tmp_store = DeskStore(Settings(data_dir=tmp_path / "state"))
    th = tmp_store.create_qa_thread(scope_type="inbox", scope_id=qa_doc["doc_id"], page_path="", title="Q1")
    tmp_store.append_qa_message(thread_id=th["id"], role="user", content="为什么重视自由现金流？")
    tmp_store.append_qa_message(thread_id=th["id"], role="assistant", content="因为净利润易受折旧和营运资金扰动。")

    ov_payload = {"category": "对话产出", "title": "现金流问答沉淀"}
    ov_plan = client.post(
        f"/api/docs/{qa_doc['doc_id']}/ingest/plan",
        json={"wiki_id": "yapex_ob", "include_qa_notes": True, "overrides": ov_payload},
    ).json()
    assert ov_plan["to_write"][0]["target_rel_path"] == "raw/ideas/对话产出/现金流问答沉淀.md"

    ov_exec = client.post(
        f"/api/docs/{qa_doc['doc_id']}/ingest/execute",
        json={"wiki_id": "yapex_ob", "include_qa_notes": True, "overrides": ov_payload},
    ).json()
    assert ov_exec["run"]["status"] == "committed"
    assert ov_exec["run"]["lint_report"]["regressed"] is False
    qa_written = (ob_repo / "raw" / "ideas" / "对话产出" / "现金流问答沉淀.md").read_text(encoding="utf-8")
    assert "为什么重视自由现金流" in qa_written
    assert "伴读讨论纪要" in qa_written

    # WeChat article -> auto routes to raw/公众号文章/
    mp_doc = client.post(
        "/api/docs",
        json={
            "title": "好生意十问",
            "format": "markdown",
            "content": "# 好生意十问\n\n来源：https://mp.weixin.qq.com/s/example123\n\n正文探讨 [[自由现金流]]。",
        },
    ).json()
    mp_plan = client.post(f"/api/docs/{mp_doc['doc_id']}/ingest/plan", json={}).json()
    assert mp_plan["to_write"][0]["target_rel_path"].startswith("raw/公众号文章/")


def test_invest_workup_fallback_to_case_dir_when_archive_missing(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_fallback")
    _init_git_repo(ob_repo)

    run_id = "00700.HK_2026Q3__fallback"
    case_dir = tmp_path / "gd_sandbox" / "inbox" / "companies" / "00700.HK_2026Q3"
    _write_workup_files(
        reports_dir=case_dir / "reports",
        symbol="00700.HK",
        company_name="腾讯控股",
        period="2026Q3",
        version_tag="case-dir-fallback",
    )
    (case_dir / "box_manifest.json").write_text(
        json.dumps({"company": "00700.HK", "company_name": "腾讯控股", "period": "2026Q3"}, ensure_ascii=False),
        encoding="utf-8",
    )

    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo)
    doc = client.post(
        "/api/docs",
        json={
            "title": "腾讯控股（00700.HK 2026Q3）三环投研整包",
            "format": "html",
            "content": "<html><body>Bundle</body></html>",
            "source_key": f"geminidock://run/{run_id}",
            "companion_backend": "geminidock",
            "geminidock_meta": {"task_type": "invest.workup", "run_id": run_id, "case_dir": str(case_dir)},
        },
    ).json()

    plan = client.post(f"/api/docs/{doc['doc_id']}/ingest/plan", json={"wiki_id": "yapex_ob"}).json()
    assert plan["strategy"] == "invest_workup_bundle"
    assert plan["company"] == "腾讯控股"

    exec_resp = client.post(f"/api/docs/{doc['doc_id']}/ingest/execute", json={"wiki_id": "yapex_ob"})
    assert exec_resp.status_code == 200
    assert exec_resp.json()["run"]["status"] == "committed"
    assert "case-dir-fallback" in (ob_repo / "raw" / "reports" / "腾讯控股" / "腾讯控股-3R分析.md").read_text(encoding="utf-8")


def test_invest_workup_selectable_items_partial_and_optional_toggle(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_partial_workup")
    pm_reports = ob_repo / "raw" / "reports" / "泡泡玛特"
    pm_reports.mkdir(parents=True)
    old_3r = pm_reports / "泡泡玛特-3R分析-20260829.md"
    old_risk = pm_reports / "泡泡玛特-排雷报告-20260829.md"
    old_td = pm_reports / "泡泡玛特-财报拆解-2026H1-20260829.md"
    old_3r.write_text("---\ntitle: old-3r\ncreated: 2026-08-29\nupdated: 2026-08-29\ntype: report\ntags: [company]\nsources: []\n---\nOLD 3R\n", encoding="utf-8")
    old_risk.write_text("---\ntitle: old-risk\ncreated: 2026-08-29\nupdated: 2026-08-29\ntype: report\ntags: [company]\nsources: []\n---\nOLD RISK\n", encoding="utf-8")
    old_td.write_text("---\ntitle: old-td\ncreated: 2026-08-29\nupdated: 2026-08-29\ntype: report\ntags: [company]\nsources: []\n---\nOLD TD\n", encoding="utf-8")

    (ob_repo / "entities" / "泡泡玛特.md").write_text(
        "---\ntitle: 泡泡玛特\ncreated: 2026-08-26\nupdated: 2026-10-28\ntype: entity\ntags: [company, hk-stock]\n"
        "sources: [raw/reports/泡泡玛特/]\n---\n\n# 泡泡玛特（09992.HK）\n\n"
        "关联 [[好公司的样子]] 与 [[自由现金流]]。\n\n## 产出物导航\n\n"
        "- [[raw/reports/泡泡玛特/泡泡玛特-3R分析-20260829|3R 分析]]\n"
        "- [[raw/reports/泡泡玛特/泡泡玛特-排雷报告-20260829|排雷报告]]\n"
        "- [[raw/reports/泡泡玛特/泡泡玛特-财报拆解-2026H1-20260829|2026H1 财报拆解]]\n",
        encoding="utf-8",
    )
    idx = (ob_repo / "index.md").read_text(encoding="utf-8").replace("## Entities\n", "## Entities\n- [[泡泡玛特]] — 活状态页\n")
    (ob_repo / "index.md").write_text(idx, encoding="utf-8")
    _init_git_repo(ob_repo)

    run_id = "09992.HK_2026H1__20261218-selectable"
    gd_archive = tmp_path / "gd_archive"
    arch_dir = gd_archive / run_id
    paths = _write_workup_files(
        reports_dir=arch_dir / "reports",
        symbol="09992.HK",
        company_name="泡泡玛特",
        period="2026H1",
        version_tag="selectable-v2",
    )
    trans_file = arch_dir / "materials" / "transcripts" / "2026Q3_transcript.md"
    trans_file.parent.mkdir(parents=True, exist_ok=True)
    trans_file.write_text("# 2026Q3 管理层电话会议纪要\n\n管理层回应库存与海外渠道策略。\n", encoding="utf-8")
    (arch_dir / "run_manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "symbol": "09992.HK",
                "company_dir": "hk09992",
                "company_name": "泡泡玛特",
                "period": "2026H1",
                "as_of": "2026-12-18",
                "currency": "CNY",
                "materials_dir": str(arch_dir / "materials"),
                "md_paths": {k: str(v) for k, v in paths.items()},
                "reference_materials": {
                    "filings": [{"filename": "09992_2026_ir.txt", "title": "2026 中报"}],
                    "transcripts": [
                        {
                            "rel_path": "transcripts/2026Q3_transcript.md",
                            "filename": "2026Q3_transcript.md",
                            "title": "2026Q3 管理层电话会议",
                            "period_label": "2026Q3",
                        }
                    ],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo, gd_archive_dir=gd_archive)
    doc = client.post(
        "/api/docs",
        json={
            "title": "泡泡玛特（09992.HK 2026H1）三环投研整包",
            "format": "html",
            "content": "<html><body><button data-tab='index'>审阅总台</button></body></html>",
            "source_key": f"geminidock://run/{run_id}",
            "companion_backend": "geminidock",
            "geminidock_meta": {"task_type": "invest.workup", "run_id": run_id},
        },
    ).json()
    doc_id = doc["doc_id"]

    plan = client.post(f"/api/docs/{doc_id}/ingest/plan", json={"wiki_id": "yapex_ob"}).json()
    assert "items" in plan
    by_id = {item["id"]: item for item in plan["items"]}
    assert by_id["3r"]["default_selected"] is True and by_id["3r"]["selectable"] is True
    assert by_id["risk-scan"]["default_selected"] is True and by_id["risk-scan"]["selectable"] is True
    assert by_id["teardown"]["default_selected"] is True and by_id["teardown"]["selectable"] is True
    assert by_id["entity"]["default_selected"] is True and by_id["entity"]["selectable"] is True
    assert by_id["3r"]["archive_from_path"] == "raw/reports/泡泡玛特/泡泡玛特-3R分析-20260829.md"
    assert by_id["summary"]["default_selected"] is False and by_id["summary"]["selectable"] is True
    assert by_id["transcript:2026Q3_transcript.md"]["default_selected"] is False
    assert by_id["transcript:2026Q3_transcript.md"]["selectable"] is True
    assert by_id["filings"]["default_selected"] is False and by_id["filings"]["selectable"] is False

    # Empty selection rejected with HTTP 400
    empty_resp = client.post(
        f"/api/docs/{doc_id}/ingest/execute",
        json={"wiki_id": "yapex_ob", "selected_item_ids": []},
    )
    assert empty_resp.status_code == 400

    # Partial + optional selection: pick 3r + entity + summary + transcript; skip risk-scan & teardown
    exec_resp = client.post(
        f"/api/docs/{doc_id}/ingest/execute",
        json={
            "wiki_id": "yapex_ob",
            "selected_item_ids": ["3r", "entity", "summary", "transcript:2026Q3_transcript.md"],
        },
    )
    assert exec_resp.status_code == 200
    run = exec_resp.json()["run"]
    assert run["status"] == "committed"
    assert run["lint_report"]["regressed"] is False
    assert _git(ob_repo, "status", "--porcelain") == ""

    # Only 3R archived; unselected old risk-scan & teardown stay untouched
    assert not old_3r.exists()
    assert old_risk.is_file()
    assert old_td.is_file()
    assert (pm_reports / "泡泡玛特-3R分析.md").is_file()
    assert not (pm_reports / "泡泡玛特-排雷报告.md").exists()
    assert not (pm_reports / "泡泡玛特-2026H1财报拆解.md").exists()
    assert len(list((pm_reports / "_archive").glob("泡泡玛特-3R分析-20260829_归档_*.md"))) == 1
    assert any(p.name.startswith("泡泡玛特-三环总览-") for p in pm_reports.glob("*.md"))
    assert any(p.name.startswith("泡泡玛特-电话会议纪要-") for p in pm_reports.glob("*.md"))


def test_generic_multipage_html_lists_all_tabs_with_smart_defaults_and_execute(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_multitab")
    _init_git_repo(ob_repo)
    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo)

    multi_html = """<!doctype html>
    <html><head><title>行业复盘专题</title></head><body>
    <nav class="nav-tabs" role="tablist">
      <button data-tab="index" aria-controls="panel-index">审阅总台</button>
      <button data-tab="thesis" aria-controls="panel-thesis">核心论点</button>
      <button data-tab="valuation" aria-controls="panel-valuation">估值测算</button>
      <button data-tab="appendix" aria-controls="panel-appendix">原始附录</button>
    </nav>
    <section data-panel="index"><h1>审阅总台</h1><p>这里是导览目录页，用于切换阅读不同章节。</p></section>
    <section data-panel="thesis"><h1>核心论点</h1><p>竞争格局趋稳，长期现金流具备高确定性。</p><ul><li>护城河来源</li><li>资本开支纪律</li></ul></section>
    <section data-panel="valuation"><h1>估值测算</h1><p>中性情景对应 15 倍自由现金流。</p></section>
    <section data-panel="appendix"><h1>原始附录</h1><p>附带补充表格与历史口径备注。</p></section>
    </body></html>"""

    doc = client.post(
        "/api/docs",
        json={
            "title": "行业复盘专题",
            "format": "html",
            "content": multi_html,
            "source_hint": "网页端投稿",
        },
    ).json()
    doc_id = doc["doc_id"]

    plan = client.post(f"/api/docs/{doc_id}/ingest/plan", json={"wiki_id": "yapex_ob"}).json()
    assert plan["strategy"] == "html_multipage_auto"
    assert len(plan["items"]) == 4
    by_id = {it["id"]: it for it in plan["items"]}
    assert by_id["thesis"]["default_selected"] is True and by_id["thesis"]["selectable"] is True
    assert by_id["valuation"]["default_selected"] is True and by_id["valuation"]["selectable"] is True
    assert by_id["index"]["default_selected"] is False and by_id["index"]["selectable"] is True
    assert by_id["appendix"]["default_selected"] is False and by_id["appendix"]["selectable"] is True

    exec_resp = client.post(
        f"/api/docs/{doc_id}/ingest/execute",
        json={"wiki_id": "yapex_ob", "selected_item_ids": ["thesis", "appendix"]},
    )
    assert exec_resp.status_code == 200
    run = exec_resp.json()["run"]
    assert run["status"] == "committed"
    assert run["lint_report"]["regressed"] is False
    assert _git(ob_repo, "status", "--porcelain") == ""

    idea_files = sorted(p.name for p in (ob_repo / "raw" / "ideas" / "精读").glob("*.md"))
    assert len(idea_files) == 2
    assert any("核心论点" in n for n in idea_files)
    assert any("原始附录" in n for n in idea_files)
    assert not any("估值测算" in n for n in idea_files)
    assert not any("审阅总台" in n for n in idea_files)

    rev = client.post(f"/api/writeback/runs/{run['id']}/revert")
    assert rev.status_code == 200
    assert list((ob_repo / "raw" / "ideas" / "精读").glob("*.md")) == []
    assert _git(ob_repo, "status", "--porcelain") == ""


def test_brand_new_company_partial_workup_entity_links_no_broken_wikilinks(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_base_ob_repo(tmp_path / "ob_new_partial")
    _init_git_repo(ob_repo)

    run_id = "MCO_2026Q3__partial"
    gd_archive = tmp_path / "gd_archive"
    paths = _write_workup_files(
        reports_dir=gd_archive / run_id / "reports",
        symbol="MCO",
        company_name="穆迪",
        period="2026Q3",
        version_tag="mco-v1",
    )
    (gd_archive / run_id / "run_manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "symbol": "MCO",
                "company_dir": "usMCO",
                "company_name": "穆迪",
                "period": "2026Q3",
                "as_of": "2026-12-18",
                "currency": "USD",
                "md_paths": {k: str(v) for k, v in paths.items()},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    client = _make_client(tmp_path, monkeypatch, ob_repo=ob_repo, gd_archive_dir=gd_archive)
    doc = client.post(
        "/api/docs",
        json={
            "title": "穆迪（MCO 2026Q3）三环投研整包",
            "format": "html",
            "content": "<html><body>Bundle</body></html>",
            "source_key": f"geminidock://run/{run_id}",
            "companion_backend": "geminidock",
            "geminidock_meta": {"task_type": "invest.workup", "run_id": run_id},
        },
    ).json()

    exec_resp = client.post(
        f"/api/docs/{doc['doc_id']}/ingest/execute",
        json={"wiki_id": "yapex_ob", "selected_item_ids": ["3r", "risk-scan", "entity"]},
    )
    assert exec_resp.status_code == 200
    run = exec_resp.json()["run"]
    assert run["status"] == "committed"
    assert run["lint_report"]["regressed"] is False
    ent_txt = (ob_repo / "entities" / "穆迪.md").read_text(encoding="utf-8")
    assert "[[raw/reports/穆迪/穆迪-3R分析|" in ent_txt
    assert "[[raw/reports/穆迪/穆迪-排雷报告|" in ent_txt
    assert "2026Q3财报拆解" not in ent_txt
    assert not (ob_repo / "raw" / "reports" / "穆迪" / "穆迪-2026Q3财报拆解.md").exists()
    assert _git(ob_repo, "status", "--porcelain") == ""
