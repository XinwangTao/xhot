"""State layer tests: atomic writes, velocity labels, snapshot deltas, pruning."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from xhot import state as state_mod


# --------------------------------------------------------------------------- #
# atomic writes
# --------------------------------------------------------------------------- #
def test_atomic_write_replaces_content_and_leaves_no_temp_file(tmp_path):
    target = tmp_path / "nested" / "latest.md"
    state_mod.atomic_write_text(target, "first")
    assert target.read_text(encoding="utf-8") == "first"
    state_mod.atomic_write_text(target, "second")
    assert target.read_text(encoding="utf-8") == "second"
    leftovers = [path.name for path in target.parent.iterdir() if path.name != target.name]
    assert leftovers == []


def test_atomic_write_json_round_trip(tmp_path):
    target = tmp_path / "state.json"
    state_mod.atomic_write_json(target, {"topics": {"AI": {"history": []}}})
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["topics"]["AI"]["history"] == []
    assert target.read_text(encoding="utf-8").endswith("\n")


def test_read_json_tolerates_missing_and_corrupt_files(tmp_path):
    assert state_mod.read_json(tmp_path / "absent.json") is None
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert state_mod.read_json(broken) is None
    state = state_mod.load_state(broken)
    assert state["topics"] == {}
    assert state["version"] == state_mod.STATE_VERSION


# --------------------------------------------------------------------------- #
# velocity
# --------------------------------------------------------------------------- #
def test_velocity_without_history_is_new():
    result = state_mod.velocity(state_mod.empty_state(), "AI", posts=10)
    assert result["label"] == "new"
    assert result["samples"] == 0
    assert result["baseline"] is None


def test_velocity_below_min_samples_stays_steady():
    state = state_mod.empty_state()
    for posts in (10, 12):
        state_mod.record_topic(state, "AI", posts=posts)
    result = state_mod.velocity(state, "AI", posts=100)
    assert result["label"] == "steady"
    assert result["samples"] == 2


def test_velocity_detects_rising_steady_and_falling():
    state = state_mod.empty_state()
    for posts in (10, 10, 10):
        state_mod.record_topic(state, "AI", posts=posts)

    rising = state_mod.velocity(state, "AI", posts=50)
    assert rising["label"] == "RISING"
    assert rising["baseline"] == 10.0
    assert rising["ratio"] == 5.0
    assert rising["delta"] == 40

    steady = state_mod.velocity(state, "AI", posts=12)
    assert steady["label"] == "steady"

    falling = state_mod.velocity(state, "AI", posts=4)
    assert falling["label"] == "falling"


def test_velocity_ignores_non_integer_history():
    state = state_mod.empty_state()
    state["topics"]["AI"] = {"history": [{"t": "x", "posts": None}, {"t": "y", "posts": "9"}]}
    result = state_mod.velocity(state, "AI", posts=9)
    assert result["samples"] == 0
    assert result["label"] == "new"


def test_record_topic_trims_history():
    state = state_mod.empty_state()
    for index in range(state_mod.MAX_HISTORY + 5):
        state_mod.record_topic(state, "AI", posts=index)
    entry = state["topics"]["AI"]
    assert len(entry["history"]) == state_mod.MAX_HISTORY
    assert entry["last_posts"] == state_mod.MAX_HISTORY + 4


def test_save_state_sets_timestamps(tmp_path):
    path = tmp_path / "state.json"
    state = state_mod.empty_state()
    state_mod.save_state(path, state)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["updated_at"]
    assert saved["version"] == state_mod.STATE_VERSION


# --------------------------------------------------------------------------- #
# snapshot deltas
# --------------------------------------------------------------------------- #
def _rows(*pairs):
    return [
        {"rank": index + 1, "name": name, "volume": volume, "movement": "", "url": ""}
        for index, (name, volume) in enumerate(pairs)
    ]


def test_snapshot_delta_first_run_has_no_baseline():
    delta = state_mod.snapshot_delta(None, _rows(("A", 10)))
    assert delta["available"] is False
    assert "baseline" in delta["note"]


def test_snapshot_delta_reports_fresh_dropped_and_growth():
    now = datetime(2026, 12, 11, 15, 0, 0)
    previous = {
        "generated_at": (now - timedelta(hours=2)).isoformat(timespec="seconds"),
        "generated_local": "2026-12-11 13:00",
        "trends": {"worldwide": {"rows": _rows(("A", 1000), ("B", 500), ("C", 10))}},
    }
    current = _rows(("A", 1500), ("C", 10), ("D", 7))
    delta = state_mod.snapshot_delta(previous, current, now=now)
    assert delta["available"] is True
    assert delta["fresh"] == ["D"]
    assert delta["dropped"] == ["B"]
    assert delta["grown"][0] == {"name": "A", "delta": 500, "before": 1000, "after": 1500}
    assert delta["comparable"] == 2  # A and C both had volumes
    assert delta["hours"] == 2.0


def test_snapshot_delta_survives_missing_sections():
    previous = {"generated_at": "2026-12-11T13:00:00"}
    delta = state_mod.snapshot_delta(previous, _rows(("A", 10)))
    assert delta["available"] is False
    assert "worldwide" in delta["note"]


def test_find_previous_snapshot_skips_current_and_foreign_names(tmp_path):
    old = tmp_path / "snapshot-2026-12-11_1000.json"
    new = tmp_path / "snapshot-2026-12-11_1400.json"
    other = tmp_path / "random.json"
    for path in (old, new, other):
        path.write_text("{}", encoding="utf-8")
    older = time.time() - 600
    os.utime(old, (older, older))
    assert state_mod.find_previous_snapshot(tmp_path, current_name=new.name) == old
    assert state_mod.find_previous_snapshot(tmp_path, current_name=other.name) == new


# --------------------------------------------------------------------------- #
# pruning / unique names
# --------------------------------------------------------------------------- #
def test_unique_path_avoids_same_minute_collision(tmp_path):
    first = state_mod.unique_path(tmp_path, "snapshot-2026-12-11_1400", ".json")
    first.write_text("{}", encoding="utf-8")
    second = state_mod.unique_path(tmp_path, "snapshot-2026-12-11_1400", ".json")
    assert second.name == "snapshot-2026-12-11_1400-2.json"


def test_prune_only_deletes_named_files_outside_retention(tmp_path):
    now = datetime(2026, 12, 11, 15, 0, 0)
    old_snapshot = tmp_path / "snapshot-2026-01-01_1000.json"
    keep_snapshot = tmp_path / "snapshot-2026-12-10_1000.json"
    unrelated = tmp_path / "notes.md"
    daily_dir = tmp_path / "daily"
    daily_dir.mkdir()
    old_daily = daily_dir / "2026-01-01_1000.md"
    keep_daily = daily_dir / "2026-12-10_1000.md"
    for path in (old_snapshot, keep_snapshot, unrelated, old_daily, keep_daily):
        path.write_text("x", encoding="utf-8")
    old_time = (now - timedelta(days=40)).timestamp()
    for path in (old_snapshot, old_daily):
        os.utime(path, (old_time, old_time))
    removed = state_mod.prune(tmp_path, retention_days=30, now=now)
    assert sorted(removed) == ["2026-01-01_1000.md", "snapshot-2026-01-01_1000.json"]
    assert keep_snapshot.exists() and keep_daily.exists() and unrelated.exists()


def test_prune_is_disabled_when_retention_is_zero(tmp_path):
    path = tmp_path / "snapshot-2026-01-01_1000.json"
    path.write_text("x", encoding="utf-8")
    os.utime(path, (time.time() - 10_000, time.time() - 10_000))
    assert state_mod.prune(tmp_path, retention_days=0) == []
    assert path.exists()


def test_velocity_requires_numeric_current_value():
    state = state_mod.empty_state()
    for posts in (10, 10, 10):
        state_mod.record_topic(state, "AI", posts=posts)
    result = state_mod.velocity(state, "AI", posts=None)
    assert result["label"] == "unknown"
