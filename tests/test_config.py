"""Configuration tests: defaults, discovery, validation, derived paths."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from xhot.config import DEFAULT_PLATFORMS, Config, ConfigError


def test_defaults():
    cfg = Config.default()
    assert cfg.via == "builtin"
    assert cfg.proxy == "auto"
    assert cfg.out == "xhot-out"
    assert cfg.regions[0] == "worldwide"
    assert cfg.platforms == DEFAULT_PLATFORMS
    assert cfg.watch["count"] == 30
    assert cfg.unknown_keys == []
    assert cfg.source_path is None


def test_load_from_file_merges_nested_watch_and_tracks_unknown_keys(tmp_path):
    path = tmp_path / "xhot.json"
    path.write_text(
        json.dumps(
            {
                "_comment": "ignored",
                "regions": ["japan"],
                "watch": {"from_trends": 2, "extra_keywords": ["AI"]},
                "legacy_key": 1,
            }
        ),
        encoding="utf-8",
    )
    cfg = Config.load(str(path))
    assert cfg.regions == ["japan"]
    assert cfg.platforms == DEFAULT_PLATFORMS  # untouched default
    assert cfg.watch["from_trends"] == 2
    assert cfg.watch["extra_keywords"] == ["AI"]
    assert cfg.watch["count"] == 30  # default preserved by the deep merge
    assert cfg.unknown_keys == ["legacy_key"]
    assert cfg.source_path == str(path)


def test_load_discovers_config_in_cwd(tmp_path):
    (tmp_path / "xhot.json").write_text('{"trend_count": 5}', encoding="utf-8")
    assert Config.load(cwd=str(tmp_path)).trend_count == 5


def test_missing_explicit_config_is_an_error(tmp_path):
    with pytest.raises(ConfigError):
        Config.load(str(tmp_path / "nope.json"))


def test_invalid_json_is_an_error(tmp_path):
    path = tmp_path / "xhot.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ConfigError):
        Config.load(str(path))


@pytest.mark.parametrize(
    "payload",
    [
        {"via": "nope"},
        {"timeout": 0},
        {"timeout": 9999},
        {"retries": 99},
        {"max_workers": 0},
        {"trend_count": 0},
        {"regions": []},
        {"regions": ["Japan!"]},
        {"platforms": [1]},
        {"archive": "yes"},
        {"out": ""},
        {"watch": {"count": 0}},
        {"watch": {"from_trends": 99}},
        {"watch": {"extra_keywords": [""]}},
        {"nitter_instances": []},
    ],
)
def test_invalid_values_are_rejected(payload):
    with pytest.raises(ConfigError):
        Config.from_dict(payload)


def test_state_path_is_isolated_and_env_overridable(monkeypatch, tmp_path):
    monkeypatch.delenv("XHOT_STATE", raising=False)
    cfg = Config.from_dict({"out": str(tmp_path / "out")})
    assert cfg.state_path == tmp_path / "out" / "state" / "xhot-state.json"
    monkeypatch.setenv("XHOT_STATE", str(tmp_path / "custom.json"))
    assert Config.from_dict({"out": str(tmp_path / "out")}).state_path == tmp_path / "custom.json"


def test_paths_layout():
    cfg = Config.from_dict({"out": "somewhere"})
    paths = cfg.paths(datetime(2026, 12, 11, 14, 50))
    assert paths["snapshot"].name == "snapshot-2026-12-11_1450.json"
    assert paths["latest"].name == "latest.md"
    assert paths["daily"].name == "2026-12-11_1450.md"
    assert paths["daily"].parent.name == "daily"


def test_replace_validates_and_keeps_base():
    cfg = Config.default()
    assert cfg.replace(via="muse").via == "muse"
    assert cfg.via == "builtin"  # original untouched
    with pytest.raises(ConfigError):
        cfg.replace(via="nope")


def test_xhot_out_env_overrides_file(tmp_path, monkeypatch):
    (tmp_path / "xhot.json").write_text('{"out": "from-file"}', encoding="utf-8")
    monkeypatch.setenv("XHOT_OUT", str(tmp_path / "from-env"))
    cfg = Config.load(cwd=str(tmp_path))
    assert cfg.out == str(tmp_path / "from-env")


def test_camelcase_aliases_are_accepted():
    cfg = Config.from_dict(
        {"outDir": "legacy-out", "trendCount": 5, "retentionDays": 7, "hotPlatforms": ["weibo"]}
    )
    assert cfg.out == "legacy-out"
    assert cfg.trend_count == 5
    assert cfg.retention_days == 7
    assert cfg.platforms == ["weibo"]
    assert cfg.unknown_keys == []


def test_xhot_config_env_is_honoured(tmp_path, monkeypatch):
    path = tmp_path / "custom.json"
    path.write_text('{"regions": ["japan"]}', encoding="utf-8")
    monkeypatch.setenv("XHOT_CONFIG", str(path))
    assert Config.load().regions == ["japan"]


def test_xhot_proxy_env_is_honoured(monkeypatch):
    from xhot.http import HttpClient

    monkeypatch.setenv("XHOT_PROXY", "http://127.0.0.1:7777")
    assert HttpClient(proxy="auto").proxy == "http://127.0.0.1:7777"


def test_round_trip_through_to_dict():
    cfg = Config.from_dict({"regions": ["japan"], "watch": {"extra_keywords": ["AI"]}})
    again = Config.from_dict(cfg.to_dict())
    assert again.to_dict() == cfg.to_dict()
