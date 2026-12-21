"""Tests for complete whole-thread writeback (no tail truncation, HTML chart copy, verbatim transcript, index registration) and clickable external/filing/cross-wiki links."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.db import DeskStore
from wiki_desk.server import create_app
from wiki_desk.wiki_index import WikiIndexManager, preprocess_markdown_for_client
from wiki_desk.writeback import compile_thread_for_writeback


def _init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=str(root), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(root), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(root), check=True, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=str(root), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)


def test_compile_thread_preserves_all_turns_up_to_80k_and_never_chops_tail() -> None:
    # 10 turns totaling ~38,000 chars: must preserve every turn verbatim (no 24k cutoff).
    msgs: list[dict[str, Any]] = []
    for i in range(1, 11):
        msgs.append({"role": "user", "mode": "qa", "status": "done", "content": f"用户提问-{i}"})
        msgs.append(
            {
                "role": "assistant",
                "mode": "qa",
                "status": "done",
                "content": f"TURN_{i}_START " + ("苹果盈利分析" * 600) + f" TURN_{i}_END",
            }
        )
    compiled, _cits, _title = compile_thread_for_writeback({"title": "长对话测试", "messages": msgs})
    assert "TURN_1_START" in compiled
    assert "TURN_10_START" in compiled
    assert "TURN_10_END" in compiled

    # Huge thread > 80,000 chars: must STILL preserve turn 1 and the last 3 turns (8, 9, 10),
    # compressing only oversized middle assistant blocks.
    huge_msgs: list[dict[str, Any]] = []
    for i in range(1, 11):
        huge_msgs.append({"role": "user", "mode": "qa", "status": "done", "content": f"用户提问-{i}"})
        huge_msgs.append(
            {
                "role": "assistant",
                "mode": "qa",
                "status": "done",
                "content": f"HUGE_{i}_HEAD " + ("长段内容" * 3500) + f" HUGE_{i}_TAIL",
                "meta": {"visuals": [{"id": f"vis_{i}", "title": f"图{i}"}]} if i == 9 else {},
            }
        )
    huge_compiled, _cits2, _title2 = compile_thread_for_writeback(
        {"title": "超长对话测试", "messages": huge_msgs},
        max_chars=80000,
    )
    assert len(huge_compiled) <= 80200
    assert "HUGE_1_HEAD" in huge_compiled
    for keep_idx in (8, 9, 10):
        assert f"HUGE_{keep_idx}_HEAD" in huge_compiled
        assert f"HUGE_{keep_idx}_TAIL" in huge_compiled
    assert "交互图表：图9" in huge_compiled


def test_complete_quick_save_persists_note_transcript_chart_external_links_and_index(
    tmp_path: Path, monkeypatch
) -> None:
    workspace = tmp_path / "workspace"
    buffett_root = workspace / "warren_buffett_wiki"
    other_root = workspace / "yapex_ob"
    ir_root = workspace / "ir-materials"
    (buffett_root / "wiki" / "research").mkdir(parents=True)
    (buffett_root / "wiki" / "concepts").mkdir(parents=True)
    (buffett_root / "raw" / "structured_data").mkdir(parents=True)
    (other_root / "entities").mkdir(parents=True)
    (ir_root / "usAAPL").mkdir(parents=True)

    (buffett_root / "wiki" / "concepts" / "转换成本.md").write_text(
        "---\ntitle: 转换成本\ntype: concept\n---\n\n# 转换成本\n高粘性生态。\n", encoding="utf-8"
    )
    (buffett_root / "raw" / "structured_data" / "positions.json").write_text(
        '{"AAPL": [2016, 2026]}', encoding="utf-8"
    )
    (buffett_root / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")
    (buffett_root / "index.md").write_text(
        "# Buffett Wiki\n\n## 研究笔记\n\n"
        "| 研究 | 核心发现 | 来源范围 |\n"
        "| --- | --- | --- |\n"
        "| [既有研究](./wiki/research/既有研究.md) | 示例 | 股东信 |\n\n"
        "## 其他章节\n",
        encoding="utf-8",
    )
    (buffett_root / "wiki" / "research" / "既有研究.md").write_text(
        "---\ntitle: 既有研究\ntype: research\n---\n\n# 既有研究\n[[转换成本]]\n", encoding="utf-8"
    )
    (buffett_root / "wiki" / "research" / "index.md").write_text(
        "---\ntype: index\n---\n\n# 深度研究\n\n## 研究笔记\n\n"
        "| 主题 | 链接 | 字数 | 完成时间 |\n"
        "|------|------|------|----------|\n"
        "| 既有研究 | [研究笔记](./既有研究.md) | 1KB | 2026-04-13 |\n\n"
        "## 案例研究\n",
        encoding="utf-8",
    )
    (other_root / "entities" / "苹果.md").write_text(
        "---\ntitle: 苹果\ntype: entity\n---\n\n# 苹果\n3R 实测。\n", encoding="utf-8"
    )
    (ir_root / "usAAPL" / "AAPL_2022.txt").write_text("Apple FY2022 10-K excerpt\n", encoding="utf-8")
    _init_git_repo(buffett_root)

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps(
            [
                {"id": "warren_buffett_wiki", "name": "Buffett Wiki", "root_path": str(buffett_root)},
                {"id": "yapex_ob", "name": "Yapex OB", "root_path": str(other_root)},
            ]
        ),
    )
    cfg = Settings(data_dir=data_dir, ir_materials_dir=ir_root)
    store = DeskStore(cfg)

    # Seed captured T3 HTML chart in qa_visuals/
    chart_html = "<!DOCTYPE html><html><head><title>巴菲特苹果股价与PE对照</title></head><body><svg id='c'></svg></body></html>"
    vis_id = "vis_deadbeef12345678"
    (cfg.qa_visuals_dir / f"{vis_id}.html").write_text(chart_html, encoding="utf-8")

    th = store.create_qa_thread(
        scope_type="wiki",
        scope_id="warren_buffett_wiki",
        page_path="index.md",
        title="巴菲特买卖苹果复盘",
        backend_id="builtin-t3",
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="最初何时买苹果？", mode="research")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content=(
            "首次买入在 2016Q1，出处 [WSJ 2016-05-16](https://blogs.wsj.com/test) "
            f"与 [AAPL_2022.txt](file://{ir_root / 'usAAPL' / 'AAPL_2022.txt'}) "
            f"及 [苹果3R](file://{other_root / 'entities' / '苹果.md'})。"
        ),
        mode="research",
        status="done",
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="画个图表说明建减仓关系", mode="qa")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content="已结合 35x PE 阈值与 [[转换成本]] 完成对照图，见下方图表。",
        mode="qa",
        status="done",
        meta={
            "protocol": "t3",
            "visuals": [
                {
                    "id": vis_id,
                    "kind": "html",
                    "title": "巴菲特苹果股价与PE对照",
                    "url": f"/api/qa/visuals/{vis_id}",
                }
            ],
        },
    )

    # Deliberately omit the chart, transcript, and external URL from the LLM draft markdown
    # to prove deterministic backend preservation guarantees nothing is lost.
    async def fake_t3(**_kwargs: Any) -> dict[str, Any]:
        return {
            "thread_id": "t3-wb-full",
            "reply": json.dumps(
                {
                    "title": "巴菲特买卖苹果复盘",
                    "intent": "new_topic",
                    "page_type": "research",
                    "category": "对话产出",
                    "company": "苹果",
                    "target_name": "巴菲特买卖苹果复盘",
                    "tags": ["apple", "buffett"],
                    "sources": ["会话:wiki-desk"],
                    "summary": "2016Q1–2026Q3 建减仓与盈利对照",
                    "markdown": "## 核心结论\n- 2016Q1 建仓，核心看重 [[转换成本]] 与 [[既有研究]]。\n",
                },
                ensure_ascii=False,
            ),
        }

    app = create_app(cfg, t3_ask_fn=fake_t3)
    client = TestClient(app)
    client.put("/api/settings", json={"task_routes": {"writeback": "builtin-t3"}})

    resp = client.post(
        "/api/writeback/thread-quick-save",
        json={"wiki_id": "warren_buffett_wiki", "thread_id": th["id"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    run = body["run"]
    assert run["status"] == "committed"
    assert run["commit_after"]
    assert run["lint_report"]["regressed"] is False

    touched = run["target_paths"]
    assert touched[0].startswith("wiki/research/") and touched[0].endswith(".md")
    transcript_paths = [p for p in touched if p.startswith("raw/other/") and p.endswith("-对话实录.md")]
    chart_paths = [p for p in touched if p.startswith("wiki/assets/qa-visuals/") and p.endswith(".html")]
    assert len(transcript_paths) == 1
    assert len(chart_paths) == 1
    assert "index.md" in touched
    assert "wiki/research/index.md" in touched

    main_txt = (buffett_root / touched[0]).read_text(encoding="utf-8")
    transcript_txt = (buffett_root / transcript_paths[0]).read_text(encoding="utf-8")
    chart_disk_bytes = (buffett_root / chart_paths[0]).read_text(encoding="utf-8")
    index_txt = (buffett_root / "index.md").read_text(encoding="utf-8")
    sub_index_txt = (buffett_root / "wiki" / "research" / "index.md").read_text(encoding="utf-8")

    # Exact chart bytes persisted
    assert chart_disk_bytes == chart_html
    # Main note links chart, transcript, external URL, filing ref, and cross-wiki ref
    assert "📊 交互图表：巴菲特苹果股价与PE对照" in main_txt
    assert ".html)" in main_txt
    assert transcript_paths[0] in main_txt
    assert "https://blogs.wsj.com/test" in main_txt
    assert "[[filing:usAAPL/AAPL_2022.txt]]" in main_txt
    # Transcript keeps every turn verbatim + normalized links + chart link
    assert "最初何时买苹果？" in transcript_txt
    assert "画个图表说明建减仓关系" in transcript_txt
    assert "已结合 35x PE 阈值" in transcript_txt
    assert "📊 交互图表：巴菲特苹果股价与PE对照" in transcript_txt
    assert "[[filing:usAAPL/AAPL_2022.txt]]" in transcript_txt
    assert "[[wiki:yapex_ob/entities/苹果.md|" in transcript_txt
    assert "file://" not in transcript_txt
    # Buffett root index.md AND wiki/research/index.md updated
    assert touched[0] in index_txt
    assert "| 巴菲特买卖苹果复盘 | [研究笔记](./巴菲特买卖苹果复盘.md) |" in sub_index_txt

    # Reading the saved main note via API rewrites chart, filing, cross-wiki & preserves https
    page_resp = client.get(
        "/api/wikis/warren_buffett_wiki/page",
        params={"path": touched[0]},
    )
    assert page_resp.status_code == 200
    proc_md = page_resp.json()["processed_markdown"]
    assert "#wiki-visual/%2Fapi%2Fwikis%2Fwarren_buffett_wiki%2Fasset%3Fpath%3D" in proc_md
    assert "#filing-open/usAAPL/AAPL_2022.txt" in proc_md
    assert "https://blogs.wsj.com/test" in proc_md

    # Reading saved HTML chart asset returns sandboxed CSP + nosniff
    asset_resp = client.get(
        "/api/wikis/warren_buffett_wiki/asset",
        params={"path": chart_paths[0]},
    )
    assert asset_resp.status_code == 200
    assert "text/html" in asset_resp.headers.get("content-type", "")
    assert asset_resp.headers.get("x-content-type-options") == "nosniff"
    csp = asset_resp.headers.get("content-security-policy", "")
    assert "sandbox" in csp and "allow-scripts" in csp

    # Reading transcript page rewrites cross-wiki link too
    tr_page_resp = client.get(
        "/api/wikis/warren_buffett_wiki/page",
        params={"path": transcript_paths[0]},
    )
    assert tr_page_resp.status_code == 200
    assert "#cross-wiki/yapex_ob/entities/" in tr_page_resp.json()["processed_markdown"]


def test_wiki_index_preprocess_external_filing_cross_wiki_and_data_assets(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    w1 = workspace / "warren_buffett_wiki"
    w2 = workspace / "yapex_ob"
    ir = workspace / "ir-materials"
    (w1 / "wiki" / "research").mkdir(parents=True)
    (w1 / "raw").mkdir(parents=True)
    (w2 / "entities").mkdir(parents=True)
    (ir / "usAAPL").mkdir(parents=True)

    (w1 / "raw" / "positions.json").write_text("{}", encoding="utf-8")
    (w2 / "entities" / "苹果.md").write_text("# 苹果\n", encoding="utf-8")
    (ir / "usAAPL" / "AAPL_2016_an.txt").write_text("10-K\n", encoding="utf-8")

    md = (
        "--- \ntitle: 测试\n---\n\n"
        "- [[filing:usAAPL/AAPL_2016_an.txt]]\n"
        "- [[wiki:yapex_ob/entities/苹果.md|苹果3R]]\n"
        f"- [年报原文](file://{ir / 'usAAPL' / 'AAPL_2016_an.txt'})\n"
        f"- [跨库苹果](file://{w2 / 'entities' / '苹果.md'})\n"
        f"- `~/workspace/ir-materials/usAAPL/AAPL_2016_an.txt`\n"
        "- [持仓表](../../raw/positions.json)\n"
    )
    note_path = w1 / "wiki" / "research" / "测试.md"
    note_path.write_text(md, encoding="utf-8")

    mgr = WikiIndexManager()
    snap = mgr.get_snapshot({"id": "warren_buffett_wiki", "name": "Buffett", "root_path": str(w1)})
    proc = preprocess_markdown_for_client(
        snap,
        snap.pages["wiki/research/测试.md"],
        ir_materials_dir=ir,
        other_wikis=[("yapex_ob", "Yapex OB", w2)],
    )
    assert "[📄 AAPL_2016_an](#filing-open/usAAPL/AAPL_2016_an.txt)" in proc
    assert "[↗ 苹果3R](#cross-wiki/yapex_ob/entities/" in proc
    assert "[📄 年报原文](#filing-open/usAAPL/AAPL_2016_an.txt)" in proc
    assert "[↗ 跨库苹果](#cross-wiki/yapex_ob/entities/" in proc
    assert "/api/wikis/warren_buffett_wiki/asset?path=raw/positions.json" in proc
    # Backtick ~/workspace/ir-materials/... rewritten to #filing-open/
    assert "[📄 AAPL_2016_an.txt](#filing-open/usAAPL/AAPL_2016_an.txt)" in proc


def test_yapex_ob_quick_save_routes_html_charts_via_wiki_py_asset_cli(
    tmp_path: Path, monkeypatch
) -> None:
    workspace = tmp_path / "workspace"
    ob_root = workspace / "yapex_ob"
    ir_root = workspace / "ir-materials"
    (ob_root / "entities").mkdir(parents=True)
    (ob_root / "research").mkdir(parents=True)
    (ob_root / "raw" / "ideas" / "对话产出").mkdir(parents=True)
    (ir_root / "usAAPL").mkdir(parents=True)

    (ob_root / "AGENTS.md").write_text("所有写入必须走 ob-wiki/scripts/wiki.py。\n", encoding="utf-8")
    (ob_root / "log.md").write_text("# Log\n", encoding="utf-8")
    (ob_root / "index.md").write_text(
        "# Index\n\n## Entities\n- [[苹果]]\n\n## Research\n",
        encoding="utf-8",
    )
    (ob_root / "entities" / "苹果.md").write_text(
        "---\ntitle: 苹果\ncreated: 2026-12-01\nupdated: 2026-12-01\ntype: entity\ntags: [apple]\nsources: [会话:wiki-desk]\n---\n\n# 苹果\n消费生态。\n",
        encoding="utf-8",
    )
    (ir_root / "usAAPL" / "AAPL_2022.txt").write_text("10-K\n", encoding="utf-8")
    _init_git_repo(ob_root)

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "yapex_ob", "name": "Yapex OB", "root_path": str(ob_root)}]),
    )
    cfg = Settings(data_dir=data_dir, ir_materials_dir=ir_root, writeback_trigger_hooks=False)
    store = DeskStore(cfg)

    vis_id = "vis_obchart98765432"
    chart_html = "<!DOCTYPE html><html><head><title>苹果盈利对照图</title></head><body>ok</body></html>"
    (cfg.qa_visuals_dir / f"{vis_id}.html").write_text(chart_html, encoding="utf-8")

    th = store.create_qa_thread(
        scope_type="wiki",
        scope_id="yapex_ob",
        page_path="entities/苹果.md",
        title="苹果估值复盘",
        backend_id="builtin-t3",
    )
    store.append_qa_message(thread_id=th["id"], role="user", content="苹果回购效率变化？", mode="qa")
    store.append_qa_message(
        thread_id=th["id"],
        role="assistant",
        content=(
            "参考 [WSJ](https://blogs.wsj.com/apple) 及 "
            f"[AAPL_2022.txt](file://{ir_root / 'usAAPL' / 'AAPL_2022.txt'})。"
        ),
        mode="qa",
        status="done",
        meta={
            "protocol": "t3",
            "visuals": [
                {
                    "id": vis_id,
                    "kind": "html",
                    "title": "苹果盈利对照图",
                    "url": f"/api/qa/visuals/{vis_id}",
                }
            ],
        },
    )

    async def fake_t3(**_kwargs: Any) -> dict[str, Any]:
        return {
            "thread_id": "t3-ob-1",
            "reply": json.dumps(
                {
                    "title": "苹果估值复盘",
                    "intent": "new_topic",
                    "page_type": "research",
                    "category": "对话产出",
                    "company": "苹果",
                    "target_name": "苹果估值复盘",
                    "tags": ["apple"],
                    "sources": ["会话:wiki-desk"],
                    "summary": "苹果回购效率与估值对照",
                    "markdown": "## 结论\n- 关联 [[苹果]]，消费生态稳固。\n",
                },
                ensure_ascii=False,
            ),
        }

    app = create_app(cfg, t3_ask_fn=fake_t3)
    client = TestClient(app)
    client.put("/api/settings", json={"task_routes": {"writeback": "builtin-t3"}})

    resp = client.post(
        "/api/writeback/thread-quick-save",
        json={"wiki_id": "yapex_ob", "thread_id": th["id"]},
    )
    assert resp.status_code == 200, resp.text
    run = resp.json()["run"]
    assert run["status"] == "committed"
    assert run["lint_report"]["engine"] == "lint_extended"
    assert run["lint_report"]["regressed"] is False, run["lint_report"]["regressions"]

    touched = run["target_paths"]
    assert touched[0] == "research/苹果估值复盘.md"
    # Saved via wiki.py asset directly into assets/qa-visual-*.html (NOT assets/qa-visuals/)
    chart_paths = [p for p in touched if p.startswith("assets/qa-visual-") and p.endswith(".html")]
    assert len(chart_paths) == 1
    assert not (ob_root / "assets" / "qa-visuals").exists()
    assert (ob_root / chart_paths[0]).read_text(encoding="utf-8") == chart_html
    assert "asset" in (ob_root / "log.md").read_text(encoding="utf-8")

    # Verbatim transcript stored via wiki.py idea
    tr_paths = [p for p in touched if p.startswith("raw/ideas/对话产出/") and p.endswith("-对话实录.md")]
    assert len(tr_paths) == 1

    # Main note links the CLI-stored chart, transcript, external URL, and filing ref
    main_txt = (ob_root / touched[0]).read_text(encoding="utf-8")
    assert f"../{chart_paths[0]}" in main_txt
    assert tr_paths[0] in main_txt
    assert "https://blogs.wsj.com/apple" in main_txt
    assert "[[filing:usAAPL/AAPL_2022.txt]]" in main_txt

    # Reading page & asset returns rewritten #wiki-visual/ and sandboxed HTML
    pr = client.get("/api/wikis/yapex_ob/page", params={"path": touched[0]})
    assert pr.status_code == 200
    assert "#wiki-visual/%2Fapi%2Fwikis%2Fyapex_ob%2Fasset%3Fpath%3D" in pr.json()["processed_markdown"]
    ar = client.get("/api/wikis/yapex_ob/asset", params={"path": chart_paths[0]})
    assert ar.status_code == 200
    assert "text/html" in ar.headers.get("content-type", "")
    assert "sandbox" in ar.headers.get("content-security-policy", "")
