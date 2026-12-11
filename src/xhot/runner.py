"""Run orchestration: concurrent capture, failure isolation, outputs.

One run:

1. loads the velocity baseline and the previous snapshot;
2. captures every configured trends region and hot-list platform **in parallel**,
   each task isolated — one dead channel records FAIL and the run continues;
3. seeds keyword-velocity tracking from the trend boards (or an explicit list)
   and measures it through Nitter;
4. writes ``snapshot-<stamp>.json``, ``latest.md``, an optional ``daily/`` copy,
   updates the baseline atomically and prunes expired snapshots;
5. returns one plain dict — the same dict the snapshot contains and the digest
   is rendered from.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeoutError
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import render as render_mod
from . import state as state_mod
from .config import Config
from .http import PROXY_ENV_KEYS, FetchError, HttpClient, ParseError
from .sources import muse, newsnow, nitter, trends24
from .sources import platform_label, region_label

MAX_WATCH_KEYWORDS = 8


class RunError(RuntimeError):
    """Raised when a run cannot even be configured (e.g. nothing to capture)."""


def resolve_via(config: Config, *, warn: bool = True) -> Tuple[str, str, str]:
    """Return ``(via_used, cli_path, cli_source)`` and warn on a silent fallback."""
    if config.via != "muse":
        return "builtin", "", ""
    cli, source = muse.find_cli_detail(
        configured=str(config.muse.get("cli") or ""), env=os.environ
    )
    if cli:
        return "muse", cli, source
    if warn:
        _warn("[xhot] muse CLI not found, falling back to builtin")
    return "builtin", "", ""


def _warn(message: str) -> None:
    try:
        print(message, file=sys.stderr)
    except (OSError, ValueError, AttributeError):
        pass


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def capture(
    config: Optional[Config] = None,
    *,
    out_dir: Optional[str] = None,
    stamp: Optional[datetime] = None,
    via: Optional[str] = None,
    proxy: Optional[str] = None,
    regions: Optional[Sequence[str]] = None,
    platforms: Optional[Sequence[str]] = None,
    limit: Optional[int] = None,
    workers: Optional[int] = None,
    archive: Optional[bool] = None,
    watch: Optional[bool] = None,
    write: bool = True,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Capture one digest; returns the run mapping (also written as snapshot)."""
    cfg = _prepare_config(
        config,
        via=via,
        proxy=proxy,
        regions=regions,
        platforms=platforms,
        limit=limit,
        workers=workers,
        archive=archive,
    )
    now = (stamp or datetime.now()).replace(microsecond=0)
    root = Path(out_dir).expanduser().absolute() if out_dir else cfg.out_dir
    paths = cfg.paths(now, out_dir=root)
    snapshot_path = state_mod.unique_path(root, "snapshot-{:%Y-%m-%d_%H%M}".format(now), ".json")
    daily_path = state_mod.unique_path(root / "daily", "{:%Y-%m-%d_%H%M}".format(now), ".md")
    previous_path = state_mod.find_previous_snapshot(root, current_name=snapshot_path.name)
    previous = state_mod.read_json(previous_path) if previous_path else None
    baseline = state_mod.load_state(cfg.state_path)

    started = time.time()
    deadline = started + cfg.overall_timeout
    clients = _make_clients(cfg)
    via_used, cli, via_source = resolve_via(cfg)
    muse_state = _muse_state_path(cfg, write=write) if via_used == "muse" else ""
    muse_env = _muse_child_env(clients["web"].proxy) if via_used == "muse" else None
    notes: List[str] = []
    if cfg.via == "muse" and not cli:
        notes.append("via=muse 但未找到 muse CLI（xkit/muse-xkit），已回落内置实现")
    if progress:
        progress(
            "xhot {} · via {} · proxy {} · {} 个地区 / {} 个平台".format(
                "capture", via_used, clients["web"].proxy_label, len(cfg.regions), len(cfg.platforms)
            )
        )

    calls: Dict[str, Dict[str, Any]] = {}
    trends: Dict[str, Dict[str, Any]] = {}
    hot: Dict[str, Dict[str, Any]] = {}

    tasks: List[Tuple[str, Callable[[], Dict[str, Any]]]] = []
    for slug in cfg.regions:
        tasks.append(
            (
                "trends:{}".format(slug),
                _trends_task(cfg, slug, via_used, cli, clients, muse_state, muse_env),
            )
        )
    for platform in cfg.platforms:
        tasks.append(
            (
                "hot:{}".format(platform),
                _hot_task(cfg, platform, via_used, cli, clients, muse_env),
            )
        )

    task_results = _run_parallel(tasks, cfg.max_workers, deadline)
    for slug in cfg.regions:
        name = "trends:{}".format(slug)
        outcome = task_results.get(name) or _failed_outcome("not executed")
        rows = list((outcome.get("data") or {}).get("rows") or [])
        ok = bool(outcome.get("ok")) and bool(rows)
        calls[name] = _call_record(outcome, ok, "解析到 0 条")
        trends[slug] = {
            "label": region_label(slug),
            "rows": rows,
            "block_at": (outcome.get("data") or {}).get("block_at", ""),
            "url": (outcome.get("data") or {}).get("url", ""),
            "error": None if ok else _failure_text(outcome, "解析到 0 条"),
        }
    for platform in cfg.platforms:
        name = "hot:{}".format(platform)
        outcome = task_results.get(name) or _failed_outcome("not executed")
        items = list((outcome.get("data") or {}).get("items") or [])
        ok = bool(outcome.get("ok")) and bool(items)
        calls[name] = _call_record(outcome, ok, "解析到 0 条")
        hot[platform] = {
            "label": platform_label(platform),
            "items": items,
            "updated_at": (outcome.get("data") or {}).get("updated_at", ""),
            "url": (outcome.get("data") or {}).get("url", ""),
            "error": None if ok else _failure_text(outcome, "解析到 0 条"),
        }

    watch_enabled = cfg.watch["enabled"] if watch is None else bool(watch)
    keywords = _watch_keywords(cfg, trends, limit) if watch_enabled else []
    watch_result: Dict[str, Any] = {
        "keywords": keywords,
        "rows": [],
        "count": int(cfg.watch["count"]),
        "error": None,
        "skipped": "",
    }
    if not watch_enabled:
        watch_result["skipped"] = "watch 已在配置或命令行关闭"
    elif not keywords:
        watch_result["skipped"] = "没有可跟踪的话题（趋势榜全挂且未配置额外关键词）"
    else:
        watch_result = _capture_watch(
            cfg,
            keywords,
            via_used,
            cli,
            clients,
            baseline,
            deadline,
            watch_result,
            muse_state=muse_state,
            muse_env=muse_env,
        )
        calls["watch"] = _call_record(watch_result.pop("_outcome"), bool(watch_result["rows"]) and any(
            row.get("posts") is not None for row in watch_result["rows"]
        ))

    finished = time.time()
    result: Dict[str, Any] = {
        "tool": "xhot",
        "generated_at": now.isoformat(timespec="seconds"),
        "generated_local": "{:%Y-%m-%d %H:%M}".format(now),
        "stamp": "{:%Y-%m-%d_%H%M}".format(now),
        "duration": round(finished - started, 1),
        "proxy": clients["web"].proxy,
        "proxy_mode": cfg.proxy,
        "via": via_used,
        "via_requested": cfg.via,
        "via_source": via_source,
        "muse_cli": cli,
        "notes": notes,
        "config": cfg.to_dict(),
        "calls": calls,
        "trends": trends,
        "hot": hot,
        "watch": watch_result,
        "delta": state_mod.snapshot_delta(
            previous, list((trends.get("worldwide") or {}).get("rows") or []), now=now
        ),
        "paths": {
            "out": str(root),
            "snapshot": str(snapshot_path),
            "latest": str(paths["latest"]),
            "daily": str(daily_path) if cfg.archive else "",
            "state": str(cfg.state_path),
        },
        "baseline_at": previous_path.name if previous_path else "",
    }
    ok_calls = sum(1 for record in calls.values() if record.get("ok"))
    result["summary"] = {"ok": ok_calls, "total": len(calls)}

    digest = render_mod.render_digest(result)
    result["digest"] = digest
    if write:
        _write_outputs(cfg, result, now, snapshot_path, daily_path, baseline)
    return result


