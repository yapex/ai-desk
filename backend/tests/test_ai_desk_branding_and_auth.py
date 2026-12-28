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
    soon_dt = datetime.now(timezone.utc) - timedelta(days=6, hours=10)
    soon_iso = soon_dt.isoformat().replace("+00:00", "Z")
    os.utime(auth_file, (soon_dt.timestamp(), soon_dt.timestamp()))
    store.set_setting("pi_google_last_reauth_at", {"at": soon_iso})
    s_warn = await check_pi_google_auth(cfg, store=store, runner_fn=ok_runner)
    assert s_warn["status"] == "expiring_soon"
    assert s_warn["remaining_hours"] is not None and 0 < s_warn["remaining_hours"] <= 24

    # 3) Over 7 days -> expired
    old_dt = datetime.now(timezone.utc) - timedelta(days=8)
    old_iso = old_dt.isoformat().replace("+00:00", "Z")
    os.utime(auth_file, (old_dt.timestamp(), old_dt.timestamp()))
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


@pytest.mark.asyncio
async def test_pi_google_auth_uses_newer_mtime_and_deduplicates_reauth(tmp_path: Path) -> None:
    data_dir = tmp_path / "state"
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({"google-ai-ultra": {"type": "oauth"}}), encoding="utf-8")
    # Set file mtime to 1 hour ago
    now_ts = datetime.now(timezone.utc).timestamp()
    os.utime(auth_file, (now_ts - 3600, now_ts - 3600))

    cfg = Settings(data_dir=data_dir, pi_auth_file=auth_file)
    store = DeskStore(cfg)
    # DB record is stale (8 days ago), simulating manual CLI re-login outside UI
    stale_iso = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat().replace("+00:00", "Z")
    store.set_setting("pi_google_last_reauth_at", {"at": stale_iso})

    async def ok_runner(_bin: str, _prov: str) -> tuple[int, str, str]:
        return 0, json.dumps({"status": "ready"}), ""

    st = await check_pi_google_auth(cfg, store=store, runner_fn=ok_runner)
    assert st["status"] == "ok"
    assert st["remaining_hours"] is not None and st["remaining_hours"] > 160

    # Concurrent start_reauth of same mode reuses in-flight job
    calls = {"count": 0}

    async def mock_login(_spec: dict) -> dict:
        calls["count"] += 1
        return {"ok": True, "status": "waiting_user", "auth_url": "https://accounts.google.com/mock", "message": "wait"}

    from ai_desk.pi_auth import PiAuthManager

    mgr = PiAuthManager(cfg, store, login_launcher_fn=mock_login, check_runner_fn=ok_runner)
    j1 = await mgr.start_reauth(remote=True)
    j2 = await mgr.start_reauth(remote=True)
    assert j1["job_id"] == j2["job_id"]
    assert calls["count"] == 1


def test_reauth_auto_detects_remote_behind_tailscale_proxy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    seen_remote: list[bool] = []

    async def mock_login(spec: dict) -> dict:
        seen_remote.append(bool(spec["remote"]))
        return {"ok": True, "status": "done", "message": "ok"}

    client = TestClient(create_app(cfg, pi_auth_login_launcher=mock_login))
    r_proxy = client.post(
        "/api/agent/auth/reauth",
        headers={"X-Forwarded-For": "100.64.0.12", "Host": "mac-mini.tail1234.ts.net:8785"},
    )
    assert r_proxy.status_code == 200
    assert r_proxy.json()["mode"] == "remote_url"
    assert seen_remote == [True]

    r_local = client.post("/api/agent/auth/reauth", headers={"Host": "127.0.0.1:8785"})
    assert r_local.status_code == 200
    assert r_local.json()["mode"] == "local_browser"
    assert seen_remote == [True, False]


@pytest.mark.asyncio
async def test_default_check_runner_propagates_pi_coding_agent_dir(tmp_path: Path) -> None:
    auth_dir = tmp_path / "custom_auth"
    auth_dir.mkdir(parents=True)
    fake_pi = tmp_path / "fake_pi.sh"
    fake_pi.write_text(
        f"""#!/bin/sh
if [ "$PI_CODING_AGENT_DIR" != "{auth_dir}" ]; then
  echo '{{"status":"not_ready","got":"'"$PI_CODING_AGENT_DIR"'"}}'
  exit 1
fi
echo '{{"status":"ready","provider":"google-ai-ultra","authType":"oauth"}}'
""",
        encoding="utf-8",
    )
    fake_pi.chmod(0o755)
    auth_file = auth_dir / "auth.json"
    auth_file.write_text('{"google-ai-ultra":{"type":"oauth"}}', encoding="utf-8")

    cfg = Settings(data_dir=tmp_path / "state", pi_bin=str(fake_pi), pi_auth_file=auth_file)
    res = await check_pi_google_auth(cfg)
    assert res["status"] == "ok"
    assert res["cli_status"] == "ready"


