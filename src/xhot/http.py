"""HTTP layer: one browser UA, explicit proxy choice, retries, error classes.

Everything in xhot goes through this module, which keeps three promises the rest
of the package relies on:

* a *browser* User-Agent is always sent (newsnow returns 403 without it);
* the proxy is resolved **once per client** and passed explicitly to urllib, so
  ambient ``HTTPS_PROXY`` variables can never silently mix direct and proxied
  traffic inside one run;
* network failures are retried with exponential backoff (1s, 2s, 4s ...), while
  parse failures are not retried at all — a malformed page will not heal itself.

Only the standard library is used (urllib / socket / json).
"""

from __future__ import annotations

import gzip
import json
import os
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, Mapping, Optional

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# Checked in order when the proxy mode is ``auto``.
PROXY_ENV_KEYS = (
    "XHOT_PROXY",
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "ALL_PROXY",
    "all_proxy",
)
DEFAULT_PROXY_PORTS = (7890, 7897)
DEFAULT_PROXY_HOSTS = ("127.0.0.1",)

MAX_BODY_BYTES = 8 * 1024 * 1024

ACCEPT_HTML = "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"
ACCEPT_JSON = "application/json,text/plain;q=0.9,*/*;q=0.8"


class FetchError(RuntimeError):
    """A classified fetch failure.

    ``kind`` is one of ``network``, ``http``, ``parse`` or ``config``.
    ``retryable`` decides whether :func:`retry_call` tries again.
    """

    def __init__(
        self,
        message: str,
        *,
        kind: str = "network",
        status: Optional[int] = None,
        url: str = "",
        attempts: int = 1,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.url = url
        self.attempts = attempts

    @property
    def retryable(self) -> bool:
        if self.kind == "network":
            return True
        if self.kind == "http" and self.status is not None:
            return self.status == 429 or self.status == 408 or self.status >= 500
        return False

    def __str__(self) -> str:  # pragma: no cover - trivial
        return str(self.args[0]) if self.args else self.kind


class ParseError(ValueError):
    """A page answered but its contents did not match the expected shape.

    Parse errors are never retried: retrying the same bytes cannot help.
    """

    def __init__(self, message: str, *, source: str = "") -> None:
        super().__init__(message)
        self.source = source


@dataclass
class Response:
    """One successful (2xx) response, already decoded to text."""

    url: str
    status: int
    body: str
    encoding: str
    attempts: int = 1
    elapsed: float = 0.0


# --------------------------------------------------------------------------- #
# proxy
# --------------------------------------------------------------------------- #
def port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    """True when a TCP connect to ``host:port`` succeeds quickly."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def is_direct_mode(mode: str) -> bool:
    return (mode or "").strip().lower() in {"none", "off", "direct", "no", "false"}


def probe_local_proxy(
    hosts: tuple = DEFAULT_PROXY_HOSTS, ports: tuple = DEFAULT_PROXY_PORTS
) -> str:
    """First ``http://host:port`` that accepts a connection, else ``""``."""
    for host in hosts:
        for port in ports:
            if port_open(host, port):
                return "http://{}:{}".format(host, port)
    return ""


def proxy_from_env(env: Optional[Mapping[str, str]] = None) -> str:
    source = os.environ if env is None else env
    for key in PROXY_ENV_KEYS:
        value = (source.get(key) or "").strip()
        if value:
            return value
    return ""


def resolve_proxy(mode: str = "auto", env: Optional[Mapping[str, str]] = None) -> str:
    """Turn a configured proxy mode into a concrete URL.

    * ``auto``    — environment first, then probe 127.0.0.1:7890 / :7897;
    * ``none``    — force a direct connection (returns ``""``);
    * ``<url>``   — used verbatim, e.g. ``http://127.0.0.1:7890``.
    """
    text = (mode or "auto").strip()
    if is_direct_mode(text):
        return ""
    if text.lower() != "auto":
        return text
    from_env = proxy_from_env(env)
    if from_env:
        return from_env
    return probe_local_proxy()


def proxy_endpoint(proxy: str) -> str:
    """Short human label for logs: the host:port of a proxy URL."""
    text = (proxy or "").strip()
    if not text:
        return "direct"
    tail = text.split("://", 1)[-1].rstrip("/")
    return tail or text


# --------------------------------------------------------------------------- #
# retries
# --------------------------------------------------------------------------- #
def retry_call(
    func: Callable[[int], Response],
    *,
    retries: int = 3,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Response:
    """Call ``func(attempt_number)`` retrying retryable :class:`FetchError`\\ s.

    ``retries`` counts *retries after the first attempt*, so ``retries=3`` makes
    at most four requests and sleeps 1s, 2s, 4s between them.
    """
    attempts = 0
    while True:
        attempts += 1
        try:
            return func(attempts)
        except FetchError as exc:
            exc.attempts = attempts
            if attempts > retries or not exc.retryable:
                raise
            sleep(backoff * (2 ** (attempts - 1)))


# --------------------------------------------------------------------------- #
# client
# --------------------------------------------------------------------------- #
class HttpClient:
    """A tiny urllib client bound to one proxy decision and one retry policy."""

    def __init__(
        self,
        proxy: str = "auto",
        timeout: float = 20.0,
        retries: int = 3,
        backoff: float = 1.0,
        user_agent: str = USER_AGENT,
        sleep: Callable[[float], None] = time.sleep,
        env: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.proxy_mode = proxy or "auto"
        self.proxy = resolve_proxy(self.proxy_mode, env=env)
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.backoff = float(backoff)
        self.user_agent = user_agent
        self._sleep = sleep

    @property
    def proxy_label(self) -> str:
        return proxy_endpoint(self.proxy)

    # -- low level --------------------------------------------------------- #
    def _proxy_map(self) -> Dict[str, str]:
        if not self.proxy:
            return {}
        return {"http": self.proxy, "https": self.proxy}

    def _once(
        self, url: str, headers: Optional[Mapping[str, str]], timeout: Optional[float]
    ) -> Response:
        started = time.time()
        request_headers = {
            "User-Agent": self.user_agent,
            "Accept": ACCEPT_HTML,
            "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
            "Connection": "close",
        }
        if headers:
            request_headers.update(headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(self._proxy_map()))
        request = urllib.request.Request(url, headers=request_headers)
        read_timeout = self.timeout if timeout is None else float(timeout)
        try:
            with opener.open(request, timeout=read_timeout) as handle:
                raw = handle.read(MAX_BODY_BYTES + 1)
                status = int(getattr(handle, "status", 0) or 0)
                content_type = handle.headers.get("Content-Type", "") if handle.headers else ""
                charset = handle.headers.get_content_charset() if handle.headers else None
                final_url = handle.geturl()
        except urllib.error.HTTPError as exc:  # 4xx / 5xx
            detail = _snippet(exc)
            raise FetchError(
                "HTTP {} from {}: {}".format(exc.code, url, detail),
                kind="http",
                status=int(exc.code),
                url=url,
            ) from exc
        except urllib.error.URLError as exc:
            raise _network_error(url, exc.reason) from exc
        except (socket.timeout, TimeoutError) as exc:
            raise FetchError(
                "timeout after {}s from {}".format(read_timeout, url), kind="network", url=url
            ) from exc
        except OSError as exc:
            raise _network_error(url, exc) from exc

        if len(raw) > MAX_BODY_BYTES:
            raise FetchError(
                "response larger than {} bytes from {}".format(MAX_BODY_BYTES, url),
                kind="parse",
                url=url,
            )
        if raw[:2] == b"\x1f\x8b":  # some CDNs gzip even without Accept-Encoding
            try:
                raw = gzip.decompress(raw)
            except OSError as exc:
                raise FetchError(
                    "bad gzip body from {}: {}".format(url, exc), kind="parse", url=url
                ) from exc
        body = _decode(raw, charset)
        return Response(
            url=final_url or url,
            status=status,
            body=body,
            encoding=charset or "utf-8",
            attempts=1,
            elapsed=round(time.time() - started, 2),
        )

    # -- public ------------------------------------------------------------ #
    def get(
        self,
        url: str,
        *,
        headers: Optional[Mapping[str, str]] = None,
        retries: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> Response:
        """GET ``url`` and return decoded text; raises :class:`FetchError`."""
        started = time.time()
        budget = self.retries if retries is None else max(0, int(retries))
        attempts = 0

        def call(attempt: int) -> Response:
            nonlocal attempts
            attempts = attempt
            return self._once(url, headers, timeout)

        try:
            response = retry_call(call, retries=budget, backoff=self.backoff, sleep=self._sleep)
        except FetchError as exc:
            exc.elapsed = round(time.time() - started, 2)
            raise
        response.attempts = attempts
        response.elapsed = round(time.time() - started, 2)
        return response

    def get_text(self, url: str, **kwargs) -> str:
        return self.get(url, **kwargs).body

    def get_json(self, url: str, **kwargs) -> "tuple[dict, Response]":
        if "headers" not in kwargs:
            kwargs["headers"] = {"Accept": ACCEPT_JSON}
        response = self.get(url, **kwargs)
        try:
            payload = json.loads(response.body)
        except ValueError as exc:
            raise FetchError(
                "invalid JSON from {}: {}".format(url, exc), kind="parse", url=url
            ) from exc
        if not isinstance(payload, dict):
            raise FetchError(
                "JSON from {} is not an object".format(url), kind="parse", url=url
            )
        return payload, response


def _network_error(url: str, reason) -> FetchError:
    text = str(reason) or reason.__class__.__name__
    return FetchError("network error from {}: {}".format(url, text), kind="network", url=url)


def _snippet(exc: urllib.error.HTTPError, limit: int = 120) -> str:
    try:
        raw = exc.read(4096)
    except Exception:  # noqa: BLE001 - diagnostics must never mask the HTTP error
        return ""
    text = _decode(raw or b"", None)
    text = " ".join(text.split())
    return text[:limit]


def _decode(raw: bytes, charset: Optional[str]) -> str:
    candidates = []
    if charset:
        candidates.append(charset)
    candidates.extend(["utf-8", "gb18030"])
    for candidate in candidates:
        try:
            text = raw.decode(candidate)
            break
        except (LookupError, UnicodeDecodeError):
            continue
    else:
        text = raw.decode("utf-8", "replace")
    return text.lstrip("\ufeff")
