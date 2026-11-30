"""Full-stack fixture: the real mock ATS served by uvicorn, real Chromium via Playwright, real SQLite + checkpoints."""

import socket
import threading
import time

import httpx
import pytest
import uvicorn


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def ats_url(tmp_path_factory):
    import os

    os.environ["MOCK_ATS_STORE"] = str(tmp_path_factory.mktemp("ats") / "submissions.db")
    import importlib

    import mock_ats.store

    importlib.reload(mock_ats.store)
    from mock_ats.app import app

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{base}/healthz").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    yield base
    server.should_exit = True
    thread.join(timeout=5)
