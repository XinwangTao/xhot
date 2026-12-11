"""Nitter adapter — keyword search on public Nitter instances.

Nitter renders X search results as ``<div class="timeline-item">`` blocks: a
``tweet-link`` pointing at ``/<user>/status/<id>#m``, a ``tweet-content`` div
holding the text, and ``tweet-stat`` spans for comments / retweets / likes /
views. Instance health changes month to month; the public table is mostly dead,
so the adapter rotates through configured hosts and **detects bot walls** — a
200 response that says "Making sure you're not a bot!" is a failure, not a hit.

Instances need a proxy (direct connections time out).
"""

from __future__ import annotations

import html as html_lib
import re
from typing import Dict, List, Optional, Sequence

from ..http import FetchError, HttpClient, ParseError

SOURCE = "nitter"
DEFAULT_INSTANCES = ("nitter.mie.foundation", "nitter.tiekoetter.is", "nitter.click")
BOT_TRAPS = (
    "making sure you're not a bot",
    "checking your browser",
    "just a moment",
    "cf-browser-verification",
    "enable javascript and cookies",
    "attention required",
)

ITEM_SPLIT_RE = re.compile(r'<div class="timeline-item\b', re.IGNORECASE)
STATUS_LINK_RE = re.compile(
    r'href="/([A-Za-z0-9_]{1,32})/status/(\d+)(?:#m?)?"', re.IGNORECASE
)
CONTENT_RE = re.compile(
    r'class="tweet-content[^"]*"[^>]*>(.*?)</div>', re.IGNORECASE | re.DOTALL
)
DATE_RE = re.compile(r'class="tweet-date"><a[^>]*title="([^"]+)"', re.IGNORECASE)
USERNAME_RE = re.compile(r'data-username="([^"]+)"', re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
COUNT_IN_STAT_RE = re.compile(r"([\d,.]+(?:\s*[KMB])?)\s*$", re.IGNORECASE)


def detect_trap(page: str) -> str:
    """Return the bot-wall reason found in ``page``, or ``""``."""
    lowered = (page or "").lower()
    for marker in BOT_TRAPS:
        if marker in lowered:
            return marker
    return ""


def parse(page: str, *, limit: Optional[int] = None, instance: str = "") -> List[Dict[str, object]]:
    """Parse one Nitter search page into posts (newest first, deduplicated)."""
    text = page or ""
    trap = detect_trap(text)
    if trap:
        raise ParseError(
            "{} answered with a bot wall ({})".format(instance or "nitter", trap), source=SOURCE
        )
    posts: List[Dict[str, object]] = []
    seen = set()
    for chunk in ITEM_SPLIT_RE.split(text)[1:]:
        link = STATUS_LINK_RE.search(chunk)
        if not link:
            continue
        user, status_id = link.group(1), link.group(2)
        if status_id in seen:
            continue
        content = CONTENT_RE.search(chunk)
        body = _text(content.group(1)) if content else ""
        stats = _stats(chunk)
        date_match = DATE_RE.search(chunk)
        user_match = USERNAME_RE.search(chunk)
        seen.add(status_id)
        posts.append(
            {
                "id": status_id,
                "user": user_match.group(1) if user_match else user,
                "text": body,
                "url": "https://x.com/{}/status/{}".format(user, status_id),
                "nitter_url": "https://{}/{}/status/{}".format(instance, user, status_id)
                if instance
                else "",
                "replies": stats.get("replies"),
                "retweets": stats.get("retweets"),
                "likes": stats.get("likes"),
                "views": stats.get("views"),
                "engagement": sum(
                    value for value in (stats.get("likes"), stats.get("retweets")) if value
                ),
                "posted_at": date_match.group(1) if date_match else "",
            }
        )
        if limit is not None and limit > 0 and len(posts) >= limit:
            break
    if not posts:
        raise ParseError(
            "{} returned no parseable post".format(instance or "nitter"), source=SOURCE
        )
    return posts


def search_url(instance: str, keyword: str) -> str:
    return "https://{}/search?f=tweets&q={}".format(instance, _quote(keyword))


def capture(
    client: HttpClient,
    keyword: str,
    *,
    count: int = 30,
    instances: Optional[Sequence[str]] = None,
    timeout: Optional[float] = None,
) -> Dict[str, object]:
    """Search ``keyword`` across instances; first instance with posts wins.

    Raises :class:`FetchError`/``ParseError`` with a per-instance summary when
    every instance failed, so the runner can record a truthful FAIL reason.
    """
    hosts = [host.strip() for host in (instances or DEFAULT_INSTANCES) if str(host).strip()]
    problems = []
    network_error = False
    for host in hosts:
        url = search_url(host, keyword)
        try:
            response = client.get(
                url,
                headers={"Accept": "text/html,application/xhtml+xml"},
                timeout=timeout,
            )
            posts = parse(response.body, limit=count, instance=host)
        except (FetchError, ParseError) as exc:
            if isinstance(exc, FetchError) and exc.kind == "network":
                network_error = True
            problems.append("{}: {}".format(host, _short(str(exc))))
            continue
        return {
            "keyword": keyword,
            "posts": posts,
            "instance": host,
            "attempts": response.attempts,
            "elapsed": response.elapsed,
            "url": response.url or url,
            "problems": problems,
        }
    detail = "; ".join(problems) if problems else "no instance configured"
    raise FetchError(
        "nitter search failed for {!r} → {}".format(keyword, detail),
        kind="network" if network_error else "parse",
    )


def _stats(chunk: str) -> Dict[str, Optional[int]]:
    """Engagement counters from the ``tweet-stats`` block of one item."""
    result: Dict[str, Optional[int]] = {
        "replies": None,
        "retweets": None,
        "likes": None,
        "views": None,
    }
    for piece in (chunk or "").split('class="tweet-stat">')[1:]:
        head = piece[:160].lower()
        if "icon-comment" in head:
            key = "replies"
        elif "icon-retweet" in head:
            key = "retweets"
        elif "icon-heart" in head:
            key = "likes"
        elif "icon-views" in head:
            key = "views"
        else:
            continue
        piece = re.sub(r"<[^>]*$", "", piece)  # split leaves a dangling "<span "
        number = _number(TAG_RE.sub(" ", piece))
        if number is not None:
            result[key] = number
    return result


def _number(text: str) -> Optional[int]:
    match = COUNT_IN_STAT_RE.search((text or "").replace("\u00a0", " ").strip())
    if not match:
        return None
    raw = match.group(1).replace(",", "").strip()
    multiplier = 1
    if raw and raw[-1].upper() in "KMB":
        factor = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[raw[-1].upper()]
        raw = raw[:-1]
        multiplier = factor
    try:
        return int(float(raw) * multiplier)
    except ValueError:
        return None


def _text(fragment: str) -> str:
    text = TAG_RE.sub(" ", fragment or "")
    text = html_lib.unescape(text)
    return WS_RE.sub(" ", text).strip()


def _quote(keyword: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(keyword)


def _short(text: str, limit: int = 120) -> str:
    return " ".join((text or "").split())[:limit]
