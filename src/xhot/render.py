"""Markdown rendering for the daily digest and the CLI's plain-text views.

Nothing here fetches or infers data: every line is derived from the ``result``
mapping produced by :mod:`xhot.runner`. Failed channels are rendered as failures
with their reason, never filled in or silently dropped.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from .sources import PLATFORM_LABELS, REGION_LABELS, platform_label, region_label

MOVEMENT_LABELS = {"NEW": "🆕"}


def md(text: Any) -> str:
    """Escape a value so it cannot break a Markdown table cell."""
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def fmt_volume(volume: Optional[int]) -> str:
    if volume is None:
        return "—"
    if volume >= 10_000:
        return "{:.1f}万".format(volume / 10_000.0)
    return "{:,}".format(int(volume))


def movement_label(movement: str) -> str:
    value = (movement or "").strip()
    if not value:
        return ""
    if value in MOVEMENT_LABELS:
        return MOVEMENT_LABELS[value]
    if value[0] in "▲▼":
        return value
    return "—"


def render_digest(result: Dict[str, Any]) -> str:
    """The full Chinese daily digest for one captured run."""
    stamp_text = str(result.get("generated_local") or result.get("generated_at") or "")
    lines: List[str] = []
    lines.append("# X 热点日报 · {}".format(stamp_text))
    lines.append("")
    lines.append(
        "> 零成本抓取（无 X API key、不登录） · 通道失败时如实标注，不补全、不编造"
    )
    lines.append("")

    trends = result.get("trends") or {}
    worldwide = trends.get("worldwide") or _first_trends(trends)
    lines.append("## 速览 · 全球 Top 10")
    lines.append("")
    rows = (worldwide or {}).get("rows") or []
    if rows:
        lines.append("| # | 话题 | 发帖量 | 变化 |")
        lines.append("|---:|---|---:|---|")
        for row in rows[:10]:
            lines.append(
                "| {} | {} | {} | {} |".format(
                    row.get("rank", ""),
                    md(row.get("name", "")),
                    fmt_volume(row.get("volume")),
                    movement_label(str(row.get("movement") or "")),
                )
            )
    else:
        lines.append("抓取失败：{}".format(_failure((worldwide or {}).get("error"))))
    lines.append("")

    lines.extend(_delta_section(result.get("delta") or {}))

    region_slugs = [slug for slug in trends if slug != "worldwide"]
    if region_slugs:
        lines.append("## 分地区热点")
        lines.append("")
        for slug in region_slugs:
            data = trends.get(slug) or {}
            lines.append("### {}".format(data.get("label") or region_label(slug)))
            lines.append("")
            region_rows = data.get("rows") or []
            if not region_rows:
                lines.append("抓取失败：{}".format(_failure(data.get("error"))))
                lines.append("")
                continue
            for row in region_rows[:8]:
                volume = " · {}".format(fmt_volume(row.get("volume"))) if row.get("volume") else ""
                mark = movement_label(str(row.get("movement") or ""))
                mark = " {}".format(mark) if mark else ""
                lines.append(
                    "- {}. {}{}{}".format(row.get("rank", ""), md(row.get("name", "")), volume, mark)
                )
            lines.append("")

    hot = result.get("hot") or {}
    if hot:
        lines.append("## 中文平台热榜")
        lines.append("")
        for platform, data in hot.items():
            data = data or {}
            lines.append("### {}".format(data.get("label") or platform_label(platform)))
            lines.append("")
            items = data.get("items") or []
            if not items:
                lines.append("抓取失败：{}".format(_failure(data.get("error"))))
                lines.append("")
                continue
            for item in items[:10]:
                url = " — <{}>".format(item["url"]) if item.get("url") else ""
                lines.append("- {}. {}{}".format(item.get("rank", ""), md(item.get("title", "")), url))
            lines.append("")

    lines.extend(_watch_section(result.get("watch") or {}))
    lines.extend(_status_section(result))
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# sections
# --------------------------------------------------------------------------- #
def _delta_section(delta: Dict[str, Any]) -> List[str]:
    lines = ["## 较上次变化", ""]
    if not delta.get("available"):
        note = delta.get("note") or "尚未建立对比基线"
        mapping = {
            "first run, no comparable baseline yet": "首次运行，尚无对比基线。",
            "previous snapshot has no usable timestamp": "上一份快照缺少时间戳，无法对比。",
            "previous snapshot has no worldwide board": "上一份快照缺少全球榜数据，无法对比。",
            "one of the two snapshots has no worldwide board": "两次快照中有一侧没有全球榜数据，无法对比。",
        }
        lines.append(mapping.get(note, note))
        lines.append("")
        return lines
    lines.append(
        "对比基线：{}（约 {} 小时前）".format(delta.get("baseline_at") or "—", delta.get("hours"))
    )
    lines.append("")
    fresh = delta.get("fresh") or []
    dropped = delta.get("dropped") or []
    lines.append("- 新进前 10：{}".format("、".join(md(name) for name in fresh) if fresh else "无"))
    lines.append("- 掉出前 10：{}".format("、".join(md(name) for name in dropped) if dropped else "无"))
    grown = delta.get("grown") or []
    if grown:
        detail = "；".join(
            "{} +{:,}（{:,}→{:,}）".format(
                md(item["name"]), item["delta"], item["before"], item["after"]
            )
            for item in grown[:3]
        )
        lines.append("- 发帖量增长最快：{}".format(detail))
    elif delta.get("comparable"):
        lines.append(
            "- 发帖量增长最快：两次都有发帖量的话题里没有增量"
            "（上游趋势页约 50 分钟才刷新一次，间隔太短看不出变化）"
        )
    else:
        lines.append("- 发帖量增长最快：两次快照都没有可比的发帖量，无法计算")
    lines.append("")
    return lines


def _watch_section(watch: Dict[str, Any]) -> List[str]:
    lines = ["## 关键词涨速", ""]
    keywords = watch.get("keywords") or []
    rows = watch.get("rows") or []
    if not keywords:
        lines.append("本次没有可跟踪的话题（趋势榜全部抓取失败且未配置 `watch.extra_keywords`），已跳过。")
        lines.append("")
        return lines
    lines.append("跟踪：{}（与历史中位数比，连续跑才准）".format("、".join(md(word) for word in keywords)))
    lines.append("")
    if not rows:
        lines.append("抓取失败：{}".format(_failure(watch.get("error"))))
        lines.append("")
        return lines
    counted = watch.get("count")
    if counted and all(row.get("posts") == counted for row in rows if row.get("posts") is not None):
        lines.append(
            "> 注意：Nitter 每次最多返回 --count={} 条，帖子数已饱和；"
            "涨速此时主要看 engagement 的变化，而不是 posts。".format(counted)
        )
        lines.append("")
    for row in rows:
        lines.append("- {}".format(_watch_line(row)))
    lines.append("")
    return lines


def _watch_line(row: Dict[str, Any]) -> str:
    keyword = md(row.get("keyword", ""))
    posts = row.get("posts")
    engagement = row.get("engagement")
    label = row.get("label") or "unknown"
    parts = [keyword]
    parts.append("posts {}".format(posts if posts is not None else "—"))
    if engagement is not None:
        parts.append("engagement {}".format(engagement))
    if label == "new":
        parts.append("首次记录（已建立基线）")
    elif label == "unknown":
        parts.append("无数据")
    else:
        ratio = row.get("ratio")
        delta = row.get("delta")
        extra = ""
        if isinstance(delta, int):
            extra = "（{}{:,}）".format("+" if delta >= 0 else "", delta)
        if isinstance(ratio, (int, float)):
            extra += "，为基线的 {:.1f}×".format(ratio)
        baseline = row.get("baseline")
        baseline_text = fmt_volume(int(baseline)) if isinstance(baseline, (int, float)) else "—"
        parts.append("{} · 基线 {}{}".format(label, baseline_text, extra))
    channel_label = row.get("channel_label")
    if channel_label and channel_label not in ("unknown", label):
        upstream = "上游 {}".format(channel_label)
        if isinstance(row.get("channel_ratio"), (int, float)):
            upstream += " x{}".format(row["channel_ratio"])
        parts.append(upstream)
    return " · ".join(parts)


def _status_section(result: Dict[str, Any]) -> List[str]:
    lines = ["## 采集状态", ""]
    lines.append("| 源 | 状态 | 耗时 |")
    lines.append("|---|---|---:|")
    calls = result.get("calls") or {}
    for name, record in calls.items():
        record = record or {}
        attempts = record.get("attempts")
        suffix = " ×{}".format(attempts) if attempts and attempts > 1 else ""
        if record.get("ok"):
            status = "OK"
        else:
            status = "FAIL（{}）".format(_failure(record.get("error")))
        lines.append("| {} | {}{} | {}s |".format(name, status, suffix, record.get("elapsed", "?")))
    lines.append("")
    summary = result.get("summary") or {}
    if summary:
        lines.append(
            "本轮 {}/{} 个源成功 · 用时 {:.1f}s · 代理 {}".format(
                summary.get("ok", 0),
                summary.get("total", 0),
                float(result.get("duration") or 0.0),
                result.get("proxy") or "direct",
            )
        )
        lines.append("")
    paths = result.get("paths") or {}
    if paths.get("snapshot"):
        lines.append("原始快照：`{}`".format(paths["snapshot"]))
    if paths.get("state"):
        lines.append("涨速基线：`{}`".format(paths["state"]))
    lines.append("")
    return lines


# --------------------------------------------------------------------------- #
# CLI views
# --------------------------------------------------------------------------- #
def render_trends(data: Dict[str, Any], limit: Optional[int] = None) -> str:
    """Plain table for ``xhot trends`` (no Markdown table syntax)."""
    rows = data.get("rows") or []
    label = data.get("label") or region_label(str(data.get("region") or ""))
    lines = ["{} · {} 条 · 数据块 {}".format(label, len(rows), data.get("block_at") or "—")]
    for row in rows[: limit or len(rows)]:
        volume = fmt_volume(row.get("volume"))
        mark = movement_label(str(row.get("movement") or ""))
        lines.append(
            "{:>3}. {}{}{}".format(
                row.get("rank", 0),
                row.get("name", ""),
                "  " + volume if row.get("volume") is not None else "",
                "  " + mark if mark else "",
            )
        )
    return "\n".join(lines)


def render_hot(data: Dict[str, Any], limit: Optional[int] = None) -> str:
    items = data.get("items") or []
    label = data.get("label") or platform_label(str(data.get("platform") or ""))
    lines = ["{} · {} 条".format(label, len(items))]
    for item in items[: limit or len(items)]:
        url = "  <{}>".format(item["url"]) if item.get("url") else ""
        lines.append("{:>3}. {}{}".format(item.get("rank", 0), item.get("title", ""), url))
    return "\n".join(lines)


def render_watch(rows: Iterable[Dict[str, Any]]) -> str:
    return "\n".join("- {}".format(_watch_line(row)) for row in rows)


def _failure(error: Any) -> str:
    text = " ".join(str(error or "").split())
    return text[:200] if text else "无数据"


def _first_trends(trends: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for data in trends.values():
        if (data or {}).get("rows"):
            return data
    return None


__all__ = [
    "md",
    "fmt_volume",
    "movement_label",
    "render_digest",
    "render_trends",
    "render_hot",
    "render_watch",
    "REGION_LABELS",
    "PLATFORM_LABELS",
]
