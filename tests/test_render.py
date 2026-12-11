"""Digest rendering tests — pure functions over a synthetic run result."""

from __future__ import annotations

from xhot.render import (
    fmt_volume,
    md,
    movement_label,
    render_digest,
    render_hot,
    render_trends,
    render_watch,
)


def make_result() -> dict:
    return {
        "generated_at": "2026-12-11T15:00:00",
        "generated_local": "2026-12-11 15:00",
        "duration": 12.5,
        "proxy": "http://127.0.0.1:7890",
        "via": "builtin",
        "trends": {
            "worldwide": {
                "label": "全球",
                "rows": [
                    {"rank": 1, "name": "A|B", "volume": 88851, "movement": "NEW"},
                    {"rank": 2, "name": "C", "volume": None, "movement": "▲3"},
                ],
                "error": None,
            },
            "japan": {
                "label": "日本",
                "rows": [],
                "error": "HTTP 403 from https://trends24.in/japan/",
            },
        },
        "hot": {
            "weibo": {
                "label": "微博热搜",
                "items": [{"rank": 1, "title": "标题1", "url": "https://e.com/1"}],
                "error": None,
            },
            "zhihu": {"label": "知乎热榜", "items": [], "error": "HTTP 500"},
        },
        "watch": {
            "keywords": ["A"],
            "rows": [
                {
                    "keyword": "A",
                    "posts": 3,
                    "engagement": 10,
                    "label": "new",
                    "ratio": None,
                    "delta": None,
                    "baseline": None,
                }
            ],
            "count": 30,
            "error": None,
        },
        "delta": {"available": False, "note": "first run, no comparable baseline yet"},
        "calls": {
            "trends:worldwide": {"ok": True, "elapsed": 1.2, "attempts": 2},
            "trends:japan": {"ok": False, "elapsed": 0.5, "attempts": 1, "error": "HTTP 403"},
        },
        "summary": {"ok": 1, "total": 2},
        "paths": {
            "snapshot": "xhot-out/snapshot-2026-12-11_1500.json",
            "latest": "xhot-out/latest.md",
            "state": "xhot-out/state/xhot-state.json",
        },
    }


def test_digest_has_every_section_in_order():
    text = render_digest(make_result())
    assert text.startswith("# X 热点日报 · 2026-12-11 15:00")
    order = [
        "## 速览",
        "## 较上次变化",
        "## 分地区热点",
        "## 中文平台热榜",
        "## 关键词涨速",
        "## 采集状态",
    ]
    positions = [text.index(heading) for heading in order]
    assert positions == sorted(positions)


def test_digest_escapes_table_cells_and_formats_numbers():
    text = render_digest(make_result())
    assert "| 1 | A\\|B | 8.9万 | 🆕 |" in text
    assert "| 2 | C | — | ▲3 |" in text


def test_digest_marks_failed_boards_with_the_reason():
    text = render_digest(make_result())
    assert "### 日本" in text
    assert "抓取失败：HTTP 403 from https://trends24.in/japan/" in text
    assert "### 知乎热榜" in text
    assert "抓取失败：HTTP 500" in text


def test_digest_renders_hot_items_with_links():
    text = render_digest(make_result())
    assert "- 1. 标题1 — <https://e.com/1>" in text


def test_digest_renders_first_run_delta_note():
    text = render_digest(make_result())
    assert "首次运行，尚无对比基线。" in text


def test_digest_renders_delta_details_when_available():
    result = make_result()
    result["delta"] = {
        "available": True,
        "baseline_at": "2026-12-11 13:00",
        "hours": 2.0,
        "fresh": ["D"],
        "dropped": ["B"],
        "grown": [{"name": "A", "delta": 500, "before": 1000, "after": 1500}],
        "comparable": 2,
        "note": "",
    }
    text = render_digest(result)
    assert "对比基线：2026-12-11 13:00（约 2.0 小时前）" in text
    assert "- 新进前 10：D" in text
    assert "- 掉出前 10：B" in text
    assert "- 发帖量增长最快：A +500（1,000→1,500）" in text


def test_digest_watch_section_labels_and_saturation_note():
    result = make_result()
    result["watch"] = {
        "keywords": ["A", "B"],
        "rows": [
            {"keyword": "A", "posts": 30, "engagement": 10, "label": "RISING", "ratio": 2.0, "delta": 15, "baseline": 15.0},
            {"keyword": "B", "posts": 30, "engagement": None, "label": "steady", "ratio": 1.0, "delta": 1, "baseline": 29.0},
        ],
        "count": 30,
        "error": None,
    }
    text = render_digest(result)
    assert "帖子数已饱和" in text
    assert "RISING · 基线 15" in text
    assert "steady · 基线 29" in text


def test_digest_watch_section_skipped_without_keywords():
    result = make_result()
    result["watch"] = {"keywords": [], "rows": [], "count": 30, "error": None}
    assert "已跳过" in render_digest(result)


def test_digest_watch_section_reports_failure_without_rows():
    result = make_result()
    result["watch"] = {
        "keywords": ["A"],
        "rows": [],
        "count": 30,
        "error": "nitter search failed: timeout",
    }
    text = render_digest(result)
    assert "抓取失败：nitter search failed: timeout" in text


def test_digest_status_table_and_paths():
    text = render_digest(make_result())
    assert "| trends:worldwide | OK ×2 | 1.2s |" in text
    assert "| trends:japan | FAIL（HTTP 403） | 0.5s |" in text
    assert "本轮 1/2 个源成功 · 用时 12.5s · 代理 http://127.0.0.1:7890" in text
    assert "原始快照：`xhot-out/snapshot-2026-12-11_1500.json`" in text
    assert "涨速基线：`xhot-out/state/xhot-state.json`" in text


def test_helpers():
    assert md("a|b\\c\nd") == "a\\|b\\\\c d"
    assert fmt_volume(None) == "—"
    assert fmt_volume(999) == "999"
    assert fmt_volume(88851) == "8.9万"
    assert movement_label("NEW") == "🆕"
    assert movement_label("▲3") == "▲3"
    assert movement_label("") == ""
    assert movement_label("?") == "—"


def test_plain_cli_views():
    trends = {
        "region": "japan",
        "label": "日本",
        "block_at": "2026-12-11T06:00:15+00:00",
        "rows": [{"rank": 1, "name": "ティファ", "volume": 88851, "movement": "▲2"}],
    }
    text = render_trends(trends)
    assert "日本 · 1 条" in text
    assert "  1. ティファ  8.9万  ▲2" in text

    hot = {
        "platform": "weibo",
        "label": "微博热搜",
        "items": [{"rank": 1, "title": "标题", "url": "https://e.com"}],
    }
    assert "微博热搜 · 1 条" in render_hot(hot)
    assert "标题  <https://e.com>" in render_hot(hot)

    rows = [{"keyword": "AI", "posts": None, "engagement": None, "label": "unknown"}]
    assert "无数据" in render_watch(rows)
