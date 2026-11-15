"""More concurrent requests than the threadpool has threads must all be served (no lock held across threads)."""

import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from ui_server import serve

from eaedit.ui import read

REQUESTS = 60  # anyio's default threadpool has 40 threads


def test_many_concurrent_requests_all_served(app, monkeypatch):
    original = read.children

    def slow(session, parent):
        time.sleep(0.05)
        return original(session, parent)

    monkeypatch.setattr(read, "children", slow)
    with serve(app) as base:
        url = f"{base}/api/models/nafv4/tree?token=t"

        def get(_):
            try:
                with urllib.request.urlopen(url, timeout=15) as r:
                    return r.status
            except Exception as exc:  # a timeout here is the deadlock
                return repr(exc)

        with ThreadPoolExecutor(REQUESTS) as pool:
            statuses = list(pool.map(get, range(REQUESTS)))
        assert statuses == [200] * REQUESTS
