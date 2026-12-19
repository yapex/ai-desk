"""Tests for wiki-desk Route A (.md-first) MinerU integration and PyMuPDF fallback."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pymupdf
from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.filings import extract_pdf_page_text_prefer_md
from wiki_desk.server import create_app


def _make_pdf(path: Path, pages: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    try:
        for text in pages:
            p = doc.new_page(width=595, height=842)
            p.insert_text((50, 72), text, fontname="china-s", fontsize=11)
        doc.save(str(path))
    finally:
        doc.close()
    return path


def _setup_wiki_and_ir(tmp_path: Path, *, with_md: bool = False, with_txt: bool = False) -> tuple[Settings, Path]:
    wiki_root = tmp_path / "wiki"
    (wiki_root / "entities").mkdir(parents=True)
    (wiki_root / "index.md").write_text("# Index\n\n- [[港交所]]\n", encoding="utf-8")
    (wiki_root / "entities" / "港交所.md").write_text(
        "---\ntitle: 港交所\ncreated: 2026-12-01\nupdated: 2026-12-01\ntype: entity\ntags: [hk-stock]\nsources: [~/workspace/ir-materials/hk00388/]\n---\n\n# 港交所（0388.HK）\n",
        encoding="utf-8",
    )
    ir_root = tmp_path / "ir_materials"
    hk = ir_root / "hk00388"
    pdf = _make_pdf(
        hk / "00388_hkex_2025_an.pdf",
        ["第1页 財務摘要 2025", "第2页 綜合收益表 29,161 11,116"],
    )
    if with_md:
        pdf.with_suffix(".md").write_text(
            "<!-- page: 1 -->\n\n## 財務摘要\n\n2025 摘要。\n\n<!-- page: 2 -->\n\n## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |\n",
            encoding="utf-8",
        )
    if with_txt:
        pdf.with_suffix(".txt").write_text("legacy plain text\n", encoding="utf-8")
    settings = Settings(
        data_dir=tmp_path / "state",
        ir_materials_dir=ir_root,
    )
    return settings, pdf


def test_catalog_folds_sibling_md_and_sets_has_markdown(tmp_path: Path) -> None:
    settings, _ = _setup_wiki_and_ir(tmp_path, with_md=True, with_txt=True)
    client = TestClient(create_app(settings))
    resp = client.get("/api/filings/catalog")
    assert resp.status_code == 200
    companies = resp.json()["companies"]
    assert len(companies) == 1
    files = companies[0]["files"]
    assert len(files) == 1
    assert files[0]["kind"] == "pdf"
    assert files[0]["has_markdown"] is True


def test_get_filing_markdown_reads_sibling_md_without_calling_mineru(tmp_path: Path, monkeypatch) -> None:
    import wiki_desk.mineru_client as mc

    called = {"count": 0}

    def _boom(request: httpx.Request) -> httpx.Response:
        called["count"] += 1
        raise AssertionError("mineru should not be called when sibling .md exists")

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_boom))
    settings, _ = _setup_wiki_and_ir(tmp_path, with_md=True)
    settings.mineru_service_url = "http://mineru.local"
    client = TestClient(create_app(settings))

    resp = client.get("/api/filings/markdown", params={"path": "hk00388/00388_hkex_2025_an.pdf"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "sibling_md"
    assert "29,161" in data["content"]
    assert called["count"] == 0


def test_get_filing_markdown_calls_mineru_and_persists_sibling_md(tmp_path: Path, monkeypatch) -> None:
    import wiki_desk.mineru_client as mc

    calls: list[dict] = []

    def _mock(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "markdown": "## 綜合收益表\n\n| 收入 | 29,161 |",
                "pages": [
                    {"page_number": 1, "markdown": "## 封面\n\nHKEX 2025"},
                    {"page_number": 2, "markdown": "## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |"},
                ],
                "assets": [],
                "meta": {"cached": False, "effective_tier": "standard", "page_count": 2},
            },
        )

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_mock))
    settings, pdf = _setup_wiki_and_ir(tmp_path, with_md=False)
    settings.mineru_service_url = "http://mineru.local"
    client = TestClient(create_app(settings))

    r1 = client.get("/api/filings/markdown", params={"path": "hk00388/00388_hkex_2025_an.pdf"})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["source"] == "mineru"
    assert d1["effective_tier"] == "standard"
    assert len(calls) == 1 and calls[0]["priority"] == "high"
    assert pdf.with_suffix(".md").is_file()
    assert "<!-- page: 2 -->" in d1["content"]

    r2 = client.get("/api/filings/markdown", params={"path": "hk00388/00388_hkex_2025_an.pdf"})
    assert r2.status_code == 200
    assert r2.json()["source"] == "sibling_md"
    assert len(calls) == 1


def test_get_filing_markdown_falls_back_when_mineru_offline(tmp_path: Path, monkeypatch) -> None:
    import wiki_desk.mineru_client as mc

    def _offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_offline))

    # Case 1: sibling .txt exists
    settings_txt, pdf_txt = _setup_wiki_and_ir(tmp_path / "with_txt", with_md=False, with_txt=True)
    settings_txt.mineru_service_url = "http://mineru.local"
    c1 = TestClient(create_app(settings_txt))
    r1 = c1.get("/api/filings/markdown", params={"path": "hk00388/00388_hkex_2025_an.pdf"})
    assert r1.status_code == 200
    assert r1.json()["source"] == "sibling_txt"
    assert "legacy plain text" in r1.json()["content"]
    assert not pdf_txt.with_suffix(".md").exists()

    # Case 2: neither .md nor .txt -> PyMuPDF fallback without persisting .md
    settings_py, pdf_py = _setup_wiki_and_ir(tmp_path / "no_txt", with_md=False, with_txt=False)
    settings_py.mineru_service_url = "http://mineru.local"
    c2 = TestClient(create_app(settings_py))
    r2 = c2.get("/api/filings/markdown", params={"path": "hk00388/00388_hkex_2025_an.pdf"})
    assert r2.status_code == 200
    assert r2.json()["source"] == "pymupdf_fallback"
    assert "29,161" in r2.json()["content"]
    assert not pdf_py.with_suffix(".md").exists()


def test_extract_pdf_page_text_slices_sibling_md_page_marker(tmp_path: Path) -> None:
    settings, pdf = _setup_wiki_and_ir(tmp_path, with_md=True)
    page2 = extract_pdf_page_text_prefer_md(settings, pdf, 2)
    assert page2["page_number"] == 2
    assert page2["source"] == "sibling_md"
    assert "| 收入 | 29,161 | 11,116 |" in page2["text"]
    assert "2025 摘要" not in page2["text"]


def test_ensure_filing_markdown_single_flight_and_no_tmp_leftovers(tmp_path: Path, monkeypatch) -> None:
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    import wiki_desk.mineru_client as mc
    from wiki_desk.filings import ensure_filing_markdown

    lock = threading.Lock()
    calls = {"count": 0}

    def _slow_mock(request: httpx.Request) -> httpx.Response:
        with lock:
            calls["count"] += 1
        time.sleep(0.08)
        return httpx.Response(
            200,
            json={
                "markdown": "## 封面",
                "pages": [{"page_number": 1, "markdown": "## 封面\n\n并发测试"}],
                "assets": [],
                "meta": {"cached": False, "effective_tier": "standard", "page_count": 1},
            },
        )

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_slow_mock))
    settings, pdf = _setup_wiki_and_ir(tmp_path, with_md=False)
    settings.mineru_service_url = "http://mineru.local"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(ensure_filing_markdown, settings, pdf)
        f2 = pool.submit(ensure_filing_markdown, settings, pdf)
        r1 = f1.result()
        r2 = f2.result()

    assert calls["count"] == 1
    assert {r1["source"], r2["source"]} == {"mineru", "sibling_md"}
    leftovers = [p.name for p in pdf.parent.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_locate_quote_in_markdown_and_qa_ask_injects_page2(tmp_path: Path) -> None:
    from wiki_desk.mineru_client import locate_quote_in_markdown

    md = (
        "<!-- page: 1 -->\n\n## 封面\n\n这是第 1 页封面说明。\n\n"
        "<!-- page: 2 -->\n\n## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |\n"
    )
    located = locate_quote_in_markdown(md, "29,161")
    assert located is not None
    pno, body = located
    assert pno == 2
    assert "綜合收益表" in body and "封面说明" not in body

    settings, _pdf = _setup_wiki_and_ir(tmp_path, with_md=True)
    wiki_root = tmp_path / "wiki"
    captured: list[str] = []

    async def _fake_t3_ask(**kwargs):
        captured.append(str(kwargs.get("prompt") or ""))
        return {"reply": "ok", "thread_id": "t-1", "thread_link": ""}

    app = create_app(settings, t3_ask_fn=_fake_t3_ask)
    client = TestClient(app)
    w_resp = client.post(
        "/api/wikis",
        json={"id": "w_test", "name": "Test Wiki", "root_path": str(wiki_root)},
    )
    assert w_resp.status_code in (200, 201)

    ask_resp = client.post(
        "/api/qa/ask",
        json={
            "scope_type": "filing",
            "scope_id": "w_test",
            "filing_path": "hk00388/00388_hkex_2025_an.pdf",
            "page_number": 0,
            "quote": "29,161 | 11,116",
            "question": "解释这一行的变化",
        },
    )
    assert ask_resp.status_code == 200
    assert "event: done" in ask_resp.text
    assert len(captured) == 1
    assert "綜合收益表" in captured[0]
    assert "2025 摘要" not in captured[0]


def test_parse_and_convert_deferred_section_splices_into_sibling_md(tmp_path: Path, monkeypatch) -> None:
    import wiki_desk.mineru_client as mc
    from wiki_desk.mineru_client import parse_deferred_sections, splice_deferred_section

    settings, pdf = _setup_wiki_and_ir(tmp_path, with_md=False)
    md_path = pdf.with_suffix(".md")
    initial_md = (
        "<!-- page: 1 -->\n\n## 財務摘要\n\n核心内容。\n\n"
        '<!-- section-deferred: id="sec-02" pages="2" title="企業管治報告" tier="C" -->\n'
    )
    md_path.write_text(initial_md, encoding="utf-8")

    defs = parse_deferred_sections(initial_md)
    assert defs == [{"id": "sec-02", "pages": "2", "title": "企業管治報告", "tier": "C"}]

    spliced_preview = splice_deferred_section(initial_md, "sec-02", [{"page_number": 2, "markdown": "## 企業管治報告\n\n正文"}])
    assert parse_deferred_sections(spliced_preview) == []
    assert "<!-- page: 2 -->" in spliced_preview

    calls: list[dict] = []

    def _mock_sec(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/convert":
            calls.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "markdown": "## 企業管治報告\n\n已按需转换完成。",
                    "pages": [{"page_number": 2, "markdown": "## 企業管治報告\n\n已按需转换完成。"}],
                    "assets": [],
                    "meta": {"cached": False, "effective_tier": "standard", "page_count": 2},
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_mock_sec))
    settings.mineru_service_url = "http://mineru.local"
    client = TestClient(create_app(settings))

    r = client.post(
        "/api/filings/markdown/convert-section",
        json={"path": "hk00388/00388_hkex_2025_an.pdf", "section_id": "sec-02", "page_range": "2"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "mineru_section"
    assert body["deferred_sections"] == []
    assert "已按需转换完成。" in body["content"]
    assert "核心内容。" in body["content"]
    assert len(calls) == 1 and calls[0]["page_range"] == "2" and calls[0]["priority"] == "high"
    assert "已按需转换完成。" in md_path.read_text(encoding="utf-8")


def test_get_filing_markdown_prefer_queue_enqueues_large_pdf_and_promotes_partial(
    tmp_path: Path, monkeypatch
) -> None:
    import wiki_desk.mineru_client as mc

    # Case 1: Large (>20p) unconverted PDF with prefer_queue=true returns queued_priority immediately.
    settings1, pdf1 = _setup_wiki_and_ir(tmp_path / "large", with_md=False)
    doc = pymupdf.open()
    for i in range(25):
        p = doc.new_page(width=595, height=842)
        p.insert_text((50, 72), f"Page {i + 1}", fontsize=11)
    doc.save(str(pdf1))
    doc.close()
    settings1.mineru_service_url = "http://mineru.local"
    seen: list[tuple[str, str]] = []

    def _mock_queue(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path == "/v1/queue/prioritize":
            return httpx.Response(
                200,
                json={
                    "pdf_path": str(pdf1.resolve()),
                    "action": "enqueued",
                    "tasks": [
                        {
                            "task_id": "t-a",
                            "status": "queued",
                            "priority_rank": -10,
                            "done_pages": 0,
                            "total_pages": 15,
                        }
                    ],
                },
            )
        if request.url.path == "/v1/queue/tasks":
            return httpx.Response(200, json=[])
        raise AssertionError(f"Unexpected call: {request.url.path}")

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_mock_queue))
    c1 = TestClient(create_app(settings1))
    r1 = c1.get(
        "/api/filings/markdown",
        params={"path": "hk00388/00388_hkex_2025_an.pdf", "prefer_queue": "true"},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["source"] == "queued_priority"
    assert d1["queue_progress"]["pending"] is True
    assert d1["queue_progress"]["is_urgent"] is True
    assert ("POST", "/v1/queue/prioritize") in seen

    # Case 2: Genuine partial sibling .md exists and background Tier B task is still queued -> auto-promotes!
    settings2, pdf2 = _setup_wiki_and_ir(tmp_path / "partial", with_md=False)
    pdf2.with_suffix(".md").write_text(
        "<!-- page: 1 -->\n\n## 財務摘要\n\n2025 摘要。\n\n"
        '<!-- section-deferred: id="sec-02" pages="2" title="附註" tier="B" -->\n',
        encoding="utf-8",
    )
    settings2.mineru_service_url = "http://mineru.local"
    seen2: list[tuple[str, str]] = []

    def _mock_promote(request: httpx.Request) -> httpx.Response:
        seen2.append((request.method, request.url.path))
        if request.url.path == "/v1/queue/tasks":
            return httpx.Response(
                200,
                json=[
                    {
                        "task_id": "t-b",
                        "status": "queued",
                        "priority_rank": 20,
                        "done_pages": 0,
                        "total_pages": 10,
                    }
                ],
            )
        if request.url.path == "/v1/queue/prioritize":
            return httpx.Response(
                200,
                json={
                    "pdf_path": str(pdf2.resolve()),
                    "action": "promoted",
                    "tasks": [
                        {
                            "task_id": "t-b",
                            "status": "queued",
                            "priority_rank": -5,
                            "done_pages": 0,
                            "total_pages": 10,
                        }
                    ],
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_mock_promote))
    c2 = TestClient(create_app(settings2))
    r2 = c2.get(
        "/api/filings/markdown",
        params={"path": "hk00388/00388_hkex_2025_an.pdf", "prefer_queue": "true"},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["source"] == "sibling_md"
    assert "2025 摘要" in d2["content"]
    assert d2["queue_progress"]["pending"] is True
    assert d2["queue_progress"]["is_urgent"] is True
    assert ("POST", "/v1/queue/prioritize") in seen2


def test_existing_complete_md_never_triggers_mineru_or_queue_even_with_prefer_queue(
    tmp_path: Path, monkeypatch
) -> None:
    import wiki_desk.mineru_client as mc

    calls: list[tuple[str, str]] = []

    def _boom(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        raise AssertionError(f"mineru should not be called for complete .md: {request.method} {request.url.path}")

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_boom))

    variants = {
        "marked_full": (
            "<!-- page: 1 -->\n\n## 財務摘要\n\n2025 摘要。\n\n"
            "<!-- page: 2 -->\n\n## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |\n"
        ),
        "tier_c_only": (
            '<!-- section-deferred: id="sec-01" pages="1" title="封面" tier="C" -->\n\n'
            "<!-- page: 2 -->\n\n## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |\n"
        ),
        "unmarked_plain": "## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |\n",
    }

    for name, md_body in variants.items():
        settings, pdf = _setup_wiki_and_ir(tmp_path / name, with_md=False)
        pdf.with_suffix(".md").write_text(md_body, encoding="utf-8")
        settings.mineru_service_url = "http://mineru.local"
        client = TestClient(create_app(settings))

        r_get = client.get(
            "/api/filings/markdown",
            params={"path": "hk00388/00388_hkex_2025_an.pdf", "prefer_queue": "true"},
        )
        assert r_get.status_code == 200, name
        d_get = r_get.json()
        assert d_get["source"] == "sibling_md", name
        assert d_get["queue_progress"] is None, name
        assert "29,161" in d_get["content"], name

        r_prio = client.post(
            "/api/filings/markdown/prioritize",
            json={"path": "hk00388/00388_hkex_2025_an.pdf"},
        )
        assert r_prio.status_code == 200, name
        d_prio = r_prio.json()
        assert d_prio["source"] == "sibling_md", name
        assert d_prio["queue_progress"] is None, name
        assert "29,161" in d_prio["content"], name

    assert calls == []


def test_extract_pdf_page_text_reuses_unmarked_and_tier_c_existing_md_without_mineru(
    tmp_path: Path, monkeypatch
) -> None:
    import wiki_desk.mineru_client as mc

    calls: list[str] = []

    def _boom(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise AssertionError(f"mineru should not be called: {request.url.path}")

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_boom))

    # Variant 1: unmarked plain .md
    s1, pdf1 = _setup_wiki_and_ir(tmp_path / "unmarked", with_md=False)
    pdf1.with_suffix(".md").write_text(
        "## 財務摘要\n\n2025 摘要。\n\n## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |\n",
        encoding="utf-8",
    )
    s1.mineru_service_url = "http://mineru.local"
    p2_plain = extract_pdf_page_text_prefer_md(s1, pdf1, 2)
    assert p2_plain["source"] == "sibling_md"
    assert "29,161" in p2_plain["text"]

    # Variant 2: progressive .md with only Tier C deferred boilerplate
    s2, pdf2 = _setup_wiki_and_ir(tmp_path / "tier_c", with_md=False)
    pdf2.with_suffix(".md").write_text(
        '<!-- section-deferred: id="sec-01" pages="1" title="封面" tier="C" -->\n\n'
        "<!-- page: 2 -->\n\n## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |\n",
        encoding="utf-8",
    )
    s2.mineru_service_url = "http://mineru.local"
    p1_tier_c = extract_pdf_page_text_prefer_md(s2, pdf2, 1)
    assert p1_tier_c["source"] == "pymupdf_fallback"
    p2_tier_c = extract_pdf_page_text_prefer_md(s2, pdf2, 2)
    assert p2_tier_c["source"] == "sibling_md"
    assert "29,161" in p2_tier_c["text"]

    assert calls == []


def test_extract_pdf_page_text_persists_canonical_md_when_missing(
    tmp_path: Path, monkeypatch
) -> None:
    import wiki_desk.mineru_client as mc

    # Subcase A: <= 20p PDF without .md -> converts full PDF once and persists canonical normalized .md
    calls_a: list[dict] = []

    def _mock_short(request: httpx.Request) -> httpx.Response:
        calls_a.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "markdown": "## 綜合收益表",
                "pages": [
                    {
                        "page_number": 1,
                        "markdown": "## 財務摘要\uF900\r\n\r\n![logo](data:image/png;base64,AAAA)   \r\n\r\n\r\n摘要正文",
                    },
                    {
                        "page_number": 2,
                        "markdown": "## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |   ",
                    },
                ],
                "assets": [],
                "meta": {"cached": False, "effective_tier": "standard", "page_count": 2},
            },
        )

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_mock_short))
    s_a, pdf_a = _setup_wiki_and_ir(tmp_path / "short", with_md=False)
    s_a.mineru_service_url = "http://mineru.local"

    res_p2 = extract_pdf_page_text_prefer_md(s_a, pdf_a, 2)
    assert res_p2["source"] == "mineru"
    assert "29,161" in res_p2["text"]
    assert len(calls_a) == 1
    assert calls_a[0]["page_range"] == ""

    md_a = pdf_a.with_suffix(".md")
    assert md_a.is_file()
    saved_a = md_a.read_text(encoding="utf-8")
    assert saved_a.endswith("\n")
    assert not saved_a.endswith("\n\n")
    assert "\r" not in saved_a
    assert "data:image/" not in saved_a
    assert "\uF900" not in saved_a
    assert "<!-- page: 1 -->" in saved_a
    assert "<!-- page: 2 -->" in saved_a
    assert saved_a.index("<!-- page: 1 -->") < saved_a.index("<!-- page: 2 -->")
    assert [p.name for p in pdf_a.parent.iterdir() if p.name.endswith(".tmp")] == []

    # Subsequent reads reuse saved sibling .md with zero additional MinerU calls
    res_p1 = extract_pdf_page_text_prefer_md(s_a, pdf_a, 1)
    assert res_p1["source"] == "sibling_md"
    assert "摘要正文" in res_p1["text"]
    c_a = TestClient(create_app(s_a))
    r_md = c_a.get("/api/filings/markdown", params={"path": "hk00388/00388_hkex_2025_an.pdf"})
    assert r_md.status_code == 200
    assert r_md.json()["source"] == "sibling_md"
    assert len(calls_a) == 1

    # Subcase B: > 20p PDF without .md -> persists single page in progressive .md and merges later pages in order
    calls_b: list[dict] = []

    def _mock_long(request: httpx.Request) -> httpx.Response:
        req = json.loads(request.content.decode("utf-8"))
        calls_b.append(req)
        pg = int(req["page_range"])
        return httpx.Response(
            200,
            json={
                "markdown": f"第 {pg} 页正文",
                "pages": [{"page_number": pg, "markdown": f"## 第 {pg} 页\n\n内容 {pg}"}],
                "assets": [],
                "meta": {"cached": False, "effective_tier": "basic", "page_count": 25},
            },
        )

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_mock_long))
    s_b, pdf_b = _setup_wiki_and_ir(tmp_path / "long", with_md=False)
    doc = pymupdf.open()
    for i in range(25):
        p = doc.new_page(width=595, height=842)
        p.insert_text((50, 72), f"Page {i + 1}", fontsize=11)
    doc.save(str(pdf_b))
    doc.close()
    s_b.mineru_service_url = "http://mineru.local"

    r_b6 = extract_pdf_page_text_prefer_md(s_b, pdf_b, 6)
    assert r_b6["source"] == "mineru"
    assert "内容 6" in r_b6["text"]
    assert len(calls_b) == 1 and calls_b[0]["page_range"] == "6"

    md_b = pdf_b.with_suffix(".md")
    assert md_b.is_file()
    txt_b1 = md_b.read_text(encoding="utf-8")
    assert 'pages="1-5"' in txt_b1 and 'tier="B"' in txt_b1
    assert "<!-- page: 6 -->" in txt_b1
    assert 'pages="7-25"' in txt_b1 and 'tier="B"' in txt_b1
    assert txt_b1.index('pages="1-5"') < txt_b1.index("<!-- page: 6 -->") < txt_b1.index('pages="7-25"')

    # Re-reading page 6 hits sibling .md with zero new MinerU calls
    r_b6_again = extract_pdf_page_text_prefer_md(s_b, pdf_b, 6)
    assert r_b6_again["source"] == "sibling_md"
    assert len(calls_b) == 1

    # Reading page 8 merges in ascending order and preserves page 6
    r_b8 = extract_pdf_page_text_prefer_md(s_b, pdf_b, 8)
    assert r_b8["source"] == "mineru"
    assert len(calls_b) == 2 and calls_b[1]["page_range"] == "8"
    txt_b2 = md_b.read_text(encoding="utf-8")
    assert "<!-- page: 6 -->" in txt_b2 and "内容 6" in txt_b2
    assert "<!-- page: 8 -->" in txt_b2 and "内容 8" in txt_b2
    assert 'pages="7"' in txt_b2
    assert 'pages="9-25"' in txt_b2
    assert txt_b2.index("<!-- page: 6 -->") < txt_b2.index('pages="7"') < txt_b2.index("<!-- page: 8 -->") < txt_b2.index('pages="9-25"')


def test_convert_deferred_section_skips_if_already_present_and_keeps_page_order(
    tmp_path: Path, monkeypatch
) -> None:
    import wiki_desk.mineru_client as mc

    calls: list[dict] = []

    def _boom(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content.decode("utf-8")))
        raise AssertionError("mineru should not be called for an already-converted section")

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_boom))
    settings, pdf = _setup_wiki_and_ir(tmp_path, with_md=True)
    settings.mineru_service_url = "http://mineru.local"
    original = pdf.with_suffix(".md").read_text(encoding="utf-8")
    client = TestClient(create_app(settings))

    r = client.post(
        "/api/filings/markdown/convert-section",
        json={"path": "hk00388/00388_hkex_2025_an.pdf", "section_id": "sec-02", "page_range": "2"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "sibling_md"
    assert body["cached"] is True
    assert calls == []
    assert pdf.with_suffix(".md").read_text(encoding="utf-8") == original


def test_filing_qa_reuses_existing_md_for_general_and_page_scoped_queries(
    tmp_path: Path, monkeypatch
) -> None:
    import wiki_desk.mineru_client as mc

    calls: list[str] = []

    def _boom(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise AssertionError(f"mineru should not be called during QA when .md exists: {request.url.path}")

    monkeypatch.setattr(mc, "_DEFAULT_TRANSPORT", httpx.MockTransport(_boom))

    # Case 1: general question (page_number=0, quote="") on marked .md includes full existing .md (incl. page 2)
    s1, _ = _setup_wiki_and_ir(tmp_path / "general", with_md=True)
    s1.mineru_service_url = "http://mineru.local"
    captured1: list[str] = []

    async def _fake_t3_1(**kwargs):
        captured1.append(str(kwargs.get("prompt") or ""))
        return {"reply": "ok", "thread_id": "t-1", "thread_link": ""}

    c1 = TestClient(create_app(s1, t3_ask_fn=_fake_t3_1))
    assert c1.post(
        "/api/wikis",
        json={"id": "w_test", "name": "Test Wiki", "root_path": str(tmp_path / "general" / "wiki")},
    ).status_code in (200, 201)
    r1 = c1.post(
        "/api/qa/ask",
        json={
            "scope_type": "filing",
            "scope_id": "w_test",
            "filing_path": "hk00388/00388_hkex_2025_an.pdf",
            "page_number": 0,
            "quote": "",
            "question": "总结整份年报核心收入数据",
        },
    )
    assert r1.status_code == 200
    assert "event: done" in r1.text
    assert len(captured1) == 1
    assert "2025 摘要" in captured1[0]
    assert "29,161" in captured1[0]

    # Case 2: page-scoped question (page_number=2, quote="29,161") on unmarked .md reuses .md
    s2, pdf2 = _setup_wiki_and_ir(tmp_path / "unmarked_qa", with_md=False)
    pdf2.with_suffix(".md").write_text(
        "## 財務摘要\n\n2025 摘要。\n\n## 綜合收益表\n\n| 收入 | 29,161 | 11,116 |\n",
        encoding="utf-8",
    )
    s2.mineru_service_url = "http://mineru.local"
    captured2: list[str] = []

    async def _fake_t3_2(**kwargs):
        captured2.append(str(kwargs.get("prompt") or ""))
        return {"reply": "ok", "thread_id": "t-2", "thread_link": ""}

    c2 = TestClient(create_app(s2, t3_ask_fn=_fake_t3_2))
    assert c2.post(
        "/api/wikis",
        json={"id": "w_test2", "name": "Test Wiki 2", "root_path": str(tmp_path / "unmarked_qa" / "wiki")},
    ).status_code in (200, 201)
    r2 = c2.post(
        "/api/qa/ask",
        json={
            "scope_type": "filing",
            "scope_id": "w_test2",
            "filing_path": "hk00388/00388_hkex_2025_an.pdf",
            "page_number": 2,
            "quote": "29,161",
            "question": "解释这一行的变化",
        },
    )
    assert r2.status_code == 200
    assert "event: done" in r2.text
    assert len(captured2) == 1
    assert "29,161" in captured2[0]
    assert calls == []
