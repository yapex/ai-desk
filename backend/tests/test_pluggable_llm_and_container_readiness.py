"""Tests for Stage 1: pluggable LLM architecture, Pi multi-provider isolation, and container readiness."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_desk.config import Settings, default_wiki_profiles, load_pi_model_catalog
from ai_desk.db import DeskStore
from ai_desk.intent_router import classify_desk_intent
from ai_desk.llm import is_loopback_url
from ai_desk.pi_auth import check_pi_google_auth
from ai_desk.pi_invest_agent import build_pi_command, run_pi_json_turn
from ai_desk.server import create_app
from ai_desk.wiki_index import resolve_local_external_ref


def test_minimal_single_llm_config_disables_optional_engines_and_routes_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With GeminiDock and Magpie disabled, a single Pi LLM runs radar, intent, research, and QA."""
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_ENABLE_GEMINIDOCK", "0")
    monkeypatch.setenv("AI_DESK_ENABLE_MAGPIE", "0")
    monkeypatch.setenv("AI_DESK_PI_PROVIDER", "anthropic")
    monkeypatch.setenv("AI_DESK_PI_MODEL", "claude-sonnet-4-20250514")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-minimal-12345")

    cfg = Settings(data_dir=tmp_path / "state")
    assert cfg.gemini_dock_enabled is False
    assert cfg.magpie_enabled is False

    store = DeskStore(cfg)
    ai_cfg = store.get_runtime_ai_config()
    profile_ids = {p["id"] for p in ai_cfg["llm_profiles"]}
    assert "builtin-pi" in profile_ids
    assert "builtin-gemini-dock" not in profile_ids
    assert "builtin-magpie" not in profile_ids
    assert "builtin-magpie-flash" not in profile_ids

    # Every task slot resolves cleanly without pointing to disabled engines
    for slot in ("overview", "qa", "research", "writeback", "annotate"):
        prof = store.resolve_llm_profile(slot)
        assert prof["id"] in profile_ids
        assert prof["protocol"] != "gemini_dock"

    # Intent router recommends Pi-only and never leaks hardcoded Helium/GeminiDock text
    intent = classify_desk_intent(cfg, text="帮我分析腾讯这家公司", store=store)
    assert intent["kind"] == "research_broad"
    plan = intent["draft_plan"]
    assert plan["recommended_engine"] == "pi"
    assert plan["available_engines"] == ["pi"]
    assert plan["gemini_dock_enabled"] is False
    assert "GeminiDock" not in plan["engine_note"]
    assert "Helium" not in plan["engine_note"]
    assert "anthropic" in plan["pi_model_label"]

    # End-to-end API: radar hides disabled GeminiDock, auth guard stays silent, research degrades hybrid -> pi
    calls: list[str] = []

    async def prep_fn(spec: dict):
        calls.append(f"prep:{spec['symbol']}")
        b = Path(spec["work_dir"]) / "bundle.json"
        b.write_text("{}", encoding="utf-8")
        return {"ok": True, "bundle_path": str(b), "log_tail": "bundle ok"}

    async def pi_fn(**kwargs):
        calls.append(f"pi:{kwargs['step_key']}")
        Path(kwargs["report_file"]).write_text("# 拆解报告\n内容充足。", encoding="utf-8")
        return {"ok": True, "session_id": "sess-min", "reply": "done", "tool_traces": []}

    async def gate_fn(_s: Settings, step_key: str, _rp: Path):
        calls.append(f"l0:{step_key}")
        return {"passed": True, "exit_code": 0, "engine": "mock_l0", "output": "PASS"}

    app = create_app(
        cfg,
        research_prep_runner=prep_fn,
        research_pi_runner=pi_fn,
        research_l0_gate_fn=gate_fn,
    )
    client = TestClient(app)

    settings_resp = client.get("/api/settings").json()
    assert settings_resp["capabilities"]["gemini_dock_enabled"] is False
    assert settings_resp["capabilities"]["magpie_enabled"] is False

    radar = client.get("/api/desk/radar").json()
    assert radar["geminidock_health"]["enabled"] is False
    assert radar["geminidock_health"]["online"] is False
    assert radar["auth_status"]["status"] == "ok"
    assert radar["auth_status"]["requires_oauth"] is False

    # Even if client requests hybrid, disabled GeminiDock gracefully executes via pi
    rs = client.post(
        "/api/research/runs",
        json={
            "symbol": "00700.HK",
            "company_name": "腾讯控股",
            "period": "2026Q3",
            "steps": ["prep", "teardown", "auto_notify"],
            "engine": "hybrid",
        },
    )
    assert rs.status_code == 200
    run_id = rs.json()["run"]["id"]
    assert rs.json()["run"]["engine"] == "pi"
    for _ in range(40):
        rr = client.get(f"/api/research/runs/{run_id}").json()["run"]
        if rr["status"] == "done":
            break
        asyncio.run(asyncio.sleep(0.05))
    final = client.get(f"/api/research/runs/{run_id}").json()["run"]
    assert final["status"] == "done"
    assert "pi:teardown" in calls


