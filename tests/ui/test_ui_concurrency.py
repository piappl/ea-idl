"""More concurrent requests than the threadpool has threads must all be served (no lock held across threads)."""

import socket
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import uvicorn

from eaedit.ui import read

REQUESTS = 60  # anyio's default threadpool has 40 threads


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_many_concurrent_requests_all_served(app, monkeypatch):
    original = read.children

    def slow(session, parent):
        time.sleep(0.05)
        return original(session, parent)

    monkeypatch.setattr(read, "children", slow)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "uvicorn did not start"
            time.sleep(0.05)
        url = f"http://127.0.0.1:{port}/api/models/nafv4/tree?token=t"

        def get(_):
            try:
                with urllib.request.urlopen(url, timeout=15) as r:
                    return r.status
            except Exception as exc:  # a timeout here is the deadlock
                return repr(exc)

        with ThreadPoolExecutor(REQUESTS) as pool:
            statuses = list(pool.map(get, range(REQUESTS)))
        assert statuses == [200] * REQUESTS
    finally:
        server.should_exit = True
        thread.join(10)
