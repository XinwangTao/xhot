"""trends24.in adapter — X trend boards per region, with post counts.

The page carries one ``<ol class=trend-card__list>`` per hourly snapshot inside
``<div class=list-container>``, each introduced by
``<h3 class=title data-timestamp=...>``. Every ``<li>`` holds

    <span class=trend-name><a href="..." class=trend-link>NAME</a>
    <span class=tweet-count data-count=16954>17K</span></span>

Only some entries carry ``data-count`` (an empty string means "unknown", which is
kept as ``None``, never coerced to 0). trends24 itself has no movement column, so
movement is derived by comparing ranks with the previous hourly block.

Cloudflare answers direct requests with 403, so this source has to go through a
proxy (see :mod:`xhot.http`).
"""

from __future__ import annotations

import html as html_lib
import re
from datetime import datetime, timezone
from typing import Dict, List, Optional

from ..http import HttpClient, ParseError

BASE = "https://trends24.in/"
SOURCE = "trends24"
MAX_BLOCKS = 3

BLOCK_RE = re.compile(
    r"<h3[^>]*\bdata-timestamp\s*=\s*\"?([\d.]+)\"?[^>]*>.*?</h3>\s*"
    r"<ol[^>]*\btrend-card__list\b[^>]*>(.*?)</ol>",
    re.IGNORECASE | re.DOTALL,
)
LI_RE = re.compile(r"<li[^>]*>(.*?)</li>", re.IGNORECASE | re.DOTALL)
LINK_RE = re.compile(r"<a\b([^>]*\btrend-link\b[^>]*)>(.*?)</a>", re.IGNORECASE | re.DOTALL)
HREF_RE = re.compile(r"href\s*=\s*\"?([^\"\s>]+)\"?", re.IGNORECASE)
COUNT_RE = re.compile(r"data-count\s*=\s*\"?(\d+)\"?", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def region_url(region: str) -> str:
    """``worldwide`` -> the site root; anything else -> ``/<slug>/``."""
    slug = (region or "worldwide").strip().lower()
    if slug in ("", "worldwide", "global", "all"):
        return BASE
    return "{}{}/".format(BASE, slug)


def parse_blocks(page: str) -> List[Dict[str, object]]:
    """All hourly blocks in the page, newest first, each with raw li markup."""
    blocks = []
    for match in BLOCK_RE.finditer(page or ""):
        try:
            timestamp = float(match.group(1))
        except (TypeError, ValueError):
            continue
        blocks.append({"timestamp": timestamp, "html": match.group(2)})
    blocks.sort(key=lambda block: block["timestamp"], reverse=True)
    return blocks


def parse_items(block_html: str) -> List[Dict[str, object]]:
    """Rows of one block: rank, name, volume (int or None), source link."""
    rows: List[Dict[str, object]] = []
    rank = 0
    for item_html in LI_RE.findall(block_html or ""):
        link = LINK_RE.search(item_html)
        if not link:
            continue
        attributes, inner = link.group(1), link.group(2)
        name = _text(inner)
        if not name:
            continue
        rank += 1
        href_match = HREF_RE.search(attributes)
        count_match = COUNT_RE.search(item_html)
        volume = int(count_match.group(1)) if count_match else None
        rows.append(
            {
                "rank": rank,
                "name": name,
                "volume": volume,
                "movement": "",
                "url": html_lib.unescape(href_match.group(1)) if href_match else "",
            }
        )
    return rows


def parse(page: str, limit: Optional[int] = None) -> Dict[str, object]:
    """Parse a trends24 page into ``{rows, block_at, blocks}``.

    ``movement`` is ``▲n`` / ``▼n`` when the topic is also present in the
    previous hourly block, ``NEW`` when it only appears in the newest one, and
    an empty string when it held its rank or there is no previous block.
    """
    blocks = parse_blocks(page)
    if not blocks:
        raise ParseError("trends24 page contains no trend-card__list block", source=SOURCE)
    newest = blocks[0]
    rows = parse_items(str(newest["html"]))
    if not rows:
        raise ParseError("trends24 newest block contains no trend-link entries", source=SOURCE)
    if len(blocks) > 1:
        previous_ranks = {
            str(row["name"]): int(row["rank"]) for row in parse_items(str(blocks[1]["html"]))
        }
        for row in rows:
            previous = previous_ranks.get(str(row["name"]))
            if previous is None:
                row["movement"] = "NEW"
            else:
                delta = previous - int(row["rank"])
                row["movement"] = "" if delta == 0 else ("▲{}".format(delta) if delta > 0 else "▼{}".format(-delta))
    if limit is not None and limit > 0:
        rows = rows[:limit]
    return {
        "rows": rows,
        "block_at": _iso_from_epoch(float(newest["timestamp"])),
        "blocks": len(blocks),
    }


def capture(
    client: HttpClient,
    region: str = "worldwide",
    limit: Optional[int] = None,
    timeout: Optional[float] = None,
) -> Dict[str, object]:
    """Fetch and parse one region board; raises on HTTP or parse failure."""
    url = region_url(region)
    response = client.get(
        url,
        headers={"Accept": "text/html,application/xhtml+xml"},
        timeout=timeout,
    )
    parsed = parse(response.body, limit=limit)
    parsed.update(
        {
            "region": (region or "worldwide").lower(),
            "url": response.url or url,
            "attempts": response.attempts,
            "elapsed": response.elapsed,
        }
    )
    return parsed


def _text(fragment: str) -> str:
    text = TAG_RE.sub("", fragment or "")
    text = html_lib.unescape(text)
    return WS_RE.sub(" ", text).strip()


def _iso_from_epoch(epoch: float) -> str:
    try:
        moment = datetime.fromtimestamp(epoch, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return ""
    return moment.isoformat(timespec="seconds")