@pytest.mark.asyncio
async def test_pi_google_auth_hourly_access_refresh_does_not_reset_7d_countdown(tmp_path: Path) -> None:
    data_dir = tmp_path / "state"
    auth_file = tmp_path / "auth.json"
    now_dt = datetime.now(timezone.utc)
    old_grant_dt = now_dt - timedelta(days=6, hours=10)
    future_exp_ms = int((now_dt + timedelta(minutes=50)).timestamp() * 1000)

    auth_file.write_text(
        json.dumps(
            {
                "google-ai-ultra": {
                    "type": "oauth",
                    "access": "tok1",
                    "refresh": "REF_SAME_123",
                    "expires": future_exp_ms,
                }
            }
        ),
        encoding="utf-8",
    )
    os.utime(auth_file, (old_grant_dt.timestamp(), old_grant_dt.timestamp()))

    cfg = Settings(data_dir=data_dir, pi_auth_file=auth_file)
    store = DeskStore(cfg)

    async def ok_runner(_bin: str, _prov: str) -> tuple[int, str, str]:
        return 0, json.dumps({"status": "ready", "provider": "google-ai-ultra", "authType": "oauth"}), ""

    s1 = await check_pi_google_auth(cfg, store=store, runner_fn=ok_runner)
    assert s1["status"] == "expiring_soon"
    assert s1["remaining_hours"] is not None and s1["remaining_hours"] <= 24.0

    # Simulate Pi hourly access-token refresh: new access/expires/mtime, SAME refresh token
    auth_file.write_text(
        json.dumps(
            {
                "google-ai-ultra": {
                    "type": "oauth",
                    "access": "tok2",
                    "refresh": "REF_SAME_123",
                    "expires": int((now_dt + timedelta(minutes=60)).timestamp() * 1000),
                }
            }
        ),
        encoding="utf-8",
    )
    os.utime(auth_file, (now_dt.timestamp(), now_dt.timestamp()))

    s2 = await check_pi_google_auth(cfg, store=store, runner_fn=ok_runner)
    assert s2["status"] == "expiring_soon"
    assert s2["remaining_hours"] is not None and s2["remaining_hours"] <= 24.0
    assert "REF_SAME_123" not in json.dumps(s2)

    # Simulate real /login: NEW refresh token resets 7-day countdown
    auth_file.write_text(
        json.dumps(
            {
                "google-ai-ultra": {
                    "type": "oauth",
                    "access": "tok3",
                    "refresh": "REF_NEW_456",
                    "expires": int((now_dt + timedelta(minutes=60)).timestamp() * 1000),
                }
            }
        ),
        encoding="utf-8",
    )
    os.utime(auth_file, (now_dt.timestamp(), now_dt.timestamp()))

    s3 = await check_pi_google_auth(cfg, store=store, runner_fn=ok_runner)
    assert s3["status"] == "ok"
    assert s3["remaining_hours"] is not None and s3["remaining_hours"] > 160.0
    assert "REF_NEW_456" not in json.dumps(s3)


@pytest.mark.asyncio
async def test_default_check_runner_omits_no_refresh_when_access_expired(tmp_path: Path) -> None:
    auth_dir = tmp_path / "custom_auth"
    auth_dir.mkdir(parents=True)
    args_log = tmp_path / "pi_args.log"
    fake_pi = tmp_path / "fake_pi.sh"
    fake_pi.write_text(
        f"""#!/bin/sh
echo "$*" >> "{args_log}"
for arg in "$@"; do
  if [ "$arg" = "--no-refresh" ]; then
    echo '{{"status":"ready","provider":"google-ai-ultra","authType":"oauth"}}'
    exit 0
  fi
done
echo '{{"status":"invalid","provider":"google-ai-ultra","reason":"invalid_state"}}'
exit 2
""",
        encoding="utf-8",
    )
    fake_pi.chmod(0o755)
    auth_file = auth_dir / "auth.json"
    past_exp_ms = int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp() * 1000)
    auth_file.write_text(
        json.dumps(
            {
                "google-ai-ultra": {
                    "type": "oauth",
                    "access": "tok",
                    "refresh": "ref",
                    "expires": past_exp_ms,
                }
            }
        ),
        encoding="utf-8",
    )

    cfg = Settings(data_dir=tmp_path / "state", pi_bin=str(fake_pi), pi_auth_file=auth_file)
    res_exp = await check_pi_google_auth(cfg)
    assert res_exp["status"] == "expired"
    assert res_exp["cli_status"] == "invalid"
    assert res_exp["remaining_hours"] == 0.0
    assert "invalid_state" in res_exp["message"]
    first_call_args = args_log.read_text(encoding="utf-8").splitlines()[-1]
    assert "--no-refresh" not in first_call_args

    # Fresh access token (30m remaining) keeps --no-refresh
    future_exp_ms = int((datetime.now(timezone.utc) + timedelta(minutes=30)).timestamp() * 1000)
    auth_file.write_text(
        json.dumps(
            {
                "google-ai-ultra": {
                    "type": "oauth",
                    "access": "tok2",
                    "refresh": "ref",
                    "expires": future_exp_ms,
                }
            }
        ),
        encoding="utf-8",
    )
    res_ok = await check_pi_google_auth(cfg)
    assert res_ok["status"] == "ok"
    second_call_args = args_log.read_text(encoding="utf-8").splitlines()[-1]
    assert "--no-refresh" in second_call_args
