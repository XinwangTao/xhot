"""newsnow.busiyi.world adapter — Chinese platform hot lists.

Endpoint: ``https://newsnow.busiyi.world/api/s?id=<platform>`` and the response is

    {"status": "cache"|"success", "id": "weibo", "updatedTime": <ms>,
     "items": [{"id": ..., "title": ..., "url": ..., "mobileUrl": ..., "extra": {...}}]}

``extra`` only carries decorative icons, so there is **no heat number** here.
A browser User-Agent is a hard requirement (403 without it). weibo/baidu
occasionally answer 500 / reset the connection (10054): those classify as
retryable HTTP/network errors and are retried by :mod:`xhot.http`.

newsnow is reachable directly from this machine and is *more* stable without the
proxy, which is why the runner hands it a direct client.
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from ..http import HttpClient, ParseError

BASE = "https://newsnow.busiyi.world/api/s"
SOURCE = "newsnow"
VALID_STATUSES = ("success", "cache", "failed")


def platform_url(platform: str) -> str:
    return "{}?id={}".format(BASE, platform)


def parse(payload: dict, limit: Optional[int] = None) -> List[Dict[str, object]]:
    """Turn one newsnow payload into ranked items with title + url."""
    if not isinstance(payload, dict):
        raise ParseError("newsnow payload is not an object", source=SOURCE)
    items = payload.get("items")
    if not isinstance(items, list):
        raise ParseError("newsnow payload has no items list", source=SOURCE)
    rows: List[Dict[str, object]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("id") or "").strip()
        if not title:
            continue
        url = str(item.get("url") or item.get("mobileUrl") or "").strip()
        rows.append(
            {
                "rank": len(rows) + 1,
                "title": title,
                "url": url,
                "id": str(item.get("id") or "").strip(),
            }
        )
    if not rows:
        status = payload.get("status")
        raise ParseError(
            "newsnow returned no usable items (status={!r})".format(status), source=SOURCE
        )
    if limit is not None and limit > 0:
        rows = rows[:limit]
    return rows


def capture(
    client: HttpClient,
    platform: str,
    limit: Optional[int] = None,
    timeout: Optional[float] = None,
) -> Dict[str, object]:
    """Fetch and parse one platform board; raises on HTTP or parse failure."""
    url = platform_url(platform)
    payload, response = client.get_json(url, timeout=timeout)
    rows = parse(payload, limit=limit)
    return {
        "platform": platform,
        "items": rows,
        "url": response.url or url,
        "updated_at": _iso_from_ms(payload.get("updatedTime")),
        "status": payload.get("status"),
        "attempts": response.attempts,
        "elapsed": response.elapsed,
    }


def _iso_from_ms(value) -> str:
    try:
        millis = int(value)
    except (TypeError, ValueError):
        return ""
    try:
        return datetime.fromtimestamp(millis / 1000.0).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return ""