def fetch_trends(
    config: Optional[Config] = None, region: str = "worldwide", limit: Optional[int] = None
) -> Dict[str, Any]:
    """One trends board, no files written (used by ``xhot trends``)."""
    cfg = _prepare_config(config, regions=[region])
    clients = _make_clients(cfg)
    via_used, cli, _source = resolve_via(cfg)
    muse_state = _muse_state_path(cfg, write=False) if via_used == "muse" else ""
    muse_env = _muse_child_env(clients["web"].proxy) if via_used == "muse" else None
    outcome = _run_parallel(
        [
            (
                "trends:{}".format(region),
                _trends_task(cfg, region, via_used, cli, clients, muse_state, muse_env),
            )
        ],
        1,
        time.time() + cfg.overall_timeout,
    )["trends:{}".format(region)]
    if not outcome.get("ok"):
        raise _outcome_error(outcome)
    data = dict(outcome.get("data") or {})
    data["rows"] = list(data.get("rows") or [])[: limit or None]
    data["label"] = region_label(region)
    return data


def fetch_hot(
    config: Optional[Config] = None, platform: str = "weibo", limit: Optional[int] = None
) -> Dict[str, Any]:
    """One Chinese hot list, no files written (used by ``xhot hot``)."""
    cfg = _prepare_config(config, platforms=[platform])
    clients = _make_clients(cfg)
    via_used, cli, _source = resolve_via(cfg)
    muse_env = _muse_child_env(clients["web"].proxy) if via_used == "muse" else None
    outcome = _run_parallel(
        [
            (
                "hot:{}".format(platform),
                _hot_task(cfg, platform, via_used, cli, clients, muse_env),
            )
        ],
        1,
        time.time() + cfg.overall_timeout,
    )["hot:{}".format(platform)]
    if not outcome.get("ok"):
        raise _outcome_error(outcome)
    data = dict(outcome.get("data") or {})
    data["items"] = list(data.get("items") or [])[: limit or None]
    data["label"] = platform_label(platform)
    return data


