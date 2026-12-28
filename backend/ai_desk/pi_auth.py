"""Google AI Ultra 7-day OAuth guard and remote/local re-auth orchestration for isolated Pi Agent."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import PI_PROVIDER_ENV_KEYS, Settings

GOOGLE_OAUTH_WINDOW_HOURS = 7.0 * 24.0
EXPIRING_SOON_THRESHOLD_HOURS = 24.0
_URL_RE = re.compile(r"https?://[^\s<>\"')]+")
_USER_CODE_RE = re.compile(r"(?:code|代码)[:：\s]+([A-Z0-9]{4}-[A-Z0-9]{4}|[A-Z0-9]{6,12})", re.IGNORECASE)


class PiAuthExpiredError(Exception):
    """Raised before spawning Pi CLI when Google OAuth is expired/missing (avoids ~55s hang)."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        auth_status: dict[str, Any],
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.auth_status = auth_status


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _read_auth_metadata(auth_file: Path, provider: str) -> dict[str, Any]:
    """Read strictly non-secret metadata from auth.json (never exposes tokens, keys, or secrets)."""
    empty: dict[str, Any] = {
        "exists": False,
        "has_provider": False,
        "mtime_dt": None,
        "auth_type": "",
        "expires_dt": None,
        "access_expired": False,
        "refresh_fp": "",
    }
    if not auth_file.is_file():
        return empty
    try:
        st = auth_file.stat()
        mtime_dt = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
        raw = json.loads(auth_file.read_text(encoding="utf-8"))
        entry = raw.get(provider) if isinstance(raw, dict) else None
        if isinstance(entry, dict):
            auth_type = str(entry.get("type") or "")
            raw_exp = entry.get("expires")
            expires_dt: datetime | None = None
            if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool) and raw_exp > 0:
                exp_sec = float(raw_exp) / 1000.0 if float(raw_exp) > 1e11 else float(raw_exp)
                try:
                    expires_dt = datetime.fromtimestamp(exp_sec, tz=timezone.utc)
                except (OSError, OverflowError, ValueError):
                    expires_dt = None
            access_expired = bool(
                expires_dt is not None and expires_dt <= _now_utc() + timedelta(minutes=5)
            )
            raw_refresh = entry.get("refresh")
            refresh_fp = (
                hashlib.sha256(str(raw_refresh).encode("utf-8")).hexdigest()[:16]
                if isinstance(raw_refresh, str) and raw_refresh.strip()
                else ""
            )
            return {
                "exists": True,
                "has_provider": True,
                "mtime_dt": mtime_dt,
                "auth_type": auth_type,
                "expires_dt": expires_dt,
                "access_expired": access_expired,
                "refresh_fp": refresh_fp,
            }
        return {**empty, "exists": True, "mtime_dt": mtime_dt}
    except (OSError, json.JSONDecodeError):
        return {**empty, "exists": True}


async def _default_check_runner(
    pi_bin: str,
    provider: str,
    *,
    agent_dir: Path | None = None,
    allow_refresh: bool = False,
) -> tuple[int, str, str]:
    env = dict(os.environ)
    if agent_dir is not None:
        env["PI_CODING_AGENT_DIR"] = str(agent_dir)
    cmd = [
        pi_bin,
        "auth",
        "check",
        "--provider",
        provider,
        "--json",
    ]
    if not allow_refresh:
        cmd.append("--no-refresh")
    wait_timeout = 15.0 if allow_refresh else 10.0
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        return 127, "", f"无法启动 pi CLI ({pi_bin}): {exc}"
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=wait_timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", f"pi auth check 超时 ({wait_timeout:.0f}s)"
    return (
        proc.returncode or 0,
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
    )


def _has_provider_in_models_json(auth_file: Path, provider: str) -> bool:
    models_json = Path(auth_file).parent / "models.json"
    if not models_json.is_file():
        return False
    try:
        raw = json.loads(models_json.read_text(encoding="utf-8"))
        provs = raw.get("providers") if isinstance(raw, dict) else None
        return isinstance(provs, dict) and isinstance(provs.get(provider), dict)
    except (OSError, json.JSONDecodeError):
        return False


