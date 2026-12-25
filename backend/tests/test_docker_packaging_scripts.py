"""Tests for Stage 2 Docker packaging scripts, entrypoint proxy rewrite, and compose manifest."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ENTRYPOINT = REPO_ROOT / "docker" / "entrypoint.sh"
UV_SHIM = REPO_ROOT / "docker" / "uv-shim.sh"
DOCKERFILE = REPO_ROOT / "Dockerfile"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy_mac.sh"
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_docker_image.sh"
MIGRATE_SCRIPT = REPO_ROOT / "scripts" / "migrate_to_invest_data.sh"


def test_entrypoint_rewrites_loopback_proxies_and_merges_no_proxy() -> None:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HTTP_PROXY": "http://127.0.0.1:7890",
        "HTTPS_PROXY": "http://localhost:7890",
        "http_proxy": "http://[::1]:7890",
        "ALL_PROXY": "socks5://user:pass@127.0.0.1:7891",
        "LOCAL_PROXY": "http://192.168.1.10:8080",
        "NO_PROXY": "example.com,localhost",
    }
    proc = subprocess.run(
        ["bash", str(ENTRYPOINT), "--print-rewritten-env"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    kv = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    assert kv["HTTP_PROXY"] == "http://host.docker.internal:7890"
    assert kv["HTTPS_PROXY"] == "http://host.docker.internal:7890"
    assert kv["http_proxy"] == "http://host.docker.internal:7890"
    assert kv["ALL_PROXY"] == "socks5://user:pass@host.docker.internal:7891"
    # Non-loopback proxy must remain untouched
    assert kv["LOCAL_PROXY"] == "http://192.168.1.10:8080"
    np_items = [x.strip() for x in kv["NO_PROXY"].split(",") if x.strip()]
    assert "example.com" in np_items
    assert "host.docker.internal" in np_items
    assert "127.0.0.1" in np_items
    assert np_items.count("localhost") == 1
    assert kv["no_proxy"] == kv["NO_PROXY"]


def test_entrypoint_respects_rewrite_disable_flag() -> None:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "AI_DESK_REWRITE_LOOPBACK_PROXY": "0",
        "HTTP_PROXY": "http://127.0.0.1:7890",
    }
    proc = subprocess.run(
        ["bash", str(ENTRYPOINT), "--print-rewritten-env"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    kv = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    assert kv["HTTP_PROXY"] == "http://127.0.0.1:7890"


def test_deploy_mac_dry_run_generates_valid_env_and_override(tmp_path: Path) -> None:
    wiki_a = tmp_path / "yapex_ob"
    wiki_a.mkdir()
    ir_dir = tmp_path / "ir-materials"
    ir_dir.mkdir()
    db_dir = tmp_path / "invest-db"
    db_dir.mkdir()
    out_dir = tmp_path / "deploy_out"

    env = dict(os.environ)
    env.update(
        {
            "AI_DESK_PI_PROVIDER": "anthropic",
            "AI_DESK_PI_MODEL": "claude-sonnet-4-20250514",
            "ANTHROPIC_API_KEY": "sk-ant-dryrun-test",
            "AI_DESK_ENABLE_GEMINIDOCK": "0",
            "AI_DESK_ENABLE_MAGPIE": "0",
            "AI_DESK_HOST_STATE_DIR": str(tmp_path / "state"),
            "AI_DESK_HOST_IR_DIR": str(ir_dir),
            "AI_DESK_HOST_INVEST_DB_DIR": str(db_dir),
            "AI_DESK_HOST_PI_AUTH_DIR": str(tmp_path / "pi-auth"),
            "AI_DESK_HOST_WIKIS_LIST": str(wiki_a),
        }
    )
    subprocess.run(
        [
            "bash",
            str(DEPLOY_SCRIPT),
            "--non-interactive",
            "--dry-run",
            "--port",
            "18785",
            "--output-dir",
            str(out_dir),
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    env_file = out_dir / ".env"
    override_file = out_dir / "docker-compose.override.yml"
    assert env_file.is_file()
    assert override_file.is_file()
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600

    env_kv = dict(
        line.split("=", 1)
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#") and "=" in line
    )
    assert env_kv["AI_DESK_HOST_PORT"] == "18785"
    assert env_kv["AI_DESK_ENABLE_GEMINIDOCK"] == "0"
    assert env_kv["AI_DESK_ENABLE_MAGPIE"] == "0"
    assert env_kv["MINERU_SERVICE_ENABLED"] == "0"
    assert env_kv["AI_DESK_PI_PROVIDER"] == "anthropic"
    assert env_kv["AI_DESK_PI_MODEL"] == "claude-sonnet-4-20250514"
    assert env_kv["ANTHROPIC_API_KEY"] == "sk-ant-dryrun-test"
    assert f"{wiki_a}=/data/wikis/yapex_ob" in env_kv["AI_DESK_HOST_PATH_MAP"]
    assert f"{ir_dir}=/data/ir-materials" in env_kv["AI_DESK_HOST_PATH_MAP"]

    override = yaml.safe_load(override_file.read_text(encoding="utf-8"))
    vols = override["services"]["ai-desk"]["volumes"]
    assert f"{wiki_a}:/data/wikis/yapex_ob:rw" in vols


def test_docker_compose_manifest_and_script_syntax() -> None:
    compose = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    svc = compose["services"]["ai-desk"]
    assert "host.docker.internal:host-gateway" in svc["extra_hosts"]
    assert any("/api/health" in str(x) for x in svc["healthcheck"]["test"])
    targets = {v.rsplit(":", 1)[1] for v in svc["volumes"]}
    assert "/data" in targets
    assert any("invest_data" in str(v) for v in svc["volumes"])

    for script in (ENTRYPOINT, UV_SHIM, BUILD_SCRIPT, DEPLOY_SCRIPT, MIGRATE_SCRIPT):
        assert script.is_file()
        assert os.access(script, os.X_OK)
        subprocess.run(["bash", "-n", str(script)], check=True)


def test_uv_shim_dispatches_run_and_rejects_unsupported_subcommands() -> None:
    ver = subprocess.run(
        ["bash", str(UV_SHIM), "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "uv-shim" in ver.stdout

    run1 = subprocess.run(
        [
            "bash",
            str(UV_SHIM),
            "run",
            "--project",
            "/nonexistent/fake-project",
            "--frozen",
            "--no-dev",
            "python",
            "-c",
            "import sys; print('ok', sys.version_info[0])",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert run1.stdout.strip() == "ok 3"

    run2 = subprocess.run(
        [
            "bash",
            str(UV_SHIM),
            "run",
            "--project=/nonexistent/fake-project",
            "--",
            "python3",
            "-c",
            "print('dashdash')",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert run2.stdout.strip() == "dashdash"

    unsupported = subprocess.run(
        ["bash", str(UV_SHIM), "sync"],
        capture_output=True,
        text=True,
    )
    assert unsupported.returncode != 0
    assert "unsupported subcommand" in unsupported.stderr


def test_dockerfile_uses_single_python_pip_without_uv_binary() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "pip install --no-cache-dir uv" not in text
    assert "uv sync" not in text
    assert "pip install --no-cache-dir -e /app" in text
    assert "COPY docker/uv-shim.sh /usr/local/bin/uv" in text


def test_dockerfile_preinstalls_westock_cli() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "ARG WESTOCK_VERSION=1.0.5" in text
    assert "westock-data-skillhub@${WESTOCK_VERSION}" in text
    assert "COPY --from=pi-builder /opt/westock /opt/westock" in text
    assert "ln -sf /opt/westock/bin/westock-data-skillhub /usr/local/bin/westock-data-skillhub" in text
    assert "WESTOCK_CMD=/usr/local/bin/westock-data-skillhub" in text


def test_dockerfile_defaults_to_self_contained_domestic_mirrors() -> None:
    df = DOCKERFILE.read_text(encoding="utf-8")
    assert "ARG BASE_IMAGE_REGISTRY=" in df
    assert "ARG APT_MIRROR=mirrors.tuna.tsinghua.edu.cn" in df
    assert "ARG NPM_REGISTRY=https://registry.npmmirror.com" in df
    assert "ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple" in df
    assert "ARG INVEST_SKILLS_REPO=https://github.com/yapex/invest-skills" in df
    assert "DATA_PIPELINE_CACHE_DIR=/data/state/cache/invest_data" in df
    assert "AI_DESK_AUTO_INIT_PLAYGROUND=1" in df
    assert "AI_DESK_LEGACY_OB_WIKI=0" in df
    assert "COPY skills/llm-wiki /opt/ai-desk/builtin-skills/llm-wiki" in df
    assert "AI_DESK_BUILTIN_SKILLS_DIR=/opt/ai-desk/builtin-skills" in df
    assert "FROM ${BASE_IMAGE_REGISTRY}node:22-bookworm-slim AS frontend-builder" in df
    assert "FROM ${BASE_IMAGE_REGISTRY}python:3.12-slim-bookworm AS runtime" in df

    build_sh = BUILD_SCRIPT.read_text(encoding="utf-8")
    assert "pip.conf" not in build_sh
    assert "--official-mirrors" in build_sh
    assert "--base-registry" in build_sh
    assert "--from-local" in build_sh


def test_migrate_to_invest_data_dry_run_is_non_destructive(tmp_path: Path) -> None:
    target = tmp_path / "invest_data"
    res = subprocess.run(
        ["bash", str(MIGRATE_SCRIPT), "--target", str(target)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "DRY-RUN" in res.stdout
    assert not target.exists()
