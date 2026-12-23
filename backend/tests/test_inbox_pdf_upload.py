"""Tests for native binary PDF upload and garble prevention in Inbox."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.server import create_app


def _make_text_pdf_bytes() -> bytes:
    """Create a 2-page PDF with Chinese + English body text using PyMuPDF built-in CJK font."""
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 80), "Li Lu Analysis Guide", fontsize=20)
    p1.insert_text(
        (72, 120),
        "如何完整分析一家公司：先看商业模式、现金流与护城河，再评估资本配置与管理层诚信。",
        fontsize=12,
        fontname="china-s",
    )
    p1.insert_text(
        (72, 145),
        "Core Principle: Owner earnings and return on incremental invested capital drive long-term value.",
        fontsize=11,
    )
    p2 = doc.new_page()
    p2.insert_text((72, 80), "Chapter 2 Financial Verification", fontsize=16)
    p2.insert_text(
        (72, 120),
        "第二章财务核验：对比十年财报口径、经营现金流净额与自由现金流，核对债务期限结构。",
        fontsize=12,
        fontname="china-s",
    )
    data = doc.tobytes()
    doc.close()
    return data


def _make_blank_scanned_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def test_inbox_upload_text_pdf_extracts_clean_markdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    pdf_bytes = _make_text_pdf_bytes()

    with TestClient(create_app(cfg)) as client:
        r = client.post(
            "/api/docs/upload",
            files={"file": ("李录手把手教你如何完整分析一家公司.pdf", pdf_bytes, "application/pdf")},
            data={"source_hint": "测试拖拽上传", "parse_mode": "auto"},
        )
        assert r.status_code == 200, r.text
        created = r.json()
        assert created["format"] == "markdown"
        assert created["title"] == "李录手把手教你如何完整分析一家公司"
        assert created["ingest_meta"]["pdf_engine"] == "pymupdf"
        assert created["ingest_meta"]["pdf_page_count"] == 2

        detail = client.get(f"/api/docs/{created['doc_id']}?include_content=true")
        assert detail.status_code == 200
        md = detail.json()["markdown_content"]
        assert "%PDF-" not in md
        assert "Li Lu Analysis Guide" in md
        assert "如何完整分析一家公司" in md
        assert "<!-- page: 2 -->" in md
        assert "第二章财务核验" in md


def test_inbox_upload_scanned_pdf_escalates_to_mineru(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state", mineru_service_url="http://mineru.local")
    scanned_bytes = _make_blank_scanned_pdf_bytes()
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path == "/v1/convert":
            return httpx.Response(
                200,
                json={
                    "pages": [
                        {
                            "page": 1,
                            "markdown": "# 扫描件识别标题\n\n这是来自 MinerU OCR 的完整中文正文内容，长度足够通过质量校验。",
                        }
                    ],
                    "meta": {"page_count": 1, "effective_tier": "ocr"},
                },
            )
        return httpx.Response(404)

    with TestClient(create_app(cfg, mineru_transport=httpx.MockTransport(handler))) as client:
        r = client.post(
            "/api/docs/upload",
            files={"file": ("scan.pdf", scanned_bytes, "application/pdf")},
            data={"parse_mode": "auto"},
        )
        assert r.status_code == 200, r.text
        created = r.json()
        assert "/v1/convert" in calls
        assert created["ingest_meta"]["pdf_engine"] == "mineru"

        detail = client.get(f"/api/docs/{created['doc_id']}?include_content=true")
        assert detail.status_code == 200
        assert "扫描件识别标题" in detail.json()["markdown_content"]


def test_inbox_rejects_raw_pdf_json_unknown_binary_and_oversized_upload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state", inbox_max_content_bytes=2048)

    with TestClient(create_app(cfg)) as client:
        r_raw_pdf = client.post(
            "/api/docs",
            json={
                "title": "fake.pdf",
                "format": "auto",
                "content": "%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n",
            },
        )
        assert r_raw_pdf.status_code == 400
        assert "upload" in json.dumps(r_raw_pdf.json(), ensure_ascii=False)

        r_zip = client.post(
            "/api/docs/upload",
            files={"file": ("archive.zip", b"PK\x03\x04binarydata", "application/zip")},
        )
        assert r_zip.status_code == 400

        r_big = client.post(
            "/api/docs/upload",
            files={"file": ("big.md", b"a" * 3000, "text/markdown")},
        )
        assert r_big.status_code == 413
