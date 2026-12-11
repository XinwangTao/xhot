"""CLI tests: exit codes and JSON modes, with fetching stubbed out."""

from __future__ import annotations

import json

import pytest

from xhot import cli
from xhot.http import FetchError


def test_version_flag_exits_zero(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])
    assert info.value.code == 0
    assert "xhot" in capsys.readouterr().out


def test_doctor_offline_json(tmp_path, capsys):
    code = cli.main(["doctor", "--offline", "--json", "--out", str(tmp_path / "out")])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    names = [check["name"] for check in payload["checks"]]
    assert {"python", "config", "out-dir", "state-dir", "proxy", "network"} <= set(names)
    assert payload["ok"] is True


def test_doctor_offline_human_output(tmp_path, capsys):
    code = cli.main(["doctor", "--offline", "--out", str(tmp_path / "out")])
    out = capsys.readouterr().out
    assert code == 0
    assert "[OK  ] python" in out
    assert "已跳过" in out


def test_doctor_missing_config_returns_usage_error(tmp_path, capsys):
    code = cli.main(["doctor", "--offline", "--config", str(tmp_path / "missing.json")])
    assert code == 2
    assert "配置错误" in capsys.readouterr().err


def test_status_json_and_last_snapshot(tmp_path, capsys):
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    snapshot = out_dir / "snapshot-2026-12-11_1500.json"
    snapshot.write_text(
        json.dumps(
            {
                "generated_at": "2026-12-11T15:00:00",
                "summary": {"ok": 1, "total": 2},
                "calls": {"trends:worldwide": {"ok": True, "elapsed": 1.0, "attempts": 1}},
            }
        ),
        encoding="utf-8",
    )
    code = cli.main(["status", "--json", "--out", str(out_dir)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["last_snapshot"]["name"] == snapshot.name
    assert payload["last_snapshot"]["ok"] == 1
    assert payload["out"] == str(out_dir)
    assert payload["via_requested"] in ("builtin", "muse")
    assert payload["via_resolved"] in ("builtin", "muse")
    assert "muse_cli" in payload and "muse_cli_source" in payload


def test_status_without_snapshot(tmp_path, capsys):
    code = cli.main(["status", "--json", "--out", str(tmp_path)])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["last_snapshot"] is None


def test_trends_prints_rows(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "fetch_trends",
        lambda cfg, region, limit=None: {
            "region": region,
            "label": "日本",
            "block_at": "2026-12-11T06:00:15+00:00",
            "rows": [{"rank": 1, "name": "ティファ", "volume": 100, "movement": "NEW"}],
        },
    )
    assert cli.main(["trends", "--region", "japan"]) == 0
    out = capsys.readouterr().out
    assert "日本" in out and "ティファ" in out


def test_trends_failure_returns_one(monkeypatch, capsys):
    def broken(cfg, region, limit=None):
        raise FetchError("HTTP 403", kind="http", status=403)

    monkeypatch.setattr(cli, "fetch_trends", broken)
    assert cli.main(["trends"]) == 1
    assert "抓取失败" in capsys.readouterr().err


def test_hot_failure_returns_one(monkeypatch, capsys):
    def broken(cfg, platform, limit=None):
        raise FetchError("HTTP 500", kind="http", status=500)

    monkeypatch.setattr(cli, "fetch_hot", broken)
    assert cli.main(["hot", "--platform", "weibo"]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_watch_command_reports_rows(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "fetch_watch",
        lambda cfg, keywords, count=None, record=True: {
            "keywords": ["AI"],
            "rows": [
                {
                    "keyword": "AI",
                    "posts": 12,
                    "engagement": 40,
                    "label": "steady",
                    "ratio": 1.1,
                    "delta": 1,
                    "baseline": 11,
                }
            ],
            "error": None,
        },
    )
    assert cli.main(["watch", "AI"]) == 0
    out = capsys.readouterr().out
    assert "posts 12" in out and "steady" in out


def test_run_json_success(monkeypatch, capsys, tmp_path):
    def fake_capture(cfg, **kwargs):
        return {
            "generated_local": "2026-12-11 15:00",
            "summary": {"ok": 1, "total": 1},
            "calls": {"trends:worldwide": {"ok": True, "elapsed": 0.1, "attempts": 1}},
            "paths": {"snapshot": str(tmp_path / "snap.json"), "latest": str(tmp_path / "latest.md")},
            "digest": "# digest",
        }

    monkeypatch.setattr(cli, "capture", fake_capture)
    assert cli.main(["run", "--json", "--out", str(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert "digest" not in payload
    assert payload["summary"] == {"ok": 1, "total": 1}


def test_module_entry_point_is_importable():
    import xhot.__main__ as entry

    assert callable(entry.main)


def test_run_format_json_writes_nothing_and_merges_watch(monkeypatch, capsys, tmp_path):
    captured = {}

    def fake_capture(cfg, **kwargs):
        captured["cfg"] = cfg
        captured["kwargs"] = kwargs
        return {
            "generated_local": "2026-12-11 15:00",
            "summary": {"ok": 1, "total": 1},
            "calls": {},
            "paths": {},
            "digest": "# digest",
        }

    monkeypatch.setattr(cli, "capture", fake_capture)
    code = cli.main(
        ["run", "--format", "json", "--out", str(tmp_path), "--watch", "a,b", "--watch", "c"]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert "digest" not in payload
    assert captured["kwargs"]["write"] is False
    assert captured["cfg"].watch["enabled"] is True
    assert captured["cfg"].watch["extra_keywords"] == ["a", "b", "c"]


def test_run_format_md_prints_digest(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(
        cli,
        "capture",
        lambda cfg, **kwargs: {
            "generated_local": "2026-12-11 15:00",
            "summary": {"ok": 1, "total": 1},
            "calls": {},
            "paths": {},
            "digest": "# hello digest",
        },
    )
    assert cli.main(["run", "--format", "md", "--out", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == "# hello digest"


def test_run_watch_flag_merges_with_config_keywords(monkeypatch, tmp_path, capsys):
    config_path = tmp_path / "xhot.json"
    config_path.write_text(
        json.dumps({"out": str(tmp_path / "out"), "watch": {"extra_keywords": ["pre"]}}),
        encoding="utf-8",
    )
    captured = {}

    def fake_capture(cfg, **kwargs):
        captured["cfg"] = cfg
        return {
            "generated_local": "x",
            "summary": {"ok": 1, "total": 1},
            "calls": {},
            "paths": {},
            "digest": "",
        }

    monkeypatch.setattr(cli, "capture", fake_capture)
    cli.main(["run", "--config", str(config_path), "--format", "json", "--watch", "post"])
    assert captured["cfg"].watch["extra_keywords"] == ["pre", "post"]


def test_explicit_out_beats_xhot_out_env(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("XHOT_OUT", str(tmp_path / "from-env"))
    assert cli.main(["status", "--json", "--out", str(tmp_path / "explicit")]) == 0
    assert json.loads(capsys.readouterr().out)["out"] == str(tmp_path / "explicit")


def test_run_all_failed_returns_one(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(
        cli,
        "capture",
        lambda cfg, **kwargs: {
            "generated_local": "2026-12-11 15:00",
            "summary": {"ok": 0, "total": 2},
            "calls": {"trends:worldwide": {"ok": False, "elapsed": 0.1, "attempts": 1, "error": "boom"}},
            "paths": {},
            "digest": "",
        },
    )
    assert cli.main(["run", "--out", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "FAIL trends:worldwide" in out