def fetch_watch(
    config: Optional[Config] = None,
    keywords: Optional[Sequence[str]] = None,
    count: Optional[int] = None,
    *,
    record: bool = True,
) -> Dict[str, Any]:
    """Keyword velocity for an explicit list; updates the baseline by default."""
    cfg = _prepare_config(config)
    words = _clean_keywords(keywords or cfg.watch["extra_keywords"])
    if not words:
        raise RunError("no keywords to watch")
    clients = _make_clients(cfg)
    via_used, cli, _source = resolve_via(cfg)
    baseline = state_mod.load_state(cfg.state_path)
    seed = {"keywords": words, "rows": [], "count": count or int(cfg.watch["count"]), "error": None}
    muse_state = ""
    muse_env = None
    if via_used == "muse":
        muse_state = _muse_state_path(cfg, write=True)
        Path(muse_state).parent.mkdir(parents=True, exist_ok=True)
        muse_env = _muse_child_env(clients["web"].proxy)
    watch_result = _capture_watch(
        cfg,
        words,
        via_used,
        cli,
        clients,
        baseline,
        time.time() + cfg.overall_timeout,
        seed,
        count=count,
        muse_state=muse_state,
        muse_env=muse_env,
    )
    outcome = watch_result.pop("_outcome")
    if record and watch_result["rows"]:
        _record_watch(baseline, watch_result["rows"])
        state_mod.save_state(cfg.state_path, baseline)
    watch_result["ok"] = all(row.get("posts") is not None for row in watch_result["rows"])
    watch_result["error"] = None if outcome.get("ok") else _failure_text(outcome, "无数据")
    watch_result["state"] = str(cfg.state_path)
    return watch_result


# --------------------------------------------------------------------------- #
# task builders
# --------------------------------------------------------------------------- #
def _trends_task(
    cfg: Config,
    region: str,
    via: str,
    cli: str,
    clients: Dict[str, HttpClient],
    muse_state: str = "",
    muse_env: Optional[Dict[str, str]] = None,
) -> Callable[[], Dict[str, Any]]:
    limit = cfg.trend_count

    def task() -> Dict[str, Any]:
        if via == "muse" and cli:
            return muse.capture_trends(
                cli,
                region,
                limit,
                timeout=cfg.timeout * 4,
                state_path=muse_state,
                env=muse_env,
            )
        return trends24.capture(clients["web"], region, limit=limit)

    return task


