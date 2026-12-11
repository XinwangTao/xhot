"""HTTP layer tests: retry policy, proxy resolution, explicit-proxy isolation.

The integration cases run against a loopback ``http.server`` so they stay
offline and deterministic.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from xhot.http import (
    FetchError,
    HttpClient,
    proxy_endpoint,
    resolve_proxy,
    retry_call,
)


# --------------------------------------------------------------------------- #
# retry_call
# --------------------------------------------------------------------------- #
def test_retry_call_retries_network_errors_with_exponential_backoff():
    sleeps = []
    calls = []

    def flaky(attempt: int) -> str:
        calls.append(attempt)
        if attempt < 3:
            raise FetchError("connection reset", kind="network")
        return "ok"

    assert retry_call(flaky, retries=3, backoff=1.0, sleep=sleeps.append) == "ok"
    assert calls == [1, 2, 3]
    assert sleeps == [1.0, 2.0]


def test_retry_call_gives_up_and_records_attempt_count():
    def always(attempt: int) -> str:
        raise FetchError("timeout", kind="network")

    with pytest.raises(FetchError) as info:
        retry_call(always, retries=2, backoff=1.0, sleep=lambda _seconds: None)
    assert info.value.attempts == 3


def test_retry_call_never_retries_parse_errors():
    calls = []

    def malformed(attempt: int) -> str:
        calls.append(attempt)
        raise FetchError("bad html", kind="parse")

    with pytest.raises(FetchError):
        retry_call(malformed, retries=3, sleep=lambda _seconds: None)
    assert calls == [1]


def test_retry_call_never_retries_client_errors():
    calls = []

    def forbidden(attempt: int) -> str:
        calls.append(attempt)
        raise FetchError("HTTP 403", kind="http", status=403)

    with pytest.raises(FetchError):
        retry_call(forbidden, retries=3, sleep=lambda _seconds: None)
    assert calls == [1]


def test_fetcherror_retryable_matrix():
    assert FetchError("x", kind="network").retryable is True
    assert FetchError("x", kind="http", status=500).retryable is True
    assert FetchError("x", kind="http", status=429).retryable is True
    assert FetchError("x", kind="http", status=403).retryable is False
    assert FetchError("x", kind="http", status=200).retryable is False
    assert FetchError("x", kind="parse").retryable is False


# --------------------------------------------------------------------------- #
# proxy resolution
# --------------------------------------------------------------------------- #
def test_resolve_proxy_explicit_url_is_verbatim():
    assert resolve_proxy("http://10.0.0.1:8080") == "http://10.0.0.1:8080"


@pytest.mark.parametrize("mode", ["none", "off", "direct", "no", "FALSE"])
def test_resolve_proxy_direct_modes(mode):
    assert resolve_proxy(mode) == ""


def test_resolve_proxy_auto_prefers_environment():
    assert (
        resolve_proxy("auto", env={"HTTPS_PROXY": "http://127.0.0.1:9999"})
        == "http://127.0.0.1:9999"
    )
    assert (
        resolve_proxy("auto", env={"XHOT_PROXY": "http://x:1", "HTTPS_PROXY": "http://y:2"})
        == "http://x:1"
    )


def test_proxy_endpoint_labels():
    assert proxy_endpoint("http://127.0.0.1:7890") == "127.0.0.1:7890"
    assert proxy_endpoint("") == "direct"


def test_direct_client_ignores_ambient_proxy(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://should-not-be-used:9")
    client = HttpClient(proxy="none")
    assert client.proxy == ""
    assert client._proxy_map() == {}


# --------------------------------------------------------------------------- #
# loopback integration
# --------------------------------------------------------------------------- #
class _FlakyHandler(BaseHTTPRequestHandler):
    counter = 0
    fail_first = 1

    def do_GET(self):  # noqa: N802 - http.server API
        type(self).counter += 1
        if type(self).counter <= type(self).fail_first:
            self.send_error(500, "planned failure")
            return
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silence the test server
        return


@pytest.fixture()
def flaky_server():
    handler = type("Handler", (_FlakyHandler,), {"counter": 0, "fail_first": 1})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield handler, "http://127.0.0.1:{}".format(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()


def test_client_retries_5xx_then_succeeds(flaky_server):
    handler, base = flaky_server
    client = HttpClient(proxy="none", timeout=5, retries=2, backoff=0.0, sleep=lambda _s: None)
    response = client.get_text(base + "/thing")
    assert response == "ok"
    assert handler.counter == 2


def test_client_does_not_retry_4xx():
    class Forbidden(BaseHTTPRequestHandler):
        seen = 0

        def do_GET(self):  # noqa: N802
            type(self).seen += 1
            self.send_error(403, "nope")

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Forbidden)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = HttpClient(proxy="none", timeout=5, retries=3, backoff=0.0, sleep=lambda _s: None)
        with pytest.raises(FetchError) as info:
            client.get("http://127.0.0.1:{}/x".format(server.server_address[1]))
        assert info.value.status == 403
        assert info.value.attempts == 1
        assert Forbidden.seen == 1
    finally:
        server.shutdown()
        server.server_close()


def test_client_classifies_connection_failure_as_network():
    client = HttpClient(proxy="none", timeout=0.5, retries=0, backoff=0.0, sleep=lambda _s: None)
    with pytest.raises(FetchError) as info:
        client.get("http://127.0.0.1:1/never")
    assert info.value.kind == "network"
