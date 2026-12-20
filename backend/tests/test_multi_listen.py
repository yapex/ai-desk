"""Tests for dual/multi-listener socket binding and Wi-Fi/LAN launchd config."""

from __future__ import annotations

import asyncio
import plistlib
import socket
from pathlib import Path

import httpx
import pytest
import uvicorn

from wiki_desk.config import Settings
from wiki_desk.server import bind_listen_sockets, create_app, parse_listen_endpoints


def test_parse_listen_endpoints_default_and_extra() -> None:
    assert parse_listen_endpoints("127.0.0.1", 8785) == [("127.0.0.1", 8785)]

    parsed = parse_listen_endpoints(
        "127.0.0.1",
        8785,
        [" 0.0.0.0:8786 , 127.0.0.1:8785 ", "[::1]:8786", "0.0.0.0:8786"],
    )
    assert parsed == [("127.0.0.1", 8785), ("0.0.0.0", 8786), ("::1", 8786)]

    invalid_specs = [
        "no_port",
        ":8786",
        "0.0.0.0:notanint",
        "0.0.0.0:0",
        "0.0.0.0:70000",
        "::1:8786",
    ]
    for bad in invalid_specs:
        with pytest.raises(ValueError):
            parse_listen_endpoints("127.0.0.1", 8785, [bad])


def test_settings_reads_extra_listen_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WIKI_DESK_EXTRA_LISTEN", "0.0.0.0:8786, [::1]:8787")
    cfg = Settings(data_dir=tmp_path)
    assert cfg.extra_listen == ["0.0.0.0:8786", "[::1]:8787"]


def test_bind_listen_sockets_dual_ephemeral_and_cleanup_on_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sockets = bind_listen_sockets([("127.0.0.1", 0), ("0.0.0.0", 0)])
    try:
        assert len(sockets) == 2
        ports = [s.getsockname()[1] for s in sockets]
        assert all(1 <= p <= 65535 for p in ports)
    finally:
        for s in sockets:
            s.close()

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    occupied_port = blocker.getsockname()[1]

    created: list[socket.socket] = []
    real_socket = socket.socket

    def tracking_socket(*args, **kwargs):
        s = real_socket(*args, **kwargs)
        created.append(s)
        return s

    monkeypatch.setattr("wiki_desk.server.socket.socket", tracking_socket)
    try:
        with pytest.raises(OSError):
            bind_listen_sockets([("127.0.0.1", 0), ("127.0.0.1", occupied_port)])
        assert len(created) == 2
        assert created[0].fileno() == -1
        assert created[1].fileno() == -1
    finally:
        blocker.close()
        for s in created:
            if s.fileno() != -1:
                s.close()


def test_uvicorn_multi_socket_serves_health_on_both_listeners(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WIKI_DESK_WIKIS_JSON", "[]")
    cfg = Settings(data_dir=tmp_path / "state")
    app = create_app(cfg)
    sockets = bind_listen_sockets([("127.0.0.1", 0), ("127.0.0.1", 0)])
    port1, port2 = (s.getsockname()[1] for s in sockets)

    async def _run_and_probe() -> None:
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port1,
            log_level="error",
            timeout_graceful_shutdown=1,
        )
        server = uvicorn.Server(config)
        serve_task = asyncio.create_task(server.serve(sockets=sockets))
        try:
            for _ in range(100):
                if server.started or serve_task.done():
                    break
                await asyncio.sleep(0.05)
            assert server.started, "uvicorn server failed to start"
            async with httpx.AsyncClient(trust_env=False, timeout=5.0) as client:
                for p in (port1, port2):
                    resp = await client.get(f"http://127.0.0.1:{p}/api/health")
                    assert resp.status_code == 200
                    assert resp.json()["status"] == "ok"
        finally:
            server.should_exit = True
            await serve_task

    try:
        asyncio.run(_run_and_probe())
    finally:
        for s in sockets:
            try:
                s.close()
            except OSError:
                pass


def test_launchd_plist_and_install_script_configure_lan_listener() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    plist_path = repo_root / "scripts" / "com.yapex.wiki-desk.plist"
    data = plistlib.loads(plist_path.read_bytes())
    prog_args = data["ProgramArguments"]
    expected_tail = ["--host", "127.0.0.1", "--port", "8785", "--extra-listen", "0.0.0.0:8786"]
    assert prog_args[1:] == expected_tail

    install_sh = (repo_root / "scripts" / "install_launchd_and_tailscale.sh").read_text(encoding="utf-8")
    assert "iTCP:8785,8786" in install_sh
    assert "/opt/homebrew/bin/tailscale serve --bg --https=8785 --yes http://127.0.0.1:8785" in install_sh
