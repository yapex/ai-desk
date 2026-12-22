"""Tests for M0: AI Desk hard rename compatibility and Google 7-day OAuth guard."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings
from ai_desk.db import DeskStore
from ai_desk.pi_auth import (
    PiAuthExpiredError,
    check_pi_google_auth,
    ensure_pi_route_ready,
)
from ai_desk.server import create_app


def test_env_precedence_ai_desk_over_legacy_wiki_desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    legacy_dir = tmp_path / "legacy-state"
    new_dir = tmp_path / "new-state"
    monkeypatch.setenv("WIKI_DESK_DATA_DIR", str(legacy_dir))
    monkeypatch.setenv("WIKI_DESK_PORT", "9100")
    monkeypatch.delenv("AI_DESK_DATA_DIR", raising=False)
    monkeypatch.delenv("AI_DESK_PORT", raising=False)

    cfg_legacy = Settings()
    assert cfg_legacy.data_dir == legacy_dir.resolve()
    assert cfg_legacy.port == 9100

    monkeypatch.setenv("AI_DESK_DATA_DIR", str(new_dir))
    monkeypatch.setenv("AI_DESK_PORT", "9200")
    cfg_new = Settings()
    assert cfg_new.data_dir == new_dir.resolve()
    assert cfg_new.port == 9200


def test_db_path_prefers_ai_desk_sqlite_but_reuses_legacy_sqlite(tmp_path: Path) -> None:
    d_legacy = tmp_path / "s1"
    d_legacy.mkdir()
    (d_legacy / "wiki_desk.sqlite").write_bytes(b"")
    cfg1 = Settings(data_dir=d_legacy)
    assert cfg1.db_path.name == "wiki_desk.sqlite"

    d_new = tmp_path / "s2"
    cfg2 = Settings(data_dir=d_new)
    assert cfg2.db_path.name == "ai_desk.sqlite"

    (d_legacy / "ai_desk.sqlite").write_bytes(b"")
    assert cfg1.db_path.name == "ai_desk.sqlite"


@pytest.mark.asyncio
async def test_pi_google_auth_states_and_never_leaks_tokens(tmp_path: Path) -> None:
    data_dir = tmp_path / "state"
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(
        json.dumps(
            {
                "google-ai-ultra": {
                    "type": "oauth",
                    "access": "SUPER_SECRET_ACCESS_TOKEN",
                    "refresh": "SUPER_SECRET_REFRESH_TOKEN",
                }
            }
        ),
        encoding="utf-8",
    )
    cfg = Settings(data_dir=data_dir, pi_auth_file=auth_file)
    store = DeskStore(cfg)

    async def ok_runner(_bin: str, _prov: str) -> tuple[int, str, str]:
        return 0, json.dumps({"status": "ready", "provider": "google-ai-ultra", "authType": "oauth"}), ""

    # 1) Fresh grant -> ok
    fresh_iso = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    store.set_setting("pi_google_last_reauth_at", {"at": fresh_iso})
    s_ok = await check_pi_google_auth(cfg, store=store, runner_fn=ok_runner)
    assert s_ok["status"] == "ok"
    assert s_ok["remaining_hours"] is not None and s_ok["remaining_hours"] > 100
    assert "SUPER_SECRET" not in json.dumps(s_ok)

    # 2) Within 24h -> expiring_soon
    soon_iso = (datetime.now(timezone.utc) - timedelta(days=6, hours=10)).isoformat().replace("+00:00", "Z")
    store.set_setting("pi_google_last_reauth_at", {"at": soon_iso})
    s_warn = await check_pi_google_auth(cfg, store=store, runner_fn=ok_runner)
    assert s_warn["status"] == "expiring_soon"
    assert s_warn["remaining_hours"] is not None and 0 < s_warn["remaining_hours"] <= 24

    # 3) Over 7 days -> expired
    old_iso = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat().replace("+00:00", "Z")
    store.set_setting("pi_google_last_reauth_at", {"at": old_iso})
    s_exp = await check_pi_google_auth(cfg, store=store, runner_fn=ok_runner)
    assert s_exp["status"] == "expired"
    assert s_exp["remaining_hours"] == 0.0

    # 4) Fail-fast gate throws without fallback; switches explicitly when allow_fallback=True
    with pytest.raises(PiAuthExpiredError):
        await ensure_pi_route_ready(cfg, store, allow_fallback=False, check_runner_fn=ok_runner)

    route = await ensure_pi_route_ready(cfg, store, allow_fallback=True, check_runner_fn=ok_runner)
    assert route["used_fallback"] is True
    assert route["provider"] == cfg.pi_fallback_provider
    assert route["model"] == cfg.pi_fallback_model


@pytest.mark.asyncio
async def test_pi_google_auth_cli_failure_blocks_fast(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path / "state", pi_auth_file=tmp_path / "missing.json")
    store = DeskStore(cfg)

    async def fail_runner(_bin: str, _prov: str) -> tuple[int, str, str]:
        return 1, json.dumps({"status": "not_ready"}), "token expired"

    s = await check_pi_google_auth(cfg, store=store, runner_fn=fail_runner)
    assert s["status"] in ("expired", "unconfigured")
    assert "55s" in s["message"] or "失效" in s["message"]


def test_agent_auth_http_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "state"
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({"google-ai-ultra": {"type": "oauth", "access": "SECRET"}}), encoding="utf-8")
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=data_dir, pi_auth_file=auth_file)

    async def check_fn(_bin: str, _prov: str) -> tuple[int, str, str]:
        return 0, json.dumps({"status": "ready"}), ""

    async def login_fn(spec: dict) -> dict:
        if spec["remote"]:
            return {
                "ok": True,
                "status": "waiting_user",
                "auth_url": "https://accounts.google.com/o/oauth2/auth?mock=1",
                "user_code": "ABCD-1234",
                "message": "请打开链接授权",
            }
        return {"ok": True, "status": "done", "message": "本机已完成授权"}

    app = create_app(cfg, pi_auth_check_runner=check_fn, pi_auth_login_launcher=login_fn)
    client = TestClient(app)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["service"] == "ai-desk"

    r_status = client.get("/api/agent/auth/status")
    assert r_status.status_code == 200
    body = r_status.json()
    assert body["status"] == "ok"
    assert "SECRET" not in r_status.text

    r_remote = client.post("/api/agent/auth/reauth", json={"remote": True})
    assert r_remote.status_code == 200
    rj = r_remote.json()
    assert rj["mode"] == "remote_url"
    assert rj["auth_url"].startswith("https://accounts.google.com/")

    r_job = client.get(f"/api/agent/auth/reauth/{rj['job_id']}")
    assert r_job.status_code == 200
    assert r_job.json()["user_code"] == "ABCD-1234"

    r_local = client.post("/api/agent/auth/reauth", json={"remote": False})
    assert r_local.status_code == 200
    assert r_local.json()["status"] == "done"

    # Legacy build meta tag compatibility check
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text(
        '<!doctype html><html><head><meta name="wiki-desk-build" content="legacy-999" /></head><body>ok</body></html>',
        encoding="utf-8",
    )
    os.utime(dist_dir / "index.html", None)
    client_legacy = TestClient(create_app(Settings(data_dir=tmp_path / "s2", frontend_dist_dir=dist_dir)))
    assert client_legacy.get("/api/health").json()["frontend_build"] == "legacy-999"