@pytest.mark.asyncio
async def test_pi_agent_supports_any_llm_provider_env_key_and_custom_base_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pi Agent injects saved API keys via env (never CLI args) and writes isolated models.json for custom base_url."""
    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    catalog = load_pi_model_catalog(tmp_path / "none-auth.json", include_magpie=False)
    prov_ids = {c["provider"] for c in catalog}
    assert {"google-ai-ultra", "google", "anthropic", "openai", "deepseek", "openrouter"}.issubset(prov_ids)
    assert "magpie" not in prov_ids

    # Fake Pi CLI prints received env key and isolated models.json content
    fake_pi = tmp_path / "fake_pi.py"
    fake_pi.write_text(
        f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
agent_dir = Path(args[args.index('--agent-dir') + 1])
models_file = agent_dir / 'models.json'
models_data = json.loads(models_file.read_text(encoding='utf-8')) if models_file.is_file() else {{}}
payload = {{
    'openai_key': os.environ.get('OPENAI_API_KEY', ''),
    'gemini_key': os.environ.get('GEMINI_API_KEY', ''),
    'has_key_in_args': any('sk-secret' in a for a in args),
    'models_providers': sorted((models_data.get('providers') or {{}}).keys()),
    'custom_base': ((models_data.get('providers') or {{}}).get('custom-gw') or {{}}).get('baseUrl', ''),
}}
print(json.dumps({{'type': 'message_update', 'assistantMessageEvent': {{'type': 'text_delta', 'delta': json.dumps(payload)}}}}), flush=True)
""",
        encoding="utf-8",
    )
    fake_pi.chmod(0o755)

    cfg = Settings(
        data_dir=tmp_path / "state",
        pi_bin=str(fake_pi),
        pi_auth_file=tmp_path / "host-pi" / "auth.json",
    )
    store = DeskStore(cfg)
    store.save_pi_agent_config(
        {
            "provider": "openai",
            "model": "gpt-4.1",
            "api_key": "sk-secret-openai-9999",
        }
    )

    # Public settings MUST NOT expose plaintext api_key
    pub = store.get_public_settings()
    pub_pi = pub["pi_agent_config"]
    assert "api_key" not in pub_pi
    assert pub_pi["has_api_key"] is True
    assert "9999" in pub_pi["api_key_masked"]
    assert "sk-secret-openai-9999" not in json.dumps(pub)

    # Auth guard reports ok without requiring OAuth or calling pi auth check
    async def fail_if_called(_b: str, _p: str):
        raise AssertionError("pi auth check should not be needed when API key is configured")

    auth = await check_pi_google_auth(cfg, store=store, runner_fn=fail_if_called)
    assert auth["status"] == "ok"
    assert auth["requires_oauth"] is False
    assert auth["reauth_available"] is False

    # Turn 1: Standard OpenAI provider receives OPENAI_API_KEY via env, not CLI args
    res1 = await run_pi_json_turn(
        cfg,
        prompt="hello",
        cwd=tmp_path / "work1",
        store=store,
        provider="openai",
        model="gpt-4.1",
    )
    assert res1["ok"] is True
    out1 = json.loads(res1["reply"])
    assert out1["openai_key"] == "sk-secret-openai-9999"
    assert out1["has_key_in_args"] is False

    # Turn 2: Custom base_url writes isolated models.json without mutating host dir
    store.save_pi_agent_config(
        {
            "provider": "custom-gw",
            "model": "my-local-model",
            "base_url": "http://host.docker.internal:11434/v1",
            "api_key": "sk-secret-gw-7777",
        }
    )
    res2 = await run_pi_json_turn(
        cfg,
        prompt="hello gw",
        cwd=tmp_path / "work2",
        store=store,
        provider="custom-gw",
        model="my-local-model",
    )
    assert res2["ok"] is True
    out2 = json.loads(res2["reply"])
    assert "custom-gw" in out2["models_providers"]
    assert out2["custom_base"] == "http://host.docker.internal:11434/v1"
    assert not (tmp_path / "host-pi" / "models.json").exists()