def resolve_pi_provider_api_key(
    settings: Settings,
    *,
    store: Any | None = None,
    provider: str,
    explicit_api_key: str = "",
) -> str:
    """Resolve API key for a Pi provider from explicit override, saved Pi config, env vars, or matching LLM profile."""
    if (explicit_api_key or "").strip():
        return explicit_api_key.strip()

    prov = (provider or "").strip()
    pi_cfg: dict[str, Any] = {}
    if store is not None and hasattr(store, "get_pi_agent_config"):
        try:
            raw_cfg = store.get_pi_agent_config()
            if isinstance(raw_cfg, dict):
                pi_cfg = raw_cfg
        except Exception:
            pi_cfg = {}

    saved_prov = str(pi_cfg.get("provider") or "").strip()
    saved_key = str(pi_cfg.get("api_key") or "").strip()
    if saved_key and (not saved_prov or saved_prov == prov):
        return saved_key

    if (settings.pi_api_key or "").strip() and (not settings.pi_provider or settings.pi_provider == prov):
        return settings.pi_api_key.strip()

    for env_name in PI_PROVIDER_ENV_KEYS.get(prov, ()):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val

    if store is not None and hasattr(store, "get_runtime_ai_config"):
        try:
            rt = store.get_runtime_ai_config()
            for prof in rt.get("llm_profiles") or []:
                if not isinstance(prof, dict):
                    continue
                k = str(prof.get("api_key") or "").strip()
                if not k:
                    continue
                proto = str(prof.get("protocol") or "").strip()
                tpl = str(prof.get("template_id") or "").strip()
                if (
                    (prov == "google" and proto == "gemini")
                    or (prov == "anthropic" and proto == "anthropic")
                    or (prov == tpl)
                ):
                    return k
        except Exception:
            pass

    return ""


