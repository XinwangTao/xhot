"""Offline parser tests — every fixture was captured once from the live source."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from xhot.http import FetchError, ParseError
from xhot.sources import muse, newsnow, nitter, trends24

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# trends24
# --------------------------------------------------------------------------- #
def test_trends24_parses_rank_name_volume_and_link():
    parsed = trends24.parse(fixture("trends24_japan.html"))
    assert parsed["blocks"] == 2
    assert parsed["block_at"].startswith("2026-12-11T06:00:15")
    rows = parsed["rows"]
    assert len(rows) == 50
    first = rows[0]
    assert first["rank"] == 1
    assert first["name"] == "ティファ"
    assert first["volume"] == 88851
    assert first["url"].startswith("https://twitter.com/search?q=")
    # an empty data-count attribute means "unknown", never 0
    assert any(row["volume"] is None for row in rows)
    assert all(isinstance(row["rank"], int) for row in rows)


def test_trends24_movement_compares_with_previous_hourly_block():
    rows = trends24.parse(fixture("trends24_japan.html"))["rows"]
    movements = {row["name"]: row["movement"] for row in rows}
    assert movements["リマスター"] == "▼2"
    assert movements["#スターレイルxFF7R"] == "▲2"
    assert "NEW" in movements.values()
    assert any(value == "" for value in movements.values())


def test_trends24_limit_is_applied_after_movement():
    parsed = trends24.parse(fixture("trends24_japan.html"), limit=5)
    assert [row["rank"] for row in parsed["rows"]] == [1, 2, 3, 4, 5]


def test_trends24_region_url():
    assert trends24.region_url("worldwide") == "https://trends24.in/"
    assert trends24.region_url("japan") == "https://trends24.in/japan/"
    assert trends24.region_url("United-States") == "https://trends24.in/united-states/"


def test_trends24_empty_page_is_a_parse_error():
    with pytest.raises(ParseError):
        trends24.parse("<html><body>nothing here</body></html>")
    with pytest.raises(ParseError):
        trends24.parse(
            "<h3 class=title data-timestamp=1></h3><ol class=trend-card__list></ol>"
        )


# --------------------------------------------------------------------------- #
# newsnow
# --------------------------------------------------------------------------- #
def test_newsnow_parses_items_with_rank_title_and_url():
    payload = json.loads(fixture("newsnow_weibo.json"))
    rows = newsnow.parse(payload)
    assert len(rows) == 6
    assert rows[0]["rank"] == 1
    assert rows[0]["title"].startswith("中央定调生育政策")
    assert rows[0]["url"].startswith("https://s.weibo.com/")
    assert [row["rank"] for row in rows] == list(range(1, 7))
    assert len(newsnow.parse(payload, limit=2)) == 2


def test_newsnow_rejects_empty_or_malformed_payload():
    with pytest.raises(ParseError):
        newsnow.parse({"status": "failed", "items": []})
    with pytest.raises(ParseError):
        newsnow.parse({"status": "success"})
    with pytest.raises(ParseError):
        newsnow.parse([])  # type: ignore[arg-type]


def test_newsnow_falls_back_to_id_when_title_missing():
    rows = newsnow.parse({"items": [{"id": "只有id", "url": "https://example.com"}]})
    assert rows[0]["title"] == "只有id"


def test_newsnow_platform_url():
    assert newsnow.platform_url("weibo") == "https://newsnow.busiyi.world/api/s?id=weibo"


# --------------------------------------------------------------------------- #
# nitter
# --------------------------------------------------------------------------- #
def test_nitter_parses_posts():
    posts = nitter.parse(fixture("nitter_search.html"), instance="nitter.mie.foundation")
    assert len(posts) == 3
    first = posts[0]
    assert first["user"] == "wang_julie21355"
    assert first["id"] == "2131226359515263478"
    assert first["url"] == "https://x.com/wang_julie21355/status/2131226359515263478"
    assert first["nitter_url"].startswith("https://nitter.mie.foundation/")
    assert "DeepSeek" in first["text"]
    assert first["views"] == 18
    assert first["likes"] is None  # zero counters render empty in Nitter
    assert len(nitter.parse(fixture("nitter_search.html"), limit=2)) == 2


def test_nitter_parses_engagement_counters_including_k_suffix():
    page = (
        '<div class="timeline">'
        '<div class="timeline-item " data-username="alice">'
        '<a class="tweet-link" href="/alice/status/123#m"></a>'
        '<div class="tweet-body"><div class="tweet-content media-body" dir="auto">'
        'hello <a href="/x">#tag</a></div>'
        '<div class="tweet-stats">'
        '<span class="tweet-stat"><div class="icon-container"><span class="icon-comment"></span></div>3</span>'
        '<span class="tweet-stat"><div class="icon-container"><span class="icon-retweet"></span></div>7</span>'
        '<span class="tweet-stat"><div class="icon-container"><span class="icon-heart"></span></div>1.2K</span>'
        '<span class="tweet-stat"><div class="icon-container"><span class="icon-views"></span> 19</div></span>'
        "</div></div></div></div>"
    )
    post = nitter.parse(page)[0]
    assert post["replies"] == 3
    assert post["retweets"] == 7
    assert post["likes"] == 1200
    assert post["views"] == 19
    assert post["engagement"] == 1207
    assert post["text"] == "hello #tag"


def test_nitter_detects_bot_walls_and_empty_pages():
    assert nitter.detect_trap(fixture("nitter_botwall.html"))
    with pytest.raises(ParseError):
        nitter.parse(fixture("nitter_botwall.html"), instance="nitter.tiekoetter.is")
    with pytest.raises(ParseError):
        nitter.parse(fixture("nitter_empty.html"), instance="nitter.mie.foundation")


def test_nitter_search_url_quotes_keywords():
    url = nitter.search_url("nitter.mie.foundation", "生成 AI")
    assert url.startswith("https://nitter.mie.foundation/search?f=tweets&q=")
    assert " " not in url


# --------------------------------------------------------------------------- #
# muse text formats (fixtures are raw stdout from research/repos/muse-xkit-lead)
# --------------------------------------------------------------------------- #
def test_muse_parse_trends_text_trends24_backend():
    rows = muse.parse_trends_text(fixture("muse_trends_region.txt"))
    assert [row["rank"] for row in rows] == [1, 2, 3, 4, 5]
    assert rows[0]["name"] == "ティファ"
    assert rows[0]["volume"] == 95667
    assert rows[0]["movement"] == "—"
    assert rows[4]["volume"] == 56729
    # the "X trends via ..." header and the "[xkit] channel=..." trailer are ignored
    assert all("trends via" not in row["name"] for row in rows)


def test_muse_parse_trends_text_fxembed_backend_without_volumes():
    rows = muse.parse_trends_text(fixture("muse_trends.txt"))
    assert rows[0]["rank"] == 1
    assert rows[0]["name"] == "#PyaadeAgainstTheSystem"
    assert rows[0]["volume"] is None  # fxembed carries no post counts
    assert rows[0]["movement"] == ""  # ...and no movement marker either
    assert rows[0]["name"] == "#PyaadeAgainstTheSystem"
    assert rows[2]["name"] == "राष्ट्रीय स्वयंसेवक संघ"


def test_muse_parse_hot_text_real_output():
    items = muse.parse_hot_text(fixture("muse_hot.txt"))
    assert len(items) == 20
    assert items[0]["rank"] == 1
    assert items[0]["title"] == "中央定调生育政策"
    assert items[0]["url"].startswith("https://s.weibo.com/")
    assert items[-1]["rank"] == 20


def test_muse_parse_watch_text_real_output():
    rows = muse.parse_watch_text(fixture("muse_watch.txt"), ["DeepSeek", "Missing"])
    row = rows[0]
    assert row["keyword"] == "DeepSeek"
    assert row["posts"] == 12
    assert row["engagement"] == 15
    assert row["label"] == "RISING"
    assert row["ratio"] == 4.0
    assert row["baseline"] == 3.0
    assert row["delta"] == 9
    assert row["channel"] == "nitter"
    assert row["instance"] == "nitter.mie.foundation"
    assert rows[1]["keyword"] == "Missing"
    assert rows[1]["posts"] is None
    assert rows[1]["label"] == "unknown"


def test_muse_find_cli_detail_precedence(tmp_path, monkeypatch):
    script = tmp_path / "repo" / "scripts" / "xkit.py"
    script.parent.mkdir(parents=True)
    script.write_text("print('x')", encoding="utf-8")
    resolved = str(script.resolve())

    assert muse.find_cli_detail(env={"PATH": ""}, configured=str(script)) == (resolved, "config")
    assert muse.find_cli_detail(env={"PATH": "", "XHOT_MUSE_CLI": str(script)}) == (resolved, "env")
    found, source = muse.find_cli_detail(env={"PATH": ""}, cwd=str(tmp_path / "repo"))
    assert (found, source) == (resolved, "script")

    monkeypatch.setattr(muse, "script_candidates", lambda cwd=None: [])
    assert muse.find_cli_detail(env={"PATH": ""}, cwd=str(tmp_path)) == ("", "")
    assert muse.find_cli(env={"PATH": ""}) == ""


def test_muse_find_cli_uses_path_binary(monkeypatch, tmp_path):
    binary = tmp_path / "xkit"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(muse.shutil, "which", lambda name, path=None: str(binary))
    assert muse.find_cli_detail(env={"PATH": "/usr/bin"}) == (str(binary), "path")


def test_muse_run_cli_round_trip_and_failure(tmp_path):
    text = muse.run_cli(
        __import__("sys").executable, ["-c", "print('hello from cli')"], timeout=30
    )
    assert text.strip() == "hello from cli"
    with pytest.raises(FetchError):
        muse.run_cli(__import__("sys").executable, ["-c", "raise SystemExit(3)"], timeout=30)
