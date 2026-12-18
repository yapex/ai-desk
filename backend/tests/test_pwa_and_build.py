"""Tests for PWA manifest, icons, Service Worker cache headers, and frontend_build auto-update detection."""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from wiki_desk.config import Settings
from wiki_desk.server import create_app


def _make_fake_dist(dist_dir: Path, build_id: str = "20261218-abcd") -> None:
    (dist_dir / "assets").mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text(
        f'<!doctype html><html><head><meta name="wiki-desk-build" content="{build_id}" /></head><body>ok</body></html>',
        encoding="utf-8",
    )
    (dist_dir / "sw.js").write_text(
        f"const CACHE_NAME = 'wiki-desk-shell-{build_id}';\n",
        encoding="utf-8",
    )
    (dist_dir / "manifest.webmanifest").write_text(
        json.dumps(
            {
                "name": "wiki-desk · AI 案头",
                "short_name": "AI 案头",
                "start_url": "/",
                "scope": "/",
                "display": "standalone",
                "icons": [
                    {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                    {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                    {"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
                    {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    png_stub = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    for name in ("apple-touch-icon.png", "icon-192.png", "icon-512.png", "icon-maskable-512.png", "favicon-32.png"):
        (dist_dir / name).write_bytes(png_stub)
    (dist_dir / "icon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    (dist_dir / "assets" / "index-1234.js").write_text("console.log('ok');", encoding="utf-8")
    (dist_dir / "pdfjs" / "cmaps").mkdir(parents=True, exist_ok=True)
    (dist_dir / "pdfjs" / "wasm").mkdir(parents=True, exist_ok=True)
    (dist_dir / "pdfjs" / "cmaps" / "UniCNS-UTF16-H.bcmap").write_bytes(b"bcmap")
    (dist_dir / "pdfjs" / "wasm" / "qcms_bg.wasm").write_bytes(b"\x00asm\x01\x00\x00\x00")


def test_health_reports_frontend_build_id_and_updates_when_dist_rebuilt(tmp_path: Path, monkeypatch) -> None:
    dist_dir = tmp_path / "dist"
    _make_fake_dist(dist_dir, "20261218-abcd")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")

    cfg = Settings(data_dir=data_dir, frontend_dist_dir=dist_dir)
    client = TestClient(create_app(cfg))

    r1 = client.get("/api/health")
    assert r1.status_code == 200
    assert "no-store" in r1.headers.get("cache-control", "")
    assert r1.json()["frontend_build"] == "20261218-abcd"

    # Simulate rebuilding frontend with a new build id
    idx = dist_dir / "index.html"
    idx.write_text(
        '<!doctype html><html><head><meta name="wiki-desk-build" content="20261218-efgh99" /></head><body>ok2</body></html>',
        encoding="utf-8",
    )
    os.utime(idx, None)

    r2 = client.get("/api/health")
    assert r2.status_code == 200
    assert r2.json()["frontend_build"] == "20261218-efgh99"


def test_pwa_assets_headers_and_manifest_contract(tmp_path: Path, monkeypatch) -> None:
    dist_dir = tmp_path / "dist"
    _make_fake_dist(dist_dir, "20261218-abcd")
    data_dir = tmp_path / "state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")

    cfg = Settings(data_dir=data_dir, frontend_dist_dir=dist_dir)
    client = TestClient(create_app(cfg))

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "javascript" in sw.headers.get("content-type", "")
    assert "no-store" in sw.headers.get("cache-control", "")

    mf = client.get("/manifest.webmanifest")
    assert mf.status_code == 200
    assert "no-store" in mf.headers.get("cache-control", "")
    manifest = mf.json()
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "/"
    sizes = {ic.get("sizes") for ic in manifest["icons"]}
    purposes = {ic.get("purpose") for ic in manifest["icons"]}
    assert {"192x192", "512x512"}.issubset(sizes)
    assert "maskable" in purposes

    for icon_path in ("/apple-touch-icon.png", "/icon-192.png", "/icon-512.png", "/icon-maskable-512.png", "/favicon-32.png"):
        ir = client.get(icon_path)
        assert ir.status_code == 200
        assert ir.headers.get("content-type", "").startswith("image/png")

    asset = client.get("/assets/index-1234.js")
    assert asset.status_code == 200
    assert "immutable" in asset.headers.get("cache-control", "")

    cmap = client.get("/pdfjs/cmaps/UniCNS-UTF16-H.bcmap")
    assert cmap.status_code == 200
    assert "max-age=" in cmap.headers.get("cache-control", "")

    wasm = client.get("/pdfjs/wasm/qcms_bg.wasm")
    assert wasm.status_code == 200
    assert wasm.headers.get("content-type", "").startswith("application/wasm")

    missing_pdfjs = client.get("/pdfjs/cmaps/NonExistent.bcmap")
    assert missing_pdfjs.status_code == 404