async def check_pi_google_auth(
    settings: Settings,
    *,
    store: Any | None = None,
    provider: str | None = None,
    runner_fn: Callable[[str, str], Awaitable[tuple[int, str, str]]] | None = None,
) -> dict[str, Any]:
    """Check Pi provider readiness (7-day OAuth window for google-ai-ultra; API key / custom base URL otherwise)."""
    pi_cfg: dict[str, Any] = {}
    if store is not None and hasattr(store, "get_pi_agent_config"):
        try:
            raw_cfg = store.get_pi_agent_config()
            if isinstance(raw_cfg, dict):
                pi_cfg = raw_cfg
        except Exception:
            pi_cfg = {}
    target_provider = (provider or pi_cfg.get("provider") or settings.pi_provider or "google-ai-ultra").strip()
    now_dt = _now_utc()
    checked_at = now_dt.isoformat(timespec="seconds").replace("+00:00", "Z")
    fallback_provider = str(pi_cfg.get("fallback_provider") or settings.pi_fallback_provider).strip()
    fallback_model = str(pi_cfg.get("fallback_model") or settings.pi_fallback_model).strip()
    is_google_oauth = target_provider == "google-ai-ultra"

    base: dict[str, Any] = {
        "provider": target_provider,
        "status": "unconfigured",
        "cli_status": "",
        "requires_oauth": is_google_oauth,
        "remaining_hours": None,
        "expires_at": None,
        "last_reauth_at": None,
        "fallback_provider": fallback_provider,
        "fallback_model": fallback_model,
        "reauth_available": is_google_oauth,
        "message": "",
        "checked_at": checked_at,
    }

    if not is_google_oauth:
        # Non-Google-OAuth providers can be ready via API key, custom base URL, or models.json.
        resolved_key = resolve_pi_provider_api_key(settings, store=store, provider=target_provider)
        custom_base = str(pi_cfg.get("base_url") or settings.pi_base_url or "").strip()
        if resolved_key:
            base["status"] = "ok"
            base["cli_status"] = "api_key_ready"
            base["message"] = f"{target_provider} 已通过 API Key 就绪"
            return base
        if custom_base or _has_provider_in_models_json(settings.pi_auth_file, target_provider):
            base["status"] = "ok"
            base["cli_status"] = "models_json_ready"
            base["message"] = f"{target_provider} 已通过自定义端点就绪"
            return base
        if target_provider == "ollama":
            base["status"] = "ok"
            base["cli_status"] = "local_ready"
            base["message"] = "ollama 本地端点就绪"
            return base

        if runner_fn is not None:
            rc, stdout, stderr = await runner_fn(settings.pi_bin, target_provider)
        else:
            rc, stdout, stderr = await _default_check_runner(
                settings.pi_bin,
                target_provider,
                agent_dir=settings.pi_auth_file.parent,
            )
        if rc == 0:
            base["status"] = "ok"
            base["cli_status"] = "ready"
            base["message"] = f"{target_provider} 就绪"
        else:
            base["status"] = "unconfigured"
            base["cli_status"] = "not_ready"
            env_hint = PI_PROVIDER_ENV_KEYS.get(target_provider, ())
            hint_str = f"（请配置 API Key 或环境变量 {env_hint[0]}）" if env_hint else ""
            base["message"] = (stderr or stdout or f"{target_provider} 尚未配置凭据{hint_str}").strip()[:200]
        return base

    meta = _read_auth_metadata(settings.pi_auth_file, target_provider)
    last_reauth_raw = ""
    saved_refresh_fp = ""
    if store is not None and hasattr(store, "get_setting"):
        val = store.get_setting("pi_google_last_reauth_at")
        if isinstance(val, str):
            last_reauth_raw = val.strip()
        elif isinstance(val, dict):
            last_reauth_raw = str(val.get("at") or "").strip()
            saved_refresh_fp = str(val.get("refresh_fp") or "").strip()

    anchor_dt = _parse_iso(last_reauth_raw)
    meta_refresh_fp = str(meta.get("refresh_fp") or "")
    if meta["has_provider"] and meta["mtime_dt"] is not None:
        if meta_refresh_fp and saved_refresh_fp and meta_refresh_fp == saved_refresh_fp:
            # Same refresh token grant: hourly access-token refresh rewrites mtime without extending the 7-day window.
            if anchor_dt is None:
                anchor_dt = meta["mtime_dt"]
        elif meta_refresh_fp and saved_refresh_fp and meta_refresh_fp != saved_refresh_fp:
            # Refresh token changed (new /login outside UI): reset anchor to file mtime and store new fingerprint.
            anchor_dt = meta["mtime_dt"]
            if store is not None and hasattr(store, "set_setting"):
                store.set_setting(
                    "pi_google_last_reauth_at",
                    {
                        "at": anchor_dt.isoformat(timespec="seconds").replace("+00:00", "Z"),
                        "refresh_fp": meta_refresh_fp,
                    },
                )
        else:
            if anchor_dt is None or meta["mtime_dt"] > anchor_dt:
                anchor_dt = meta["mtime_dt"]
            if meta_refresh_fp and anchor_dt is not None and store is not None and hasattr(store, "set_setting"):
                store.set_setting(
                    "pi_google_last_reauth_at",
                    {
                        "at": anchor_dt.isoformat(timespec="seconds").replace("+00:00", "Z"),
                        "refresh_fp": meta_refresh_fp,
                    },
                )

    remaining_hours: float | None = None
    expires_at: str | None = None
    if anchor_dt is not None:
        exp_dt = anchor_dt + timedelta(hours=GOOGLE_OAUTH_WINDOW_HOURS)
        expires_at = exp_dt.isoformat(timespec="seconds").replace("+00:00", "Z")
        remaining_hours = round((exp_dt - now_dt).total_seconds() / 3600.0, 1)
        base["last_reauth_at"] = anchor_dt.isoformat(timespec="seconds").replace("+00:00", "Z")
        base["expires_at"] = expires_at
        base["remaining_hours"] = remaining_hours

    if runner_fn is not None:
        rc, stdout, stderr = await runner_fn(settings.pi_bin, target_provider)
    else:
        rc, stdout, stderr = await _default_check_runner(
            settings.pi_bin,
            target_provider,
            agent_dir=settings.pi_auth_file.parent,
            allow_refresh=bool(meta.get("access_expired")),
        )
    cli_status = ""
    cli_reason = ""
    try:
        parsed = json.loads(stdout.strip()) if stdout.strip().startswith("{") else {}
        if isinstance(parsed, dict):
            cli_status = str(parsed.get("status") or "").strip().lower()
            cli_reason = str(parsed.get("reason") or "").strip()
    except json.JSONDecodeError:
        cli_status = ""
    base["cli_status"] = cli_status or ("ready" if rc == 0 else "invalid")

    if rc != 0 or cli_status in ("not_ready", "invalid", "error"):
        if not meta["has_provider"] and runner_fn is None and rc in (1, 127) and (rc == 127 or not meta["exists"]):
            base["status"] = "unconfigured"
        else:
            base["status"] = "expired"
            base["remaining_hours"] = 0.0
        detail = (stderr or cli_reason or "").strip()[:160]
        base["message"] = (
            f"Google AI Ultra 授权已失效（已前置拦截，避免卡顿 55s）{('：' + detail) if detail else ''}"
        )
        return base

    if remaining_hours is not None and remaining_hours <= 0:
        base["status"] = "expired"
        base["remaining_hours"] = 0.0
        base["message"] = "Google AI Ultra 7 天授权窗口已到期，请一键重新授权或临时切备用路由。"
        return base

    if remaining_hours is not None and remaining_hours <= EXPIRING_SOON_THRESHOLD_HOURS:
        base["status"] = "expiring_soon"
        hrs_lbl = max(0.5, remaining_hours)
        base["message"] = f"Google AI Ultra 授权将于约 {hrs_lbl:.0f} 小时后到期，建议提前一键续签。"
        return base

    base["status"] = "ok"
    if remaining_hours is not None:
        days = int(remaining_hours // 24)
        hrs = int(round(remaining_hours % 24))
        base["message"] = f"Google AI Ultra 授权健康（预计剩余 {days} 天 {hrs} 小时）"
    else:
        base["message"] = "Google AI Ultra 授权就绪"
    return base


def resolve_pi_fallback_route(
    settings: Settings,
    store: Any | None = None,
    pi_cfg: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Resolve fallback (provider, model) using configured Pi fallback or an API-key LLM profile."""
    cfg_dict = pi_cfg
    if cfg_dict is None:
        cfg_dict = {}
        if store is not None and hasattr(store, "get_pi_agent_config"):
            try:
                raw_cfg = store.get_pi_agent_config()
                if isinstance(raw_cfg, dict):
                    cfg_dict = raw_cfg
            except Exception:
                cfg_dict = {}
    fb_prov = str(cfg_dict.get("fallback_provider") or settings.pi_fallback_provider).strip()
    fb_mod = str(cfg_dict.get("fallback_model") or settings.pi_fallback_model).strip()
    if fb_prov == "magpie" and not settings.magpie_enabled and store is not None and hasattr(store, "get_runtime_ai_config"):
        # Fall back to any configured API-key LLM profile when Magpie is disabled
        try:
            for prof in store.get_runtime_ai_config().get("llm_profiles") or []:
                if not isinstance(prof, dict) or not str(prof.get("api_key") or "").strip():
                    continue
                proto = str(prof.get("protocol") or "").strip()
                tpl = str(prof.get("template_id") or "").strip()
                cand_model = str(prof.get("model") or "").strip()
                if not cand_model:
                    continue
                if proto == "gemini":
                    fb_prov, fb_mod = "google", cand_model
                    break
                if proto == "anthropic":
                    fb_prov, fb_mod = "anthropic", cand_model
                    break
                if tpl in ("openai", "deepseek", "openrouter"):
                    fb_prov, fb_mod = tpl, cand_model
                    break
        except Exception:
            pass
    return fb_prov, fb_mod


async def ensure_pi_route_ready(
    settings: Settings,
    store: Any | None = None,
    *,
    provider: str | None = None,
    model: str | None = None,
    allow_fallback: bool = False,
    check_runner_fn: Callable[[str, str], Awaitable[tuple[int, str, str]]] | None = None,
) -> dict[str, Any]:
    """Fail-fast gate before invoking Pi CLI; returns explicit route metadata."""
    pi_cfg: dict[str, Any] = {}
    if store is not None and hasattr(store, "get_pi_agent_config"):
        try:
            raw_cfg = store.get_pi_agent_config()
            if isinstance(raw_cfg, dict):
                pi_cfg = raw_cfg
        except Exception:
            pi_cfg = {}
    eff_provider = (provider or pi_cfg.get("provider") or settings.pi_provider or "google-ai-ultra").strip()
    eff_model = (model or pi_cfg.get("model") or settings.pi_model or "gemini-helium").strip()

    if eff_provider != "google-ai-ultra":
        return {
            "provider": eff_provider,
            "model": eff_model,
            "used_fallback": False,
            "auth_status": None,
        }

    status = await check_pi_google_auth(
        settings,
        store=store,
        provider=eff_provider,
        runner_fn=check_runner_fn,
    )
    if status["status"] in ("ok", "expiring_soon"):
        return {
            "provider": eff_provider,
            "model": eff_model,
            "used_fallback": False,
            "auth_status": status,
        }

    if allow_fallback:
        fb_prov, fb_mod = resolve_pi_fallback_route(settings, store=store, pi_cfg=pi_cfg)
        return {
            "provider": fb_prov,
            "model": fb_mod,
            "used_fallback": True,
            "fallback_reason": status["message"],
            "auth_status": status,
        }

    raise PiAuthExpiredError(
        status["message"] or "Google AI Ultra 授权已过期，请重新授权或显式切换备用路由。",
        provider=eff_provider,
        auth_status=status,
    )


class PiAuthManager:
    """Manages local-browser and remote --no-browser Google OAuth re-auth jobs."""

    def __init__(
        self,
        settings: Settings,
        store: Any | None = None,
        *,
        login_launcher_fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
        check_runner_fn: Callable[[str, str], Awaitable[tuple[int, str, str]]] | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._login_launcher_fn = login_launcher_fn
        self._check_runner_fn = check_runner_fn
        self._jobs: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._procs: dict[str, asyncio.subprocess.Process] = {}

    async def get_status(self, *, provider: str | None = None) -> dict[str, Any]:
        return await check_pi_google_auth(
            self._settings,
            store=self._store,
            provider=provider,
            runner_fn=self._check_runner_fn,
        )

    def _record_reauth_success(self) -> None:
        if self._store is not None and hasattr(self._store, "set_setting"):
            meta = _read_auth_metadata(self._settings.pi_auth_file, "google-ai-ultra")
            self._store.set_setting(
                "pi_google_last_reauth_at",
                {
                    "at": _now_iso(),
                    "refresh_fp": str(meta.get("refresh_fp") or ""),
                },
            )

    async def start_reauth(self, *, remote: bool = False) -> dict[str, Any]:
        mode = "remote_url" if remote else "local_browser"
        # Reuse any in-flight re-auth job of the same mode to prevent concurrent OAuth port collisions.
        for existing_id, existing in list(self._jobs.items()):
            if existing.get("mode") != mode:
                continue
            if existing.get("status") not in ("starting", "waiting_user", "running"):
                continue
            proc = self._procs.get(existing_id)
            if proc is not None and proc.returncode is None:
                return dict(existing)
            if self._login_launcher_fn is not None and not existing.get("finished_at"):
                return dict(existing)

        job_id = f"auth-{uuid.uuid4().hex[:10]}"
        job: dict[str, Any] = {
            "ok": True,
            "job_id": job_id,
            "provider": "google-ai-ultra",
            "mode": mode,
            "status": "starting",
            "auth_url": "",
            "user_code": "",
            "message": "正在启动 Google AI Ultra 浏览器授权…" if not remote else "正在生成远程授权链接…",
            "started_at": _now_iso(),
            "finished_at": None,
            "error": "",
        }
        self._jobs[job_id] = job

        if self._login_launcher_fn is not None:
            res = await self._login_launcher_fn({"remote": remote, "job_id": job_id})
            job.update(
                {
                    "ok": bool(res.get("ok", True)),
                    "status": str(res.get("status") or ("waiting_user" if remote else "running")),
                    "auth_url": str(res.get("auth_url") or ""),
                    "user_code": str(res.get("user_code") or ""),
                    "message": str(res.get("message") or job["message"]),
                    "error": str(res.get("error") or ""),
                }
            )
            if job["status"] == "done":
                job["finished_at"] = _now_iso()
                self._record_reauth_success()
            return dict(job)

        args = [self._settings.pi_bin, "auth", "login", "google-ai-ultra"]
        if remote:
            args.append("--no-browser")
        reauth_env = dict(os.environ)
        reauth_env["PI_CODING_AGENT_DIR"] = str(self._settings.pi_auth_file.parent)
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                env=reauth_env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except OSError as exc:
            job["ok"] = False
            job["status"] = "error"
            job["error"] = f"无法启动 pi CLI：{exc}"
            job["message"] = job["error"]
            job["finished_at"] = _now_iso()
            return dict(job)

        self._procs[job_id] = proc
        job["status"] = "waiting_user"

        buf_lines: list[str] = []
        if remote and proc.stdout is not None:
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                rem = max(0.2, deadline - time.monotonic())
                try:
                    line_b = await asyncio.wait_for(proc.stdout.readline(), timeout=rem)
                except asyncio.TimeoutError:
                    break
                if not line_b:
                    break
                ln = line_b.decode("utf-8", errors="replace").strip()
                if ln:
                    buf_lines.append(ln)
                    um = _URL_RE.search(ln)
                    if um and not job["auth_url"]:
                        job["auth_url"] = um.group(0)
                    cm = _USER_CODE_RE.search(ln)
                    if cm and not job["user_code"]:
                        job["user_code"] = cm.group(1)
                    if job["auth_url"]:
                        job["message"] = "请点击下方链接在浏览器中完成一次 Google 授权确认。"
                        break

        task = asyncio.create_task(self._watch_proc(job_id, proc, buf_lines))
        self._tasks[job_id] = task
        return dict(job)

    async def _watch_proc(
        self,
        job_id: str,
        proc: asyncio.subprocess.Process,
        initial_lines: list[str],
    ) -> None:
        job = self._jobs[job_id]
        lines = list(initial_lines)
        try:
            if proc.stdout is not None:
                while True:
                    line_b = await asyncio.wait_for(proc.stdout.readline(), timeout=180.0)
                    if not line_b:
                        break
                    ln = line_b.decode("utf-8", errors="replace").strip()
                    if ln:
                        lines.append(ln)
                        um = _URL_RE.search(ln)
                        if um and not job["auth_url"]:
                            job["auth_url"] = um.group(0)
                        cm = _USER_CODE_RE.search(ln)
                        if cm and not job["user_code"]:
                            job["user_code"] = cm.group(1)
            rc = await asyncio.wait_for(proc.wait(), timeout=10.0)
            if rc == 0:
                self._record_reauth_success()
                job["status"] = "done"
                job["message"] = "Google AI Ultra 授权已续签（7 天窗口已刷新）。"
            else:
                job["ok"] = False
                job["status"] = "error"
                tail = " | ".join(lines[-3:])[:240]
                job["error"] = tail or f"pi auth login 退出码 {rc}"
                job["message"] = f"授权未完成：{job['error']}"
        except asyncio.TimeoutError:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
            job["ok"] = False
            job["status"] = "error"
            job["error"] = "等待浏览器授权超时 (180s)"
            job["message"] = job["error"]
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.terminate()
            raise
        finally:
            job["finished_at"] = _now_iso()
            self._procs.pop(job_id, None)
            self._tasks.pop(job_id, None)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        j = self._jobs.get(job_id)
        return dict(j) if j is not None else None

    async def shutdown(self) -> None:
        for jid, proc in list(self._procs.items()):
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
        for jid, task in list(self._tasks.items()):
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
