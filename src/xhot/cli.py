"""Command line interface: ``xhot run|trends|hot|watch|status|doctor``.

Every command works from the same :class:`xhot.config.Config`; overrides are
applied per invocation. Exit codes are stable so cron / scheduled tasks can act
on them: ``0`` = data captured or checks passed, ``1`` = every source failed,
``2`` = configuration or usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from .config import Config, ConfigError
from .http import FetchError, HttpClient, ParseError
from .render import render_hot, render_trends, render_watch
from .runner import RunError, capture, fetch_hot, fetch_trends, fetch_watch
from .sources import muse, newsnow, nitter, trends24
from .sources import platform_label, region_label
from . import state as state_mod

EXIT_OK = 0
EXIT_ALL_FAILED = 1
EXIT_USAGE = 2


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #
def main(argv: Optional[Sequence[str]] = None) -> int:
    """Console-script entry point; returns the process exit code."""
    _ensure_stdio()
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        _error("配置错误：{}".format(exc))
        return EXIT_USAGE
    except RunError as exc:
        _error("无法执行：{}".format(exc))
        return EXIT_USAGE
    except FetchError as exc:
        _error("抓取失败：{}".format(exc))
        return EXIT_ALL_FAILED
    except KeyboardInterrupt:
        _error("已中断")
        return 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xhot",
        description="零依赖抓取 X 趋势、中文热榜与关键词涨速（公开通道，不用 key、不登录）。",
    )
    parser.add_argument("--version", action="version", version="xhot {}".format(__version__))
    subparsers = parser.add_subparsers(dest="command", metavar="命令")

    run_parser = subparsers.add_parser("run", help="抓一轮并写 snapshot / latest.md / 存档")
    _add_common(run_parser)
    run_parser.add_argument("--regions", help="逗号分隔的地区 slug，覆盖配置，例如 worldwide,japan")
    run_parser.add_argument("--platforms", help="逗号分隔的 newsnow 平台 id，覆盖配置")
    run_parser.add_argument("--limit", type=int, help="每个地区抓多少条趋势（默认 20）")
    run_parser.add_argument("--workers", type=int, help="并发线程数（默认 4）")
    run_parser.add_argument("--no-archive", action="store_true", help="不写 daily/ 存档")
    run_parser.add_argument(
        "--watch",
        dest="watch_keywords",
        action="append",
        metavar="K1,K2",
        help="额外跟踪的关键词，逗号分隔且可重复；与配置 watch.extra_keywords 合并",
    )
    run_parser.add_argument("--no-watch", action="store_true", help="跳过关键词涨速")
    run_parser.add_argument(
        "--format",
        choices=["md", "json"],
        help="md 把日报打到 stdout；json 只把结构化结果打到 stdout（不写文件）",
    )
    run_parser.add_argument("--quiet", action="store_true", help="只打印一行摘要")
    run_parser.set_defaults(func=_cmd_run)

    trends_parser = subparsers.add_parser("trends", help="打印一个地区的 X 趋势榜")
    _add_common(trends_parser)
    trends_parser.add_argument("--region", default="worldwide", help="地区 slug（默认 worldwide）")
    trends_parser.add_argument("--limit", type=int, help="最多打印多少条")
    trends_parser.set_defaults(func=_cmd_trends)

    hot_parser = subparsers.add_parser("hot", help="打印中文平台热榜")
    _add_common(hot_parser)
    hot_parser.add_argument("--platform", help="平台 id（默认 weibo）；--all 抓配置里的全部")
    hot_parser.add_argument("--all", action="store_true", help="抓配置里全部平台")
    hot_parser.add_argument("--limit", type=int, help="每个平台最多打印多少条")
    hot_parser.set_defaults(func=_cmd_hot)

    watch_parser = subparsers.add_parser("watch", help="抓关键词涨速并更新基线")
    _add_common(watch_parser)
    watch_parser.add_argument("keywords", nargs="*", help="关键词（默认取 watch.extra_keywords）")
    watch_parser.add_argument("--count", type=int, help="每个关键词采样多少帖（默认 30）")
    watch_parser.add_argument("--no-state", action="store_true", help="只读基线，不写入")
    watch_parser.set_defaults(func=_cmd_watch)

    status_parser = subparsers.add_parser("status", help="显示配置、路径与最近一次运行")
    _add_common(status_parser)
    status_parser.set_defaults(func=_cmd_status)

    doctor_parser = subparsers.add_parser("doctor", help="自检：环境、配置、写入权限、通道连通")
    _add_common(doctor_parser)
    doctor_parser.add_argument("--offline", action="store_true", help="只做本地检查，不联网")
    doctor_parser.set_defaults(func=_cmd_doctor)
    return parser


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", help="配置文件路径（默认找 ./xhot.json、$XHOT_CONFIG）")
    parser.add_argument("--out", help="输出目录（默认 xhot-out）")
    parser.add_argument("--via", choices=["builtin", "muse"], help="内置实现或委托 xkit/muse-xkit")
    parser.add_argument("--proxy", help="代理：auto / none / http://host:port")
    parser.add_argument("--timeout", type=float, help="单次请求超时秒数（默认 20）")
    parser.add_argument("--retries", type=int, help="网络错误重试次数（默认 3）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（便于脚本消费）")


# --------------------------------------------------------------------------- #
# config plumbing
# --------------------------------------------------------------------------- #
def _load_config(args: argparse.Namespace) -> Config:
    cfg = Config.load(getattr(args, "config", None))
    overrides: Dict[str, Any] = {}
    if getattr(args, "out", None):
        overrides["out"] = args.out
    if getattr(args, "via", None):
        overrides["via"] = args.via
    if getattr(args, "proxy", None):
        overrides["proxy"] = args.proxy
    if getattr(args, "timeout", None) is not None:
        overrides["timeout"] = args.timeout
    if getattr(args, "retries", None) is not None:
        overrides["retries"] = args.retries
    if overrides:
        return cfg.replace(**overrides)
    return cfg


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #
def _cmd_run(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    if args.watch_keywords:
        merged = list(cfg.watch["extra_keywords"])
        for chunk in args.watch_keywords:
            merged.extend(_split_csv(chunk))
        cfg = cfg.replace(watch={**cfg.watch, "enabled": True, "extra_keywords": _dedupe(merged)})
    regions = _split_csv(args.regions)
    platforms = _split_csv(args.platforms)
    output_format = args.format or ("json" if args.json else None)
    write_files = output_format != "json"
    human = output_format is None

    def progress(text: str) -> None:
        if human and not args.quiet:
            print(text)

    result = capture(
        cfg,
        regions=regions or None,
        platforms=platforms or None,
        limit=args.limit,
        workers=args.workers,
        archive=False if args.no_archive else None,
        watch=False if args.no_watch else None,
        write=write_files,
        progress=progress,
    )
    summary = result.get("summary") or {}
    if output_format == "json":
        print(json.dumps(_jsonable(result), ensure_ascii=False, indent=1))
    elif output_format == "md":
        print(result.get("digest", ""))
    elif human:
        print(
            "{} captured: {}/{} sources ok -> {}".format(
                result.get("generated_local", ""),
                summary.get("ok", 0),
                summary.get("total", 0),
                (result.get("paths") or {}).get("snapshot", ""),
            )
        )
        if not args.quiet:
            for name, record in (result.get("calls") or {}).items():
                if record.get("error"):
                    print("  FAIL {}: {}".format(name, _one_line(record["error"])))
            latest = (result.get("paths") or {}).get("latest", "")
            if latest:
                print("digest: {}".format(latest))
            for note in result.get("notes") or []:
                print("note: {}".format(note))
    return EXIT_OK if summary.get("ok", 0) > 0 else EXIT_ALL_FAILED


def _cmd_trends(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    data = fetch_trends(cfg, args.region, limit=args.limit)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
    else:
        print(render_trends(data, limit=args.limit))
    return EXIT_OK if data.get("rows") else EXIT_ALL_FAILED


def _cmd_hot(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    platforms = list(cfg.platforms) if args.all else [args.platform or "weibo"]
    failures = 0
    payload: List[Dict[str, Any]] = []
    for platform in platforms:
        try:
            data = fetch_hot(cfg, platform, limit=args.limit)
        except (FetchError, ParseError) as exc:
            failures += 1
            if not args.json:
                print("FAIL {}: {}".format(platform_label(platform), _one_line(str(exc))))
            continue
        payload.append(data)
        if not args.json:
            print(render_hot(data, limit=args.limit))
            print()
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    return EXIT_OK if len(payload) > 0 else EXIT_ALL_FAILED


def _cmd_watch(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    data = fetch_watch(cfg, args.keywords or None, count=args.count, record=not args.no_state)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
    else:
        print("跟踪：{}（与历史中位数比，连续跑才准）".format("、".join(data["keywords"])))
        print(render_watch(data.get("rows") or []))
        if data.get("error"):
            print("FAIL: {}".format(_one_line(str(data["error"]))))
    ok = any(row.get("posts") is not None for row in data.get("rows") or [])
    return EXIT_OK if ok else EXIT_ALL_FAILED


def _cmd_status(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    snapshot = _latest_snapshot(cfg.out_dir)
    payload = _status_payload(cfg, snapshot, args)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return EXIT_OK
    print("xhot {} · 配置 {}".format(__version__, cfg.source_path or "（内置默认值）"))
    print("输出目录：{}".format(cfg.out_dir))
    print("涨速基线：{}".format(cfg.state_path))
    cli, cli_source = muse.find_cli_detail(
        configured=str(cfg.muse.get("cli") or ""), env=os.environ
    )
    via_resolved = "muse" if cfg.via == "muse" and cli else "builtin"
    print(
        "采集：{} 个地区 · {} 个平台 · 请求 via {}".format(
            len(cfg.regions), len(cfg.platforms), cfg.via
        )
    )
    if via_resolved == "muse":
        print("通道（via）：muse · {}（来源 {}）".format(cli, cli_source))
    elif cfg.via == "muse":
        print("通道（via）：builtin · --via muse 未生效（未找到 muse CLI，已回落内置）")
    else:
        print("通道（via）：builtin · 内置实现")
    client = HttpClient(proxy=cfg.proxy, timeout=cfg.timeout, retries=cfg.retries)
    print("代理：{}（{}）".format(client.proxy_label, cfg.proxy))
    if not snapshot:
        print("最近运行：尚无快照（先跑 xhot run）")
        return EXIT_OK
    print(
        "最近快照：{} · 写入 {} · {}/{} 源成功".format(
            snapshot["name"],
            snapshot["modified"],
            snapshot.get("ok", 0),
            snapshot.get("total", 0),
        )
    )
    for name, record in (snapshot.get("calls") or {}).items():
        status = "OK" if record.get("ok") else "FAIL（{}）".format(_one_line(record.get("error") or ""))
        print("  {:<28} {}".format(name, status))
    if cfg.unknown_keys:
        print("未知配置项（会被忽略）：{}".format("、".join(cfg.unknown_keys)))
    return EXIT_OK


def _cmd_doctor(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: Optional[bool], detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    version_ok = sys.version_info >= (3, 9)
    add("python", version_ok, "{}.{}.{}（需要 ≥3.9）".format(*sys.version_info[:3]))
    add("config", True, cfg.source_path or "内置默认值（未找到配置文件）")
    unknown = cfg.unknown_keys
    add("config-keys", not unknown, "未知项：{}".format("、".join(unknown)) if unknown else "全部可识别")

    writable, detail = _check_writable(cfg.out_dir)
    add("out-dir", writable, detail)
    state_writable, state_detail = _check_writable(cfg.state_path.parent)
    add("state-dir", state_writable, state_detail)

    web = HttpClient(proxy=cfg.proxy, timeout=cfg.timeout, retries=0)
    direct = HttpClient(proxy="none", timeout=cfg.timeout, retries=0)
    add("proxy", True, "{}（模式 {}）".format(web.proxy_label, cfg.proxy))

    cli, cli_source = muse.find_cli_detail(
        configured=str(cfg.muse.get("cli") or ""), env=os.environ
    )
    add(
        "muse-cli",
        True if cli else None,
        "找到 {}（来源 {}，--via muse 会委托它）".format(cli, cli_source)
        if cli
        else "未找到 xkit/muse-xkit 或 scripts/xkit.py（--via muse 会回落内置）",
    )
    if cfg.via == "muse":
        add(
            "via",
            True,
            "请求 muse，实际 {}（{}）".format(
                "muse" if cli else "builtin", cli if cli else "CLI 未找到，已回落内置"
            ),
        )

    if args.offline:
        add("network", None, "已跳过（--offline）")
    else:
        probe_timeout = min(float(cfg.timeout), 12.0)
        probes = [
            ("trends24", lambda: trends24.capture(web, "worldwide", limit=3, timeout=probe_timeout)),
            ("newsnow", lambda: newsnow.capture(direct, "weibo", limit=3, timeout=probe_timeout)),
            ("nitter", lambda: nitter.capture(
                web, "test", count=3, timeout=probe_timeout, instances=cfg.nitter_instances
            )),
        ]
        for name, probe in probes:
            started = time.time()
            try:
                data = probe()
                count = len(data.get("rows") or data.get("items") or data.get("posts") or [])
                add("source:" + name, True, "{} 条 · {:.1f}s".format(count, time.time() - started))
            except (FetchError, ParseError) as exc:
                add("source:" + name, False, "{} · {:.1f}s".format(_one_line(str(exc), 160), time.time() - started))

    hard_failures = [check for check in checks if check["ok"] is False]
    network_checks = [check for check in checks if check["name"].startswith("source:")]
    if args.json:
        print(json.dumps({"checks": checks, "ok": not hard_failures and (
            not network_checks or any(check["ok"] for check in network_checks)
        )}, ensure_ascii=False, indent=1))
    else:
        print("xhot doctor · xhot {} · 输出 {}".format(__version__, cfg.out_dir))
        for check in checks:
            mark = "OK  " if check["ok"] is True else ("WARN" if check["ok"] is None else "FAIL")
            print("[{}] {:<14} {}".format(mark, check["name"], check["detail"]))
    if hard_failures:
        return EXIT_USAGE if any(check["name"].startswith("config") for check in hard_failures) else EXIT_ALL_FAILED
    if network_checks and not any(check["ok"] for check in network_checks):
        return EXIT_ALL_FAILED
    return EXIT_OK


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _status_payload(cfg: Config, snapshot: Optional[Dict[str, Any]], args: argparse.Namespace) -> Dict[str, Any]:
    client = HttpClient(proxy=cfg.proxy, timeout=cfg.timeout, retries=cfg.retries)
    cli, cli_source = muse.find_cli_detail(
        configured=str(cfg.muse.get("cli") or ""), env=os.environ
    )
    return {
        "version": __version__,
        "config": cfg.source_path or "",
        "unknown_keys": list(cfg.unknown_keys),
        "out": str(cfg.out_dir),
        "state": str(cfg.state_path),
        "proxy": client.proxy,
        "proxy_mode": cfg.proxy,
        "via": cfg.via,
        "via_requested": cfg.via,
        "via_resolved": "muse" if cfg.via == "muse" and cli else "builtin",
        "muse_cli": cli,
        "muse_cli_source": cli_source,
        "regions": list(cfg.regions),
        "platforms": list(cfg.platforms),
        "last_snapshot": snapshot,
    }


def _latest_snapshot(out_dir: Path) -> Optional[Dict[str, Any]]:
    candidates = sorted(
        (path for path in Path(out_dir).glob("snapshot-*.json") if state_mod.SNAPSHOT_RE.match(path.name)),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    ) if Path(out_dir).is_dir() else []
    if not candidates:
        return None
    newest = candidates[0]
    payload = state_mod.read_json(newest) or {}
    summary = payload.get("summary") or {}
    return {
        "name": newest.name,
        "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(newest.stat().st_mtime)),
        "ok": summary.get("ok", 0),
        "total": summary.get("total", 0),
        "calls": payload.get("calls") or {},
        "generated_at": payload.get("generated_at", ""),
    }


def _check_writable(directory: Path) -> "tuple[bool, str]":
    target = Path(directory)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, "无法创建 {}：{}".format(target, exc)
    probe = target / ".xhot-write-test-{}".format(os.getpid())
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return False, "无法写入 {}：{}".format(target, exc)
    return True, str(target)


def _dedupe(items: Sequence[str]) -> List[str]:
    seen: List[str] = []
    for item in items:
        cleaned = str(item).strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _split_csv(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [item.strip() for item in str(value).split(",") if item.strip()]


def _jsonable(result: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in result.items() if key != "digest"}


def _one_line(text: Any, limit: int = 200) -> str:
    return " ".join(str(text or "").split())[:limit]


def _error(text: str) -> None:
    try:
        print(text, file=sys.stderr)
    except (OSError, ValueError, AttributeError):
        pass


def _ensure_stdio() -> None:
    """``pythonw.exe`` hands us ``None`` streams; keep logging usable anyway."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - stdio quirks must never abort the CLI
            pass


if __name__ == "__main__":  # pragma: no cover - console entry point
    sys.exit(main())
