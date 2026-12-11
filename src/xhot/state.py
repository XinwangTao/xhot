"""Run state: atomic writes, the velocity baseline, snapshot deltas, pruning.

Two different "previous" concepts live here:

* the **velocity baseline** (``state/xhot-state.json``) keeps a short history per
  watched keyword so ``xhot watch`` can say rising / steady / falling;
* the **previous snapshot** (``snapshot-*.json``) feeds the "较上次变化" section:
  what entered/left the worldwide top 10 and which topic gained most posts.

Everything written under the output directory goes through :func:`atomic_write_text`
(temp file named with the pid, then ``os.replace``), so a reader never sees a
half-written digest and a crashed run cannot leave a truncated baseline behind.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional

STATE_VERSION = 1
MAX_HISTORY = 240
MIN_SAMPLES = 3
RISING_RATIO = 1.5
FALLING_RATIO = 0.6

SNAPSHOT_RE = re.compile(r"^snapshot-\d{4}-\d{2}-\d{2}_\d{4}(?:-\d+)?\.json$")
DAILY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}(?:-\d+)?\.md$")


# --------------------------------------------------------------------------- #
# atomic IO
# --------------------------------------------------------------------------- #
def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> Path:
    """Write ``text`` to ``path`` through a pid-suffixed temp file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = None
    temp_name = ""
    try:
        handle, temp_name = tempfile.mkstemp(
            prefix=".{}.".format(target.name), suffix=".{}.tmp".format(os.getpid()), dir=str(target.parent)
        )
        with os.fdopen(handle, "w", encoding=encoding, newline="\n") as stream:
            handle = None
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, str(target))
        temp_name = ""
        return target
    finally:
        if handle is not None:
            try:
                os.close(handle)
            except OSError:
                pass
        if temp_name and os.path.exists(temp_name):
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def atomic_write_json(path: Path, payload: Any, indent: int = 1) -> Path:
    return atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=indent) + "\n")


def read_json(path: Path) -> Optional[Any]:
    """Parse a JSON file; ``None`` when missing or corrupt (never raises)."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# velocity baseline
# --------------------------------------------------------------------------- #
def empty_state(now: Optional[datetime] = None) -> Dict[str, Any]:
    stamp = now or datetime.now()
    return {
        "version": STATE_VERSION,
        "created_at": stamp.isoformat(timespec="seconds"),
        "updated_at": stamp.isoformat(timespec="seconds"),
        "topics": {},
    }


def load_state(path: Path) -> Dict[str, Any]:
    """Load the baseline, tolerating a missing/corrupt/foreign file."""
    payload = read_json(path)
    if not isinstance(payload, dict) or not isinstance(payload.get("topics"), dict):
        return empty_state()
    payload.setdefault("version", STATE_VERSION)
    payload.setdefault("created_at", payload.get("updated_at", ""))
    return payload


def save_state(path: Path, state: Dict[str, Any]) -> Path:
    state["version"] = STATE_VERSION
    state["updated_at"] = datetime.now().isoformat(timespec="seconds")
    state.setdefault("created_at", state["updated_at"])
    return atomic_write_json(path, state)


def record_topic(
    state: Dict[str, Any],
    keyword: str,
    *,
    posts: Optional[int],
    engagement: Optional[int] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Append one observation for ``keyword`` and trim the history."""
    topics = state.setdefault("topics", {})
    entry = topics.setdefault(keyword, {"keyword": keyword, "history": []})
    history = entry.setdefault("history", [])
    stamp = now or datetime.now()
    history.append(
        {
            "t": stamp.isoformat(timespec="seconds"),
            "posts": _as_count(posts),
            "engagement": _as_count(engagement),
        }
    )
    if len(history) > MAX_HISTORY:
        del history[: len(history) - MAX_HISTORY]
    entry["last_posts"] = _as_count(posts)
    entry["last_engagement"] = _as_count(engagement)
    entry["last_seen"] = stamp.isoformat(timespec="seconds")
    return entry


def velocity(
    state: Dict[str, Any],
    keyword: str,
    *,
    posts: Optional[int],
    engagement: Optional[int] = None,
    min_samples: int = MIN_SAMPLES,
    rising: float = RISING_RATIO,
    falling: float = FALLING_RATIO,
) -> Dict[str, Any]:
    """Compare the current value with the history *before* it is recorded.

    Returns ``{"label", "samples", "baseline", "ratio", "delta"}`` where label is
    ``new`` (no baseline yet), ``RISING``, ``steady``, ``falling`` or ``unknown``.
    """
    entry = (state or {}).get("topics", {}).get(keyword) or {}
    history = [row for row in entry.get("history", []) if isinstance(row, dict)]
    post_values = [row.get("posts") for row in history if isinstance(row.get("posts"), int)]
    result: Dict[str, Any] = {
        "label": "unknown",
        "samples": len(post_values),
        "baseline": None,
        "ratio": None,
        "delta": None,
    }
    if posts is None and engagement is None:
        return result
    if not post_values or len(post_values) < min_samples:
        result["label"] = "new" if not post_values else "steady"
        result["samples"] = len(post_values)
        return result
    baseline = float(median(post_values))
    result["baseline"] = baseline
    current = posts if isinstance(posts, int) else engagement
    if not current or not baseline:
        result["label"] = "steady"
        return result
    ratio = current / baseline
    result["ratio"] = round(ratio, 2)
    result["delta"] = current - baseline
    if ratio >= rising:
        result["label"] = "RISING"
    elif ratio <= falling:
        result["label"] = "falling"
    else:
        result["label"] = "steady"
    return result