def _hot_task(
    cfg: Config,
    platform: str,
    via: str,
    cli: str,
    clients: Dict[str, HttpClient],
    muse_env: Optional[Dict[str, str]] = None,
) -> Callable[[], Dict[str, Any]]:
    def task() -> Dict[str, Any]:
        if via == "muse" and cli:
            return muse.capture_hot(
                cli, platform, limit=100, timeout=cfg.timeout * 3, env=muse_env
            )
        return newsnow.capture(clients["direct"], platform, limit=100)

    return task


def _capture_watch(
    cfg: Config,
    keywords: Sequence[str],
    via: str,
    cli: str,
    clients: Dict[str, HttpClient],
    baseline: Dict[str, Any],
    deadline: float,
    seed: Dict[str, Any],
    *,
    count: Optional[int] = None,
    muse_state: str = "",
    muse_env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    wanted = int(count or cfg.watch["count"])
    result = dict(seed)
    result["count"] = wanted
    if via == "muse" and cli:
        if muse_state:
            Path(muse_state).parent.mkdir(parents=True, exist_ok=True)
        outcome = _guard(
            "watch",
            lambda: muse.capture_watch(
                cli,
                list(keywords),
                wanted,
                timeout=cfg.overall_timeout,
                state_path=muse_state,
                env=muse_env,
            ),
        )
        rows: List[Dict[str, Any]] = []
        if outcome.get("ok"):
            for row in (outcome.get("data") or {}).get("rows") or []:
                merged = _watch_row(
                    baseline,
                    str(row.get("keyword") or ""),
                    row.get("posts"),
                    row.get("engagement"),
                    attempt=row.get("attempts"),
                )
                merged["channel"] = str(row.get("channel") or "")
                merged["channel_label"] = row.get("channel_label")
                merged["channel_ratio"] = row.get("ratio")
                merged["channel_baseline"] = row.get("baseline")
                merged["instance"] = str(row.get("instance") or merged.get("instance") or "")
                rows.append(merged)
        result["rows"] = rows
        result["error"] = None if outcome.get("ok") else _failure_text(outcome, "无数据")
        result["_outcome"] = outcome
        result["instance"] = ""
        return result

    instances = list(cfg.nitter_instances)
    tasks = [
        (
            "watch:{}".format(word),
            lambda word=word: nitter.capture(
                clients["web"], word, count=wanted, instances=instances
            ),
        )
        for word in keywords
    ]
    outcomes = _run_parallel(tasks, cfg.max_workers, deadline)
    rows = []
    attempts = 0
    problems: List[str] = []
    for word in keywords:
        outcome = outcomes.get("watch:{}".format(word)) or _failed_outcome("not executed")
        attempts = max(attempts, int(outcome.get("attempts") or 0))
        if not outcome.get("ok"):
            problems.append("{}: {}".format(word, _failure_text(outcome, "无数据")))
            rows.append(_watch_row(baseline, word, None, None, attempt=outcome.get("attempts")))
            continue
        data = outcome.get("data") or {}
        posts = list(data.get("posts") or [])
        engagement = sum(int(post.get("engagement") or 0) for post in posts)
        rows.append(
            _watch_row(
                baseline,
                word,
                len(posts),
                engagement,
                attempt=outcome.get("attempts"),
                instance=data.get("instance", ""),
            )
        )
    result["rows"] = rows
    result["error"] = "; ".join(problems) or None
    result["instance"] = next(
        (row.get("instance") for row in rows if row.get("instance")), ""
    )
    agg = {
        "ok": any(row.get("posts") is not None for row in rows),
        "error": "; ".join(problems) or None,
        "attempts": attempts or 1,
        "elapsed": round(sum(float(o.get("elapsed") or 0.0) for o in outcomes.values()), 2),
        "kind": "network" if problems else None,
    }
    result["_outcome"] = agg
    return result


def _watch_row(
    baseline: Dict[str, Any],
    keyword: str,
    posts: Optional[int],
    engagement: Optional[int],
    *,
    attempt: Optional[int] = None,
    instance: str = "",
) -> Dict[str, Any]:
    row = {
        "keyword": keyword,
        "posts": posts,
        "engagement": engagement,
        "instance": instance,
        "attempts": attempt,
    }
    row.update(
        state_mod.velocity(baseline, keyword, posts=posts, engagement=engagement)
    )
    return row


def _record_watch(baseline: Dict[str, Any], rows: Sequence[Dict[str, Any]]) -> None:
    for row in rows:
        if row.get("posts") is None and row.get("engagement") is None:
            continue
        state_mod.record_topic(
            baseline,
            str(row.get("keyword") or ""),
            posts=row.get("posts"),
            engagement=row.get("engagement"),
        )


# --------------------------------------------------------------------------- #
# config / clients
# --------------------------------------------------------------------------- #
def _prepare_config(
    config: Optional[Config],
    *,
    via: Optional[str] = None,
    proxy: Optional[str] = None,
    regions: Optional[Sequence[str]] = None,
    platforms: Optional[Sequence[str]] = None,
    limit: Optional[int] = None,
    workers: Optional[int] = None,
    archive: Optional[bool] = None,
) -> Config:
    base = config or Config.load()
    overrides: Dict[str, Any] = {}
    if via is not None:
        overrides["via"] = via
    if proxy is not None:
        overrides["proxy"] = proxy
    if regions is not None:
        overrides["regions"] = [str(item).strip() for item in regions if str(item).strip()]
    if platforms is not None:
        overrides["platforms"] = [str(item).strip() for item in platforms if str(item).strip()]
    if limit is not None:
        overrides["trend_count"] = int(limit)
    if workers is not None:
        overrides["max_workers"] = int(workers)
    if archive is not None:
        overrides["archive"] = bool(archive)
    cfg = base.replace(**overrides) if overrides else base
    if not cfg.regions and not cfg.platforms:
        raise RunError("nothing to capture: both regions and platforms are empty")
    return cfg


def _muse_child_env(proxy: str) -> Dict[str, str]:
    """Environment for the muse child: same resolved proxy, UTF-8 output."""
    env = dict(os.environ)
    for key in PROXY_ENV_KEYS:
        env.pop(key, None)
    if proxy:
        for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
            env[key] = proxy
        env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _muse_state_path(cfg: Config, *, write: bool) -> str:
    """Where the muse child keeps its own baseline.

    A written run keeps it next to xhot's baseline; a read-only run uses the
    system temp directory so the child never touches the user's home folder.
    """
    base = cfg.out_dir / "state" if write else Path(tempfile.gettempdir()) / "xhot"
    path = base / "muse-xkit-state.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ""
    return str(path)


def _make_clients(cfg: Config) -> Dict[str, HttpClient]:
    """``web`` follows the proxy setting; newsnow deliberately goes direct."""
    return {
        "web": HttpClient(
            proxy=cfg.proxy, timeout=cfg.timeout, retries=cfg.retries
        ),
        "direct": HttpClient(proxy="none", timeout=cfg.timeout, retries=cfg.retries),
    }


# --------------------------------------------------------------------------- #
# concurrency + isolation
# --------------------------------------------------------------------------- #
def _run_parallel(
    tasks: Sequence[Tuple[str, Callable[[], Dict[str, Any]]]],
    max_workers: int,
    deadline: float,
) -> Dict[str, Dict[str, Any]]:
    """Run guarded tasks concurrently; unfinished work becomes a timeout FAIL."""
    if not tasks:
        return {}
    results: Dict[str, Dict[str, Any]] = {}
    worker_count = max(1, min(int(max_workers or 1), len(tasks)))
    executor = ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="xhot")
    futures = {executor.submit(_guard, name, fn): name for name, fn in tasks}
    try:
        remaining = max(0.0, deadline - time.time())
        iterator = as_completed(futures, timeout=remaining)
        while True:
            try:
                future = next(iterator)
            except StopIteration:
                break
            except FuturesTimeoutError:
                break
            name = futures[future]
            results[name] = future.result()
    finally:
        for future in futures:
            if not future.done():
                future.cancel()
        executor.shutdown(wait=False)
    for name, _fn in tasks:
        if name not in results:
            results[name] = {
                "ok": False,
                "data": None,
                "error": "overall timeout exceeded before this source answered",
                "kind": "timeout",
                "attempts": 0,
                "elapsed": 0.0,
            }
    return results


