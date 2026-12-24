"""Tests for Phase 2 compliant Wiki writeback, diff/lint reporting, and git revert."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.server import create_app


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


def _build_ob_repo(root: Path) -> Path:
    (root / "entities").mkdir(parents=True)
    (root / "concepts").mkdir(parents=True)
    (root / "research").mkdir(parents=True)
    (root / "raw" / "ideas" / "对话产出").mkdir(parents=True)

    (root / "AGENTS.md").write_text(
        "# AGENTS.md\n走 `~/workspace/yapex-skills/ob-wiki/scripts/wiki.py` 写入。\n",
        encoding="utf-8",
    )
    (root / "SCHEMA.md").write_text("# Wiki Schema\n测试库规范。\n", encoding="utf-8")
    (root / "log.md").write_text("# Log\n", encoding="utf-8")
    (root / "index.md").write_text(
        "# Index\n\n## Entities\n- [[测试公司]]\n\n## Concepts\n- [[护城河]]\n- [[自由现金流]]\n\n## Research\n",
        encoding="utf-8",
    )
    (root / "entities" / "测试公司.md").write_text(
        "---\ntitle: 测试公司\ncreated: 2026-01-01\nupdated: 2026-01-01\ntype: entity\ntags: [company]\nsources: []\n---\n\n# 测试公司\n\n原始内容保留段：核心逻辑见 [[护城河]] 与 [[自由现金流]]。\n",
        encoding="utf-8",
    )
    (root / "concepts" / "护城河.md").write_text(
        "---\ntitle: 护城河\ncreated: 2026-01-01\nupdated: 2026-01-01\ntype: concept\ntags: [moat]\nsources: []\n---\n\n# 护城河\n\n关联 [[测试公司]] 与 [[自由现金流]]。\n",
        encoding="utf-8",
    )
    (root / "concepts" / "自由现金流.md").write_text(
        "---\ntitle: 自由现金流\ncreated: 2026-01-01\nupdated: 2026-01-01\ntype: concept\ntags: [fcf]\nsources: []\n---\n\n# 自由现金流\n\n关联 [[测试公司]] 与 [[护城河]]。\n",
        encoding="utf-8",
    )
    _init_git_repo(root)
    _git(root, "add", ".")
    _git(root, "commit", "-m", "init ob test repo")
    return root


def _build_buffett_repo(root: Path) -> Path:
    (root / "wiki" / "concepts").mkdir(parents=True)
    (root / "wiki" / "research").mkdir(parents=True)
    (root / "raw" / "other").mkdir(parents=True)

    (root / "SCHEMA.md").write_text("# Buffett Wiki Schema\n写回 wiki/research/ 并记 wiki/log.md。\n", encoding="utf-8")
    (root / "index.md").write_text("# Buffett Index\n\n- [[安全边际]]\n", encoding="utf-8")
    (root / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")
    (root / "wiki" / "concepts" / "安全边际.md").write_text(
        "---\ntitle: 安全边际\ncreated: 2026-01-01\nupdated: 2026-01-01\ntype: concept\ntags: [valuation]\nsources: []\n---\n\n# 安全边际\n\n核心原则，见 [[index]]。\n",
        encoding="utf-8",
    )
    _init_git_repo(root)
    _git(root, "add", ".")
    _git(root, "commit", "-m", "init buffett test repo")
    return root


def _mock_writeback_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content.decode("utf-8"))
            user_text = body["messages"][-1]["content"]
            if "update_live" in user_text:
                draft = {
                    "title": "测试公司更新",
                    "intent": "update_live",
                    "page_type": "entity",
                    "category": "对话产出",
                    "company": "测试公司",
                    "target_name": "测试公司",
                    "tags": ["company"],
                    "sources": ["会话:ai-desk"],
                    "summary": "更新测试公司最新跟踪要点",
                    "markdown": "新增一线核查：参考 [[护城河]] 与 [[自由现金流]]，竞争格局维持稳定。",
                }
            elif "new_topic" in user_text:
                draft = {
                    "title": "测试专题",
                    "intent": "new_topic",
                    "page_type": "research",
                    "category": "对话产出",
                    "company": "",
                    "target_name": "测试专题",
                    "tags": ["methodology"],
                    "sources": ["会话:ai-desk"],
                    "summary": "沉淀新的专题研究笔记",
                    "markdown": "# 测试专题\n\n围绕 [[测试公司]] 与 [[护城河]] 展开的新专题分析。",
                }
            else:
                draft = {
                    "title": "对话沉淀快照",
                    "intent": "raw",
                    "page_type": "idea",
                    "category": "对话产出",
                    "company": "",
                    "target_name": "对话沉淀快照",
                    "tags": ["methodology"],
                    "sources": ["会话:ai-desk"],
                    "summary": "收件到 raw/ideas/对话产出",
                    "markdown": "# 对话沉淀快照\n\n引用 [[测试公司]] 与 [[护城河]] 的初步对话笔记。",
                }
            payload = json.dumps(draft, ensure_ascii=False)
            sse = (
                f"data: {json.dumps({'choices': [{'delta': {'content': payload}}]}, ensure_ascii=False)}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _setup_client(tmp_path: Path, wikis: list[dict[str, Any]], monkeypatch) -> tuple[TestClient, Path]:
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", json.dumps(wikis))
    scripts_dir = Path(
        os.environ.get("AI_DESK_OB_WIKI_SCRIPTS_DIR")
        or (Path.home() / "workspace" / "yapex-skills" / "ob-wiki" / "scripts")
    )
    if any(w.get("id") == "yapex_ob" for w in wikis) and not (scripts_dir / "wiki.py").is_file():
        pytest.skip("optional legacy ob-wiki CLI not installed")
    cfg = Settings(
        data_dir=data_dir,
        ob_wiki_scripts_dir=scripts_dir,
        writeback_trigger_hooks=False,
    )
    app = create_app(cfg, llm_transport=_mock_writeback_transport())
    client = TestClient(app)
    client.put(
        "/api/settings",
        json={"default_profile_id": "builtin-magpie", "task_routes": {"writeback": "builtin-magpie"}},
    )
    return client, data_dir


def test_yapex_ob_adapter_writeback_lint_diff_and_git_revert(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_ob_repo(tmp_path / "yapex_ob_sim")
    client, _ = _setup_client(
        tmp_path,
        [
            {
                "id": "yapex_ob",
                "name": "模拟 OB 库",
                "root_path": str(ob_repo),
                "entry_page": "index.md",
                "schema_page": "SCHEMA.md",
                "agents_page": "AGENTS.md",
                "log_page": "log.md",
            }
        ],
        monkeypatch,
    )

    # 1. Draft & Apply intent=raw
    d_raw = client.post(
        "/api/writeback/draft",
        json={
            "wiki_id": "yapex_ob",
            "intent": "raw",
            "page_path": "entities/测试公司.md",
            "content": "一段需要收件的问答总结",
        },
    )
    assert d_raw.status_code == 200
    draft_raw = d_raw.json()["draft"]
    assert draft_raw["intent"] == "raw"

    r_raw = client.post(
        "/api/writeback/apply",
        json={
            "wiki_id": "yapex_ob",
            "intent": "raw",
            "title": draft_raw["title"],
            "page_type": draft_raw["page_type"],
            "category": draft_raw["category"],
            "target_name": draft_raw["target_name"],
            "tags": draft_raw["tags"],
            "sources": draft_raw["sources"],
            "summary": draft_raw["summary"],
            "markdown": draft_raw["markdown"],
        },
    )
    assert r_raw.status_code == 200
    run_raw = r_raw.json()
    assert run_raw["status"] == "committed"
    assert run_raw["commit_before"] != run_raw["commit_after"]
    assert "+" in run_raw["diff_summary"]
    assert run_raw["lint_report"]["engine"] == "lint_extended"
    assert run_raw["lint_report"]["regressed"] is False
    assert any(p.startswith("raw/ideas/对话产出/") for p in run_raw["target_paths"])
    assert (ob_repo / "raw" / "ideas" / "对话产出" / "对话沉淀快照.md").is_file()
    assert "idea[对话产出]" in (ob_repo / "log.md").read_text(encoding="utf-8")

    # 2. Apply intent=update_live (append-only on existing entity)
    r_upd = client.post(
        "/api/writeback/apply",
        json={
            "wiki_id": "yapex_ob",
            "intent": "update_live",
            "title": "测试公司更新",
            "page_type": "entity",
            "target_name": "测试公司",
            "tags": ["company"],
            "sources": ["会话:ai-desk"],
            "markdown": "新增一线核查：参考 [[护城河]] 与 [[自由现金流]]。",
        },
    )
    assert r_upd.status_code == 200
    run_upd = r_upd.json()
    assert run_upd["status"] == "committed"
    entity_text = (ob_repo / "entities" / "测试公司.md").read_text(encoding="utf-8")
    assert "原始内容保留段" in entity_text
    assert "## 更新 " in entity_text
    assert "新增一线核查" in entity_text

    # 3. Apply intent=new_topic (research page + index.md registration) and revert it
    r_topic = client.post(
        "/api/writeback/apply",
        json={
            "wiki_id": "yapex_ob",
            "intent": "new_topic",
            "title": "测试专题",
            "page_type": "research",
            "target_name": "测试专题",
            "tags": ["methodology"],
            "sources": ["会话:ai-desk"],
            "summary": "专题一句话摘要",
            "markdown": "# 测试专题\n\n围绕 [[测试公司]] 与 [[护城河]] 的新专题分析。",
        },
    )
    assert r_topic.status_code == 200
    run_topic = r_topic.json()
    assert run_topic["status"] == "committed"
    topic_file = ob_repo / "research" / "测试专题.md"
    assert topic_file.is_file()
    assert "[[测试专题]]" in (ob_repo / "index.md").read_text(encoding="utf-8")

    # Revert the new_topic commit
    rev = client.post(f"/api/writeback/runs/{run_topic['id']}/revert")
    assert rev.status_code == 200
    reverted = rev.json()
    assert reverted["status"] == "reverted"
    assert reverted["revert_commit"]
    assert not topic_file.exists()

    # List runs
    runs_resp = client.get("/api/writeback/runs", params={"wiki_id": "yapex_ob"})
    assert runs_resp.status_code == 200
    assert len(runs_resp.json()["runs"]) == 3


def test_warren_buffett_adapter_writeback_and_revert(tmp_path: Path, monkeypatch) -> None:
    buffett_repo = _build_buffett_repo(tmp_path / "buffett_sim")
    client, _ = _setup_client(
        tmp_path,
        [
            {
                "id": "warren_buffett_wiki",
                "name": "模拟巴菲特库",
                "root_path": str(buffett_repo),
                "entry_page": "index.md",
                "schema_page": "SCHEMA.md",
                "agents_page": "",
                "log_page": "wiki/log.md",
            }
        ],
        monkeypatch,
    )

    resp = client.post(
        "/api/writeback/apply",
        json={
            "wiki_id": "warren_buffett_wiki",
            "intent": "new_topic",
            "title": "保险浮存金专题",
            "page_type": "research",
            "target_name": "保险浮存金专题",
            "tags": ["valuation"],
            "sources": ["会话:ai-desk"],
            "markdown": "# 保险浮存金专题\n\n关联 [[安全边际]] 与 [[index]] 的分析。",
        },
    )
    assert resp.status_code == 200
    run = resp.json()
    assert run["status"] == "committed"
    assert run["lint_report"]["engine"] == "builtin"
    res_file = buffett_repo / "wiki" / "research" / "保险浮存金专题.md"
    assert res_file.is_file()
    log_text = (buffett_repo / "wiki" / "log.md").read_text(encoding="utf-8")
    assert "**操作**:" in log_text
    assert "保险浮存金专题" in log_text

    rev = client.post(f"/api/writeback/runs/{run['id']}/revert")
    assert rev.status_code == 200
    assert rev.json()["status"] == "reverted"
    assert not res_file.exists()


def test_writeback_stages_only_touched_files_preserving_unrelated_dirty(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_ob_repo(tmp_path / "yapex_ob_dirty")
    tracked_dirty = ob_repo / "concepts" / "护城河.md"
    original_tracked = tracked_dirty.read_text(encoding="utf-8")
    tracked_dirty.write_text(original_tracked + "\n未提交的外部修改\n", encoding="utf-8")
    untracked_file = ob_repo / "unrelated_note.md"
    untracked_file.write_text("# Untracked\n不应被自动提交。\n", encoding="utf-8")

    client, _ = _setup_client(
        tmp_path,
        [
            {
                "id": "yapex_ob",
                "name": "模拟 OB 库",
                "root_path": str(ob_repo),
                "entry_page": "index.md",
                "schema_page": "SCHEMA.md",
                "agents_page": "AGENTS.md",
                "log_page": "log.md",
            }
        ],
        monkeypatch,
    )

    resp = client.post(
        "/api/writeback/apply",
        json={
            "wiki_id": "yapex_ob",
            "intent": "raw",
            "title": "隔离提交验证",
            "category": "对话产出",
            "target_name": "隔离提交验证",
            "tags": ["methodology"],
            "sources": ["会话:ai-desk"],
            "markdown": "# 隔离提交验证\n\n仅提交本次落盘文件，引用 [[测试公司]] 与 [[自由现金流]]。",
        },
    )
    assert resp.status_code == 200
    run = resp.json()
    assert run["status"] == "committed"

    committed_files = _git(ob_repo, "show", "--name-only", "--pretty=format:", run["commit_after"]).splitlines()
    assert "unrelated_note.md" not in committed_files
    assert "concepts/护城河.md" not in committed_files
    assert untracked_file.is_file()
    assert "未提交的外部修改" in tracked_dirty.read_text(encoding="utf-8")


def test_writeback_revert_conflict_aborts_cleanly(tmp_path: Path, monkeypatch) -> None:
    ob_repo = _build_ob_repo(tmp_path / "yapex_ob_conflict")
    client, _ = _setup_client(
        tmp_path,
        [
            {
                "id": "yapex_ob",
                "name": "模拟 OB 库",
                "root_path": str(ob_repo),
                "entry_page": "index.md",
                "schema_page": "SCHEMA.md",
                "agents_page": "AGENTS.md",
                "log_page": "log.md",
            }
        ],
        monkeypatch,
    )

    resp = client.post(
        "/api/writeback/apply",
        json={
            "wiki_id": "yapex_ob",
            "intent": "update_live",
            "title": "冲突测试更新",
            "page_type": "entity",
            "target_name": "测试公司",
            "tags": ["company"],
            "sources": ["会话:ai-desk"],
            "markdown": "第一版写入内容：锚定 [[护城河]] 与 [[自由现金流]]。",
        },
    )
    assert resp.status_code == 200
    run_id = resp.json()["id"]

    # Overwrite the exact same file with conflicting commit
    entity_path = ob_repo / "entities" / "测试公司.md"
    entity_path.write_text(
        "---\ntitle: 测试公司\ncreated: 2026-01-01\nupdated: 2026-12-18\ntype: entity\ntags: [company]\nsources: []\n---\n\n# 完全重写冲突行\n\n[[护城河]] [[自由现金流]]\n",
        encoding="utf-8",
    )
    _git(ob_repo, "add", "entities/测试公司.md")
    _git(ob_repo, "commit", "-m", "conflicting manual edit")

    rev = client.post(f"/api/writeback/runs/{run_id}/revert")
    assert rev.status_code == 409
    assert not (ob_repo / ".git" / "REVERT_HEAD").exists()