def test_container_readiness_loopback_wikis_root_and_host_path_aliases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify host.docker.internal proxy bypass, AI_DESK_WIKIS_ROOT discovery, and host path mapping."""
    assert is_loopback_url("http://host.docker.internal:8790/v1/health") is True
    assert is_loopback_url("http://host.docker.internal:3425/v1/chat/completions") is True

    monkeypatch.setenv("AI_DESK_NO_PROXY_HOSTS", "mac-studio.local, 192.168.1.50")
    assert is_loopback_url("http://mac-studio.local:8790/v1/health") is True
    assert is_loopback_url("https://api.openai.com/v1") is False

    # AI_DESK_WIKIS_ROOT auto-discovers mounted wikis when AI_DESK_WIKIS_JSON is unset
    wikis_root = tmp_path / "mounted_wikis"
    w1 = wikis_root / "my_notes"
    w1.mkdir(parents=True)
    (w1 / "index.md").write_text("# My Notes\n", encoding="utf-8")
    (wikis_root / "not_a_wiki").mkdir(parents=True)

    monkeypatch.delenv("AI_DESK_WIKIS_JSON", raising=False)
    monkeypatch.delenv("WIKI_DESK_WIKIS_JSON", raising=False)
    monkeypatch.setenv("AI_DESK_WIKIS_ROOT", str(wikis_root))
    discovered = default_wiki_profiles()
    assert len(discovered) == 1
    assert discovered[0]["id"] == "my_notes"
    assert discovered[0]["root_path"] == str(w1.resolve())

    # AI_DESK_HOST_PATH_MAP resolves host absolute file:// paths to container-mounted ir-materials
    ir_dir = tmp_path / "data" / "ir-materials"
    pdf = ir_dir / "hk00700" / "2025_annual.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF-1.4")

    monkeypatch.setenv(
        "AI_DESK_HOST_PATH_MAP",
        f"/Users/yapex/workspace/ir-materials={ir_dir}",
    )
    hit = resolve_local_external_ref(
        "file:///Users/yapex/workspace/ir-materials/hk00700/2025_annual.pdf",
        current_root=w1,
        ir_materials_dir=ir_dir,
    )
    assert hit == ("filing", "", "hk00700/2025_annual.pdf")


@pytest.mark.asyncio
async def test_pi_reuses_matching_profile_api_key_and_vic_screener_runs_without_magpie(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Configuring a single Gemini API profile lets both Pi(google) and VIC screener work with Magpie/GeminiDock off."""
    from ai_desk.pi_auth import resolve_pi_provider_api_key
    from ai_desk.vic_screener import VicScreenManager

    monkeypatch.setenv("AI_DESK_WIKIS_JSON", "[]")
    monkeypatch.setenv("AI_DESK_ENABLE_GEMINIDOCK", "0")
    monkeypatch.setenv("AI_DESK_ENABLE_MAGPIE", "0")
    monkeypatch.setenv("AI_DESK_PI_PROVIDER", "google")
    monkeypatch.setenv("AI_DESK_PI_MODEL", "gemini-2.5-pro")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    cfg = Settings(data_dir=tmp_path / "state")
    store = DeskStore(cfg)

    # User only sets API key on the Gemini profile once
    rt = store.get_runtime_ai_config()
    profs = [dict(p) for p in rt["llm_profiles"]]
    for p in profs:
        if p["id"] == "builtin-gemini":
            p["api_key"] = "AIza-single-key-demo-8888"
    store.save_llm_config(profiles=profs, default_profile_id="builtin-gemini")

    # Pi Agent automatically reuses the matching Gemini API key
    resolved = resolve_pi_provider_api_key(cfg, store=store, provider="google")
    assert resolved == "AIza-single-key-demo-8888"

    # VIC screener resolves without hardcoded builtin-magpie
    used_profiles: list[str] = []

    async def fake_complete(_settings, profile, **_kwargs):
        used_profiles.append(profile["id"])
        return json.dumps(
            {
                "verdict": "Yes",
                "company_cn": "测试公司",
                "industry_cn": "软件",
                "business_summary": "SaaS 龙头",
                "munger_reason": "高留存+强现金流",
                "suggested_priority": "high",
                "key_risks": "竞争加剧",
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("ai_desk.vic_screener.complete_llm_prompt", fake_complete)
    mgr = VicScreenManager(cfg, store)
    parsed, model_label = await mgr._call_llm_for_item(
        {"ticker": "TEST", "name": "Test Corp", "market": "US", "exchange": "NASDAQ", "side": "long", "idea_date": "2026-12-01"},
        "Strong moat and 95% net dollar retention.",
    )
    assert parsed["verdict"] == "Yes"
    assert used_profiles == ["builtin-gemini"]
    assert "Gemini" in model_label