def _guard(name: str, fn: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    """Never raise: turn any source failure into a recorded FAIL outcome."""
    started = time.time()
    try:
        data = fn()
        attempts = int((data or {}).get("attempts") or 1)
        return {
            "ok": True,
            "data": data,
            "error": None,
            "kind": None,
            "attempts": attempts,
            "elapsed": round(time.time() - started, 2),
        }
    except (FetchError, ParseError) as exc:
        return {
            "ok": False,
            "data": None,
            "error": _short(str(exc)),
            "kind": getattr(exc, "kind", "parse"),
            "attempts": int(getattr(exc, "attempts", 1) or 1),
            "elapsed": round(time.time() - started, 2),
        }
    except Exception as exc:  # noqa: BLE001 - one source must never kill the run
        return {
            "ok": False,
            "data": None,
            "error": _short("{}: {}".format(type(exc).__name__, exc)),
            "kind": "internal",
            "attempts": 1,
            "elapsed": round(time.time() - started, 2),
        }


def _failed_outcome(reason: str) -> Dict[str, Any]:
    return {"ok": False, "data": None, "error": reason, "kind": "internal", "attempts": 0, "elapsed": 0.0}


def _call_record(
    outcome: Dict[str, Any], ok: bool, fallback: str = "no entries parsed"
) -> Dict[str, Any]:
    record = {
        "ok": bool(ok),
        "elapsed": outcome.get("elapsed", 0.0),
        "attempts": outcome.get("attempts", 1),
    }
    if not ok:
        record["error"] = outcome.get("error") or fallback
        record["kind"] = outcome.get("kind")
    return record


def _failure_text(outcome: Dict[str, Any], fallback: str) -> str:
    text = outcome.get("error") or fallback
    return _short(str(text), 200)


def _outcome_error(outcome: Dict[str, Any]) -> Exception:
    message = str(outcome.get("error") or "capture failed")
    if outcome.get("ok"):
        return RunError(message)
    return FetchError(message, kind=str(outcome.get("kind") or "network"))


def _short(text: str, limit: int = 200) -> str:
    return " ".join(str(text or "").split())[:limit]


def _clean_keywords(words: Sequence[str]) -> List[str]:
    seen = []
    for word in words:
        cleaned = str(word).strip().lstrip("#").strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _watch_keywords(
    cfg: Config, trends: Dict[str, Dict[str, Any]], limit: Optional[int]
) -> List[str]:
    seed: List[Dict[str, Any]] = []
    for slug in ("worldwide", "united-states", "japan"):
        seed = list((trends.get(slug) or {}).get("rows") or [])
        if seed:
            break
    if not seed:
        for data in trends.values():
            seed = list((data or {}).get("rows") or [])
            if seed:
                break
    count = int(cfg.watch["from_trends"])
    if limit is not None:
        count = min(count, int(limit))
    words = [str(row.get("name") or "") for row in seed[:count]]
    words.extend(list(cfg.watch["extra_keywords"] or []))
    return _clean_keywords(words)[:MAX_WATCH_KEYWORDS]


# --------------------------------------------------------------------------- #
# outputs
# --------------------------------------------------------------------------- #
def _write_outputs(
    cfg: Config,
    result: Dict[str, Any],
    now: datetime,
    snapshot_path: Path,
    daily_path: Path,
    baseline: Dict[str, Any],
) -> None:
    """Write digest + snapshot + baseline, then prune expired snapshots."""
    digest = result.get("digest") or render_mod.render_digest(result)
    if cfg.archive:
        state_mod.atomic_write_text(daily_path, digest)
    state_mod.atomic_write_text(Path(result["paths"]["latest"]), digest)
    payload = {key: value for key, value in result.items() if key != "digest"}
    state_mod.atomic_write_json(snapshot_path, payload)
    rows = result.get("watch", {}).get("rows") or []
    if rows:
        _record_watch(baseline, rows)
        state_mod.save_state(cfg.state_path, baseline)
    removed = state_mod.prune(Path(result["paths"]["out"]), cfg.retention_days, now=now)
    if removed:
        result["pruned"] = removed