# --------------------------------------------------------------------------- #
# snapshot deltas
# --------------------------------------------------------------------------- #
def find_previous_snapshot(out_dir: Path, current_name: str = "") -> Optional[Path]:
    """Newest ``snapshot-*.json`` under ``out_dir``, excluding the current run."""
    root = Path(out_dir)
    candidates: List[Path] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        return None
    for path in entries:
        if not path.is_file() or path.name == current_name:
            continue
        if not SNAPSHOT_RE.match(path.name):
            continue
        candidates.append(path)
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def snapshot_delta(
    previous: Optional[Dict[str, Any]],
    current_rows: List[Dict[str, Any]],
    now: Optional[datetime] = None,
    *,
    top: int = 10,
) -> Dict[str, Any]:
    """Compare the current worldwide top N with the previous snapshot."""
    now = now or datetime.now()
    result: Dict[str, Any] = {
        "available": False,
        "baseline_at": "",
        "hours": None,
        "fresh": [],
        "dropped": [],
        "grown": [],
        "comparable": 0,
        "note": "",
    }
    if not previous:
        result["note"] = "first run, no comparable baseline yet"
        return result
    try:
        baseline_at = datetime.fromisoformat(
            str(previous.get("generated_at") or previous["generated_local"])
        )
    except (KeyError, TypeError, ValueError):
        result["note"] = "previous snapshot has no usable timestamp"
        return result
    try:
        before_rows = previous["trends"]["worldwide"]["rows"] or []
    except (KeyError, TypeError):
        result["note"] = "previous snapshot has no worldwide board"
        return result
    if not before_rows or not current_rows:
        result["note"] = "one of the two snapshots has no worldwide board"
        return result

    before_top = {str(row.get("name")): row for row in before_rows[:top]}
    after_top = {str(row.get("name")): row for row in current_rows[:top]}
    result["available"] = True
    result["baseline_at"] = previous["generated_local"]
    result["hours"] = round((now - baseline_at).total_seconds() / 3600.0, 1)
    result["fresh"] = [name for name in after_top if name not in before_top]
    result["dropped"] = [name for name in before_top if name not in after_top]
    grown = []
    comparable = 0
    for name, row in after_top.items():
        old = before_top.get(name)
        old_volume = (old or {}).get("volume")
        new_volume = row.get("volume")
        if not isinstance(old_volume, int) or not isinstance(new_volume, int):
            continue
        comparable += 1
        delta = new_volume - old_volume
        if delta > 0:
            grown.append({"name": name, "delta": delta, "before": old_volume, "after": new_volume})
    grown.sort(key=lambda item: item["delta"], reverse=True)
    result["comparable"] = comparable
    result["grown"] = grown
    return result


# --------------------------------------------------------------------------- #
# retention
# --------------------------------------------------------------------------- #
def unique_path(directory: Path, base: str, suffix: str) -> Path:
    """``<base><suffix>``, or ``<base>-2<suffix>`` when the minute repeats."""
    directory = Path(directory)
    candidate = directory / "{}{}".format(base, suffix)
    counter = 2
    while candidate.exists():
        candidate = directory / "{}-{}{}".format(base, counter, suffix)
        counter += 1
    return candidate


def prune(out_dir: Path, retention_days: int, now: Optional[datetime] = None) -> List[str]:
    """Delete only files this package names, older than the retention window."""
    root = Path(out_dir)
    if retention_days <= 0:
        return []
    cutoff = (now or datetime.now()) - timedelta(days=int(retention_days))
    removed: List[str] = []
    targets = [(root, SNAPSHOT_RE), (root / "daily", DAILY_RE)]
    for directory, pattern in targets:
        try:
            entries = list(directory.iterdir())
        except OSError:
            continue
        for path in entries:
            if not path.is_file() or not pattern.match(path.name):
                continue
            try:
                if datetime.fromtimestamp(path.stat().st_mtime) < cutoff:
                    path.unlink()
                    removed.append(path.name)
            except OSError:
                continue
    return sorted(removed)


def _as_count(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None
