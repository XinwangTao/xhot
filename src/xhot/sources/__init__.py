"""Source adapters: X trends (trends24), Chinese hot lists (newsnow), Nitter.

Every adapter has the same shape:

``parse(text_or_payload) -> list[dict]``
    Pure function; raises :class:`xhot.http.ParseError` when the payload does
    not contain any usable entry. This is what the offline tests exercise.

``capture(client, ...) -> dict``
    Fetch + parse; returns ``{"rows"/"items"/"posts": [...], ...}``. It never
    swallows a failure — the runner records it as FAIL.
"""

from __future__ import annotations

from typing import Dict

REGION_LABELS: Dict[str, str] = {
    "worldwide": "全球",
    "japan": "日本",
    "united-states": "美国",
    "india": "印度",
    "brazil": "巴西",
    "united-kingdom": "英国",
    "france": "法国",
    "germany": "德国",
    "korea": "韩国",
    "canada": "加拿大",
    "australia": "澳大利亚",
    "mexico": "墨西哥",
    "spain": "西班牙",
    "italy": "意大利",
    "netherlands": "荷兰",
    "turkey": "土耳其",
    "indonesia": "印度尼西亚",
    "philippines": "菲律宾",
    "thailand": "泰国",
    "vietnam": "越南",
    "singapore": "新加坡",
    "malaysia": "马来西亚",
    "saudi-arabia": "沙特阿拉伯",
    "united-arab-emirates": "阿联酋",
    "south-africa": "南非",
    "nigeria": "尼日利亚",
    "egypt": "埃及",
    "argentina": "阿根廷",
    "chile": "智利",
    "colombia": "哥伦比亚",
    "poland": "波兰",
    "sweden": "瑞典",
    "norway": "挪威",
    "denmark": "丹麦",
    "finland": "芬兰",
    "switzerland": "瑞士",
    "austria": "奥地利",
    "belgium": "比利时",
    "portugal": "葡萄牙",
    "greece": "希腊",
    "ireland": "爱尔兰",
    "new-zealand": "新西兰",
    "pakistan": "巴基斯坦",
    "bangladesh": "孟加拉国",
    "russia": "俄罗斯",
    "ukraine": "乌克兰",
    "israel": "以色列",
    "hong-kong": "香港",
    "taiwan": "台湾",
}

PLATFORM_LABELS: Dict[str, str] = {
    "weibo": "微博热搜",
    "zhihu": "知乎热榜",
    "bilibili-hot-search": "B站热搜",
    "douyin": "抖音热点",
    "toutiao": "头条热榜",
    "baidu": "百度热搜",
    "thepaper": "澎湃新闻",
    "ifeng": "凤凰网",
    "36kr": "36氪",
    "sspai": "少数派",
    "ithome": "IT之家",
    "tieba": "贴吧热议",
    "wallstreetcn": "华尔街见闻",
    "cls": "财联社",
    "github-trending": "GitHub 趋势",
    "hackernews": "Hacker News",
    "producthunt": "Product Hunt",
}


def region_label(slug: str) -> str:
    """Display name for a trends24 region slug (falls back to the slug)."""
    return REGION_LABELS.get((slug or "").lower(), slug)


def platform_label(platform: str) -> str:
    """Display name for a newsnow platform id (falls back to the id)."""
    return PLATFORM_LABELS.get((platform or "").lower(), platform)


__all__ = [
    "REGION_LABELS",
    "PLATFORM_LABELS",
    "region_label",
    "platform_label",
]
