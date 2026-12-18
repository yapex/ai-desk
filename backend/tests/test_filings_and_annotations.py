"""Tests for Phase 3 ir-materials discovery, PyMuPDF inspector, sliding-window prepass, on-demand annotations, and filing Q&A."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pymupdf
from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.filings import locate_quote_rects
from wiki_desk.server import create_app


def _create_synthetic_pdf(pdf_path: Path) -> None:
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page_texts = {
        1: "腾讯控股 2026年中期报告\n本报告仅供投资者参考。\n",
        2: "财务摘要 (Financial Highlights)\n营业收入达到人民币 3,200 亿元，同比增长 11%。非国际财务报告准则经营盈利增长 8%。\n",
        3: "主席报告\n公司持续加大在人工智能与云计算基础设施上的投入，同时保持核心社交生态稳健增长。\n",
        4: "业务回顾\n本土市场游戏收入同比增长 11%，视频号用户使用时长同比提升 20%，广告曝光量增长 50%。\n",
        5: "管理层讨论与分析 (MD&A)\n第三季度计提资本开支达人民币 814.33 亿元，同比增长 35%。\n管理层强调现金口径资本开支已在峰值区间波动，预计 2028 年起逐步下降。\n",
        6: "成本与费用分析\n营销服务毛利率由 57% 调整至 52%，主要受 AI 算力折旧与短剧内容前置投入影响。\n",
        7: "研发投入\n本期研发开支占收入比重维持在 10.2%，重点投向混元大模型及云原生底座。\n",
        8: "分部资料与收入构成\n增值服务分部收入占比 48%，网络广告分部收入占比 19%，金融科技及企业服务占比 31%。\n",
        9: "现金流量表\n单季经营现金流受预付算力采购影响下降，剔除预付后自由现金流仍保持正值。\n",
        10: "附注与治理\nPwC 出具标准无保留审计意见，本报告期内未见非豁免关联交易违规事项。\n",
    }
    for i in range(1, 11):
        page = doc.new_page(width=595, height=842)
        y = 72
        for line in page_texts[i].strip().splitlines():
            page.insert_text((60, y), line, fontname="china-s", fontsize=11)
            y += 24
    doc.set_toc(
        [
            [1, "公司简介与业务概览", 1],
            [1, "财务摘要 (Financial Highlights)", 2],
            [1, "管理层讨论与分析 (MD&A)", 5],
            [1, "分部资料与收入构成", 8],
            [1, "现金流量表", 9],
        ]
    )
    doc.save(str(pdf_path))
    doc.close()


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for frame in raw_text.split("\n\n"):
        if not frame.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for ln in frame.splitlines():
            if ln.startswith("event:"):
                ev_name = ln[6:].strip()
            elif ln.startswith("data:"):
                data_lines.append(ln[5:].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def _setup_env(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path]:
    wiki_root = tmp_path / "wiki"
    (wiki_root / "entities").mkdir(parents=True)
    (wiki_root / "research").mkdir(parents=True)
    (wiki_root / "index.md").write_text("# Index\n\n- [[腾讯控股]]\n- [[腾讯资本开支]]\n", encoding="utf-8")
    (wiki_root / "entities" / "腾讯控股.md").write_text(
        "---\ntitle: 腾讯控股\ncreated: 2026-08-30\nupdated: 2026-12-09\ntype: entity\ntags: [company, hk-stock]\nsources: [~/workspace/ir-materials/hk00700/]\n---\n\n# 腾讯控股（0700.HK）\n\n核心判定：营销毛利率 57%→52% 系 AI 算力与短剧前置所致；[[腾讯资本开支]] 关注峰值波动与现金流。\n",
        encoding="utf-8",
    )
    (wiki_root / "research" / "腾讯资本开支.md").write_text(
        "---\ntitle: 腾讯资本开支\ncreated: 2026-10-01\nupdated: 2026-12-09\ntype: research\ntags: [company]\nsources: [entities/腾讯控股.md]\n---\n\n# 腾讯资本开支\n\n跟踪计提与现金口径分化。\n",
        encoding="utf-8",
    )

    ir_dir = tmp_path / "ir_materials"
    hk700 = ir_dir / "hk00700"
    (hk700 / "transcripts").mkdir(parents=True)
    pdf_path = hk700 / "00700_腾讯控股_2026_interim.pdf"
    _create_synthetic_pdf(pdf_path)
    (hk700 / "00700_腾讯控股_2026_interim.txt").write_text("配套提取文本\n", encoding="utf-8")
    (hk700 / "transcripts" / "2026Q3_transcript.md").write_text("# 2026Q3 电话会纪要\n管理层强调 AI 算力投入节奏。\n", encoding="utf-8")
    (hk700 / "腾讯控股_2026Q3财报拆解.html").write_text("<html><body><h1>腾讯控股拆解</h1></body></html>", encoding="utf-8")

    # Outside file for path traversal test
    (tmp_path / "secret.pdf").write_text("secret", encoding="utf-8")

    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_IR_MATERIALS_DIR", str(ir_dir))
    monkeypatch.setenv(
        "WIKI_DESK_WIKIS_JSON",
        json.dumps([{"id": "w1", "name": "Test Wiki", "root_path": str(wiki_root)}]),
    )
    return wiki_root, ir_dir, pdf_path


def test_entity_materials_discovery_meta_and_security(tmp_path: Path, monkeypatch) -> None:
    _, ir_dir, pdf_path = _setup_env(tmp_path, monkeypatch)
    app = create_app(Settings(data_dir=tmp_path / "state", ir_materials_dir=ir_dir))
    client = TestClient(app)

    mat = client.get("/api/wikis/w1/materials", params={"path": "entities/腾讯控股.md"})
    assert mat.status_code == 200
    mdata = mat.json()
    assert "hk00700" in mdata["matched_codes"]
    kinds = {item["kind"] for item in mdata["materials"]}
    assert kinds == {"pdf", "transcript", "report"}
    # Companion .txt of .pdf should not clutter materials list
    assert not any(item["name"].endswith(".txt") for item in mdata["materials"])

    cat = client.get("/api/filings/catalog")
    assert cat.status_code == 200
    codes = [c["code"] for c in cat.json()["companies"]]
    assert "hk00700" in codes

    rel_pdf = "hk00700/00700_腾讯控股_2026_interim.pdf"
    meta = client.get("/api/filings/meta", params={"path": rel_pdf, "wiki_id": "w1"})
    assert meta.status_code == 200
    meta_json = meta.json()
    assert meta_json["page_count"] == 10
    assert meta_json["matched_entity_path"] == "entities/腾讯控股.md"
    assert meta_json["matched_entity_title"]
    assert len(meta_json["toc"]) == 5
    core_pages = {s["page"] for s in meta_json["core_sections"]}
    assert 5 in core_pages
    assert 8 in core_pages
    assert 5 in meta_json["recommended_prepass_pages"]

    file_resp = client.get("/api/filings/file", params={"path": rel_pdf})
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"].startswith("application/pdf")

    sec_resp = client.get("/api/filings/file", params={"path": "../secret.pdf"})
    assert sec_resp.status_code == 403

    # Traditional Chinese HKEX TOC detection
    tc_pdf = ir_dir / "hk00700" / "00700_tc_an.pdf"
    doc = pymupdf.open()
    for i in range(1, 6):
        doc.new_page()
    doc.set_toc(
        [
            [1, "財務概要", 2],
            [1, "管理層討論及分析\r", 3],
            [1, "綜合現金流量表", 5],
        ]
    )
    doc.save(str(tc_pdf))
    doc.close()
    tc_meta = client.get("/api/filings/meta", params={"path": "hk00700/00700_tc_an.pdf", "wiki_id": "w1"})
    assert tc_meta.status_code == 200
    tc_pages = {s["page"] for s in tc_meta.json()["core_sections"]}
    assert {2, 3, 5}.issubset(tc_pages)


def test_locate_quote_rects_on_generated_pdf(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    _create_synthetic_pdf(pdf_path)

    res = locate_quote_rects(pdf_path, 5, "第三季度计提资本开支达人民币 814.33 亿元")
    assert res["matched"] is True
    assert len(res["rects"]) >= 1
    r = res["rects"][0]
    assert 0.0 <= r["x"] <= 1.0
    assert 0.0 <= r["y"] <= 1.0
    assert 0.0 < r["w"] <= 1.0
    assert 0.0 < r["h"] <= 1.0


def test_on_demand_annotate_page_and_wiki_echo_resolution(tmp_path: Path, monkeypatch) -> None:
    _, ir_dir, _ = _setup_env(tmp_path, monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            payload = {
                "annotations": [
                    {
                        "quote": "第三季度计提资本开支达人民币 814.33 亿元，同比增长 35%",
                        "category": "corroborate",
                        "reason": "印证 Wiki 中关于 Q3 计提 capex 814.33 亿及峰值波动的判定。",
                        "echoes_wiki_paths": ["腾讯控股", "research/腾讯资本开支.md"],
                    },
                    {
                        "quote": "预计 2028 年起逐步下降",
                        "category": "drift",
                        "reason": "管理层叙事由一次性计提切向现金口径峰值波动口径。",
                        "echoes_wiki_paths": ["腾讯资本开支"],
                    },
                ]
            }
            sse = (
                f"data: {json.dumps({'choices': [{'delta': {'content': json.dumps(payload, ensure_ascii=False)}}]}, ensure_ascii=False)}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    app = create_app(
        Settings(data_dir=tmp_path / "state", ir_materials_dir=ir_dir),
        llm_transport=httpx.MockTransport(handler),
    )
    client = TestClient(app)
    client.put(
        "/api/settings",
        json={"default_profile_id": "builtin-magpie", "task_routes": {"annotate": "builtin-magpie"}},
    )

    rel_pdf = "hk00700/00700_腾讯控股_2026_interim.pdf"
    res = client.post(
        "/api/filings/annotate-page",
        json={
            "wiki_id": "w1",
            "entity_path": "entities/腾讯控股.md",
            "filing_path": rel_pdf,
            "page_number": 5,
        },
    )
    assert res.status_code == 200
    body = res.json()
    anns = body["annotations"]
    assert len(anns) == 2
    assert anns[0]["source_mode"] == "on_demand"
    assert anns[0]["locator"]["matched"] is True
    assert len(anns[0]["locator"]["rects"]) >= 1
    assert "entities/腾讯控股.md" in anns[0]["echoes_wiki_paths"]
    assert "research/腾讯资本开支.md" in anns[0]["echoes_wiki_paths"]

    listed = client.get(
        "/api/filings/annotations",
        params={"wiki_id": "w1", "filing_path": rel_pdf, "entity_path": "entities/腾讯控股.md"},
    )
    assert listed.status_code == 200
    assert len(listed.json()["annotations"]) == 2
    assert 5 in listed.json()["scanned_pages"]

    del_resp = client.delete(f"/api/filings/annotations/{anns[0]['id']}")
    assert del_resp.status_code == 200
    listed2 = client.get(
        "/api/filings/annotations",
        params={"wiki_id": "w1", "filing_path": rel_pdf, "entity_path": "entities/腾讯控股.md"},
    )
    assert len(listed2.json()["annotations"]) == 1


def test_sliding_window_prepass_dedup_and_filing_qa(tmp_path: Path, monkeypatch) -> None:
    _, ir_dir, _ = _setup_env(tmp_path, monkeypatch)
    seen_prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            req_json = json.loads(request.content.decode("utf-8"))
            user_content = req_json["messages"][-1]["content"]
            seen_prompts.append(user_content)
            if "annotations" in req_json["messages"][0]["content"] or "JSON" in user_content:
                payload = {
                    "annotations": [
                        {
                            "quote": "营业收入达到人民币 3,200 亿元",
                            "category": "corroborate",
                            "reason": "营收与基本盘稳健增长口径一致。",
                            "echoes_wiki_paths": ["entities/腾讯控股.md"],
                        }
                    ]
                }
                reply = json.dumps(payload, ensure_ascii=False)
            else:
                reply = "依据财报第 5 页披露，暂未触发 [[腾讯控股]] 证伪条件。"
            sse = (
                f"data: {json.dumps({'choices': [{'delta': {'content': reply}}]}, ensure_ascii=False)}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    app = create_app(
        Settings(data_dir=tmp_path / "state", ir_materials_dir=ir_dir),
        llm_transport=httpx.MockTransport(handler),
    )
    with TestClient(app) as client:
        client.put(
            "/api/settings",
            json={
                "default_profile_id": "builtin-magpie",
                "task_routes": {"qa": "builtin-magpie", "annotate": "builtin-magpie"},
            },
        )
        rel_pdf = "hk00700/00700_腾讯控股_2026_interim.pdf"

        pre1 = client.post(
            "/api/filings/prepass",
            json={
                "wiki_id": "w1",
                "entity_path": "entities/腾讯控股.md",
                "filing_path": rel_pdf,
                "current_page": 1,
                "window_ahead": 3,
                "include_core": True,
            },
        )
        assert pre1.status_code == 200
        q1 = pre1.json()["queued_pages"]
        assert 1 in q1 and 4 in q1 and 5 in q1

        # Wait for background tasks to finish via manager
        import time

        for _ in range(40):
            st = client.get(
                "/api/filings/annotations",
                params={"wiki_id": "w1", "filing_path": rel_pdf, "entity_path": "entities/腾讯控股.md"},
            ).json()
            if all(p in st["scanned_pages"] for p in q1) and not st["inflight_pages"]:
                break
            time.sleep(0.05)

        # Re-triggering same window must deduplicate completely
        pre2 = client.post(
            "/api/filings/prepass",
            json={
                "wiki_id": "w1",
                "entity_path": "entities/腾讯控股.md",
                "filing_path": rel_pdf,
                "current_page": 1,
                "window_ahead": 3,
                "include_core": True,
            },
        )
        assert pre2.status_code == 200
        assert pre2.json()["queued_pages"] == []

        # Ask Q&A in filing scope
        ask_resp = client.post(
            "/api/qa/ask",
            json={
                "scope_type": "filing",
                "scope_id": "w1",
                "filing_path": rel_pdf,
                "page_number": 5,
                "entity_path": "entities/腾讯控股.md",
                "quote": "第三季度计提资本开支达人民币 814.33 亿元",
                "question": "这条披露是否触发证伪？",
            },
        )
        assert ask_resp.status_code == 200
        events = _parse_sse(ask_resp.text)
        done = next(p for name, p in events if name == "done")
        assert "腾讯控股" in done["message"]["content"]
        # Prompt included both filing page text and entity wiki judgment
        assert "814.33" in seen_prompts[-1]
        assert "AI 算力" in seen_prompts[-1]


def test_default_annotate_route_and_filing_prefs_persistence(tmp_path: Path, monkeypatch) -> None:
    _, ir_dir, _ = _setup_env(tmp_path, monkeypatch)
    app = create_app(Settings(data_dir=tmp_path / "state", ir_materials_dir=ir_dir))
    client = TestClient(app)

    cfg = client.get("/api/config").json()
    profile_by_id = {p["id"]: p for p in cfg["llm_profiles"]}
    assert "builtin-magpie-flash" in profile_by_id
    flash_prof = profile_by_id["builtin-magpie-flash"]
    assert flash_prof["model"] == "tokenhub/hy4-flash"
    assert flash_prof["reasoning_effort"] == "none"
    assert cfg["task_routes"]["annotate"] == "builtin-magpie-flash"

    prefs = cfg["filing_prefs"]
    assert prefs["scan_mode"] == "sliding_window"
    assert prefs["auto_prepass"] is True
    assert prefs["lookahead_pages"] == 5
    assert prefs["include_core_sections"] is True
    assert prefs["concurrency"] == 4
    assert prefs["max_annotations_per_page"] == 4
    assert prefs["min_page_chars"] == 60
    assert prefs["default_categories"] == ["corroborate", "falsify", "drift", "risk"]

    upd = client.put(
        "/api/settings",
        json={
            "filing_prefs": {
                "scan_mode": "full_doc_on_open",
                "lookahead_pages": 99,
                "concurrency": 99,
                "max_annotations_per_page": 2,
                "min_page_chars": 80,
                "default_categories": ["falsify", "risk", "invalid_cat"],
            }
        },
    )
    assert upd.status_code == 200
    cfg2 = client.get("/api/config").json()
    p2 = cfg2["filing_prefs"]
    assert p2["scan_mode"] == "full_doc_on_open"
    assert p2["lookahead_pages"] == 15
    assert p2["concurrency"] == 8
    assert p2["max_annotations_per_page"] == 2
    assert p2["min_page_chars"] == 80
    assert p2["default_categories"] == ["falsify", "risk"]


def test_prepass_lookahead_5_priority_entity_inference_and_error_tracking(tmp_path: Path, monkeypatch) -> None:
    _, ir_dir, _ = _setup_env(tmp_path, monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            req_json = json.loads(request.content.decode("utf-8"))
            user_content = req_json["messages"][-1]["content"]
            if "第 3 页" in user_content:
                return httpx.Response(500, json={"error": {"message": "upstream boom"}})
            if "第 4 页" in user_content:
                sse = (
                    f"data: {json.dumps({'choices': [{'delta': {'content': 'not valid json reply'}}]}, ensure_ascii=False)}\n\n"
                    "data: [DONE]\n\n"
                )
                return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
            payload = {
                "annotations": [
                    {
                        "quote": "营业收入达到人民币 3,200 亿元",
                        "category": "corroborate",
                        "reason": "营收与基本盘稳健增长口径一致。",
                        "echoes_wiki_paths": ["腾讯控股"],
                    }
                ]
            }
            sse = (
                f"data: {json.dumps({'choices': [{'delta': {'content': json.dumps(payload, ensure_ascii=False)}}]}, ensure_ascii=False)}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    app = create_app(
        Settings(data_dir=tmp_path / "state", ir_materials_dir=ir_dir),
        llm_transport=httpx.MockTransport(handler),
    )
    with TestClient(app) as client:
        client.put("/api/settings", json={"filing_prefs": {"min_page_chars": 30}})
        rel_pdf = "hk00700/00700_腾讯控股_2026_interim.pdf"
        pre = client.post(
            "/api/filings/prepass",
            json={
                "wiki_id": "w1",
                "entity_path": "",
                "filing_path": rel_pdf,
                "current_page": 2,
                "include_core": True,
            },
        )
        assert pre.status_code == 200
        q_pages = pre.json()["queued_pages"]
        assert q_pages[:6] == [2, 3, 4, 5, 6, 7]

        import time

        st: dict[str, Any] = {}
        for _ in range(60):
            st = client.get(
                "/api/filings/annotations",
                params={"wiki_id": "w1", "filing_path": rel_pdf, "entity_path": ""},
            ).json()
            if not st["inflight_pages"]:
                break
            time.sleep(0.05)

        assert st["resolved_entity_path"] == "entities/腾讯控股.md"
        scans_by_pg = {row["page_number"]: row for row in st["page_scans"]}
        assert scans_by_pg[3]["status"] == "error"
        assert "500" in scans_by_pg[3]["error_msg"] or "boom" in scans_by_pg[3]["error_msg"] or scans_by_pg[3]["error_msg"]
        assert scans_by_pg[4]["status"] == "error"
        assert scans_by_pg[4]["error_msg"]
        assert 3 not in st["scanned_pages"]
        assert 4 not in st["scanned_pages"]
        assert st["summary"]["error_pages"] == 2

        # Failed pages must be re-queued on next prepass
        pre2 = client.post(
            "/api/filings/prepass",
            json={
                "wiki_id": "w1",
                "entity_path": "",
                "filing_path": rel_pdf,
                "current_page": 2,
                "include_core": False,
            },
        )
        assert pre2.status_code == 200
        assert set(pre2.json()["queued_pages"]) == {3, 4}


def test_full_document_scan_all_retry_failed_and_cancel(tmp_path: Path, monkeypatch) -> None:
    _, ir_dir, _ = _setup_env(tmp_path, monkeypatch)
    fail_p6_once = {"done": False}
    slow_mode = {"enabled": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            import time

            if slow_mode["enabled"]:
                time.sleep(0.25)
            req_json = json.loads(request.content.decode("utf-8"))
            user_content = req_json["messages"][-1]["content"]
            if "第 6 页" in user_content and not fail_p6_once["done"]:
                fail_p6_once["done"] = True
                return httpx.Response(500, json={"error": {"message": "transient error p6"}})
            payload = {
                "annotations": [
                    {
                        "quote": "营销服务毛利率由 57% 调整至 52%",
                        "category": "risk",
                        "reason": "毛利率波动需持续跟踪。",
                        "echoes_wiki_paths": ["entities/腾讯控股.md"],
                    }
                ]
            } if "第 6 页" in user_content else {"annotations": []}
            sse = (
                f"data: {json.dumps({'choices': [{'delta': {'content': json.dumps(payload, ensure_ascii=False)}}]}, ensure_ascii=False)}\n\n"
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    app = create_app(
        Settings(data_dir=tmp_path / "state", ir_materials_dir=ir_dir),
        llm_transport=httpx.MockTransport(handler),
    )
    with TestClient(app) as client:
        client.put("/api/settings", json={"filing_prefs": {"min_page_chars": 30}})
        rel_pdf = "hk00700/00700_腾讯控股_2026_interim.pdf"
        scan_resp = client.post(
            "/api/filings/scan-all",
            json={
                "wiki_id": "w1",
                "filing_path": rel_pdf,
                "force": True,
                "concurrency": 3,
            },
        )
        assert scan_resp.status_code == 200

        import time

        st: dict[str, Any] = {}
        for _ in range(80):
            st = client.get(
                "/api/filings/annotations",
                params={"wiki_id": "w1", "filing_path": rel_pdf},
            ).json()
            if not (st.get("job") or {}).get("running") and not st["inflight_pages"]:
                break
            time.sleep(0.05)

        assert st["summary"]["total_pages"] == 10
        assert st["summary"]["error_pages"] == 1
        assert st["summary"]["ok_pages"] + st["summary"]["empty_pages"] == 9

        # Retry failed pages only
        retry_resp = client.post(
            "/api/filings/scan-all",
            json={
                "wiki_id": "w1",
                "filing_path": rel_pdf,
                "retry_failed_only": True,
                "concurrency": 3,
            },
        )
        assert retry_resp.status_code == 200

        for _ in range(80):
            st = client.get(
                "/api/filings/annotations",
                params={"wiki_id": "w1", "filing_path": rel_pdf},
            ).json()
            if not (st.get("job") or {}).get("running") and not st["inflight_pages"]:
                break
            time.sleep(0.05)

        assert st["summary"]["error_pages"] == 0
        assert st["summary"]["ok_pages"] + st["summary"]["empty_pages"] == 10
        assert st["summary"]["coverage_pct"] == 100.0
        p6_anns = [a for a in st["annotations"] if a["page_number"] == 6]
        assert len(p6_anns) == 1
        assert p6_anns[0]["source_mode"] == "full_scan"

        # Cancel flow must not record cancelled pages as errors
        slow_mode["enabled"] = True
        scan2 = client.post(
            "/api/filings/scan-all",
            json={"wiki_id": "w1", "filing_path": rel_pdf, "force": True, "concurrency": 2},
        )
        assert scan2.status_code == 200
        time.sleep(0.08)
        cancel_resp = client.post(
            "/api/filings/scan-cancel",
            json={"wiki_id": "w1", "filing_path": rel_pdf},
        )
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["ok"] is True

        for _ in range(40):
            st_cancel = client.get(
                "/api/filings/annotations",
                params={"wiki_id": "w1", "filing_path": rel_pdf},
            ).json()
            if not (st_cancel.get("job") or {}).get("running") and not st_cancel["inflight_pages"]:
                break
            time.sleep(0.05)

        assert st_cancel["summary"]["error_pages"] == 0

