"""Orchestration tests — fully offline, every source is replaced by a fake.

These cover the requirements that matter for a released package: per-source
failure isolation, "ok means parsed entries", the timeout guard, baseline
recording and the on-disk output layout.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import pytest

from xhot import runner as runner_mod
from xhot.config import Config, ConfigError
from xhot.http import FetchError
from xhot.runner import capture, fetch_hot, fetch_trends, fetch_watch
from xhot.sources import muse, newsnow, nitter, trends24

STAMP = datetime(2026, 12, 11, 15, 0, 0)


def fake_trends(client, region, limit=None, timeout=None):
    return {
        "region": region,
        "rows": [
            {"rank": 1, "name": "Topic {}".format(region), "volume": 1000, "movement": "NEW", "url": ""},
            {"rank": 2, "name": "#Hash", "volume": 500, "movement": "▲2", "url": ""},
        ],
        "block_at": "2026-12-11T06:00:00+00:00",
        "url": "https://trends24.in/{}/".format(region),
        "attempts": 2,
        "elapsed": 0.1,
    }


def fake_hot(client, platform, limit=None, timeout=None):
    return {
        "platform": platform,
        "items": [{"rank": 1, "title": "标题", "url": "https://e.com/1", "id": "1"}],
        "url": "https://newsnow.busiyi.world/api/s?id={}".format(platform),
        "updated_at": "",
        "status": "success",
        "attempts": 1,
        "elapsed": 0.1,
    }


def fake_nitter(client, keyword, count=30, instances=None, timeout=None):
    return {
        "keyword": keyword,
        "posts": [{"id": "1", "user": "u", "text": "t", "url": "https://x.com/u/status/1", "engagement": 5}],
        "instance": "nitter.mie.foundation",
        "attempts": 3,
        "elapsed": 0.2,
        "problems": [],
    }


@pytest.fixture()
def config(tmp_path):
    return Config.from_dict(
        {
            "out": str(tmp_path / "out"),
            "regions": ["worldwide", "japan"],
            "platforms": ["weibo"],
            "max_workers": 2,
            "retention_days": 0,
            "watch": {"enabled": False},
        }
    )


@pytest.fixture()
def patched(monkeypatch):
    monkeypatch.setattr(trends24, "capture", fake_trends)
    monkeypatch.setattr(newsnow, "capture", fake_hot)
    monkeypatch.setattr(nitter, "capture", fake_nitter)


def test_capture_writes_snapshot_digest_archive(config, patched):
    result = capture(config, watch=False, stamp=STAMP)
    assert result["summary"] == {"ok": 3, "total": 3}
    assert result["via"] == "builtin"
    assert set(result["trends"]) == {"worldwide", "japan"}
    assert result["trends"]["worldwide"]["rows"][0]["name"] == "Topic worldwide"
    assert result["calls"]["trends:worldwide"]["attempts"] == 2

    snapshot = Path(result["paths"]["snapshot"])
    latest = Path(result["paths"]["latest"])
    daily = Path(result["paths"]["daily"])
    assert snapshot.name == "snapshot-2026-12-11_1500.json"
    assert snapshot.is_file() and latest.is_file() and daily.is_file()
    payload = json.loads(snapshot.read_text(encoding="utf-8"))
    assert payload["summary"] == {"ok": 3, "total": 3}
    assert "digest" not in payload  # derived, not duplicated in the raw snapshot
    assert "## 速览" in result["digest"]
    assert not Path(result["paths"]["state"]).exists()  # watch disabled -> no baseline


def test_one_failing_source_does_not_abort_the_run(config, monkeypatch):
    def flaky(client, region, limit=None, timeout=None):
        if region == "japan":
            raise FetchError("HTTP 403 from https://trends24.in/japan/", kind="http", status=403)
        return fake_trends(client, region, limit, timeout)

    monkeypatch.setattr(trends24, "capture", flaky)
    monkeypatch.setattr(newsnow, "capture", fake_hot)

    result = capture(config, watch=False, stamp=STAMP)
    assert result["summary"] == {"ok": 2, "total": 3}
    failed = result["calls"]["trends:japan"]
    assert failed["ok"] is False
    assert "HTTP 403" in failed["error"]
    assert result["trends"]["japan"]["rows"] == []
    assert "抓取失败：HTTP 403" in result["digest"]
    assert result["trends"]["worldwide"]["rows"]  # the other source still produced data


def test_empty_board_counts_as_failure(config, monkeypatch):
    monkeypatch.setattr(
        trends24,
        "capture",
        lambda client, region, limit=None, timeout=None: {
            "region": region,
            "rows": [],
            "block_at": "",
            "url": "",
            "attempts": 1,
            "elapsed": 0.1,
        },
    )
    monkeypatch.setattr(newsnow, "capture", fake_hot)
    result = capture(config, watch=False, stamp=STAMP)
    record = result["calls"]["trends:worldwide"]
    assert record["ok"] is False
    assert "解析到 0 条" in record["error"]
    assert result["trends"]["worldwide"]["error"]


def test_watch_tracks_keywords_and_writes_baseline(config, patched, monkeypatch):
    config = config.replace(**{"watch": {"enabled": True, "from_trends": 2, "count": 5, "extra_keywords": ["Extra"]}})
    result = capture(config, stamp=STAMP)
    watch = result["watch"]
    assert watch["keywords"] == ["Topic worldwide", "Hash", "Extra"]
    assert [row["keyword"] for row in watch["rows"]] == watch["keywords"]
    assert all(row["posts"] == 1 for row in watch["rows"])
    assert all(row["label"] == "new" for row in watch["rows"])
    assert result["calls"]["watch"]["ok"] is True
    assert result["calls"]["watch"]["attempts"] == 3

    state = json.loads(Path(config.state_path).read_text(encoding="utf-8"))
    assert set(state["topics"]) == set(watch["keywords"])
    assert len(state["topics"]["Hash"]["history"]) == 1


def test_second_run_sees_previous_snapshot_and_grows_baseline(config, patched):
    first = capture(config, watch=False, stamp=STAMP)
    second = capture(config, watch=False, stamp=datetime(2026, 12, 11, 17, 0, 0))
    assert second["delta"]["available"] is True
    assert second["delta"]["baseline_at"] == "2026-12-11 15:00"
    assert second["delta"]["hours"] == 2.0
    assert second["delta"]["fresh"] == []
    assert second["baseline_at"] == Path(first["paths"]["snapshot"]).name
    assert Path(second["paths"]["snapshot"]).name == "snapshot-2026-12-11_1700.json"


def test_via_muse_falls_back_when_cli_is_absent(config, patched, monkeypatch, capsys):
    monkeypatch.setattr(muse, "find_cli_detail", lambda **kwargs: ("", ""))
    mused = config.replace(via="muse")
    result = capture(mused, watch=False, stamp=STAMP)
    assert result["via"] == "builtin"
    assert result["via_requested"] == "muse"
    assert result["muse_cli"] == ""
    assert any("muse CLI" in note for note in result["notes"])
    assert "[xhot] muse CLI not found, falling back to builtin" in capsys.readouterr().err
    assert result["summary"]["ok"] == 3


def test_via_muse_delegates_to_configured_script(config, tmp_path, monkeypatch):
    script = tmp_path / "fake_xkit.py"
    script.write_text(
        "import sys\n"
        "cmd = sys.argv[1]\n"
        "if cmd == 'trends':\n"
        "    print('X trends via trends24:worldwide (3)')\n"
        "    print(' 1. Topic A  \u2014  1,234 posts')\n"
        "    print(' 2. Topic B  NEW  42 posts')\n"
        "    print('[xkit] channel=trends24:worldwide')\n"
        "elif cmd == 'hot':\n"
        "    print('\u5fae\u535a\u70ed\u641c via newsnow (30)')\n"
        "    print(' 1. \u6807\u9898\u7532')\n"
        "    print('    https://e.com/a')\n"
        "elif cmd == 'watch':\n"
        "    print('DeepSeek: posts=5 engagement=7 via nitter(nitter.mie.foundation) -> RISING x2.0 (baseline 2)')\n"
        "    print('[xkit] state=x')\n"
        "else:\n"
        "    raise SystemExit(2)\n",
        encoding="utf-8",
    )
    mused = config.replace(via="muse", **{"muse": {"cli": str(script)}})
    mused = mused.replace(**{"watch": {"enabled": True, "from_trends": 1, "extra_keywords": ["DeepSeek"]}})
    result = capture(mused, stamp=STAMP)
    assert result["via"] == "muse"
    assert result["via_source"] == "config"
    assert result["muse_cli"] == str(script.resolve())
    assert result["trends"]["worldwide"]["rows"][0]["name"] == "Topic A"
    assert result["trends"]["worldwide"]["rows"][0]["volume"] == 1234
    assert result["hot"]["weibo"]["items"][0]["title"] == "标题甲"
    rows = {row["keyword"]: row for row in result["watch"]["rows"]}
    assert rows["DeepSeek"]["posts"] == 5
    assert rows["DeepSeek"]["channel"] == "nitter"
    assert rows["DeepSeek"]["channel_label"] == "RISING"
    assert result["calls"]["watch"]["ok"] is True
    assert result["summary"]["ok"] == 4  # 2 regions + 1 platform + watch


def test_no_archive_skips_daily_copy(config, patched):
    result = capture(config, watch=False, stamp=STAMP, archive=False)
    assert result["paths"]["daily"] == ""
    assert not (config.out_dir / "daily").exists()
    assert Path(result["paths"]["latest"]).is_file()


def test_muse_state_path_stays_out_of_home(config):
    written = runner_mod._muse_state_path(config, write=True)
    assert Path(written).parent == config.out_dir / "state"
    read_only = runner_mod._muse_state_path(config, write=False)
    assert str(config.out_dir) not in read_only
    assert read_only.endswith("muse-xkit-state.json")


def test_parallel_guard_times_out_slow_tasks():
    def slow():
        time.sleep(1.0)
        return {"rows": [{"rank": 1, "name": "x"}]}

    results = runner_mod._run_parallel([("slow", slow)], 1, time.time() + 0.2)
    assert results["slow"]["ok"] is False
    assert "timeout" in results["slow"]["error"]
    assert results["slow"]["kind"] == "timeout"


def test_guard_never_raises_on_unexpected_errors():
    def explode():
        raise RuntimeError("boom")

    results = runner_mod._run_parallel([("boom", explode)], 1, time.time() + 5)
    assert results["boom"]["ok"] is False
    assert "RuntimeError: boom" in results["boom"]["error"]
    assert results["boom"]["kind"] == "internal"


def test_fetch_helpers_bypass_file_writes(config, patched):
    assert fetch_trends(config, "japan")["label"] == "日本"
    assert fetch_hot(config, "weibo")["items"][0]["title"] == "标题"
    watch = fetch_watch(config, ["AI"], count=3, record=False)
    assert watch["rows"][0]["keyword"] == "AI"
    assert not config.out_dir.exists()


def test_fetch_helpers_raise_on_failure(config, monkeypatch):
    def broken(client, region, limit=None, timeout=None):
        raise FetchError("network error", kind="network")

    monkeypatch.setattr(trends24, "capture", broken)
    with pytest.raises(FetchError):
        fetch_trends(config, "worldwide")


def test_capture_rejects_empty_selection(config):
    with pytest.raises(ConfigError):
        capture(config, regions=[], platforms=[], watch=False)
